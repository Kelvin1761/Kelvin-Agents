import copy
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


def test_evaluate_missing_last_and_missing_time(monkeypatch):
    monkeypatch.setattr(bt, 'horse_code', lambda h: 'A123')
    monkeypatch.setattr(bt.debut_trainer, 'is_debut', lambda h: h.get('debut', False))
    table = {'trials': {'A123': [row(seconds=None)]}}
    assert bt.evaluate({}, '2026-02-10', table) is None
    delta, info = bt.evaluate({'debut': True}, '2026-02-10', table)
    assert info['tf'] is None and delta == pytest.approx(bt.score(row(seconds=None), None, True)[0], abs=.0001)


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
