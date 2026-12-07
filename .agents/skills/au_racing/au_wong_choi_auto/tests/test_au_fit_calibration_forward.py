import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import au_fit_calibration_forward as f


def sample(tagged_position=5):
    return [{"date": f"2026-12-{day:02}", "tagged": tagged, "p_top3": 0.5,
             "p_win": 0.2, "position": tagged_position if tagged else 1}
            for day in range(9, 12) for tagged in (True, True, False)]


def test_cutoff_and_primary_verdict(monkeypatch):
    monkeypatch.setattr(f, "TARGET_DAYS", 2)
    monkeypatch.setattr(f, "TARGET_HORSES", 4)
    out = f.evaluate(sample(), draws=100)
    assert out["cutoff"] == "2026-12-10"
    assert out["tagged_horses"] == 4
    assert out["verdict"] == "supported"
    assert out["groups"]["control"]["top3"]["residual"] == 0.5
    assert f.evaluate(sample(1), draws=100)["verdict"] == "rejected"


def test_not_ready_or_missing_tag(monkeypatch):
    monkeypatch.setattr(f, "TARGET_DAYS", 4)
    assert f.evaluate(sample()) is None
    rows = sample()
    rows[0]["tagged"] = None
    with pytest.raises(ValueError):
        f.evaluate(rows)


def test_boundary_zero_is_undecided(monkeypatch):
    monkeypatch.setattr(f, "TARGET_DAYS", 2)
    monkeypatch.setattr(f, "TARGET_HORSES", 4)
    rows = sample(1)
    for row in rows:
        row["p_top3"] = 1.0
    assert f.evaluate(rows, draws=100)["verdict"] == "undecided"


def test_target_and_future_results_do_not_change_target_probabilities(tmp_path, monkeypatch):
    import copy
    import json
    from datetime import date, timedelta
    import model_probability as M

    monkeypatch.setattr(M, 'fit_params', lambda train, platform: {
        'a': sum(x['pos'] == 1 and x['n'] == 1 for r in train for x in r['rows']) / 10,
        'alpha': 0.02, 'gamma': 0.0, 'beta_win': 0.05})
    races, snapshots = [], {}
    for i in range(23):
        day = (date(2026, 11, 19) + timedelta(days=i)).isoformat()
        meeting = day + '_test'
        directory = tmp_path / meeting
        directory.mkdir()
        tags = {'good': [], 'bad': [], 'note': []}
        horses = {str(n): {'horse_number': n, 'python_auto': {'tags': tags}} for n in range(1, 6)}
        (directory / 'Race_1_Logic.json').write_text(json.dumps({'horses': horses}))
        snapshots[meeting] = directory
        races.append({'date': day, 'meeting': meeting, 'race': 1,
                      'rows': [{'n': n, 'ability': 50 + n, 'pos': n} for n in range(1, 6)]})
    before, _ = f.probability_rows(races, snapshots)
    changed = copy.deepcopy(races)
    for race in changed:
        if race['date'] >= f.START:
            for x in race['rows']:
                x['pos'] = 6 - x['pos']
    after, _ = f.probability_rows(changed, snapshots)
    assert [(x['p_top3'], x['p_win']) for x in before if x['date'] == f.START] == [
        (x['p_top3'], x['p_win']) for x in after if x['date'] == f.START]
    assert sum(x['p_top3'] for x in before if x['date'] == f.START) == pytest.approx(3)
    assert sum(x['p_win'] for x in before if x['date'] == f.START) == pytest.approx(1)


def test_tag_missing_is_not_control():
    assert f.tag_value({'python_auto': {'tags': {'_error': 'broken'}}}) is None
    assert f.tag_value({'python_auto': {'tags': {'good': [], 'bad': [], 'note': []}}}) is False
    tags = {'good': [{'key': 'fit:現役騎師對此駒配合率偏高'}], 'bad': [], 'note': []}
    assert f.tag_value({'python_auto': {'tags': tags}}) is True


def test_verdict_is_frozen_and_restores_status(tmp_path, monkeypatch):
    import json
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'DATA_ROOT', tmp_path)
    monkeypatch.setattr(f, 'TARGET_DAYS', 2)
    monkeypatch.setattr(f, 'TARGET_HORSES', 4)
    monkeypatch.setattr(f, 'collect', lambda root: (sample(), {}, []))
    result = f.run(tmp_path, tmp_path / 'work')
    assert result['evaluation']['cutoff'] == '2026-12-10'
    monkeypatch.setattr(f, 'collect', lambda root: pytest.fail('frozen verdict must not be recomputed'))
    restored = f.run(tmp_path, tmp_path / 'other')
    assert restored == result
    assert json.loads((tmp_path / 'other/au-fit-calibration-forward-status.json').read_text()) == result


def test_unfinished_earlier_day_blocks_later_complete_days(tmp_path, monkeypatch):
    import model_probability as M
    import json
    from datetime import datetime, timedelta, timezone
    early = tmp_path / '2026-12-09_early'
    later = tmp_path / '2026-12-10_later'
    for p in (early, later):
        p.mkdir()
    now = datetime(2026, 12, 10, 10, tzinfo=timezone.utc)
    (later / 'Race_1_Logic.json').write_text(json.dumps({'horses': {'1': {}}}))
    (later / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': now.timestamp() + 3600}}))
    class Core:
        def select_prerace_snapshot(self, meeting, platform):
            return meeting, now, now + timedelta(hours=1)
        def find_existing_results_file(self, platform, meeting):
            return meeting / 'result.json'
        def load_structured_results(self, platform, path):
            return {1: {'results': [{'horse_no': 1, 'placing': 1}]}}
        def load_prediction_rows(self, snapshot, platform):
            return {1: [{'horse_no': 1}]}
    core = Core()
    monkeypatch.setattr(M, '_core', lambda: core)
    monkeypatch.setattr(M, 'meeting_list', lambda platform, root: [early, later])
    monkeypatch.setattr(M, 'collect_meeting', lambda platform, meeting, core:
                        ([], 'no_results') if meeting == early else
                        ([{'date': '2026-12-10', 'meeting': later.name, 'race': 1}], 'snapshot'))
    monkeypatch.setattr(f, 'probability_rows', lambda races, snapshots:
                        ([{'date': r['date'], 'tagged': True} for r in races], {}))
    rows, counts, blocked = f.collect(tmp_path)
    assert rows == []
    assert blocked == ['2026-12-09']
    assert counts['no_results'] == 1


def test_complete_field_and_race_start_apply_to_training_and_forward(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone
    import model_probability as M
    days = ['2026-12-08', '2026-12-09', '2026-12-10']
    meetings = [tmp_path / (d + '_test') for d in days]
    created = datetime(2026, 12, 8, 0, 15, tzinfo=timezone.utc)
    for m in meetings:
        m.mkdir()
        (m / 'Race_1_Logic.json').write_text(json.dumps({'horses': {str(n): {} for n in range(1, 6)}}))
        (m / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': created.timestamp() + 60}}))
    class Core:
        def select_prerace_snapshot(self, meeting, platform):
            return meeting, created, datetime(2026, 12, 8, 1, tzinfo=timezone.utc)
        def find_existing_results_file(self, platform, meeting): return meeting / 'result.json'
        def load_structured_results(self, platform, path):
            return {1: {'results': [{'horse_no': n, 'placing': n} for n in range(1, 5)]}}
        def load_prediction_rows(self, snapshot, platform):
            return {1: [{'horse_no': n} for n in range(1, 6)]}
    monkeypatch.setattr(M, '_core', lambda: Core())
    monkeypatch.setattr(M, 'meeting_list', lambda *args: meetings)
    monkeypatch.setattr(M, 'collect_meeting', lambda platform, meeting, core:
                        ([{'date': meeting.name[:10], 'meeting': meeting.name, 'race': 1}], 'snapshot'))
    monkeypatch.setattr(f, 'probability_rows', lambda races, snapshots: (races, {}))
    rows, counts, blocked = f.collect(tmp_path)
    assert not rows and blocked == days[1:] and counts['incomplete_meetings'] == 3
    # Explicit scratches make the field complete; a post-start snapshot is excluded.
    original = Core.load_structured_results
    def results(self, platform, path):
        out = original(self, platform, path)
        out[1]['scratched_horse_numbers'] = [5]
        return out
    monkeypatch.setattr(Core, 'load_structured_results', results)
    (meetings[0] / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': created.timestamp() - 60}}))
    (meetings[1] / 'Race_Start_Times.json').write_text('{}')
    rows, counts, blocked = f.collect(tmp_path)
    assert [r['date'] for r in rows] == [days[2]]
    assert counts['unverified_start_races'] == 2 and not blocked
    (meetings[1] / 'AU_Settlement_Status.json').write_text(json.dumps({'settlement_state': 'void'}))
    monkeypatch.setattr(M, 'collect_meeting', lambda platform, meeting, core:
                        ([], 'no_results') if meeting == meetings[1] else
                        ([{'date': meeting.name[:10], 'meeting': meeting.name, 'race': 1}], 'snapshot'))
    rows, counts, blocked = f.collect(tmp_path)
    assert not blocked and counts['void_meetings'] == 1 and rows[0]['date'] == days[2]


def test_extreme_scores_have_bounded_top3(tmp_path, monkeypatch):
    import json
    import model_probability as M
    monkeypatch.setattr(M, 'walk_forward', lambda races, platform: {f.START: {'beta_win': 1}})
    tags = {'good': [], 'bad': [], 'note': []}
    (tmp_path / 'Race_1_Logic.json').write_text(json.dumps({'horses': {
        str(n): {'horse_number': n, 'python_auto': {'tags': tags}} for n in range(1, 6)}}))
    race = {'date': f.START, 'meeting': 'm', 'race': 1,
            'rows': [{'n': n, 'ability': score, 'pos': n} for n, score in enumerate([0, 0, 0, 10, 10], 1)]}
    rows, counts = f.probability_rows([race], {'m': tmp_path})
    assert len(rows) == 5 and not counts
    assert all(0 <= r['p_top3'] <= 1 for r in rows)
    assert sum(r['p_top3'] for r in rows) == pytest.approx(3)
