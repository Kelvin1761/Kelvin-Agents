"""Read-only dev match metadata census; not a complete universe or PIT proof.

Never selects participants, outcomes, pick/price rows, fixture JSON or raw bodies.
Current matches are mutable; observation timestamps cannot prove their identity.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
import json
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills'))
from shared_wong_choi.learning_split import _tennis_db

CUTOFF = '2026-12-01T00:00:00+00:00'
DATE_CUTOFF = '2026-12-01'
MAX_MATCHES = 100_000
MAX_OBSERVATIONS = 300_000


def aware(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def valid_day(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def analyze(matches, observations):
    """All inputs are dev-scoped metadata; no participant or raw payload data."""
    cutoff = aware(CUTOFF)
    counts, tours = Counter(), defaultdict(Counter)
    by_id, event_groups, provider_groups = {}, defaultdict(list), defaultdict(list)
    for m in matches:
        mid = m['id']
        if mid in by_id:
            raise ValueError('duplicate database match identity')
        created, updated, start = (aware(m.get(k)) for k in ('created_at','updated_at','start_time_utc'))
        # SQL also fences dates; rejecting unzoned times prevents SQLite treating
        # a naive timestamp as UTC historical authority.
        if not valid_day(m.get('match_date')) or m['match_date'] >= DATE_CUTOFF or created is None or created >= cutoff:
            counts['invalid_or_unzoned_dev_metadata'] += 1
            continue
        tour = m['tour'] if m.get('tour') in ('ATP','WTA') else 'UNKNOWN'
        by_id[mid] = m
        counts['eligible_metadata_rows'] += 1
        tours[tour]['current_match_rows'] += 1
        if updated is None:
            counts['current_updated_at_missing_or_unzoned'] += 1
            tours[tour]['current_updated_at_missing_or_unzoned'] += 1
        elif updated >= cutoff:
            counts['current_updated_at_at_or_after_cutoff'] += 1
            tours[tour]['current_updated_at_at_or_after_cutoff'] += 1
        else:
            counts['current_updated_at_before_cutoff_not_pit_proof'] += 1
        if start is None:
            counts['current_start_missing_or_unzoned'] += 1
        elif start >= cutoff:
            counts['current_start_at_or_after_cutoff'] += 1
        else:
            counts['current_start_before_cutoff'] += 1
            if start.date().isoformat() != m['match_date']:
                # Match-day may be local; this is a discrepancy, not an error.
                counts['utc_start_date_differs_match_day'] += 1
        if m.get('supersedes_match_id') is not None:
            counts['current_has_supersedes_reference'] += 1
        if not m.get('provider_match_id'):
            counts['current_provider_match_id_missing'] += 1
        if m.get('source_provider') and m.get('provider_match_id'):
            provider_groups[(str(m['source_provider']), str(m['provider_match_id']))].append(mid)
        if not m.get('market_event_id'):
            counts['current_market_event_id_missing'] += 1
        else:
            event_groups[str(m['market_event_id'])].append(mid)
        counts['current_status_' + (m.get('fixture_status') if m.get('fixture_status') in ('ACTIVE','QUARANTINED','DISPUTED','NOT_LISTED','SUPERSEDED') else 'other_or_missing')] += 1
    counts['current_duplicate_provider_match_groups'] = sum(len(v) > 1 for v in provider_groups.values())
    counts['current_duplicate_provider_match_rows'] = sum(len(v) for v in provider_groups.values() if len(v) > 1)
    counts['current_duplicate_market_event_groups'] = sum(len(v) > 1 for v in event_groups.values())
    counts['current_duplicate_market_event_rows'] = sum(len(v) for v in event_groups.values() if len(v) > 1)
    flags = defaultdict(set)
    for o in observations:
        mid = o['match_id']
        if mid not in by_id:
            continue
        m = by_id[mid]
        observed = aware(o.get('observed_at'))
        if observed is None or observed >= cutoff:
            counts['observation_invalid_or_unzoned'] += 1
            continue
        flags[mid].add('observation_before_cutoff')
        start = aware(m.get('start_time_utc'))
        if start is None or start >= cutoff or observed >= start:
            continue
        flags[mid].add('observation_before_current_start')
        updated = aware(m.get('updated_at'))
        if updated is None:
            flags[mid].add('prestart_current_update_time_unknown')
        elif updated >= cutoff:
            flags[mid].add('prestart_current_metadata_updated_after_cutoff')
        else:
            flags[mid].add('prestart_current_update_before_cutoff_not_pit_proof')
        fetched, created = aware(o.get('raw_fetched_at')), aware(o.get('raw_created_at'))
        if not o.get('raw_response_id'):
            flags[mid].add('raw_reference_missing')
        elif fetched is None or created is None or fetched >= cutoff or created >= cutoff:
            flags[mid].add('raw_metadata_missing_unzoned_or_after_cutoff')
        elif max(fetched, created) < start and max(fetched, created) <= observed:
            flags[mid].add('observation_raw_metadata_before_current_start')
        else:
            flags[mid].add('raw_metadata_not_available_at_observation_or_start')
    for mid in by_id:
        t = by_id[mid]['tour'] if by_id[mid].get('tour') in ('ATP','WTA') else 'UNKNOWN'
        if mid not in flags:
            counts['no_valid_pre_cutoff_observation'] += 1
            tours[t]['no_valid_pre_cutoff_observation'] += 1
        for name in flags[mid]:
            counts[name] += 1
            tours[t][name] += 1
    for key in ('invalid_or_unzoned_dev_metadata', 'current_updated_at_at_or_after_cutoff',
                'current_updated_at_missing_or_unzoned', 'current_provider_match_id_missing',
                'current_start_at_or_after_cutoff', 'observation_invalid_or_unzoned',
                'prestart_current_metadata_updated_after_cutoff', 'prestart_current_update_time_unknown'):
        counts.setdefault(key, 0)
    return {'counts': dict(sorted(counts.items())), 'by_tour': {k:dict(sorted(v.items())) for k,v in sorted(tours.items())}}


def inventory(db=None):
    conn = sqlite3.connect(Path(db if db is not None else _tennis_db()).resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only=ON')
    conn.execute('PRAGMA trusted_schema=OFF')
    deadline = time.monotonic() + 30
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
    try:
        match_sql = '''SELECT id,tour,match_date,created_at,updated_at,start_time_utc,fixture_status,
                       supersedes_match_id,source_provider,provider_match_id,market_event_id FROM matches
                       WHERE date(match_date) < date(?) AND julianday(created_at) < julianday(?) ORDER BY id LIMIT ?'''
        matches = conn.execute(match_sql, (DATE_CUTOFF,CUTOFF,MAX_MATCHES + 1)).fetchall()
        if len(matches) > MAX_MATCHES:
            raise ValueError('match budget exceeded')
        observation_sql = '''SELECT o.match_id,o.observed_at,o.raw_response_id,
                     r.fetched_at raw_fetched_at,r.created_at raw_created_at
                FROM matches m JOIN fixture_observations o ON o.match_id=m.id
                LEFT JOIN raw_api_responses r ON r.id=o.raw_response_id
                    AND julianday(r.fetched_at)<julianday(?) AND julianday(r.created_at)<julianday(?)
                WHERE date(m.match_date)<date(?) AND julianday(m.created_at)<julianday(?)
                  AND julianday(o.observed_at)<julianday(?) ORDER BY m.id,o.id LIMIT ?'''
        observations = conn.execute(observation_sql, (CUTOFF,CUTOFF,DATE_CUTOFF,CUTOFF,CUTOFF,MAX_OBSERVATIONS+1)).fetchall()
        if len(observations) > MAX_OBSERVATIONS:
            raise ValueError('observation budget exceeded')
        output = analyze([dict(r) for r in matches], [dict(r) for r in observations])
        return {'scope': 'current dev-scoped match metadata candidate inventory', 'cutoff': CUTOFF,
                'match_rows_sql': len(matches), 'observation_rows_sql': len(observations), **output,
                'complete_universe_verified': False, 'pit_verified': False, 'screen_authorized': False,
                'blockers': ['mutable_current_match_metadata', 'observation_identity_and_schedule_unchecked',
                             'raw_content_and_source_identity_unchecked', 'independent_time_and_completeness_unverified',
                             'no_new_universe_seal']}
    finally:
        conn.close()


if __name__ == '__main__':
    print(json.dumps(inventory(), sort_keys=True, indent=2))
