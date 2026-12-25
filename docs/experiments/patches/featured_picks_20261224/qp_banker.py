# ruff: noqa: F821  # 變數由 exec 前一個檔提供
"""EXP-20261224-60 補充：位置 Q 一膽兩腳過關。qp_banker.py hk_pred.csv base.jsonl dividends.json"""
from pathlib import Path

ROOT = Path(__file__).parents[1]
src = (Path(__file__).parent / 'featured.py').read_text().split("R = pd.DataFrame(rows)\ntiers(R, sorted(R.date.unique()), '香港')")[0]
hook = "        legs.append(dict(date=day, race=race, pq=m[a, b]"
assert src.count(hook) == 1
src = src.replace(hook, '''        full = m + m.T
        ev, k = -1, 0
        for z in range(len(q)):   # 膽＝同最夾兩隻腳加埋機率最高嗰匹
            two = np.argsort(-full[z], kind='stable')[:2]
            if full[z, two].sum() > ev:
                ev, k, best2 = full[z, two].sum(), z, two
        BK.append(dict(date=day, race=race, ev=ev, pairs=[tuple(sorted((ids[k], ids[z]))) for z in best2],
                       fin={n for n, x in pos.items() if x <= 3}))
''' + hook)
BK = []
exec(src)
L = pd.DataFrame(BK).merge(pd.DataFrame(legs)[['date', 'race', 'qpl']], on=['date', 'race'], validate='1:1')
L['nhit'] = [sum(set(k) <= f for k in ps) for ps, f in zip(L.pairs, L.fin)]
print('場數', len(L), '最少中一組', f'{(L.nhit > 0).mean():.1%}', '兩組全中', f'{(L.nhit == 2).mean():.1%}', '估中組數', round(L.ev.mean(), 3), '實際', round(L.nhit.mean(), 3))
out = []
for day, d in L.groupby('date'):
    x = d.sort_values(['ev', 'race'], ascending=[False, True]).head(3)
    if len(x) < 3 or any(v is None for v in x.qpl):
        continue
    t = [sum(v.get(k, 0) for k in ks) for v, ks in zip(x.qpl, x.pairs)]
    dbl = sum(a * b for a, b in itertools.combinations(t, 2))
    out.append(dict(date=day, treble=np.prod(t) / 8 - 1, mixed=(dbl + np.prod(t)) / 20 - 1, single=sum(t) / 6 - 1, n=sum(v > 0 for v in t)))
O = pd.DataFrame(out)
print('賽日', len(O), '中場數', O.n.value_counts().sort_index().to_dict())
for k, z in (('treble', '3關 8注'), ('mixed', '2關12注＋3關8注'), ('single', '分開買 6注')):
    v = O[k]
    print(z, f'有收回 {(v > -1).mean():.1%} 有賺 {(v > 0).mean():.1%} 回報', pct(*boot(v, O.date)), f'扣最大一次 {v.sort_values()[:-1].mean():+.1%}')
