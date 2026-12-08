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
    assert sweep(tmp_path, tip + timedelta(hours=47)) == {'added': 0, 'missing_tip': 1, 'conflicts': []}
    assert not read(tmp_path)
    assert sweep(tmp_path, tip + timedelta(hours=48)) == {'added': 1, 'missing_tip': 1, 'conflicts': []}
    original = (tmp_path / 'Postponed_Voids.json').read_bytes()
    (tmp_path / 'Results_Brief_2026-12-01.json').write_text(json.dumps({
        '_version': 'RESULTS_BRIEF_V1', 'games': [{'away': {'team': 'BOS'},
        'home': {'team': 'NYK'}, 'status': 'Final'}]}))
    assert sweep(tmp_path, tip + timedelta(hours=49)) == {'added': 0, 'missing_tip': 1, 'conflicts': []}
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
    assert result == {'added': 2, 'missing_tip': 1, 'conflicts': []}
    data, hashes = read_with_sha(tmp_path)
    before = hashes['LAL_BOS']
    (tmp_path / 'Sportsbet_Odds_NYK_GSW.json').write_text(json.dumps({'event_start_time': tip.isoformat()}))
    assert sweep(tmp_path, tip + timedelta(hours=49))['added'] == 1
    assert read_with_sha(tmp_path)[1]['LAL_BOS'] == before
    assert len(data) == 2


def test_espn_final_protects_and_persisted_void_never_revives(tmp_path):
    import json
    from nba_postponed_void import read, sweep
    tip = datetime(2026, 12, 1, tzinfo=timezone.utc)
    (tmp_path / 'Sportsbet_Odds_BOS_NYK.json').write_text(json.dumps({'event_start_time': tip.isoformat()}))
    final = {'BOS_NYK': {'status_name': 'STATUS_FINAL', 'completed': True}}
    result = sweep(tmp_path, tip + timedelta(hours=48), espn_status=final)
    assert result['added'] == 0 and result['espn_final_local_missing'] == 1
    assert sweep(tmp_path, tip + timedelta(hours=48), espn_status={'BOS_NYK': {'status_name': 'STATUS_POSTPONED'}})['added'] == 1
    assert sweep(tmp_path, tip + timedelta(hours=49), espn_status=final)['added'] == 0
    assert 'BOS_NYK' in read(tmp_path)


def test_rescheduled_missing_espn_event_is_void(tmp_path):
    import json
    from nba_postponed_void import sweep
    tip = datetime(2026, 12, 1, tzinfo=timezone.utc)
    (tmp_path / 'Sportsbet_Odds_BOS_NYK.json').write_text(json.dumps({'event_start_time': tip.isoformat()}))
    assert sweep(tmp_path, tip + timedelta(hours=48), espn_status={})['added'] == 1


def test_sweep_skips_unreachable_without_writing(tmp_path, monkeypatch):
    import nba_daily_schedule as schedule
    class Log:
        def step(self, *args, **kwargs):
            self.args, self.kwargs = args, kwargs
    log = Log()
    monkeypatch.setattr(schedule, 'load_espn_event_status', lambda day: ({}, False))
    schedule._sweep_postponed(tmp_path, '2026-12-01', log)
    assert log.args == ('postponed_void_sweep', 'skipped')
    assert log.kwargs['reason'] == 'espn_unreachable'
    assert not list(tmp_path.iterdir())


def test_sweep_blocks_verified_ledger_and_reports_existing_conflict(tmp_path):
    import json
    from nba_postponed_void import sweep
    tip = datetime(2026, 12, 1, tzinfo=timezone.utc)
    row = {'row_type': 'settlement', 'game_tag': 'BOS_NYK', 'outcome': 'hit',
           'actual': 10, 'results_sha256': 'a' * 64, 'settled_at': tip.isoformat()}
    kwargs = {'schedule': {'BOS_NYK': tip}, 'settlements': [row]}
    result = sweep(tmp_path, tip + timedelta(hours=49), **kwargs)
    assert result['added'] == 0 and result['conflicts'] == ['BOS_NYK']
    (tmp_path / 'Postponed_Voids.json').write_text(json.dumps({'BOS_NYK': {'rule': '48h'}}))
    before = (tmp_path / 'Postponed_Voids.json').read_bytes()
    assert sweep(tmp_path, tip + timedelta(hours=49), **kwargs)['conflicts'] == ['BOS_NYK']
    assert (tmp_path / 'Postponed_Voids.json').read_bytes() == before


def test_espn_final_wins_competition_and_duplicate_queries(monkeypatch):
    import json
    from unittest.mock import Mock
    import nba_schedule
    def event(event_status, competition_status):
        return {'date': '2026-12-01T23:00:00Z', 'status': {'type': event_status},
                'competitions': [{'status': {'type': competition_status}, 'competitors': [
                    {'homeAway': 'away', 'team': {'abbreviation': 'BOS'}},
                    {'homeAway': 'home', 'team': {'abbreviation': 'NYK'}}]}]}
    scheduled = {'state': 'pre', 'name': 'STATUS_SCHEDULED'}
    final = {'state': 'post', 'name': 'STATUS_FINAL', 'completed': True}
    def response(item):
        result = Mock()
        result.__enter__ = Mock(return_value=result)
        result.__exit__ = Mock(return_value=False)
        result.read.return_value = json.dumps({'events': [item]}).encode()
        return result
    monkeypatch.setattr(nba_schedule.request, 'urlopen', Mock(side_effect=[response(event(final, scheduled)), response(event(scheduled, scheduled))]))
    statuses, ok = nba_schedule.load_espn_event_status('2026-12-02')
    assert ok and statuses['BOS_NYK']['completed']
    monkeypatch.setattr(nba_schedule.request, 'urlopen', Mock(side_effect=[response(event(scheduled, scheduled)), response(event(final, final))]))
    statuses, ok = nba_schedule.load_espn_event_status('2026-12-02')
    assert ok and statuses['BOS_NYK']['completed']
