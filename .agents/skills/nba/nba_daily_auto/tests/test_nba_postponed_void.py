from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nba_postponed_void import postponed_void


def test_boundary_and_final():
    tip = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert not postponed_void(tip + timedelta(hours=47), tip, False)
    assert postponed_void(tip + timedelta(hours=48), tip, False)
    assert not postponed_void(tip + timedelta(hours=48), tip, True)


def test_missing_invalid_and_naive_times_are_not_guessed():
    now = '2026-12-03T11:00:00+11:00'
    assert postponed_void(now, '2026-12-01T00:00:00Z', False)
    for tip in (None, 'bad', '2026-12-01T00:00:00'):
        assert not postponed_void(now, tip, False)


def test_sweep_boundary_persists_and_ignores_late_result(tmp_path):
    import json
    from nba_postponed_void import read, sweep
    tip = datetime(2026, 12, 1, tzinfo=timezone.utc)
    (tmp_path / 'Sportsbet_Odds_BOS_NYK.json').write_text(json.dumps({'event_start_time': tip.isoformat()}))
    (tmp_path / 'Sportsbet_Odds_LAL_GSW.json').write_text(json.dumps({'event_start_time': None}))
    assert sweep(tmp_path, tip + timedelta(hours=47)) == {'added': 0, 'missing_tip': 1}
    assert not read(tmp_path)
    assert sweep(tmp_path, tip + timedelta(hours=48)) == {'added': 1, 'missing_tip': 1}
    original = (tmp_path / 'Postponed_Voids.json').read_bytes()
    (tmp_path / 'Results_Brief_2026-12-01.json').write_text(json.dumps({
        '_version': 'RESULTS_BRIEF_V1', 'games': [{'away': {'team': 'BOS'},
        'home': {'team': 'NYK'}, 'status': 'Final'}]}))
    assert sweep(tmp_path, tip + timedelta(hours=49)) == {'added': 0, 'missing_tip': 1}
    assert (tmp_path / 'Postponed_Voids.json').read_bytes() == original
    assert read(tmp_path)['BOS_NYK']['void_reason'] == 'postponed_no_result'


def test_sweep_final_is_not_void_and_corrupt_evidence_fails_closed(tmp_path):
    import json
    import pytest
    from nba_postponed_void import sweep
    tip = datetime(2026, 12, 1, tzinfo=timezone.utc)
    (tmp_path / 'Sportsbet_Odds_BOS_NYK.json').write_text(json.dumps({'event_start_time': tip.isoformat()}))
    (tmp_path / 'Results_Brief_2026-12-01.json').write_text(json.dumps({
        '_version': 'RESULTS_BRIEF_V1', 'games': [{'away': {'team': 'BOS'},
        'home': {'team': 'NYK'}, 'status': 'Final'}]}))
    assert sweep(tmp_path, tip + timedelta(hours=48))['added'] == 0
    (tmp_path / 'Postponed_Voids.json').write_text('{bad')
    with pytest.raises(ValueError):
        sweep(tmp_path, tip + timedelta(hours=48))


def test_sweep_enumerates_schedule_sidecars_tracking_and_entry_hash_is_stable(tmp_path):
    import json
    from nba_postponed_void import read_with_sha, sweep
    tip = datetime(2026, 12, 1, tzinfo=timezone.utc)
    (tmp_path / 'Game_NYK_GSW_Full_Analysis.md.market_legs.json').write_text('{}')
    tracking = [{'game_tag': 'LAL_BOS', 'start_time_utc': tip.isoformat()}]
    result = sweep(tmp_path, tip + timedelta(hours=48), schedule={'MIA_CHI': tip}, tracking=tracking)
    assert result == {'added': 2, 'missing_tip': 1}
    data, hashes = read_with_sha(tmp_path)
    before = hashes['LAL_BOS']
    (tmp_path / 'Sportsbet_Odds_NYK_GSW.json').write_text(json.dumps({'event_start_time': tip.isoformat()}))
    assert sweep(tmp_path, tip + timedelta(hours=49))['added'] == 1
    assert read_with_sha(tmp_path)[1]['LAL_BOS'] == before
    assert len(data) == 2
