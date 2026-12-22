# ruff: noqa: F821
"""EXP-20261222-20 Q5：現行 v2 對只揀大。純探索。"""
from pathlib import Path
src = (Path(__file__).parents[1]/'nba_ou_review/one_a_night.py').read_text().split('KEYS = {')[0]
exec(compile(src, str(Path(__file__).parents[1]/'nba_ou_review/one_a_night.py'), 'exec'), globals())
from nba_engine.slips.joint import outcomes
LG = {}
for (dy, tag), (odds, side) in games.items():
    z = [dict(x, y=yy.get((dy, tag, x['player'], x['market'], x['ou_line'], x['side']))) for x in S.legs_for_arm(odds, side, S.BUFFER)]
    if z: LG[(dy, tag)] = z
ds = sorted({k[0] for k in LG}); mid = ds[len(ds)//2]; print('合資格日', len(ds), ds[0], ds[-1], '切半', mid)
def make(rule, m, first=False):
    T = []
    for (dy, tag), z in LG.items():
        z = z if rule == 'V' else [x for x in z if x['side'] == 'over']; C = []
        for g in itertools.combinations(z, 3):
            if len({S.player_name_key(x['player']) for x in g}) < 3: continue
            o = math.prod(x['price'] for x in g)*m; w, one, _ = outcomes([x['p_model'] for x in g]); ev = w*o-1
            if o >= 2 and (rule == 'O2' or ev > 0): C.append((-(sum(x['signed_buffer'] for x in g)) if rule == 'O2' else -ev, tuple(sorted((x['player'], x['market'], x['ou_line'], x['side']) for x in g)), o, w, g))
        used = set()
        for _, k, o, w, g in sorted(C, key=lambda c: c[:2]):
            if used & set(k): continue
            used |= set(k); ys = [x['y'] for x in g]
            if None not in ys: T.append((dy, o, w, sum(ys)))
            if first: break
    return T
for rule, m0 in (('V', .914), ('O1', .944), ('O2', .944)):
    for m in (m0, m0-.04):
        T = make(rule, m)
        if len(T) < 5: print(rule, m, '張', len(T)); continue
        d = np.array([t[0] for t in T]); o, w, h = (np.array([t[i] for t in T], float) for i in (1, 2, 3)); v = np.where(h == 3, o-1, -1); f = v+np.where(h == 2, .7, 0)
        print(f"{rule} m={m:.3f} 張 {len(T)} 日 {len(set(d))} 均價 {o.mean():.2f} 模型全中 {w.mean():.1%} 實際 {(h==3).mean():.1%} 差一腳 {(h==2).mean():.1%} 普通 {boot(d, v)} 前 {v[d < mid].mean():+.3f} 後 {v[d >= mid].mean():+.3f} 連退款 {boot(d, f)}")
print('每場一條（緩衝總和最高嗰條）')
for m in (.944, .904):
    T = make('O2', m, True); d = np.array([t[0] for t in T]); o, w, h = (np.array([t[i] for t in T], float) for i in (1, 2, 3)); v = np.where(h == 3, o-1, -1)
    print(f"O2 每場一條 m={m} 張 {len(T)} 日 {len(set(d))} 每晚 {len(T)/len(set(d)):.1f} 均價 {o.mean():.2f} 全中 模型 {w.mean():.1%} 實際 {(h==3).mean():.1%} 差一腳 {(h==2).mean():.1%} 普通 {boot(d, v)} 前 {v[d < mid].mean():+.3f} 後 {v[d >= mid].mean():+.3f} 連退款 {boot(d, v+np.where(h==2,.7,0))}")
