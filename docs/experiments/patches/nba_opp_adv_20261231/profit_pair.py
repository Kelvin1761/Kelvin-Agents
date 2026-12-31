"""EXP-20261231-02 盈利尺（只喺本機跑；賠率唔上傳、唔入任何 Colab 包）。只報，唔判 KEEP。

1) 拆 final 單結果：  python3 profit_pair.py npz --id nba-oppadv-final-20261231 <新資料夾>
   （或者 npz <pred27.npz> <新資料夾>）。--id 用 colab_followup.result_dir 解析成功嗰個 attempt，唔使人手打 attempt-N。
   → <新資料夾>/pred27_<臂>.npz（date, player_id, game_id, PTS, REB, AST, FG3M；同 nba_model_profit_20261224/lines.py 食嘅格式一樣）
2) 每個臂用現有 lines.py 砌盤口表（dev 窗 2026-10-21 至 11-30，lines.py 自己剔悉尼留底日）：
   python ../nba_model_profit_20261224/lines.py <pred27_<臂>.npz> <player_box_2027.parquet> <ledger 資料夾> <資料夾>/lines_<臂>.csv dev
3) 對比：python profit_pair.py compare <資料夾>（lines_base.csv 做對照，其餘 lines_*.csv 逐個比）
   盤口行：悉尼日喺窗內、唔係留底日，而且對應美國比賽日（悉尼日 − 1）都唔係留底日（同 build.us_day_ok 一致）。
   報：(a) 原始模型機率 m 對去水價 log-loss 差；(b) 逐日向前「市場＋模型」邏輯迴歸（頭 10 日只訓練）對淨市場；
   (c) 揀邊命中率；(d) EV ≥ 2% 注：注數、命中、ROI 連日 bootstrap 95% CI；(e) 臂 − base 配對差。
   **口徑（同正式 nba_model_profit_20261224/profit.py 一致）：揀邊同 EV 揀注一律用 (b) 嘅混合機率（逐日向前，只用較早日子擬合），
   只計頭 10 日之後；原始 m 只用嚟報 (a)，唔用嚟揀注。**
"""
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

HOLDOUT = {'2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'}   # 悉尼日 = dev_inventory.NBA_HOLDOUT_DAYS（測試核）
WINDOW = ('2026-10-21', '2026-11-30')
WARM, EDGE, DRAWS, SEED = 10, .02, 2000, 20261224
STATS = ('PTS', 'REB', 'AST', 'FG3M')
SAME = ['date', 'game', 'player', 'stat', 'line', 'over', 'under', 'y']
REPO = Path(__file__).resolve().parents[4]
lg = lambda p: np.log(np.clip(p, .01, .99) / (1 - np.clip(p, .01, .99)))  # noqa: E731
sg = lambda z: 1 / (1 + np.exp(-z))  # noqa: E731
ll = lambda p, y: -np.log(np.where(y == 1, np.clip(p, 1e-4, 1), np.clip(1 - p, 1e-4, 1)))  # noqa: E731


def sydney_ok(day):
    """悉尼日 day：窗內、唔係留底日、美國比賽日（day − 1）都唔係留底日。"""
    us = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    return WINDOW[0] <= day <= WINDOW[1] and day not in HOLDOUT and us not in HOLDOUT


def us_ok(day):
    nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    return day not in HOLDOUT and nxt not in HOLDOUT and nxt <= WINDOW[1]


def resolve(ident):
    sys.path.insert(0, str(REPO / '.agents/scripts'))
    import colab_followup
    folder = colab_followup.result_dir(colab_followup.queue_root(), ident)
    if folder is None:
        raise SystemExit(f'{ident} 未完成（done 冇紀錄）：唔拆')
    return folder / 'pred27.npz'


def split_npz(src, out):
    out = Path(out)
    out.mkdir(parents=True)
    z = np.load(src)
    bad = sorted({str(d) for d in z['date'] if not us_ok(str(d))})
    if bad:
        raise SystemExit(f'pred27 有留底相關或者截止後嘅美國日 {bad[:5]}：唔拆')
    arms = sorted({k.split('__')[0] for k in z.files if '__' in k})
    for a in arms:
        np.savez_compressed(out / f'pred27_{a}.npz', date=z['date'], player_id=z['player_id'], game_id=z['game_id'], **{s: z[f'{a}__{s}'] for s in STATS})
    print('拆咗', arms)


def fit(X, y):
    from scipy.optimize import minimize
    X = np.c_[np.ones(len(X)), X]
    f = lambda w: (np.logaddexp(0, X @ w) - y * (X @ w)).mean()  # noqa: E731
    return minimize(f, np.r_[0, 1, np.zeros(X.shape[1] - 2)], jac=lambda w: X.T @ (sg(X @ w) - y) / len(y), method='BFGS').x


def walk(d, cols, start):
    out = np.full(len(d), np.nan)
    for day in sorted(set(d.date[d.date >= start])):
        tr, te = (d.date < day).to_numpy(), (d.date == day).to_numpy()
        w = fit(d.loc[tr, cols].to_numpy(), d.y[tr].to_numpy())
        out[te] = np.c_[np.ones(te.sum()), d.loc[te, cols]] @ w
    return sg(out)


def boot(day, num, den=None):
    g = pd.DataFrame(dict(d=np.asarray(day), n=np.asarray(num, float), k=1. if den is None else den)).groupby('d').sum().to_numpy()
    i = np.random.default_rng(SEED).integers(0, len(g), (DRAWS, len(g)))
    s = g[i].sum(1)
    return g[:, 0].sum() / g[:, 1].sum(), *np.percentile(s[:, 0] / s[:, 1], [2.5, 97.5])


def show(v, pct=False):
    return (f'{v[0]:+.1%} [{v[1]:+.1%}, {v[2]:+.1%}]' if pct else f'{v[0]:+.5f} [{v[1]:+.5f}, {v[2]:+.5f}]')


def bets(t, p):
    """t = 計分段盤口行（有 over／under／y），p = 同一批行嘅混合機率。每場每人揀 EV 最高一注，EV ≥ 2% 先落。"""
    y = t.y.to_numpy()
    ev = np.c_[p * t.over - 1, (1 - p) * t.under - 1]
    best = ev.argmax(1)
    hit = np.where(best == 0, y, 1 - y)
    s = t.assign(ev=ev.max(1), hit=hit, pnl=np.where(hit == 1, np.where(best == 0, t.over, t.under) - 1, -1.))
    return s[s.ev >= EDGE].sort_values('ev', ascending=False, kind='stable').drop_duplicates(['date', 'game', 'player'])


def load_lines(folder, expect=None):
    folder = Path(folder)
    paths = [folder / 'lines_base.csv'] + sorted(p for p in folder.glob('lines_*.csv') if p.name != 'lines_base.csv')
    if not paths[0].exists() or len(paths) < 2:
        raise SystemExit(f'{folder} 要有 lines_base.csv 同最少一個臂')
    got = {p.stem.replace('lines_', '') for p in paths}
    if expect is not None and got != set(expect):
        raise SystemExit(f'盤口表臂 {sorted(got)} 同預期 {sorted(expect)} 唔一致：唔比')
    return {p.stem.replace('lines_', ''): pd.read_csv(p) for p in paths}


def compare(frames):
    names = list(frames)
    for n, f in frames.items():
        f = f[f.date.map(sydney_ok).astype(bool)]
        frames[n] = f.sort_values(SAME[:5]).reset_index(drop=True)
    base = frames[names[0]]
    for n, f in frames.items():
        if len(f) != len(base) or not (f[SAME].to_numpy() == base[SAME].to_numpy()).all() or f.duplicated(SAME[:5]).any() or f.m.isna().any():
            raise SystemExit(f'{n} 同 {names[0]} 盤口行唔一樣或者有缺值：唔比')
    d = base[SAME].copy()
    d['q'] = (1 / d.over) / (1 / d.over + 1 / d.under)
    d['lq'] = lg(d.q)
    days = sorted(set(d.date))
    if len(days) <= WARM:
        raise SystemExit(f'得 {len(days)} 日，唔夠頭 {WARM} 日暖身')
    start = days[WARM]
    mk = walk(d, ['lq'], start)
    k = (d.date >= start).to_numpy()
    y = d.y.to_numpy()
    print(f'{len(d)} 條線、{len(days)} 日（計分 {k.sum()} 條、{len(days) - WARM} 日）；第一個臂 = 對照（{names[0]}）；揀注用混合機率')
    P, raw, out = {}, {}, {}
    for n, f in frames.items():
        m = f.m.to_numpy()
        raw[n] = ll(m, y) - ll(d.q.to_numpy(), y)
        d['dm'] = lg(m) - d.lq
        P[n] = walk(d, ['lq', 'dm'], start)
        t = d[k].reset_index(drop=True)
        p = P[n][k]
        side = p > t.q.to_numpy()
        hit = np.where(side, t.y, 1 - t.y)
        b = bets(t, p)
        out[n] = b
        print(f'[{n}] 原始 m − 去水價 log-loss', show(boot(d.date, raw[n])),
              '｜向前（市場＋模型）− 淨市場', show(boot(d.date[k], ll(P[n][k], y[k]) - ll(mk[k], y[k]))),
              f'｜揀邊命中（混合）{hit.mean():.1%}（{len(hit)} 條）',
              f'｜EV≥2% 注（混合）{len(b)}、中 {int(b.hit.sum())}、ROI', show(boot(b.date, b.pnl), True) if len(b) else '冇注')
        for s in STATS:
            g = (d.stat == s).to_numpy() & k
            if g.any():
                print(f'　{s} 向前 − 淨市場', show(boot(d.date[g], ll(P[n][g], y[g]) - ll(mk[g], y[g]))))
    for n in names[1:]:
        print(f'配對 {n} − {names[0]}：原始', show(boot(d.date, raw[n] - raw[names[0]])),
              '｜向前', show(boot(d.date[k], ll(P[n][k], y[k]) - ll(P[names[0]][k], y[k]))))
    print('（只報；盈利尺唔係閘。11 月盤樣本細，CI 闊係預期）')
    return P, out


if __name__ == '__main__':
    a = sys.argv[1:]
    if len(a) == 4 and a[:2] == ['npz', '--id']:
        split_npz(resolve(a[2]), a[3])
    elif len(a) == 3 and a[0] == 'npz':
        split_npz(a[1], a[2])
    elif len(a) == 3 and a[0] == 'compare':
        compare(load_lines(a[1], Path(a[2]).read_text().split()))
    else:
        raise SystemExit(__doc__)
