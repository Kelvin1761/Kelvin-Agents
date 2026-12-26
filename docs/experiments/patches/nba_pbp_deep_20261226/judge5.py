"""NBA 逐球深入判決（預先寫死；形式照 judge4.py，三組 Holm 照 judge3.py）：底加一組 − 底，同一批行、同一條線。judge5.py <pred.csv.gz> [smoke]
每組過關要齊：Holm 單邊 5% 過；總差 95% CI 上界 < 0；五季至少四季係負；四項冇一項顯著變差，亦冇一項點估計差過 +0.0005。"""
import sys
import numpy as np, pandas as pd

ARMS, C, STATS = ('shotq', 'rot', 'mate'), 1e-4, ('PTS', 'REB', 'AST', 'FG3M')
LABEL = dict(shotq='出手質素', rot='輪換形狀', mate='同隊配搭')
NAMES = ('base', *ARMS, 's')
ROWS = {2022: 20439, 2023: 20086, 2024: 20000, 2025: 20201, 2026: 20753}          # 打包清單：每季幾多個球員場次


def check(g, smoke=False):
    need = [f'p{j}_{n}' for j in range(3) for n in NAMES] + [f'l{j}' for j in range(3)] + ['nll_' + n for n in NAMES] + ['y', 'MIN', 'em'] + ['em_' + n for n in ARMS]
    if g.duplicated(['game_id', 'player_id', 'stat']).any() or not np.isfinite(g[need].to_numpy(float)).all():
        raise SystemExit('有重複或者缺值，唔判')
    if not smoke and {(s, k): n for (s, k), n in g.groupby(['season', 'stat']).size().items()} != {(s, k): n for s, n in ROWS.items() for k in STATS}:
        raise SystemExit('唔齊五季四項每個球員場次，唔判')
    if pd.to_datetime(g.date).isna().any():
        raise SystemExit('日期有空，唔判')
    grouped = g.groupby(['game_id', 'player_id'], dropna=False)
    if (g[['game_id', 'player_id']].isna().any().any() or
            not grouped.stat.agg(lambda x: set(x) == set(STATS) and len(x) == len(STATS)).all() or
            (grouped[['date', 'season', 'MIN', 'em', *['em_' + n for n in ARMS]]].nunique(dropna=False) != 1).any().any()):
        raise SystemExit('球員場次四項或者共用資料唔一致，唔判')
    p = g[[c for c in need if c[0] == 'p']].to_numpy()
    if p.min() < -1e-6 or p.max() > 1 + 1e-6:
        raise SystemExit('機率越界，唔判')


def score(g):
    g = g.copy()
    for n in NAMES:
        p = [np.clip(g[f'p{j}_{n}'], C, 1 - C) for j in range(3)]
        g['ll_' + n] = sum(-np.where(g.y >= g[f'l{j}'], np.log(p[j]), np.log(1 - p[j])) for j in range(3)) / 3
    return g


def delta(d, a, b, seed=47, draws=10000):
    """按日 bootstrap：差、95% CI、單邊 p（真係冇改善嘅機會）。"""
    x = (d[a] - d[b]).groupby(d.date).agg(['sum', 'count']).to_numpy()
    r = np.random.default_rng(seed).integers(0, len(x), (draws, len(x)))
    s = x[r].sum(1)
    s = s[:, 0] / s[:, 1]
    return x[:, 0].sum() / x[:, 1].sum(), *np.percentile(s, [2.5, 97.5]), (1 + (s >= 0).sum()) / (draws + 1)


def holm(p, level=.05):
    out, alive = {}, True
    for i, a in enumerate(sorted(p, key=p.get)):
        out[a] = alive = alive and p[a] <= level / (len(p) - i)
    return out


def judge(g):
    """g 要先過 score()。回傳 {組: (過唔過, 總差, 逐季, 逐項)}。"""
    main = {a: delta(g, 'll_' + a, 'll_base') for a in ARMS}
    ok, out = holm({a: v[3] for a, v in main.items()}), {}
    for a in ARMS:
        S = {k: delta(d, 'll_' + a, 'll_base') for k, d in g.groupby('season')}
        K = {k: delta(d, 'll_' + a, 'll_base') for k, d in g.groupby('stat')}
        good = ok[a] and main[a][2] < 0 and sum(v[0] < 0 for v in S.values()) >= 4 and all(v[1] <= 0 for v in K.values()) and max(v[0] for v in K.values()) <= .0005
        out[a] = good, main[a], S, K
    return out


def show(v):
    return f'{v[0]:+.5f} [{v[1]:+.5f},{v[2]:+.5f}]'


if __name__ == '__main__':
    g, SMOKE = pd.read_csv(sys.argv[1]), len(sys.argv) > 2                    # 試行：只印數，永遠唔出判決
    check(g, SMOKE)
    g = score(g)
    print(f'{len(g)} 行、{g.date.nunique()} 日、{g.game_id.nunique()} 場；平均過盤 log-loss', {n: round(float(g['ll_' + n].mean()), 5) for n in NAMES})
    m = g.drop_duplicates(['game_id', 'player_id']).copy()
    m['e_base'] = (m.em - m.MIN).abs()
    for a in ARMS:
        m['e_' + a] = (m['em_' + a] - m.MIN).abs()
    R = judge(g)
    for a, (good, v, S, K) in R.items():
        print(f'{LABEL[a]} − 底 {show(v)} p={v[3]:.4f}', '' if SMOKE else '｜過關' if good else '｜REJECT' if v[1] > 0 or v[0] >= 0 else '｜樣本分唔到')
        print('　整個分佈 nll', show(delta(g, 'nll_' + a, 'nll_base')), '｜上場時間平均誤差（分鐘）', show(delta(m, 'e_' + a, 'e_base')))
        for k, x in [*S.items(), *K.items()]:
            print('　', k, show(x))
    win = [LABEL[a] for a in ARMS if R[a][0]]
    if SMOKE:
        print('試行，唔判')
    elif win:
        print('判決：留', '、'.join(win), '；多過一組，入最終模型前要合埋一齊再對底跑一次' if len(win) > 1 else '')
    else:
        print('判決：三組都未過，唔加')
