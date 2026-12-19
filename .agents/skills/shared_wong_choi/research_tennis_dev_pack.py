"""Aggregate-only, read-only inspection of the sealed featured Tennis dev census.

This is an eligibility diagnostic, not a PIT dataset or permission to evaluate.
Active database records are mutable and cannot independently attest history.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import time

from .learning_split import read_split, _tennis_db
from .research_tennis_source import (
    TennisSourcePolicy, _Reader, _time, _name, SourceExcluded,
    _PRICE_COLUMNS, _FEATURE_COLUMNS,
)

CUTOFF = '2026-12-01T00:00:00+00:00'
KEYS_HASH = '67fdb5158f8aa9667f3884d9093ab339f2f8d60d8c34649cff1f078faccc769c'
CONTROL = Path.home() / 'WongChoiData/WongChoiControl'
MAX_ROWS = 2000


def _keys(control):
    split = read_split(control, 'tennis')
    keys = split['keys']
    if (split.get('keys_sha256') != KEYS_HASH or len(keys) != 216
            or len(set(keys)) != 216
            or split.get('source_summary', {}).get('settlement_cutoff') != CUTOFF
            or any(not k.isascii() or not k.isdecimal() or str(int(k)) != k or int(k) <= 0 for k in keys)):
        raise ValueError('unexpected tennis dev seal or cutoff')
    return [int(k) for k in keys]


def _rows(conn, sql, args):
    rows = conn.execute(sql, args).fetchmany(MAX_ROWS + 1)
    if len(rows) > MAX_ROWS:
        raise ValueError('per-pick row limit exceeded')
    return [dict(r) for r in rows]



def _reason(exc):
    # Emit only known implementation-defined error tokens; never leak row data.
    reason = str(exc).split(':', 1)[0]
    known = {'empty_json', 'invalid_json', 'invalid_retained_source', 'missing_raw_response',
             'invalid_raw_reference', 'mock_or_unknown_provider', 'feature_player_identity_mismatch',
             'missing_numeric_feature_or_provenance', 'feature_provenance_warning',
             'feature_source_mismatch', 'future_or_mismatched_feature_source', 'stale_feature_source',
             'price_provider_mismatch', 'raw_event_identity_mismatch', 'raw_participant_or_bookmaker_mismatch',
             'raw_schedule_mismatch', 'live_or_ambiguous_market_state', 'live_or_ambiguous_market_status',
             'missing_raw_markets', 'ambiguous_raw_market', 'raw_selection_identity_mismatch',
             'raw_price_mismatch', 'price_not_verifiably_pre_start', 'invalid_two_way_price',
             'invalid_or_naive_timestamp'}
    return reason if reason in known else 'malformed_or_unclassified'

def inspect(control=CONTROL, db=None):
    ids = _keys(control)
    counts = Counter()
    # URI mode=ro preserves WAL visibility. query_only is a second write barrier.
    conn = sqlite3.connect(Path(db if db is not None else _tennis_db()).resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only=ON')
    conn.execute('PRAGMA trusted_schema=OFF')
    conn.set_progress_handler(lambda: 1 if __import__('time').monotonic() > deadline else 0, 10000)
    deadline = time.monotonic() + 60
    policy = TennisSourcePolicy('2020-01-01', '2026-11-30', CUTOFF, ('overall_elo',), 86400 * 365, 86400 * 365)
    reader = _Reader(conn, policy, lambda: None)
    try:
        for key in ids:
            pick = _rows(conn, 'SELECT id,match_id,match_date,start_time_utc,featured_at FROM featured_picks WHERE id=?', (key,))
            if len(pick) != 1:
                counts['missing_pick'] += 1
                continue
            p = pick[0]
            try:
                decision, start = _time(p['featured_at']), _time(p['start_time_utc'])
                if not (decision < start and decision < _time(CUTOFF) and p['match_date'] < '2026-12-01'):
                    raise ValueError()
            except (ValueError, TypeError, SourceExcluded):
                counts['invalid_pick_time'] += 1
                continue
            counts['pick_prestart'] += 1
            # All child rows are scoped through the sealed featured ID.
            fixtures = _rows(conn, 'SELECT o.* FROM fixture_observations o JOIN featured_picks f ON f.match_id=o.match_id WHERE f.id=? ORDER BY o.id', (key,))
            candidates = []
            fixture_reasons = set()
            for row in fixtures:
                try:
                    if not isinstance(row['fixture_json'], str) or len(row['fixture_json'].encode()) > 4_000_000:
                        raise ValueError('fixture payload limit')
                    data = json.loads(row['fixture_json'])
                    if not isinstance(data, dict):
                        raise ValueError('invalid fixture')
                    if not data.get('start_time_utc'):
                        fixture_reasons.add('missing_schedule')
                        continue
                    if data.get('player_a_id') == data.get('player_b_id'):
                        fixture_reasons.add('duplicate_player')
                    if _time(row['observed_at']) >= decision:
                        fixture_reasons.add('not_before_decision')
                    if _time(data['start_time_utc']) != start:
                        fixture_reasons.add('schedule_mismatch')
                    if (_time(row['observed_at']) < decision and _time(data['start_time_utc']) == start
                            and data.get('player_a_id') != data.get('player_b_id')
                            and type(data.get('player_a_id')) is int and type(data.get('player_b_id')) is int):
                        candidates.append((row, data))
                except (ValueError, TypeError, KeyError, SourceExcluded):
                    fixture_reasons.add('malformed_or_incomplete')
            if not candidates:
                counts['fixture_timing_missing'] += 1
                for reason in fixture_reasons or {'no_observation'}:
                    counts['fixture_gap_' + reason] += 1
                continue
            counts['fixture_timing_exists'] += 1
            # Historical observation must agree on identity; never use current matches as evidence.
            identities = {(x[1]['player_a_id'], x[1]['player_b_id'], x[1].get('market_event_id')) for x in candidates}
            if len(identities) != 1:
                counts['fixture_identity_ambiguous'] += 1
                continue
            fixture, data = candidates[-1]
            try:
                names = [_name(data['player_a_name']), _name(data['player_b_name'])]
                if names[0] == names[1] or not data.get('market_event_id'):
                    raise ValueError()
            except (ValueError, KeyError, SourceExcluded):
                counts['fixture_identity_invalid'] += 1
                continue
            counts['fixture_identity_consistent'] += 1
            match = {'id': p['match_id'], 'market_event_id': str(data['market_event_id'])}
            quotes = _rows(conn, f'SELECT {_PRICE_COLUMNS} FROM market_odds_snapshots WHERE match_id IN (SELECT match_id FROM featured_picks WHERE id=?) ORDER BY id', (key,))
            eligible_quotes = []
            for q in quotes:
                try:
                    if (q['event_id'] != match['market_event_id'] or q['market_key'] != 'match_winner'
                            or q['source_provider'] != 'sportsbet' or q['bookmaker'] != 'Sportsbet'
                            or max(_time(q['fetched_at']), _time(q['created_at'])) >= decision):
                        continue
                    eligible_quotes.append(q)
                except SourceExcluded:
                    continue
            if eligible_quotes:
                counts['market_timing_exists'] += 1
            verified_names = set()
            quote_reasons = set()
            for q in eligible_quotes:
                try:
                    verified = reader.quote(q, match, names, start)
                    if _time(verified['available_at']) < decision:
                        verified_names.add(_name(q['selection_name']))
                except (ValueError, KeyError, TypeError) as exc:
                    quote_reasons.add(_reason(exc))
                    continue
            if verified_names != set(names):
                for reason in quote_reasons or {'no_matching_quote'}:
                    counts['market_gap_' + reason] += 1
            if verified_names == set(names):
                counts['market_two_player_raw_verified'] += 1
            snapshots = reader.query(f'SELECT {_FEATURE_COLUMNS} FROM feature_snapshots WHERE match_id IN (SELECT match_id FROM featured_picks WHERE id=?) ORDER BY id', (key,))
            people = [data['player_a_id'], data['player_b_id']]
            available = []
            for s in snapshots:
                try:
                    if s['player_id'] in people and _time(s['created_at']) < decision:
                        available.append(s)
                except SourceExcluded:
                    pass
            if {s['player_id'] for s in available} == set(people):
                counts['feature_two_player_timing_exists'] += 1
            verified = set()
            feature_reasons = set()
            for s in available:
                try:
                    reader.features(s, names[people.index(s['player_id'])], decision)
                    verified.add(s['player_id'])
                except (ValueError, KeyError, TypeError) as exc:
                    feature_reasons.add(_reason(exc))
                    continue
            if verified != set(people):
                for reason in feature_reasons or {'no_matching_snapshot'}:
                    counts['feature_gap_' + reason] += 1
            if verified == set(people):
                counts['feature_overall_elo_provenance_verified'] += 1
    finally:
        conn.close()
    return {'schema_version': 'tennis-featured-dev-eligibility/v1', 'sealed_featured_count': len(ids),
            'scope': 'sealed featured census only; not full development population',
            'cutoff': CUTOFF, 'counts': dict(sorted(counts.items())),
            'blockers': ['active_database_is_not_historical_witness', 'fixture_raw_and_clock_not_independently_attested',
                         'feature_derivations_not_independently_verified', 'market_history_not_proven_complete',
                         'featured_census_not_full_development_population'],
            'pit_dataset_ready': False, 'evaluator_authorized': False, 'screen_authorized': False}


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(inspect(), sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
