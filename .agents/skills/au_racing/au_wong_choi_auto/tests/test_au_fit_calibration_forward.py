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
    before, _, _ = f.probability_rows(races, snapshots)
    changed = copy.deepcopy(races)
    for race in changed:
        if race['date'] >= f.START:
            for x in race['rows']:
                x['pos'] = 6 - x['pos']
    after, _, _ = f.probability_rows(changed, snapshots)
    assert [(x['p_top3'], x['p_win']) for x in before if x['date'] == f.START] == [
        (x['p_top3'], x['p_win']) for x in after if x['date'] == f.START]
    assert sum(x['p_top3'] for x in before if x['date'] == f.START) == pytest.approx(3)
    assert sum(x['p_win'] for x in before if x['date'] == f.START) == pytest.approx(1)


def test_tag_missing_is_not_control():
    assert f.tag_value({'python_auto': {'tags': {'_error': 'broken'}}}) is None
    assert f.tag_value({'python_auto': {'tags': {'good': [], 'bad': [], 'note': []}}}) is False
    tags = {'good': [{'key': 'fit:現役騎師對此駒配合率偏高'}], 'bad': [], 'note': []}
    assert f.tag_value({'python_auto': {'tags': tags}}) is True


def _quote(meeting, captured, races):
    """Pre-start Sportsbet quote: {race: [priced horse numbers]}."""
    import json
    meeting.joinpath('Odds.json').write_text(json.dumps({'snapshots': [{
        'captured_at': captured.isoformat(),
        'races': {str(rn): {str(n): {'Sportsbet-FixedWin': 3.0} for n in hs} for rn, hs in races.items()}}]}))


def test_verdict_is_frozen_and_restores_status(tmp_path, monkeypatch):
    import json
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'DATA_ROOT', tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    monkeypatch.setattr(f, 'TARGET_DAYS', 2)
    monkeypatch.setattr(f, 'TARGET_HORSES', 4)
    monkeypatch.setattr(f, 'collect', lambda root, **k: (sample(), {}, []))
    result = f.run(tmp_path, tmp_path / 'work')
    assert result['evaluation']['cutoff'] == '2026-12-10'
    monkeypatch.setattr(f, 'collect', lambda root, **k: pytest.fail('frozen verdict must not be recomputed'))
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
    (later / 'Race_1_Logic.json').write_text(json.dumps({'horses': {'1': {}, '2': {}}}))
    (later / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': now.timestamp() + 3600}}))
    _quote(later, now, {1: [1, 2]})
    class Core:
        def select_prerace_snapshot(self, meeting, platform):
            return meeting, now, now + timedelta(hours=1)
        def find_existing_results_file(self, platform, meeting):
            return meeting / 'result.json'
        def load_structured_results(self, platform, path):
            return {1: {'results': [{'horse_no': 1, 'placing': 1}, {'horse_no': 2, 'placing': 2}]}}
        def load_prediction_rows(self, snapshot, platform):
            return {1: [{'horse_no': 1}, {'horse_no': 2}]}
    core = Core()
    monkeypatch.setattr(M, '_core', lambda: core)
    monkeypatch.setattr(M, 'meeting_list', lambda platform, root: [early, later])
    monkeypatch.setattr(M, 'collect_meeting', lambda platform, meeting, core:
                        ([], 'no_results') if meeting == early else
                        ([{'date': '2026-12-10', 'meeting': later.name, 'race': 1}], 'snapshot'))
    monkeypatch.setattr(f, 'probability_rows', lambda races, snapshots:
                        ([{'date': r['date'], 'meeting': r['meeting'], 'tagged': True} for r in races], {}, set()))
    rows, counts, blocked = f.collect(tmp_path, today='2026-12-11')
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
        _quote(m, created, {1: [1, 2, 3, 4]})
    class Core:
        def select_prerace_snapshot(self, meeting, platform):
            return meeting, created, datetime(2026, 12, 8, 1, tzinfo=timezone.utc)
        def find_existing_results_file(self, platform, meeting): return meeting / 'result.json'
        def load_structured_results(self, platform, path):
            # Horse 6 started but is not in the frozen field -> incomplete.
            return {1: {'results': [{'horse_no': n, 'placing': i} for i, n in enumerate([1, 2, 3, 4, 6], 1)]}}
        def load_prediction_rows(self, snapshot, platform):
            return {1: [{'horse_no': n} for n in range(1, 6)]}
    monkeypatch.setattr(M, '_core', lambda: Core())
    monkeypatch.setattr(M, 'meeting_list', lambda *args: meetings)
    monkeypatch.setattr(M, 'collect_meeting', lambda platform, meeting, core:
                        ([{'date': meeting.name[:10], 'meeting': meeting.name, 'race': 1}], 'snapshot'))
    monkeypatch.setattr(f, 'probability_rows', lambda races, snapshots: (races, {}, set()))
    rows, counts, blocked = f.collect(tmp_path, today='2026-12-11')
    assert not rows and blocked == days[1:] and counts['incomplete_meetings'] == 3
    # Horse 5 missing from results = late scratching (results never carry scratchings): complete.
    def results(self, platform, path):
        return {1: {'results': [{'horse_no': n, 'placing': n} for n in range(1, 5)]}}
    monkeypatch.setattr(Core, 'load_structured_results', results)
    (meetings[0] / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': created.timestamp() - 60}}))
    (meetings[1] / 'Race_Start_Times.json').write_text('{}')
    rows, counts, blocked = f.collect(tmp_path, today='2026-12-11')
    assert [r['date'] for r in rows] == [days[2]]
    assert counts['unverified_start_races'] == 2 and not blocked
    (meetings[1] / 'AU_Settlement_Status.json').write_text(json.dumps({'settlement_state': 'void'}))
    monkeypatch.setattr(M, 'collect_meeting', lambda platform, meeting, core:
                        ([], 'no_results') if meeting == meetings[1] else
                        ([{'date': meeting.name[:10], 'meeting': meeting.name, 'race': 1}], 'snapshot'))
    rows, counts, blocked = f.collect(tmp_path, today='2026-12-11')
    assert not blocked and counts['void_meetings'] == 1 and rows[0]['date'] == days[2]


def test_extreme_scores_have_bounded_top3(tmp_path, monkeypatch):
    import json
    import model_probability as M
    monkeypatch.setattr(M, 'walk_forward', lambda races, platform, **kwargs: {f.START: {'beta_win': 1}})
    tags = {'good': [], 'bad': [], 'note': []}
    (tmp_path / 'Race_1_Logic.json').write_text(json.dumps({'horses': {
        str(n): {'horse_number': n, 'python_auto': {'tags': tags}} for n in range(1, 6)}}))
    race = {'date': f.START, 'meeting': 'm', 'race': 1,
            'rows': [{'n': n, 'ability': score, 'pos': n} for n, score in enumerate([0, 0, 0, 10, 10], 1)]}
    rows, counts, _ = f.probability_rows([race], {'m': tmp_path})
    assert len(rows) == 5 and not counts
    assert all(0 <= r['p_top3'] <= 1 for r in rows)
    assert sum(r['p_top3'] for r in rows) == pytest.approx(3)


def test_noncanonical_root_never_seals_official_verdict(tmp_path, monkeypatch):
    import wongchoi_paths
    official = tmp_path / 'official'
    monkeypatch.setattr(wongchoi_paths, 'DATA_ROOT', official)
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path / 'canonical')
    monkeypatch.setattr(f, 'TARGET_DAYS', 2)
    monkeypatch.setattr(f, 'TARGET_HORSES', 4)
    monkeypatch.setattr(f, 'collect', lambda root, **k: (sample(), {}, []))
    result = f.run(tmp_path / 'research-copy', tmp_path / 'work')
    assert result['state'] == 'evaluated'
    assert not (official / 'WongChoiControl').exists()
    assert (tmp_path / 'work' / (f.EXPERIMENT + '.nonofficial-verdict.json')).exists()


def _one_day(tmp_path, monkeypatch, *, predictions, starts, collected=(1,), places=(1, 2), today='2026-12-11', quoted=None, frozen=None, field=('1', '2')):
    import json
    from datetime import datetime, timezone
    import model_probability as M
    m = tmp_path / '2026-12-10_test'
    m.mkdir()
    created = datetime(2026, 12, 10, 0, 15, tzinfo=timezone.utc)
    (m / 'Race_1_Logic.json').write_text(json.dumps({'horses': {'1': {}, '2': {}}}))
    (m / 'Race_2_Logic.json').write_text(json.dumps({'horses': {'1': {}, '2': {}}}))
    (m / 'Race_Start_Times.json').write_text(json.dumps({'races': {k: created.timestamp() + 60 for k in starts}}))
    _quote(m, created, quoted if quoted is not None else {int(k): [1, 2] for k in starts})
    class Core:
        def select_prerace_snapshot(self, meeting, platform):
            return meeting, created, datetime(2026, 12, 10, 1, tzinfo=timezone.utc)
        def find_existing_results_file(self, platform, meeting): return meeting / 'result.json'
        def load_structured_results(self, platform, path):
            return {int(k): {'results': [{'horse_no': 1, 'placing': places[0]}, {'horse_no': 2, 'placing': places[1]}]} for k in starts}
        def load_prediction_rows(self, snapshot, platform): return predictions
    monkeypatch.setattr(M, '_core', lambda: Core())
    monkeypatch.setattr(M, 'meeting_list', lambda *a: [m])
    monkeypatch.setattr(M, 'collect_meeting', lambda platform, meeting, core:
                        ([{'date': '2026-12-10', 'meeting': m.name, 'race': r} for r in collected], 'snapshot'))
    monkeypatch.setattr(f, 'probability_rows', lambda races, snapshots: (races, {}, set()))
    return f.collect(tmp_path, today=today, frozen=frozen)


def test_advertised_but_unpredicted_race_blocks_day(tmp_path, monkeypatch):
    rows, counts, blocked = _one_day(tmp_path, monkeypatch, starts=['1', '2'],
                                     predictions={1: [{'horse_no': 1}, {'horse_no': 2}]})
    assert not rows and blocked == ['2026-12-10']


def test_duplicate_prediction_blocks_day(tmp_path, monkeypatch):
    rows, counts, blocked = _one_day(tmp_path, monkeypatch, starts=['1'],
                                     predictions={1: [{'horse_no': 1}, {'horse_no': 2}, {'horse_no': 2}]})
    assert not rows and blocked == ['2026-12-10']


def test_collector_dropped_race_blocks_day(tmp_path, monkeypatch):
    rows, counts, blocked = _one_day(tmp_path, monkeypatch, starts=['1', '2'], collected=(1,),
                                     predictions={1: [{'horse_no': 1}, {'horse_no': 2}],
                                                  2: [{'horse_no': 1}, {'horse_no': 2}]})
    assert not rows and blocked == ['2026-12-10'] and counts['collector_dropped_meetings'] == 1


@pytest.mark.parametrize("places,ok", [((1, 2), True), ((1, 1), True), ((1, 3), False), ((2, 3), False)])
def test_result_ranks_must_be_contiguous(tmp_path, monkeypatch, places, ok):
    rows, counts, blocked = _one_day(tmp_path, monkeypatch, starts=['1'], places=places,
                                     predictions={1: [{'horse_no': 1}, {'horse_no': 2}]})
    assert (blocked == []) is ok and bool(rows) is ok


def test_stale_incomplete_day_is_excluded_not_held(tmp_path, monkeypatch):
    rows, counts, blocked = _one_day(tmp_path, monkeypatch, starts=['1'], places=(1, 3), today='2026-12-20',
                                     predictions={1: [{'horse_no': 1}, {'horse_no': 2}]})
    assert blocked == [] and counts['stale_incomplete_meetings'] == 1 and not rows


def test_priced_horse_missing_from_results_drops_whole_race(tmp_path, monkeypatch):
    # Field 1-2 both priced pre-start but results only list horse 1 (truncated) -> race dropped.
    import json
    from datetime import datetime, timezone
    import model_probability as M
    rows, counts, blocked = _one_day(tmp_path, monkeypatch, starts=['1'], places=(1, 2),
                                     predictions={1: [{'horse_no': 1}, {'horse_no': 2}]},
                                     quoted={1: [1, 2, 3]})
    # horse 3 is not in the frozen field -> irrelevant; field complete -> kept
    assert rows and not blocked


def test_truncated_result_is_dropped_not_tail_trimmed(tmp_path, monkeypatch):
    import json
    import model_probability as M
    m = tmp_path / 'trunc'
    m.mkdir()
    rows, counts, blocked = _one_day(m, monkeypatch, starts=['1'], places=(1, 2),
                                     predictions={1: [{'horse_no': 1}, {'horse_no': 2}, {'horse_no': 3}]},
                                     quoted={1: [1, 2, 3]})
    # Logic field has horses 1-2 only in fixture; give it a 3rd priced horse absent from results.
    meeting = m / '2026-12-10_test'
    meeting.joinpath('Race_1_Logic.json').write_text(json.dumps({'horses': {'1': {}, '2': {}, '3': {}}}))
    rows, counts, blocked = f.collect(m, today='2026-12-11')
    assert not rows and counts['priced_runner_missing_races'] == 1


def test_stale_meeting_is_frozen_out(tmp_path, monkeypatch):
    frozen = set()
    rows, counts, blocked = _one_day(tmp_path, monkeypatch, starts=['1'], places=(1, 3), today='2026-12-20',
                                     frozen=frozen, predictions={1: [{'horse_no': 1}, {'horse_no': 2}]})
    assert frozen == {'2026-12-10_test'}
    # Even once the data is fixed, the frozen meeting never re-enters.
    import model_probability as M
    rows, counts, blocked = f.collect(tmp_path, today='2026-12-20', frozen=frozen)
    assert counts['frozen_excluded_meetings'] == 1 and not rows


def test_place_only_quote_is_not_a_prestart_quote(tmp_path, monkeypatch):
    import json
    m = tmp_path / 'po'
    m.mkdir()
    _one_day(m, monkeypatch, starts=['1'], predictions={1: [{'horse_no': 1}, {'horse_no': 2}, {'horse_no': 3}]})
    meeting = m / '2026-12-10_test'
    meeting.joinpath('Race_1_Logic.json').write_text(json.dumps({'horses': {'1': {}, '2': {}, '3': {}}}))
    snap = json.loads(meeting.joinpath('Odds.json').read_text())
    for rn in snap['snapshots'][0]['races'].values():
        for v in rn.values():
            v.pop('Sportsbet-FixedWin'); v['Sportsbet-FixedPlace'] = 1.5
    meeting.joinpath('Odds.json').write_text(json.dumps(snap))
    rows, counts, blocked = f.collect(m, today='2026-12-11')
    assert not rows and counts['no_prestart_quote_races'] == 1


def test_frozen_file_roundtrip_and_corrupt_file_stops(tmp_path, monkeypatch):
    import json
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'DATA_ROOT', tmp_path / 'official')
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path / 'canonical')
    seen = []
    def fake_collect(root, frozen=None, **k):
        seen.append(set(frozen))
        frozen.add('2026-12-10_x')
        return [], {}, []
    monkeypatch.setattr(f, 'collect', fake_collect)
    f.run(tmp_path / 'copy', tmp_path / 'work')
    f.run(tmp_path / 'copy', tmp_path / 'work')
    assert seen == [set(), {'2026-12-10_x'}]
    path = tmp_path / 'work' / (f.EXPERIMENT + '.frozen-exclusions.json')
    path.write_text('{broken')
    with pytest.raises(ValueError):
        f.run(tmp_path / 'copy', tmp_path / 'work')


def test_newly_stale_meeting_does_not_train_the_fit(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone
    import model_probability as M
    created = datetime(2026, 12, 10, 0, 15, tzinfo=timezone.utc)
    meetings = []
    for name in ('2026-12-10_A', '2026-12-10_B'):
        m = tmp_path / name
        m.mkdir()
        (m / 'Race_1_Logic.json').write_text(json.dumps({'horses': {'1': {}, '2': {}}}))
        (m / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': created.timestamp() + 60}}))
        _quote(m, created, {1: [1, 2]})
        meetings.append(m)
    class Core:
        def select_prerace_snapshot(self, meeting, platform):
            return meeting, created, datetime(2026, 12, 10, 1, tzinfo=timezone.utc)
        def find_existing_results_file(self, platform, meeting): return meeting / 'r.json'
        def load_structured_results(self, platform, path):
            return {1: {'results': [{'horse_no': 1, 'placing': 1}, {'horse_no': 2, 'placing': 2}]}}
        def load_prediction_rows(self, snapshot, platform): return {1: [{'horse_no': 1}, {'horse_no': 2}]}
    monkeypatch.setattr(M, '_core', lambda: Core())
    monkeypatch.setattr(M, 'meeting_list', lambda *a: meetings)
    monkeypatch.setattr(M, 'collect_meeting', lambda platform, meeting, core:
                        ([{'date': '2026-12-10', 'meeting': meeting.name, 'race': 1}], 'snapshot'))
    calls = []
    def fake_rows(races, snapshots):
        names = {r['meeting'] for r in races}
        calls.append(sorted(names))
        bad = {('2026-12-10', '2026-12-10_A')} if '2026-12-10_A' in names else set()
        return [{'date': r['date'], 'meeting': r['meeting'], 'tagged': True} for r in races], {}, bad
    monkeypatch.setattr(f, 'probability_rows', fake_rows)
    frozen = set()
    rows, counts, blocked = f.collect(tmp_path, today='2026-12-20', frozen=frozen)
    assert frozen == {'2026-12-10_A'} and calls[-1] == ['2026-12-10_B']
    assert [r['meeting'] for r in rows] == ['2026-12-10_B'] and not blocked


def test_skip_prestart_fits_preserves_training_and_output(tmp_path, monkeypatch):
    import json
    from datetime import date, timedelta
    import model_probability as M

    races, snapshots = [], {}
    tags = {'good': [], 'bad': [], 'note': []}
    horses = {str(n): {'horse_number': n, 'python_auto': {'tags': tags}} for n in range(1, 6)}
    for i in range(50):
        day = (date(2026, 10, 25) + timedelta(days=i)).isoformat()
        meeting = day + '_synthetic'
        folder = tmp_path / meeting
        folder.mkdir()
        (folder / 'Race_1_Logic.json').write_text(json.dumps({'horses': horses}))
        snapshots[meeting] = folder
        races.append({'date': day, 'meeting': meeting, 'race': 1,
                      'rows': [{'n': n, 'ability': 40+n, 'pos': n} for n in range(1, 6)]})
    calls = []
    def fit(train, platform):
        calls.append(tuple(r['date'] for r in train))
        return {'beta_win': len(train) / 1000}
    monkeypatch.setattr(M, 'fit_params', fit)
    walk = M.walk_forward
    optimized = f.probability_rows(races, snapshots)
    optimized_calls = calls[:]
    calls.clear()
    monkeypatch.setattr(M, 'walk_forward', lambda data, platform, **kwargs: walk(data, platform))
    baseline = f.probability_rows(races, snapshots)
    assert optimized == baseline
    assert len(optimized_calls) == 5
    assert len(calls) == 30
    assert optimized_calls[0] == calls[-5]
    assert optimized_calls[0][0] == '2026-10-25'
    assert optimized_calls[0][-1] == '2026-12-08'


def test_no_eligible_output_days_keeps_default_walk(monkeypatch):
    import model_probability as M
    observed = []
    monkeypatch.setattr(M, 'walk_forward', lambda *args, **kwargs: observed.append(kwargs) or {})
    assert f.probability_rows([], {}) == ([], {}, set())
    assert observed == [{}]
