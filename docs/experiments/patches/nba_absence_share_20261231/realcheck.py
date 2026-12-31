"""真 21:00 名單核對（本機；預先登記，睇結果之前寫死）。用法：realcheck.py <真名單版 table 夾> <final_base.pkl> <final_L.pkl> <predict.py> <工作夾>
美國日 2026-10-26 至 11-30，剔 NBA 留底日（悉尼 10-29、11-01、11-02、11-03 同對應美國日前一日）；12 月一行都唔計。
三條線只由平滑平均（z_rate_s，兩臂一樣）定：floor(平均 × .7／1／1.3) + 1。Δ = L − base，負數 = 好咗，按比賽日 bootstrap 2,000 次。
判決：上界 < 0 → 真名單都確認；下界 > 0 → 變差，唔接正式；其他 → 真名單樣本分唔到，由五季歷史主判。"""
import subprocess, sys
from pathlib import Path
import numpy as np, pandas as pd

FIRST, LAST = '2026-10-26', '2026-11-30'
HOLD = {'2026-10-28', '2026-10-29', '2026-10-31', '2026-11-01', '2026-11-02', '2026-11-03'}
STATS = ('PTS', 'REB', 'AST', 'FG3M')
table, base, new, predict, work = map(Path, sys.argv[1:6])
work.mkdir(parents=True, exist_ok=True)
feat = pd.read_csv(table / 'feat.2027.csv')
keep = ((feat.date >= FIRST) & (feat.date <= LAST) & ~feat.date.isin(HOLD)).to_numpy()
feat = feat[keep].reset_index(drop=True)
assert len(feat) and not feat.duplicated(['game_id', 'player_id']).any()
feat.to_csv(work / 'feat.csv', index=False)
Z = {}
for arm, pkl in (('base', base), ('L', new)):
    subprocess.run([sys.executable, str(predict), str(work / 'feat.csv'), str(pkl), str(work / f'pred_{arm}.npz')], check=True)
    Z[arm] = np.load(work / f'pred_{arm}.npz')
    assert (Z[arm]['game_id'] == feat.game_id).all() and (Z[arm]['player_id'] == feat.player_id).all()
lab = pd.read_csv(table / 'label.2027.csv').pivot(index=['game_id', 'player_id'], columns='stat', values='y')
lab = lab.reindex(pd.MultiIndex.from_frame(feat[['game_id', 'player_id']]))
assert lab[list(STATS)].notna().all().all(), '有球員冇賽果，唔判'
days = np.array(sorted(feat.date.unique()))
di = np.searchsorted(days, feat.date)
W = np.random.default_rng(20261231).multinomial(len(days), np.ones(len(days)) / len(days), 2000)


def show(name, v, mask=None):
    mask = np.ones(len(v), bool) if mask is None else mask
    s, n = np.bincount(di[mask], v[mask], len(days)), np.bincount(di[mask], minlength=len(days))
    b = (W @ s) / np.maximum(W @ n, 1)
    lo, hi = np.percentile(b, [2.5, 97.5])
    print(f'　{name}：{v[mask].mean():+.5f} [{lo:+.5f}, {hi:+.5f}]（{mask.sum()} 行）')
    return lo, hi


LL, MAE = {}, {}
for s in STATS:
    y, mu = lab[s].to_numpy().astype(int), feat[f'z_rate_s_{s.lower()}'].to_numpy()
    for a in Z:
        p = Z[a][s].astype(float)
        p /= p.sum(1, keepdims=True)
        tail = np.c_[p[:, ::-1].cumsum(1)[:, ::-1], np.zeros(len(p))]
        v = np.zeros(len(y))
        for f in (.7, 1., 1.3):
            k = np.minimum(np.floor(mu * f).astype(int) + 1, p.shape[1])
            q = np.clip(tail[np.arange(len(y)), k], 1e-6, 1 - 1e-6)
            v -= np.where(y >= k, np.log(q), np.log(1 - q)) / 3
        LL[a, s], MAE[a, s] = v, np.abs(p @ np.arange(p.shape[1]) - y)
print(f'真名單核對：{len(feat)} 個球員場次、{len(days)} 日（{days[0]} 至 {days[-1]}）；L − base，負數 = 好咗')
d = {s: LL['L', s] - LL['base', s] for s in STATS}
lo, hi = show('過線 log-loss（四項平均，主判）', sum(d.values()) / 4)
for s in STATS:
    show(f'{s} 過線 log-loss', d[s])
    show(f'{s} 估數平均差', MAE['L', s] - MAE['base', s])
show('預計返場（變化項 ≤ −12 分鐘）', sum(d.values()) / 4, (feat.z_minutes_ldelta <= -12).to_numpy())
print('判決：' + ('值得再驗（真名單都確認）' if hi < 0 else 'REJECT（真名單明顯變差，唔接正式）' if lo > 0 else '真名單樣本分唔到，由五季歷史主判'))
