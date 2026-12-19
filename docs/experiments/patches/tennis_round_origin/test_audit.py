import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location('round_origin', Path(__file__).with_name('audit.py'))
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def case():
    pick = {'start_time_utc': '2026-11-01T12:00:00Z', 'featured_at': '2026-11-01T11:00:00Z', 'match_date': '2026-11-01'}
    fixture = {'start_time_utc': pick['start_time_utc'], 'player_a_id': 1, 'player_b_id': 2,
               'player_a_name': 'A Player', 'player_b_name': 'B Player', 'market_event_id': 'x', 'round': 'UNKNOWN'}
    obs = {'fixture_json': json.dumps(fixture), 'observed_at': '2026-11-01T10:00:00Z'}
    raw = [{'event_id': 'x', 'player_a_name': 'A Player', 'player_b_name': 'B Player',
            'start_time_utc': pick['start_time_utc'], 'competition': 'WTA Rome', 'raw': {'event': {'name': 'Quarter Final'}}}]
    return pick, fixture, obs, raw


def test_parser_detects_nested_only_and_no_promotion():
    pick, _, obs, raw = case()
    status, out = audit.classify(pick, obs, raw, '2026-11-01T10:00:00Z', '2026-11-01T10:00:00Z')
    assert status == 'identity_and_time_consistent'
    assert out['fixture_round_missing'] and out['nested_only_round_available']
    assert not out['root_round_available']


def test_wrong_identity_and_duplicate_events_fail_closed():
    pick, fixture, obs, raw = case()
    fixture['player_b_id'] = 1
    obs['fixture_json'] = json.dumps(fixture)
    assert audit.classify(pick, obs, raw, '2026-11-01T10:00:00Z', '2026-11-01T10:00:00Z')[0] == 'fixture_identity_ambiguous'
    pick, _, obs, raw = case()
    assert audit.classify(pick, obs, raw * 2, '2026-11-01T10:00:00Z', '2026-11-01T10:00:00Z')[0] == 'raw_event_missing_or_ambiguous'
    raw[0]['player_b_name'] = 'other'
    assert audit.classify(pick, obs, raw, '2026-11-01T10:00:00Z', '2026-11-01T10:00:00Z')[0] == 'raw_participant_mismatch'


def test_times_are_aware_and_strictly_before_decision():
    pick, _, obs, raw = case()
    assert audit.classify(pick, obs, raw, '2026-11-01T11:00:00Z', '2026-11-01T10:00:00Z')[0] == 'source_not_predecision'
    assert audit.classify(pick, obs, raw, '2026-11-01 10:00:00', '2026-11-01T10:00:00Z')[0] == 'invalid_or_missing_source'
    pick['featured_at'] = '2026-12-01T00:00:00Z'
    assert audit.classify(pick, obs, raw, '2026-11-01T10:00:00Z', '2026-11-01T10:00:00Z')[0] == 'invalid_decision'


def test_missing_contract_and_doubles():
    assert all(audit.missing(v) for v in (None, '', 'unknown', ' N/A '))
    pick, _, obs, raw = case()
    raw[0]['competition'] = 'WTA Doubles'
    assert audit.classify(pick, obs, raw, '2026-11-01T10:00:00Z', '2026-11-01T10:00:00Z')[1]['competition_category'] == 'doubles'
