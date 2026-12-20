"""Bounded sealed-featured dev round-source audit; aggregate output only.

Current DB and local timestamps are not immutable capture-time attestations.
This module neither repairs fixtures nor establishes PIT/model eligibility.
"""
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / '.agents/skills'), str(ROOT / 'tennis-wong-choi/src')]
from shared_wong_choi.learning_split import read_split, _tennis_db
from shared_wong_choi.sqlite_payload_archive import read_payload
from shared_wong_choi.research_tennis_source import _name, _time
from tennis_wc.sources.sportsbet_fixture_mapping import sportsbet_round_label, sportsbet_competition_meta

CUTOFF = '2026-12-01T00:00:00+00:00'
PIN = '67fdb5158f8aa9667f3884d9093ab339f2f8d60d8c34649cff1f078faccc769c'
MISSING = {'', 'UNKNOWN', 'N/A', 'NA', 'NONE', 'NULL'}
CONTROL = Path.home() / 'WongChoiData/WongChoiControl'


def missing(value):
    return value is None or str(value).strip().upper() in MISSING


def classify(pick, obs, raw, fetched, created):
    """Return coarse reason only, never participant names or event IDs."""
    try:
        start, decision = _time(pick['start_time_utc']), _time(pick['featured_at'])
        if (not decision < start or decision >= _time(CUTOFF)
                or not isinstance(pick.get('match_date'), str) or pick['match_date'] >= '2026-12-01'):
            return 'invalid_decision', None
        if not (_time(obs['observed_at']) < decision and _time(fetched) < decision and _time(created) < decision):
            return 'source_not_predecision', None
        fixture = json.loads(obs['fixture_json'])
        if _time(fixture['start_time_utc']) != start:
            return 'fixture_schedule_mismatch', None
        if (type(fixture.get('player_a_id')) is not int or type(fixture.get('player_b_id')) is not int
                or fixture.get('player_a_id') <= 0 or fixture.get('player_b_id') <= 0
                or fixture.get('player_a_id') == fixture.get('player_b_id')
                or not fixture.get('market_event_id')):
            return 'fixture_identity_ambiguous', None
        events = raw if isinstance(raw, list) else [raw]
        matches = [e for e in events if isinstance(e, dict) and str(e.get('event_id')) == str(fixture.get('market_event_id'))]
        if len(matches) != 1:
            return 'raw_event_missing_or_ambiguous', None
        event = matches[0]
        names = [_name(fixture['player_a_name']), _name(fixture['player_b_name'])]
        if names[0] == names[1] or [_name(event['player_a_name']), _name(event['player_b_name'])] != names:
            return 'raw_participant_mismatch', None
        if _time(event['start_time_utc']) != start:
            return 'raw_schedule_mismatch', None
        nested = event.get('raw') if isinstance(event.get('raw'), dict) else {}
        nested_event = nested.get('event') if isinstance(nested.get('event'), dict) else {}
        root_round = sportsbet_round_label(*(event.get(x) for x in ('round', 'event_name', 'name', 'event_url', 'competition')))
        nested_round = sportsbet_round_label(nested_event.get('name'))
        comp = str(event.get('competition') or '')
        meta = sportsbet_competition_meta(comp, match_date=pick['match_date'])
        category = ('doubles' if 'doubles' in comp.casefold() else
                    'supported_tour' if meta.is_mvp_supported else 'unsupported_or_unconfirmed')
        return 'identity_and_time_consistent', {
            'fixture_round_missing': missing(fixture.get('round')),
            'root_round_available': bool(root_round),
            'nested_only_round_available': bool(nested_round and not root_round),
            'fixture_round_conflict': bool(root_round and not missing(fixture.get('round')) and root_round.casefold() != str(fixture['round']).strip().casefold()),
            'competition_category': category,
        }
    except (TypeError, ValueError, KeyError, AttributeError):
        return 'invalid_or_missing_source', None


def audit(control=CONTROL, db=None):
    split = read_split(control, 'tennis')
    keys = split['keys']
    if (split.get('keys_sha256') != PIN or len(keys) != 216 or len(set(keys)) != 216
            or split.get('source_summary', {}).get('settlement_cutoff') != CUTOFF
            or any(not k.isascii() or not k.isdecimal() or str(int(k)) != k for k in keys)):
        raise ValueError('dev seal mismatch')
    counts = Counter()
    con = sqlite3.connect(Path(db if db is not None else _tennis_db()).resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA query_only=ON')
    con.execute('PRAGMA trusted_schema=OFF')
    try:
        for key in keys:
            rows = con.execute('''SELECT f.match_date, f.start_time_utc, f.featured_at,
                   o.fixture_json, o.observed_at, r.id raw_id, r.provider_name, r.response_json, r.fetched_at, r.created_at
                   FROM featured_picks f JOIN fixture_observations o ON o.match_id=f.match_id
                   JOIN raw_api_responses r ON r.id=o.raw_response_id
                   WHERE f.id=? AND o.observed_at < f.featured_at
                   ORDER BY o.observed_at DESC, o.id DESC LIMIT 1''', (int(key),)).fetchall()
            if len(rows) != 1:
                counts['no_predecision_observation_with_raw_ref'] += 1
                continue
            row = dict(rows[0])
            try:
                raw = json.loads(read_payload(con, 'raw_response', row['raw_id'], row['response_json'], max_bytes=4_000_000))
            except (ValueError, TypeError):
                counts['raw_unreadable'] += 1
                continue
            status, info = classify(row, row, raw, row['fetched_at'], row['created_at'])
            counts[status] += 1
            if info:
                # Inspect bounded earlier observation metadata, not results or live
                # matches. A matching source is a lead, not independent proof.
                older = con.execute('''SELECT o.fixture_json,o.observed_at,r.provider_name,r.fetched_at,r.created_at
                    FROM featured_picks f JOIN fixture_observations o ON o.match_id=f.match_id
                    JOIN raw_api_responses r ON r.id=o.raw_response_id
                    WHERE f.id=? AND o.observed_at < f.featured_at
                    ORDER BY o.observed_at DESC, o.id DESC LIMIT 101''', (int(key),)).fetchall()
                if len(older) > 100:
                    counts['alternate_observation_budget_exceeded'] += 1
                else:
                    baseline = json.loads(row['fixture_json'])
                    candidates = set()
                    for previous in older:
                        try:
                            f = json.loads(previous['fixture_json'])
                            if (previous['provider_name'] != row['provider_name']
                                and _time(previous['observed_at']) < _time(row['featured_at'])
                                and _time(previous['fetched_at']) < _time(row['featured_at'])
                                and _time(previous['created_at']) < _time(row['featured_at'])
                                and _time(f['start_time_utc']) == _time(row['start_time_utc'])
                                and [_name(f['player_a_name']), _name(f['player_b_name'])] ==
                                    [_name(baseline['player_a_name']), _name(baseline['player_b_name'])]
                                and not missing(f.get('round'))):
                                candidates.add(str(previous['provider_name']))
                        except (ValueError, TypeError, KeyError, AttributeError):
                            continue
                    if candidates:
                        counts['alternate_provider_round_metadata_lead'] += 1
                counts['category_' + info['competition_category']] += 1
                for label in ('fixture_round_missing', 'root_round_available', 'nested_only_round_available', 'fixture_round_conflict'):
                    counts[label] += int(info[label])
                if info['fixture_round_missing'] and info['root_round_available']:
                    counts['missing_fixture_but_root_parseable'] += 1
                if info['fixture_round_missing'] and info['nested_only_round_available']:
                    counts['missing_fixture_but_nested_parseable'] += 1
    finally:
        con.close()
    return {'scope': 'all sealed featured IDs; not all fixtures', 'sample_size': len(keys),
            'cutoff': CUTOFF, 'counts': dict(sorted(counts.items())), 'historical_attestation': False,
            'safe_repair_authorized': False, 'blockers': ['mutable_db', 'timestamps_not_independently_attested',
            'single_observation_per_pick', 'no_cross_provider_identity_proof']}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True, indent=2))
