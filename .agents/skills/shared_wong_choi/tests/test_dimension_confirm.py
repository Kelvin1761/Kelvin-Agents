"""dimension_confirm 同 EXP-20261226-10 實驗夾逐項相同：遠端計法逐字、砌單一樣、同一組合成輸入新舊判決一樣。"""
import copy
import importlib.util
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
EXP = HERE.parents[2] / 'docs/experiments/patches/dim_confirm_20261226'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


NEW = load('dimension_confirm_under_test', HERE / 'dimension_confirm.py')
OLD = load('exp_20261226_10_judge', EXP / 'judge.py')
OLD_COMPOSE = load('exp_20261226_10_compose', EXP / 'compose.py')


def docs(delta=-.002, clues=None):
    c = dict(delta=delta, se=abs(delta) / 5, lo=delta * 1.4, hi=delta * .6, p=1e-6, fake_better=.005)
    out = {}
    for dom, dim, q in sorted(clues or OLD.CLUES):
        r = dict(base='main', dimension=dim, question=q, nulls=200, own=dict(c), net=dict(c), parts=[delta] * 4,
                 race=dict(auc_lo=0., gold_pp=0., good_pp=0.))
        rows = out.setdefault(dom, dict(domain=dom, results=[]))['results']
        rows += [r, *([dict(copy.deepcopy(r), base=OLD.ALT[dom], nulls=0)] if dom in OLD.ALT else [])]
    return list(out.values())


def find(d, key, base='main'):
    return next(r for x in d for r in x['results'] if (x['domain'], r['dimension'], r['question'], r['base']) == (*key, base))


KEY = ('au', 'preparation', 'shape')
CHANGES = {
    'all_pass': lambda d: None,
    '對底淨得益範圍': lambda d: find(d, KEY)['net'].update(hi=.001),
    '原問題範圍': lambda d: find(d, KEY)['own'].update(hi=.001),
    'Holm': lambda d: find(d, KEY)['net'].update(p=.2),
    '打亂對照': lambda d: find(d, KEY)['own'].update(fake_better=.06),
    '時間分段': lambda d: find(d, KEY).update(parts=[-1, -1, 1, 1]),
    '賽馬護欄': lambda d: find(d, KEY)['race'].update(good_pp=-1.),
    '混合底': lambda d: find(d, KEY, 'aumix')['net'].update(delta=.001),
    'mixed_p': lambda d: [find(d, k)['own'].update(p=p) for k, p in zip(sorted(OLD.CLUES), (.001, .002, .003, .004, .02, .5))],
    'tennis_fails': lambda d: find(d, ('tennis', 'rating', 'weight')).update(parts=[1, 1, 1, -1]),
}


def test_remote_is_word_for_word_the_experiment():
    assert NEW.REMOTE.read_bytes() == (EXP / 'remote.py').read_bytes()


@pytest.mark.parametrize('domain', ['hkjc', 'au', 'nba', 'tennis'])
def test_compose_matches_experiment(domain):
    job = dict(domain=domain, clues=[['form', 'unused'], ['rate', 'weight']], alt={'au': 'aumix', 'nba': 'z_rate_alt'}.get(domain, ''), nulls=200)
    assert NEW.compose(domain, job) == OLD_COMPOSE.compose(domain, job)


@pytest.mark.parametrize('change', sorted(CHANGES))
def test_same_synthetic_input_same_verdict(change):
    d = docs()
    CHANGES[change](d)
    assert NEW.judge(copy.deepcopy(d), OLD.CLUES) == OLD.judge(copy.deepcopy(d))


def test_missing_clue_same_verdict():
    d = docs()
    for x in d:
        x['results'] = [r for r in x['results'] if (r['dimension'], r['question']) != ('pace', 'weight')]
    missing = [('nba', 'pace', 'weight')]
    assert NEW.judge(copy.deepcopy(d), OLD.CLUES, missing) == OLD.judge(copy.deepcopy(d), missing)


def test_same_refusals():
    cases = []
    d = docs()
    d[0]['results'].pop()
    cases.append(d)
    cases.append(docs() + docs()[:1])
    d = docs()
    d[-1]['results'][0]['nulls'] = 0
    cases.append(d)
    d = docs()
    d[0]['results'][0]['base'] = 'other'
    cases.append(d)
    for bad in cases:
        with pytest.raises(SystemExit) as old:
            OLD.judge(copy.deepcopy(bad))
        with pytest.raises(SystemExit) as new:
            NEW.judge(copy.deepcopy(bad), OLD.CLUES)
        assert str(old.value) == str(new.value)


def test_holm_same():
    p = {'a': .01, 'b': .02, 'c': .5, 'd': .02}
    assert NEW.holm(p) == OLD.holm(p)


def test_clue_set_comes_from_argument():
    clues = {('nba', 'rate', 'unused'), ('nba', 'usage', 'unused')}
    d = docs(clues=clues)
    rows, _ = NEW.judge(d, clues)
    assert {k for k, *_ in rows} == clues and all(q == pytest.approx(2e-6) for _, _, q, _ in rows)   # Holm 族 = 傳入嘅 2 條
    with pytest.raises(SystemExit):
        NEW.judge(docs(), clues)                       # 名單以外嘅結果唔收
    rows, alt = NEW.judge([dict(x, results=[r for r in x['results'] if r['base'] == 'main']) for x in d], clues, alt_bases={})
    assert not alt and len(rows) == 2                  # 冇第二個底就唔要第二個底


def test_cli_summary_never_promises_more_than_rerun(tmp_path, capsys):
    import json
    clues = [('nba', 'rate', 'unused')]
    path = tmp_path / 'confirm.json'
    path.write_text(json.dumps(docs(clues=set(clues))[0]))
    NEW.main([f'--clues={json.dumps(clues)}', '--alt={"nba": "z_rate_alt"}', str(path)])
    out = capsys.readouterr().out
    assert '1 條確認：1 條過' in out and '要正式引擎重跑再問 Kelvin' in out and '評分冇改' in out
    with pytest.raises(SystemExit):
        NEW.main([str(path)])                          # 冇傳線索集合唔判


def test_summary_distinguishes_family_from_dispatched(tmp_path, capsys):
    import json
    clues = [('nba', 'rate', 'unused'), ('nba', 'pace', 'weight')]
    path = tmp_path / 'confirm.json'
    path.write_text(json.dumps(docs(clues={clues[0]})[0]))
    NEW.main([f'--clues={json.dumps(clues)}', '--alt={"nba": "z_rate_alt"}',
              '--missing=nba:pace:weight', str(path)])
    output = capsys.readouterr().out
    assert '家族 2 題' in output and '實際確認 1 條' in output and '未派 1 題' in output
