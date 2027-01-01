import copy
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine import barrier_trial as bt, tags


def row(day='2026-02-01', order=2, field=3, comment='好', seconds=60):
    return [day, 0, '草地', 1000, '好', seconds, order, field, comment, None, '第1組']


def test_formula_and_single_horse_no_centering():
    r = row()
    assert bt.score(r, 2, False)[0] == pytest.approx(-3.941901 * .5 + .236503 * 2 + 2.443285)
    assert bt.score(r, 2, True)[0] == pytest.approx((-3.941901 - 6.498718) * .5 + (.236503 + 3.797977) * 2 + 2.443285 + .472107)
    assert bt.score(row(order=1, field=1), None, False)[0] == pytest.approx(2.443285)


@pytest.mark.parametrize('days,valid', [(2, False), (3, True), (45, True), (46, False)])
def test_selection_boundaries(days, valid):
    race = date(2026, 3, 1)
    r = row((race - timedelta(days=days)).isoformat())
    assert (bt.choose('A123', race.isoformat(), None, {'trials': {'A123': [r]}}) is not None) == valid


def test_last_start_duplicate_comment_and_legacy():
    r = row()
    table = {'trials': {'A123': [r]}}
    assert bt.choose('A123', '2026-02-10', date(2026, 2, 1), table) is None
    assert bt.choose('A123', '2026-02-10', date(2026, 2, 2), table) is None
    assert bt.choose('A123', '2026-02-10', None, table) == r
    for rows in ([r, r], [row(comment=' ')], [['2026-02-01', 1]], [r[:6]], [None, [], ['broken']]):
        assert bt.choose('A123', '2026-02-10', None, {'trials': {'A123': rows}}) is None


def test_figures_prior_day_fallback_window_and_cap():
    table = {'trials': {f'A{i:03}': [row('2026-01-01', seconds=60)] for i in range(30)}}
    table['trials']['B123'] = [row('2026-01-01', seconds=20), row('2026-01-02', seconds=70)]
    table['trials']['B123'][1][4] = '黏'
    figs = bt.trial_figures(table)
    assert ('B123', '2026-01-01') not in figs
    assert figs['B123', '2026-01-02'] == -3
    table2 = {'trials': {'A123': [row('2026-01-01', seconds=10)] * 30 + [row('2026-01-02', seconds=60)] * 600,
                         'B123': [row('2026-01-03', seconds=59)]}}
    assert bt.trial_figures(table2)['B123', '2026-01-03'] == 1
    table3 = {'trials': {f'A{i:03}': [row('2026-01-01')] for i in range(29)}}
    table3['trials']['B123'] = [row('2026-01-02')]
    assert ('B123', '2026-01-02') not in bt.trial_figures(table3)


def _runner(debut=False, days=None):
    return {'horse_code': 'A123', 'python_auto': {'ability_score_raw': 60.0, 'days_since_last': days,
                                                  'reason_codes': ['debut_weights'] if debut else ['form']}}


def test_debut_status_and_last_start_follow_the_final_engine_state():
    table = {'trials': {'A123': [row(seconds=None)]}}
    assert bt.evaluate(_runner(), '2026-02-10', table) is None
    # 引擎日數 0 = 上仗日期未知，唔准退讀 Logic 舊欄
    assert bt.evaluate({**_runner(days=0), 'days_since_last': 60}, '2026-02-10', table) is None
    delta, info = bt.evaluate(_runner(debut=True), '2026-02-10', table)
    assert info['tf'] is None and info['debut'] and delta == pytest.approx(bt.score(row(), None, True)[0], abs=1e-4)
    # 外隊馬有海外往績已轉普通馬權重：is_debut 旗仲喺度都用普通馬比重
    switched = {**_runner(days=60), 'is_debut': True, 'debut_runner': True}
    delta, info = bt.evaluate(switched, '2026-02-10', table)
    assert not info['debut'] and delta == pytest.approx(bt.score(row(), None, False)[0], abs=1e-4)


def test_comment_first_seen_after_race_day_noon_never_scores():
    ok, late = [[*row(), seen] for seen in ('2026-02-10T11:59:00+08:00', '2026-02-10T12:00:00+08:00')]
    assert bt.choose('A123', '2026-02-10', None, {'trials': {'A123': [ok]}}) == ok
    assert bt.choose('A123', '2026-02-10', None, {'trials': {'A123': [late]}}) is None


def test_live_row_without_comment_seen_is_not_treated_as_archive():
    old_live = row(); old_live[9] = '2026-02-10T13:00:00+08:00'
    for r in (old_live, [*old_live, None]):
        assert bt.choose('A123', '2026-02-10', None, {'trials': {'A123': [r]}}) is None


def test_foreign_comparison_scores_move_with_the_official_score(monkeypatch):
    monkeypatch.setattr(bt, 'load_table', lambda: {'trials': {'A123': [row()]}})
    horse = _runner(debut=True)
    horse['python_auto'].update(_foreign_arm_scores={'new': 60.0, 'old': 58.0, 'neutral': 57.0}, _foreign_neutral_raw=57.0)
    bt.apply({'1': horse}, {'race_date': '2026-02-10'})
    auto = horse['python_auto']; arms = auto['_foreign_arm_scores']
    assert arms['new'] == auto['ability_score_raw'] != 60
    assert arms['new'] - arms['old'] == pytest.approx(2) and arms['neutral'] == auto['_foreign_neutral_raw']


def test_joint_lock_stays_off_while_the_sealed_monitor_subtracts_the_delta():
    from hkjc_racing_engine import joint_lock2      # 重開會重排第 3–6 名，封存監察唔可以再直接扣 delta
    assert not joint_lock2.ENABLED


def test_broken_table_never_breaks_scoring(tmp_path, monkeypatch):
    path = tmp_path / 't.json'
    good = row()
    for text in ('{', '[]', '{"trials": []}', '{"trials": null}', '{}'):
        path.write_text(text)
        assert bt.load_table(path) is None
    bad = [['2099-01-01', 0, '草地', 10 ** 400, '好', 60], ['2099-01-01', 0, [], 1000, '好', 60], [*good[:5], 'x', *good[6:]], [*good[:6], 'x', 3, '好', None, 'g'],
           [*good[:5], float('nan'), *good[6:]], [*good, 'not-a-time'], good[:9], good[:10]]
    path.write_text(json.dumps({'trials': {'A123': [good], 'B456': bad, 'C789': 'x'}}))
    table = bt.load_table(path)
    assert table['trials'] == {'A123': [good], 'B456': []}
    assert bt.evaluate(_runner(debut=True), '2026-02-10', table)
    # 計算途中出錯 → 全場都唔加，唔會半場
    monkeypatch.setattr(bt, 'load_table', lambda: table)
    calls = []
    monkeypatch.setattr(bt, 'evaluate', lambda *a: calls.append(1) or (_ for _ in ()).throw(TypeError()) if calls else (calls.append(1), (2, {}))[1])
    horses = {'1': _runner(), '2': _runner()}
    before = copy.deepcopy(horses)
    assert bt.apply(horses, {'race_date': '2026-02-10'}) == 0 and horses == before


def test_apply_and_disabled(monkeypatch):
    monkeypatch.setattr(bt, 'load_table', lambda: {'trials': {}})
    monkeypatch.setattr(bt, 'evaluate', lambda *args: (2, {'parts': {}}))
    horses = {'1': {'python_auto': {'ability_score_raw': 60, 'grade': 'old', 'shadow_profiles': {'s': {'ability_score_raw': 61}}}}}
    assert bt.apply(horses, {'race_date': '2026-02-10'}) == 1
    a = horses['1']['python_auto']; shadow = a['shadow_profiles']['s']
    assert a['ability_score_raw'] == 62 and a['trial_score_delta'] == 2 and a['grade'] != 'old'
    assert shadow['ability_score_raw'] == 63 and shadow['sip_flags'][-1]['boost'] == 2
    before = copy.deepcopy(horses)
    monkeypatch.setattr(bt, 'ENABLED', False)
    assert bt.apply(horses, {'race_date': '2026-02-10'}) == 0 and horses == before


@pytest.mark.parametrize('delta,debut,tf,seconds', [(2,False,1,60),(-2,False,-1,60),(1,True,0,60),(1,False,None,60),(1,False,None,None)])
def test_trial_chip(monkeypatch, delta, debut, tf, seconds):
    monkeypatch.setattr(bt, 'ENABLED', True)
    info = {'date':'2026-02-01','track':'草地','dist':1000,'field':3,'order':1,'tf':tf,'time':seconds,'debut':debut,'parts':{'rank':0,'time':0,'present':delta}}
    chips = tags._trial_tag({'trial_score': info, 'trial_score_delta': delta})
    assert len(chips) == 1 and chips[0]['key'] == 'trial' and chips[0]['impact'] == delta
    assert chips[0]['tone'] == ('good' if delta > 0 else 'bad')
    assert not tags._trial_tag({})
    monkeypatch.setattr(bt, 'ENABLED', False)
    assert not tags._trial_tag({'trial_score': info, 'trial_score_delta': delta})


def test_validation_includes_trial_delta(monkeypatch):
    from hkjc_racing_engine.scoring import MATRIX_KEYS_ALL, MATRIX_WEIGHTS, to_display_scale, compute_grade
    from hkjc_racing_engine.validation import _validate_auto_namespace
    matrix = {k: 60.0 for k in MATRIX_KEYS_ALL}
    raw = sum(matrix[k] * w for k, w in MATRIX_WEIGHTS.items())
    shown = round(to_display_scale(raw), 2)
    auto = {'matrix_scores': matrix, 'ability_score_raw': raw, 'ability_score': shown, 'grade': compute_grade(shown)}
    monkeypatch.setattr(bt, 'load_table', lambda: {})
    monkeypatch.setattr(bt, 'evaluate', lambda *args: (2, {'parts': {}}))
    bt.apply({'1': {'python_auto': auto}}, {'race_date': '2026-02-10'})
    assert not any(e.startswith('SCORE-004') for e in _validate_auto_namespace('1', auto))
    auto['trial_score_delta'] = 0
    assert any(e.startswith('SCORE-004') for e in _validate_auto_namespace('1', auto))


def test_explanation_follows_live_constants_and_switch(monkeypatch):
    import importlib.util
    root = Path(__file__).resolve().parents[3]
    path = root / 'shared_racing/scripts/explain_model.py'
    spec = importlib.util.spec_from_file_location('trial_explain_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = Path(bt.__file__).parent
    monkeypatch.setattr(bt, 'ENABLED', True)
    adjustment = next(a for a in module.load_engine(engine)['ranking_adjustments'] if a['key'] == 'trial_score')
    assert all(str(n) in adjustment['formula'] for n in bt.POINTS + bt.DEBUT_POINTS)
    assert '混合之後足額' in adjustment['formula'] and 'forward' in adjustment['label']
    monkeypatch.setattr(bt, 'ENABLED', False)
    assert not any(a['key'] == 'trial_score' for a in module.load_engine(engine)['ranking_adjustments'])


@pytest.mark.parametrize('text,expected', [('SH', .1), ('NECK', .25), ('1-1/4L', 1.25), ('ML', None)])
def test_margin_parser(text, expected):
    assert bt.margin_lengths(text) == expected


def test_observation_cutoff_applies_to_trial_and_time_pool():
    # A correction after noon must not leak into either the selected row or the pool.
    original = ['2026-02-01', 0, '草地', 1000, '', 60.0, 1, 2, '好', '2026-02-02T09:00:00+08:00', '第1組', '2026-02-02T09:00:00+08:00']
    revised = original.copy()
    revised[5], revised[6], revised[9] = 50.0, 2, '2026-02-10T12:00:00+08:00'
    revised.append([original])
    table = {'trials': {'A123': [revised]}}
    assert bt.choose('A123', '2026-02-10', None, table)[5:7] == [60.0, 1]
    assert bt.choose('A123', '2026-02-11', None, table)[5:7] == [50.0, 2]
    assert bt.choose('A123', '2026-02-10', None, {'trials': {'A123': [revised[:12]]}}) is None
    # Later observations cannot enter the pool used for an earlier decision.
    rows = {f'B{i:03}': [['2026-01-01', 0, '草地', 1000, '', 60.0, 1, 1, '好', '2026-02-10T12:00:00+08:00', '第1組', '2026-02-10T12:00:00+08:00']] for i in range(30)}
    rows['A123'] = [original]
    assert ('A123', '2026-02-01') not in bt.trial_figures({'trials': rows}, '2026-02-10')


def test_table_coverage_warns_without_changing_available_trial_scores(tmp_path, monkeypatch, capsys):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path)
    path = tmp_path / 'HKJC_Sections/barrier_trials.json'
    path.parent.mkdir()
    race = date(2026, 2, 10)
    context = {'race_date': race.isoformat()}
    days = [(race - timedelta(days=n)).isoformat() for n in range(bt.MAX_DAYS, bt.MIN_DAYS - 1, -1)]
    raw = {'A123': [row(order=1)]}
    for payload, status, scored in [
        (None, 'unavailable', False), ('{', 'unavailable', False),
        ({'trials': raw}, 'unknown_coverage', True),
        ({'trials': raw, 'scraped': 'not a date list', 'empty': []}, 'unknown_coverage', True),
        ({'trials': raw, 'scraped': days[:-7], 'empty': []}, 'stale', True),  # 課已入表，日期簿落後
        ({'trials': raw, 'scraped': days[:-1], 'empty': []}, 'stale', True),
        ({'trials': raw, 'scraped': days[1:], 'empty': []}, 'incomplete', True),
        ({'trials': raw, 'scraped': days[:-1], 'empty': days[-1:]}, 'covered', True),
        ({'trials': {}, 'scraped': [], 'empty': days}, 'covered', False),
    ]:
        if payload is not None:
            path.write_text(payload if isinstance(payload, str) else json.dumps(payload))
        horse = _runner(days=60)
        assert bt.apply({'1': horse}, context) == int(scored)
        assert context['python_auto_barrier_trial']['status'] == status
        assert ('⚠️' in capsys.readouterr().out) == (status != 'covered')
        assert horse['python_auto']['ability_score_raw'] == (62.4433 if scored else 60.0)
