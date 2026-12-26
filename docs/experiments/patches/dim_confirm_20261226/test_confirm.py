import copy, importlib.util
from pathlib import Path

import pytest

H = Path(__file__).resolve().parent


def load(name):
    s = importlib.util.spec_from_file_location(name, H / f'{name}.py')
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


J = load('judge')


def docs(delta=-.002):
    c = dict(delta=delta, se=abs(delta) / 5, lo=delta * 1.4, hi=delta * .6, p=1e-6, fake_better=.005)
    out = {}
    for dom, dim, q in sorted(J.CLUES):
        r = dict(base='main', dimension=dim, question=q, nulls=200, own=dict(c), net=dict(c), parts=[delta] * 4, race=dict(auc_lo=0., gold_pp=0., good_pp=0.))
        rows = out.setdefault(dom, dict(domain=dom, results=[]))['results']
        rows += [r, *([dict(copy.deepcopy(r), base=J.ALT[dom], nulls=0)] if dom in J.ALT else [])]
    return list(out.values())


def fails(d, key):
    return {k: f for k, _, _, f in J.judge(d)[0]}[key]


def test_all_pass_and_each_gate_blocks():
    assert all(not f for *_, f in J.judge(docs())[0])
    key = ('au', 'preparation', 'shape')
    changes = {'對底淨得益範圍': lambda r: r['net'].update(hi=.001), '原問題範圍': lambda r: r['own'].update(hi=.001), 'Holm': lambda r: r['net'].update(p=.2),
               '打亂對照': lambda r: r['own'].update(fake_better=.06), '時間分段': lambda r: r.update(parts=[-1, -1, 1, 1]), '賽馬護欄': lambda r: r['race'].update(good_pp=-1.)}
    for name, change in changes.items():
        d = docs()
        change(next(r for x in d for r in x['results'] if (x['domain'], r['dimension'], r['question'], r['base']) == (*key, 'main')))
        assert fails(d, key) == [name]
    d = docs()
    next(r for x in d for r in x['results'] if r['base'] == 'aumix' and r['dimension'] == 'preparation' and r['question'] == 'shape')['net']['delta'] = .001
    assert fails(d, key) == ['混合底']


def test_incomplete_duplicate_or_few_nulls_refused():
    d = docs()
    d[0]['results'].pop()
    for bad in (d, docs() + docs()[:1]):
        with pytest.raises(SystemExit):
            J.judge(bad)
    d = docs()
    d[-1]['results'][0]['nulls'] = 0
    with pytest.raises(SystemExit):
        J.judge(d)


def test_holm_uses_all_and_is_monotone():
    a = J.holm({'a': .01, 'b': .02, 'c': .5})
    assert a == {'a': pytest.approx(.03), 'b': pytest.approx(.04), 'c': .5}


@pytest.mark.parametrize('domain', ['hkjc', 'au', 'nba', 'tennis'])
def test_composed_script_keeps_original_method(domain):
    compose = load('compose')
    text = compose.compose(domain, dict(domain=domain, clues=[], alt='', nulls=200))
    compile(text, domain, 'exec')
    assert compose.body(compose.SHARED / 'dimension_deep_remote.py') in text and 'def main_confirm' in text
    g = {'__name__': 'x'}
    exec(compile(text, domain, 'exec'), g)
    assert {k[1] for k in J.CLUES if k[0] == domain} <= set(g['DIMS'])


def test_missing_clue_still_counts():
    d = docs()
    for x in d:
        x['results'] = [r for r in x['results'] if (r['dimension'], r['question']) != ('pace', 'weight')]
    rows = J.judge(d, [('nba', 'pace', 'weight')])[0]
    assert len(rows) == 16 and max(q for _, _, q, _ in rows) == pytest.approx(17e-6)
    with pytest.raises(SystemExit):
        J.judge(d)
    d[0]['results'][1]['base'] = 'other'
    with pytest.raises(SystemExit):
        J.judge(d, [('nba', 'pace', 'weight')])


def test_candidate_is_the_right_prediction_and_metrics():
    import numpy as np
    import pandas as pd
    g = {'__name__': 'x'}
    exec(compile(load('compose').compose('hkjc', dict(domain='hkjc', clues=[], alt='', nulls=0)), 'c', 'exec'), g)
    rng, rows = np.random.default_rng(1), []
    for race in range(400):
        x = rng.normal(size=10)
        y = np.zeros(10)
        y[np.argsort(-(x + rng.normal(size=10)))[:3]] = 1
        rows.append(pd.DataFrame(dict(date=str(np.datetime64('2022-01-01') + race // 4), unit=race, y=y, b1=rng.normal(size=10), b2=0.1, m=60 + x)))
    t = pd.concat(rows, ignore_index=True)
    for name, (leaves, raws) in g['DIMS'].items():
        for c in (f'm_{name}', *leaves, *raws):
            t[c] = rng.normal(size=len(t)) + 60
    t = t.assign(m_trainer_signal=t.m, x_hv=0., x_awt=0., x_dist=1200. + rng.normal(size=len(t)))
    r = g['one'](t, 'trainer_signal', 'shape', 1, True)
    base = g['base_of'](t)
    shape = g['CALLS'][1]
    ok = np.isfinite(base[2])
    want = (g['losses'](base[0][ok], shape[ok]) - g['losses'](base[0][ok], base[2][ok])).mean()
    assert r['net']['delta'] == pytest.approx(want) and r['net']['delta'] < -.05 and all(v < 0 for v in r['parts']) and len(g['CALLS']) <= 3
    assert r['race']['auc'] > .1 and r['race']['gold_pp'] > 0 and r['race']['good_pp'] > 0
    s = g['race_stats'](np.array([1, 1, 1, 0, 0.]), np.array([0, 1, 2, 3, 4.]), np.array([4, 3, 2, 1, 0.]), np.zeros(5, int), np.array([0, 0, 0, 0, 0]))
    assert (s['auc'], s['gold_pp'], s['good_pp']) == (1., 100., 100.)
