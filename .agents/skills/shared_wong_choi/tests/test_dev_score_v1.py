import copy
import json
from datetime import date, timedelta
import sys
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dev_judge as judge
import dev_paired
import lord

P = {'domain': 'au', 'field': 'ability', 'condition': {}, 'comparator': {'op': 'gt', 'value': '同場賽前中位數'}, 'direction': 'model_under'}


def races(days, per_day=1, selected=5):
    out=[]
    for d in range(days):
        for n in range(per_day):
            rows=[{'ability': i, 'pos': 1 if i == 9 else 2, 'win_probability': .1} for i in range(10)]
            out.append({'date': str(date(2024,1,1)+timedelta(days=d)), 'meeting': 'm', 'race': n, 'rows': rows})
    return out


def registration(tmp_path, proposal=P, rule=judge.SCORE_RULE):
    frozen = {k: proposal[k] for k in ("domain", "field", "condition", "comparator", "direction")}
    if rule == judge.SCORE_RULE: frozen["rule"] = rule
    record = {"id": "h", "source": {"kind": "v2-preregistration"}, "frozen_rule": rule, "frozen_proposal": frozen, "frozen_fingerprint": lord.fingerprint(frozen)}
    path = tmp_path / "queue.jsonl"
    path.write_text(json.dumps(record))
    return (path, "h")


def test_boundaries_and_direction(monkeypatch, tmp_path):
    monkeypatch.setattr(judge, 'walk_forward_probabilities', lambda records, **kw: records)
    monkeypatch.setattr(judge, 'score_preflight', _powerful_preflight(judge.score_preflight))
    for days, count, expected in [(19,1,'underpowered'), (20,1,'dev_supported'), (3,1,'underpowered')]:
        data=races(days,count)
        result, state=judge.judge_score(data,P,allowed_dates={r['date'] for r in data},state=lord.initial_state(), preregistration=registration(tmp_path))
        assert result['lord']['status']==expected
        assert state['tested']==(expected=='dev_supported')
    data=races(20); data[-1]['rows'].pop(0)
    for row in data[-1]['rows']: row['win_probability'] = 1/9
    result,state=judge.judge_score(data,P,allowed_dates=set(),state=lord.initial_state(), preregistration=registration(tmp_path))
    assert result['lord']['reason']=='min_sample' # 99 selected runners
    result,_=judge.judge_score(races(20),dict(P,direction='model_over'),allowed_dates=set(),state=lord.initial_state(), preregistration=registration(tmp_path, dict(P,direction='model_over')))
    assert result['p'] > .99


def _powerful_preflight(original):
    def wrapped(*args):
        c,r=original(*args); r['power']=.8; return c,r
    return wrapped


def test_fingerprint_and_resource(monkeypatch, tmp_path):
    monkeypatch.setattr(judge, 'walk_forward_probabilities', lambda records, **kw: records)
    monkeypatch.setattr(judge, 'score_preflight', _powerful_preflight(judge.score_preflight))
    data=races(20); state=lord.initial_state()
    result, unchanged=judge.judge_score(data,P,allowed_dates=set(),state=state,max_iterations=9998, preregistration=registration(tmp_path))
    assert result['lord']['status']=='compute_budget' and result['p'] is None and unchanged==state
    _, state=judge.judge_score(data,P,allowed_dates=set(),state=state, preregistration=registration(tmp_path))
    with pytest.raises(ValueError,match='mismatch'):
        judge.judge_score(data,dict(P,rule='other'),allowed_dates=set(),state=state, preregistration=registration(tmp_path))
    with pytest.raises(ValueError, match='duplicate'):
        judge.judge_score(data,P,allowed_dates=set(),state=state, preregistration=registration(tmp_path))
    with pytest.raises(ValueError, match='rule mismatch'):
        judge.judge_score(data,P,allowed_dates=set(),state=lord.initial_state(), preregistration=registration(tmp_path, rule='racing_fixed_tilt_v1'))
    with pytest.raises(ValueError, match='preregistration'):
        judge.judge_score(data,P,allowed_dates=set(),state=lord.initial_state())


def test_sign_flip_null_and_direction():
    rng=np.random.default_rng(20)
    ps=[judge.wild_score_pvalue(rng.normal(size=35),9999,seed=i) for i in range(200)]
    assert sum(p<=.05 for p in ps) <= 20
    assert judge.wild_score_pvalue([1]*30,9999) < .01
    assert judge.wild_score_pvalue([-1]*30,9999) > .99


def test_walk_forward_no_future_or_same_day(monkeypatch):
    import market_ruler
    monkeypatch.setattr(market_ruler,'WARMUP_DAYS',2)
    monkeypatch.setattr(market_ruler,'REFIT_EVERY',1)
    def fit(fn, start, training, *args):
        return [0, sum(x['win'] for x in training)/max(1,len(training))]
    monkeypatch.setattr(market_ruler,'_fit',fit)
    data=races(5,2); allowed={r['date'] for r in data}
    first=judge.walk_forward_probabilities(data,allowed_dates=allowed)
    changed=copy.deepcopy(data)
    for race in changed[-2:]:
        for row in race['rows']: row['pos']=2
        race['rows'][0]['pos']=1
    second=judge.walk_forward_probabilities(changed,allowed_dates=allowed)
    assert [[r['win_probability'] for r in x['rows']] for x in first] == [[r['win_probability'] for r in x['rows']] for x in second]
    with pytest.raises(ValueError,match='whitelist'):
        judge.walk_forward_probabilities(data,allowed_dates=allowed-{data[-1]['date']})


def test_fixed_rule_requires_matching_sealed_registration(tmp_path, monkeypatch):
    monkeypatch.setattr(judge, '_judge_fixed', lambda *a, **k: ('ok', k['state']))
    state = lord.initial_state()
    fixed = registration(tmp_path, rule='racing_fixed_tilt_v1')
    assert judge.judge([], P, allowed_dates=set(), state=state, preregistration=fixed)[0] == 'ok'
    with pytest.raises(ValueError, match='rule mismatch'):
        judge.judge([], P, allowed_dates=set(), state=state, rule=judge.SCORE_RULE, preregistration=fixed)
    with pytest.raises(ValueError, match='preregistration'):
        judge.judge([], P, allowed_dates=set(), state=state)
    with pytest.raises(ValueError, match='hypothesis mismatch'):
        judge.judge([], dict(P, field='other'), allowed_dates=set(), state=state, preregistration=fixed)


def test_score_alpha_boundary_and_batch(monkeypatch, tmp_path):
    monkeypatch.setattr(judge, 'walk_forward_probabilities', lambda records, **kw: records)
    monkeypatch.setattr(judge, 'score_preflight', _powerful_preflight(judge.score_preflight))
    monkeypatch.setattr(lord, 'next_alpha', lambda state: .0002)
    seen = []
    monkeypatch.setattr(judge, 'wild_score_pvalue', lambda scores, iterations, seed: seen.append(iterations) or 1.0)
    monkeypatch.setattr(lord, 'advance', lambda state, **kwargs: (state, {'status': 'dev_rejected'}))
    result, _ = judge.judge_score(races(20), P, allowed_dates=set(), state=lord.initial_state(), preregistration=registration(tmp_path))
    assert seen == [50000] and result['p'] == 1
    assert judge.wild_score_pvalue.__name__ == '<lambda>'


def test_score_hard_compute_ceiling(monkeypatch, tmp_path):
    monkeypatch.setattr(judge, 'walk_forward_probabilities', lambda records, **kw: records)
    monkeypatch.setattr(judge, 'score_preflight', _powerful_preflight(judge.score_preflight))
    monkeypatch.setattr(lord, 'next_alpha', lambda state: .000004)
    monkeypatch.setattr(judge, 'wild_score_pvalue', lambda *args: pytest.fail('must not bootstrap'))
    state = lord.initial_state()
    result, after = judge.judge_score(races(20), P, allowed_dates=set(), state=state,
                                      max_iterations=9000000, preregistration=registration(tmp_path))
    assert result['lord']['status'] == 'compute_budget' and result['p'] is None and after == state


def test_monte_carlo_uses_score_resolution(monkeypatch):
    import importlib
    previous = sys.modules.get('learning_split')
    mc = importlib.import_module('score_v1_monte_carlo')
    if previous is not None:
        sys.modules['learning_split'] = previous
    else:
        sys.modules.pop('learning_split', None)
    monkeypatch.setattr(judge, 'walk_forward_probabilities', lambda records, **kw: records)
    monkeypatch.setattr(judge, 'score_preflight', lambda *args: ([], {'information': 1}))
    seen = []
    monkeypatch.setattr(judge, 'wild_score_pvalue', lambda scores, iterations, seed: seen.append(iterations) or 1)
    mc.run({'domain': 'au', 'records': []}, repetitions=1, gammas=(0,), alpha=.0002)
    assert seen == [50000]
    with pytest.raises(ValueError, match='compute_budget'):
        mc.run({'records': []}, repetitions=1, gammas=(0,), alpha=.000004)
