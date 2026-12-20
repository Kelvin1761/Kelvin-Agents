"""Outcome-blind Tennis dev availability diagnostic, not a PIT or completeness proof."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo
import sqlite3
import sys

SKILLS = Path(__file__).resolve().parents[4] / '.agents' / 'skills'
sys.path[:0] = [str(SKILLS), str(SKILLS / "shared_wong_choi")]
from shared_wong_choi import dev_inventory, research_tennis_source as source, sqlite_payload_archive as archive

FIELD = 'overall_elo'
MAX_AGE = 365 * 86400
MAX_MATCHES = 100000
MAX_SNAPSHOTS = 2000


def _stamp(value):
    return source._time(value)



# Each reason identifies the first failed stage. The furthest stage reached by
# any snapshot wins, so every rejected slot contributes exactly one reason.
REASONS = ('wrong_version', 'no_retained_body', 'invalid_receipt', 'malformed_snapshot', 'identity_mismatch',
           'field_missing', 'invalid_value', 'provenance_missing',
           'provenance_invalid', 'source_timeline', 'raw_missing',
           'raw_metadata_invalid', 'raw_mismatch')


def _snapshot_reason(conn, snap, person, start, asof, policy, bind):
    try:
        created = _stamp(snap['created_at'])
        if created >= start or created >= asof:
            return 'malformed_snapshot'
        if snap['feature_set_version'] != policy.feature_set_version:
            return 'wrong_version'
        raw_json = snap['features_json']
        if not isinstance(raw_json, str) or len(raw_json.encode()) > policy.max_json_bytes:
            return 'malformed_snapshot'
        data = json.loads(raw_json)
        if not isinstance(data, dict):
            return 'malformed_snapshot'
    except (ValueError, TypeError, OverflowError, source.SourceExcluded):
        return 'malformed_snapshot'
    identity = data.get('id')
    if (not isinstance(identity, dict) or type(identity.get('value')) is not int
            or identity['value'] != person):
        return 'identity_mismatch'
    point = data.get(FIELD)
    if not isinstance(point, dict):
        return 'field_missing'
    try:
        if not source._numeric(point.get('value')):
            return 'invalid_value'
    except (TypeError, OverflowError):
        return 'invalid_value'
    prov = point.get('provenance')
    if not isinstance(prov, dict):
        return 'provenance_missing'
    raw_id = prov.get('raw_response_id')
    if (type(raw_id) is not int or raw_id <= 0 or prov.get('warnings') != []
            or not isinstance(prov.get('source_provider'), str)
            or not isinstance(prov.get('source_endpoint'), str)):
        return 'provenance_invalid'
    try:
        seen = _stamp(prov.get('source_timestamp'))
        calculated = _stamp(prov.get('calculated_at'))
        if not (seen <= calculated <= created and
                (created - seen).total_seconds() <= MAX_AGE):
            return 'source_timeline'
    except (ValueError, TypeError, OverflowError, source.SourceExcluded):
        return 'source_timeline'
    raw = conn.execute(
        """SELECT id,provider_name,endpoint,fetched_at,created_at
           FROM raw_api_responses WHERE id=?
           AND julianday(fetched_at)<=julianday(?)
           AND julianday(created_at)<=julianday(?)""",
        (raw_id, created.isoformat(), created.isoformat()),
    ).fetchone()
    if raw is None:
        return 'raw_missing'
    bind(raw)
    provider, endpoint = raw['provider_name'], raw['endpoint']
    if (not isinstance(provider, str) or not provider.strip()
            or not isinstance(endpoint, str) or not endpoint.strip()
            or 'mock' in provider.casefold()):
        return 'raw_metadata_invalid'
    try:
        fetched = _stamp(raw['fetched_at'])
        raw_created = _stamp(raw['created_at'])
    except (ValueError, TypeError, OverflowError, source.SourceExcluded):
        return 'raw_metadata_invalid'
    if (prov['source_provider'] != provider or prov['source_endpoint'] != endpoint
            or fetched != seen or not seen <= raw_created <= calculated):
        return 'raw_mismatch'
    return 'available'


def inspect(db, *, as_of):
    """Count pre-start overall_elo presence on bounded matches, without outcomes."""
    asof = _stamp(as_of)
    cutoff = datetime.combine(dev_inventory.CUTOFF, datetime.min.time(), ZoneInfo('Australia/Sydney')).astimezone(timezone.utc)
    if asof > cutoff or asof > datetime.now(timezone.utc):
        raise ValueError('as_of outside dev window')
    policy = source.TennisSourcePolicy('2020-01-01', (dev_inventory.CUTOFF).isoformat(),
                                       asof.isoformat(), (FIELD,), MAX_AGE, MAX_AGE)
    policy.validate()
    path = Path(db).absolute()
    if not path.is_file() or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('invalid source path')
    codepaths = (Path(__file__), Path(source.__file__), Path(dev_inventory.__file__), Path(archive.__file__))
    code = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in codepaths}
    conn = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1)
    conn.row_factory = sqlite3.Row
    counts = Counter()
    evidence = hashlib.sha256()
    def bind(row):
        evidence.update(json.dumps(dict(row), sort_keys=True, separators=(',', ':'), allow_nan=False).encode() + b'\n')
    try:
        conn.execute('PRAGMA query_only=ON')
        conn.execute('PRAGMA trusted_schema=OFF')
        conn.execute('BEGIN')
        for table in ('matches', 'feature_snapshots', 'raw_api_responses'):
            meta = conn.execute('SELECT type FROM sqlite_schema WHERE name=?', (table,)).fetchone()
            if not meta or meta[0] != 'table':
                raise ValueError('unrecognized evidence table')
        matches = conn.execute('''SELECT id,match_date,start_time_utc,player_a_id,player_b_id FROM matches
            WHERE match_date >= ? AND match_date < ? AND julianday(start_time_utc) < julianday(?)
            AND julianday(start_time_utc) < julianday(?) ORDER BY match_date,id LIMIT ?''',
            (policy.date_from, dev_inventory.CUTOFF.isoformat(), asof.isoformat(), cutoff.isoformat(), MAX_MATCHES + 1)).fetchall()
        if len(matches) > MAX_MATCHES:
            raise ValueError('match limit exceeded')
        for match in matches:
            bind(match)
            counts['matches'] += 1
            try:
                day = datetime.fromisoformat(match['match_date']).date()
                start = _stamp(match['start_time_utc'])
                people = [match['player_a_id'], match['player_b_id']]
                if day.isoformat() != match['match_date'] or day >= dev_inventory.CUTOFF or start >= asof or start >= cutoff or any(type(x) is not int for x in people) or people[0] == people[1]:
                    raise ValueError('invalid match')
            except (ValueError, TypeError, source.SourceExcluded):
                counts['invalid_match'] += 1
                continue
            paired = 0
            for person in people:
                counts['player_slots'] += 1
                rows = conn.execute('''SELECT id,player_id,feature_set_version,features_json,created_at
                    FROM feature_snapshots WHERE match_id=? AND player_id=?
                    AND julianday(created_at) < julianday(?) AND julianday(created_at) < julianday(?)
                    ORDER BY created_at,id LIMIT ?''',
                    (match['id'], person, start.isoformat(), asof.isoformat(), MAX_SNAPSHOTS + 1)).fetchall()
                if len(rows) > MAX_SNAPSHOTS:
                    raise ValueError('snapshot limit exceeded')
                found = False
                reasons = []
                if not rows:
                    counts['no_prestart_snapshot'] += 1
                for snap in rows:
                    # Run the same lossless reader used by the shared inventory. Never
                    # expand earlier than the match, person and time checks in SQL.
                    snap = dict(snap)
                    stored = snap['features_json']
                    try:
                        body = archive.read_payload(
                            conn, 'feature_snapshot', snap['id'], stored,
                            max_bytes=min(policy.max_json_bytes, archive.MAX_PAYLOAD_BYTES))
                    except archive.PayloadArchiveLimit as exc:
                        raise ValueError('feature snapshot too large') from exc
                    except archive.PayloadArchiveError:
                        bind({'snapshot': snap['id'], 'error': 'invalid_receipt'})
                        reasons.append('invalid_receipt')
                        continue
                    if not stored and body:
                        counts['verified_retained_snapshots'] += 1
                    snap['features_json'] = body
                    bind(snap)
                    if not body:
                        reasons.append('no_retained_body')
                        continue
                    reason = _snapshot_reason(conn, snap, person, start, asof,
                                              policy, bind)
                    if reason == 'available':
                        found = True
                    else:
                        reasons.append(reason)
                if rows and not found:
                    # Fixed stage order breaks ties consistently across snapshots.
                    deepest = max(reasons, key=REASONS.index)
                    counts['unverified_' + deepest] += 1
                counts['available' if found else 'unavailable'] += 1
                paired += found
                if rows and not found:
                    counts['prestart_unverified'] += 1
            counts[('neither', 'one', 'both')[paired]] += 1
    finally:
        conn.close()
    if (counts['matches'] != sum(counts[k] for k in ('invalid_match', 'neither', 'one', 'both'))
            or counts['available'] != 2*counts['both'] + counts['one']
            or counts['unavailable'] != counts['no_prestart_snapshot'] + counts['prestart_unverified']
            or counts['player_slots'] != counts['available'] + counts['unavailable']
            or counts['prestart_unverified'] != sum(counts['unverified_' + reason] for reason in REASONS)):
        raise ValueError('availability counts do not reconcile')
    if code != {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in codepaths}:
        raise ValueError('code changed')
    return {'research_only': True, 'as_of': asof.isoformat(), 'dev_cutoff_exclusive': cutoff.isoformat(),
            'field': FIELD, 'counts': dict(sorted(counts.items())), 'evidence_sha256': evidence.hexdigest(),
            'code_sha256': code, 'complete_dev_verified': False, 'pit_verified': False,
            'screen_authorized': False, 'promotion_allowed': False,
            'limitations': ['mutable_database_not_historical_witness', 'derivation_not_verified',
                            'no_independent_full_history_census', 'only_snapshots_before_as_of_and_start']}
