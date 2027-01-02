"""EXP-20270102-18 合成測試（唔使資料庫）：pytest docs/experiments/patches/tennis_elo_order_20270102/test_run.py"""
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run as R  # noqa: E402


def row(ev, rnd, w, l_, day='2023-01-02', src='jeff_sackmann', surface='Hard'):
    return (src, ev, rnd, w, l_, day, surface)


def test_reorder_fixes_reversed_event_keeps_slots_and_missing_rounds():
    rows = [row('A', 'F', 1, 2), row('B', 'R32', 7, 8), row('A', 'SF', 1, 3), row('A', 'QF', 2, 4),
            row('C', 'F', 5, 6), row('C', 'BR', 6, 9), row(None, 'F', 10, 11)]
    out, st = R.reorder(rows)
    assert [r[2] for r in out if r[1] == 'A'] == ['QF', 'SF', 'F']
    assert [i for i, r in enumerate(out) if r[1] == 'A'] == [0, 2, 3]          # 只喺原本嘅位之間調
    assert out[1] == rows[1] and out[4:] == rows[4:]                             # 其他賽事唔郁；BR 缺輪次 → 保持
    assert st['改咗次序'] == 1 and st['原本完全由後輪寫起'] == 1
    assert st['輪次缺_保持原次序'] == 1 and st['輪次缺_行'] == 2 and st['冇賽事編號_保持'] == 1


def test_reorder_same_round_keeps_original_order():
    rows = [row('A', 'R32', 1, 2), row('A', 'R32', 3, 4), row('A', 'R64', 5, 6)]
    out, _ = R.reorder(rows)
    assert out == [rows[2], rows[0], rows[1]]


def test_build_matches_v2_semantics():
    rows = [row('A', 'R32', 1, 2, surface='Clay'), row('A', 'R16', 1, 3, surface='Clay'), row('B', 'R32', 2, 3, day='2023-01-09', surface=None)]
    log = R.build(rows)
    e = R.elo_probability(1500, 1500)
    k0 = R.elo_k_factor(0)
    after1 = 1500 + k0 * (1 - e)
    e2 = R.elo_probability(after1, 1500)
    after2 = after1 + R.elo_k_factor(1) * (1 - e2)
    assert R.sod(log, 1, '2023-01-02') is None                                   # 當日賽果唔計
    assert math.isclose(R.sod(log, 1, '2023-01-03'), after2)                     # 同日最後一場為準
    assert math.isclose(R.sod(log, 1, '2023-01-03', 'clay'), after2)             # 場地起點 = 整體，兩場一樣路徑
    assert R.sod(log, 2, '2023-01-10', 'hard') == R.sod(log, 2, '2023-01-10')    # 冇場地評分就用整體
    assert R.sod(log, 2, '2023-01-10', 'clay') != R.sod(log, 2, '2023-01-10')


def test_drop_te_only_removes_listed_te_rows():
    rows = [row('A', 'F', 1, 2, src=R.TE), row('A', 'F', 1, 2), row('B', 'F', 3, 4, src=R.TE)]
    keep, st = R.drop_te(rows, {2})
    assert keep == rows[1:] and st['剔走TE行'] == 1 and st['TE行_截數前'] == 2


def _tree(rng, depth, ncol):
    if depth == 0:
        return {'leaf_value': rng.uniform(-.3, .3)}
    return {'split_feature': rng.randrange(ncol), 'threshold': rng.uniform(-2, 2), 'missing_type': 'None', 'default_left': True,
            'left_child': _tree(rng, depth - 1, ncol), 'right_child': _tree(rng, depth - 1, ncol)}


def test_unchanged_is_exact():
    rng = random.Random(20270102)
    cols = ['z_rating_overall', 'z_rating_surface', 'm_rating', 'x_hv']
    model = {'columns': cols, 'diff': {c: c != 'x_hv' for c in cols}, 'trees': [_tree(rng, 4, 4) for _ in range(60)]}
    T = R.thresholds(model)
    same = moved = 0
    for _ in range(3000):
        x0 = [rng.uniform(-2, 2), rng.uniform(-2, 2), rng.uniform(-1, 1), float(rng.random() < .5)]
        x1 = [x0[0] + rng.gauss(0, .02), x0[1] + rng.gauss(0, .02), x0[2], x0[3]]
        if R.unchanged(T, model, x0, x1):
            same += 1
            assert R.M.score(x0, model) == R.M.score(x1, model)
        else:
            moved += R.M.score(x0, model) != R.M.score(x1, model)
    assert same > 100 and moved > 100


def test_unchanged_treats_nan_and_zero_as_changed():
    model = {'columns': ['z_rating_overall'], 'diff': {'z_rating_overall': True}, 'trees': []}
    T = {0: [5.]}
    assert not R.unchanged(T, model, [0.], [.1]) and not R.unchanged(T, model, [math.nan], [.1])
    assert R.unchanged(T, model, [.2], [.1])


def test_cluster_ci_by_hand():
    d, g = [1., 3., 2., 6.], ['a', 'a', 'b', 'b']
    st = R.cluster_ci(d, g)
    mean = 3.
    se = math.sqrt(((4 - 2 * mean) ** 2 + (8 - 2 * mean) ** 2) * 2) / 4
    assert math.isclose(st['delta'], mean) and math.isclose(st['se'], se) and st['clusters'] == 2


def test_power_gate_never_reads_y():
    res = {1: None, 2: (0., 1e-6)}
    out = R.judge(res, {1: (0, 0, '', 'a'), 2: (0, 0, '', 'b')}, get_y=lambda: 1 / 0)   # 上限好細 → 停，唔會讀 y
    assert out['判決'].startswith('唔計：影響上限')
