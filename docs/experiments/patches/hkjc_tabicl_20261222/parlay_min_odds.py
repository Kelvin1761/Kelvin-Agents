# ruff: noqa: F821  # 名由 exec 前一個研究檔提供
"""EXP-20261223-16：parlay_min_odds.py pred.csv base.jsonl dividends.json eval_odds.csv.gz"""
from pathlib import Path
src = (Path(__file__).parent / 'kelvin_tickets.py').read_text().split("T = pd.DataFrame(tri)")[0]
src = src.replace("legs.append(dict(date=", "legs.append(dict(rid=int(d.race.iloc[0]), date=")
exec(src)
O = pd.read_csv(argv[4]); odds = {(int(r), int(n)): (d, float(o)) for r, n, d, o in zip(O.race, O.n, O.date, O.odds)}
bad = 0
for r in legs:
    d, o = odds.get((r['rid'], r['n']), (None, float('nan')))
    assert d in (None, r['date']), '場次編號唔夾'
    r['odds'] = o
    if r['win'] and (r['n'],) in r['win']: bad += abs(r['win'][(r['n'],)] - o) > .11
    r['odds'] = o
print('首選場', len(legs), '冇賠率', sum(x['odds'] != x['odds'] for x in legs), '派彩同賠率唔夾', bad)
def run(lo):
    out = {}
    for day, rows in itertools.groupby(sorted(legs, key=lambda r: (r['date'], r['race'])), key=lambda r: r['date']):
        pick = sorted((r for r in rows if lo == 0 or r['odds'] >= lo), key=lambda r: (-r['p'], r['race']))[:3]
        if len(pick) < 3 or any(not r['win'] or not r['pla'] for r in pick): continue
        x = [(r['win'].get((r['n'],), 0), r['pla'].get((r['n'],), 0)) for r in pick]
        lines = [np.prod(c) for k in (2, 3) for g in itertools.combinations(x, k) for c in itertools.product(*g)]
        out[day] = (sum(lines) / 20 - 1, sum(map(sum, x)) / 6 - 1, sum(b > 0 for _, b in x), np.mean([r['odds'] for r in pick]))
    return out
rng = np.random.default_rng(20261223); base0 = run(0)
def ci(v): b = np.asarray(v)[rng.integers(0, len(v), (10000, len(v)))].mean(1); return np.percentile(b, [2.5, 97.5]) * 100, (b <= 0).mean()
for lo in (0, 3, 4, 6):
    c = run(lo); v = np.array([x[0] for x in c.values()]); s = np.array([x[1] for x in c.values()]); (a, b), _ = ci(v); (e, f), _ = ci(s)
    print(f'≥{lo}: {len(v)} 日 平均賠率 {np.mean([x[3] for x in c.values()]):.1f} 有收回 {(v > -1).mean():.1%} 有賺 {(v > 0).mean():.1%} 過關 {v.mean():+.1%} [{a:+.1f},{b:+.1f}] 扣最大 {np.sort(v)[:-1].mean():+.1%}｜分開買 {s.mean():+.1%} [{e:+.1f},{f:+.1f}]')
    if lo:
        k = [d for d in c if d in base0]; w = np.array([c[d][0] - base0[d][0] for d in k]); (g, h), p = ci(w)
        print(f'   同日對現行：{len(k)} 日 差 {w.mean():+.1%} [{g:+.1f},{h:+.1f}] 單尾 p {p:.3f}')
