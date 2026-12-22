import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dimension_check as D
from hkjc_racing_engine import dimensions, scoring

W = {**scoring.MATRIX_WEIGHTS, **scoring.CENTRED_MATRIX_WEIGHTS}
DIMS = [d for d in dimensions.DIMENSIONS if W.get(d.key) or scoring.DEBUT_MATRIX_WEIGHTS.get(d.key)]


def races(truth, n=1400, seed=3):
    """truth：每個維度嘅真倍率；模型一律用 1 倍。"""
    rng, out = np.random.default_rng(seed), []
    leaves = {n for d in DIMS for n, w in d.leaves + tuple(d.debut_leaves or ()) if w}
    for i in range(n):
        y = 2020 + i * 4 // n
        date = f'{y}-{9 + i // 5 % 4:02d}-{1 + i // 5 % 28:02d}' if y < 2023 or i % 2 else f'{y}-10-{1 + i // 5 % 28:02d}'
        m = [{d.key: float(60 + 12 * rng.standard_normal()) for d in DIMS} for _ in range(12)]
        raw = [60 + sum(W.get(k, 0) * (v - 60) for k, v in h.items()) for h in m]
        ideal = [60 + sum(truth.get(k, 1) * W.get(k, 0) * (v - 60) for k, v in h.items()) for h in m]
        order = np.argsort(-(np.array(ideal) / 4 + rng.gumbel(size=12)))
        pos = order.argsort() + 1
        out.append(dict(date=date, meeting=f'{date}_{i}', race=1, venue='沙田' if i % 2 else '跑馬地', awt=i % 10 == 1,
                        horses=[dict(n=j + 1, pos=int(pos[j]), raw=raw[j], m=m[j], f={k: 60. for k in leaves}) for j in range(12)]))
    return sorted(out, key=lambda r: r['date'])


def scan(truth):
    rows, leaves = D.analyse(D.table(races(truth), DIMS, W, scoring.DEBUT_MATRIX_WEIGHTS), DIMS)
    return {r['key']: r for r in rows}, leaves


def test_finds_the_planted_overweight_and_leaves_the_rest_alone():
    rows, leaves = scan({'stability': .2})
    assert rows['stability']['multiplier']['passes'] and rows['stability']['multiplier']['hi'] < .8
    assert '偏重' in rows['stability']['conclusion']
    # 倍率係相對現行總分尺度：一個維度偏重，其他維度會相對偏輕，但唔應該有第二個偏重
    assert all(r['multiplier']['hi'] > .8 for k, r in rows.items() if r['status'] == 'ok' and k != 'stability')
    assert all(x['status'] == 'no_data' for x in leaves)


def test_a_correct_model_reads_as_one_with_nominal_false_alarms(monkeypatch):
    # 5% FDR 容許間中誤報，所以量 6 份合成數據嘅整體誤報率，唔要求每份零警號
    monkeypatch.setattr(D, 'BOOT', 100)
    runs = [[r for r in D.analyse(D.table(races({}, seed=s), DIMS, W, scoring.DEBUT_MATRIX_WEIGHTS), DIMS)[0] if r['status'] == 'ok'] for s in range(6)]
    assert np.allclose(np.mean([[r['multiplier']['best'] for r in run] for run in runs], 0), 1, atol=.25)
    for family in ('multiplier', 'forward', 'venue'):
        assert np.mean([r[family]['p'] < .05 for run in runs for r in run]) < .2


def test_bh_matches_hand_calculation():
    x = [dict(p=.01), dict(p=.04), dict(p=.03), dict(p=.5)]
    D.bh(x)
    assert [round(i['q'], 4) for i in x] == [.04, .0533, .0533, .5] and [i['passes'] for i in x] == [True, False, False, False]


def test_later_seasons_never_change_earlier_forward_results():
    t = D.table(races({}), DIMS, W, scoring.DEBUT_MATRIX_WEIGHTS)
    one = np.ones(len(t['y']))
    a, b = np.column_stack([one, t['x']]), np.column_stack([one, t['x'], t['eff'][:, 0]])
    full = D.forward(a, b, t['y'], t['season'])
    cut = t['season'] < t['season'].max()
    assert np.allclose(full[cut], D.forward(a[cut], b[cut], t['y'][cut], t['season'][cut]), equal_nan=True)


def test_dump_outside_dev_is_refused_and_latest_ignores_junk(tmp_path):
    p = tmp_path / 'd.jsonl'
    p.write_text(json.dumps(dict(date='2024-09-08', horses=[])) + '\n')
    with pytest.raises(ValueError):
        D.read_dump(p)
    assert D.latest(tmp_path) is None
    D.output_path(tmp_path).parent.mkdir(parents=True)
    D.output_path(tmp_path).write_text('{"version": "old"}')
    assert D.latest(tmp_path) is None
