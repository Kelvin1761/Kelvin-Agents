"""泥草轉換殘差診斷（只用 dev 2020-09→2024-07；唔改評分、唔揀參數）。
模型分只加「跑道組別」虛擬變數入 Plackett–Luce（頭三），睇組別有冇模型以外嘅系統偏差；市場版只做診斷。"""
import collections, datetime as dt, gzip, json, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
from coverage import surface, card_ids, START, END
ROOT = Path(sys.argv[1]); B = int(sys.argv[2]) if len(sys.argv) > 2 else 400
runs = {}
for line in gzip.open(ROOT/'work/data/horses_dev.jsonl.gz', 'rt', encoding='utf-8'):
    h = json.loads(line); out = []
    for r in h.get('runs') or []:
        try: d = dt.datetime.strptime(r['date'], '%d/%m/%Y').date().isoformat()
        except (ValueError, KeyError, TypeError): continue
        p = ''.join(c for c in str(r.get('pos') or '') if c.isdigit())
        try: o = float(r.get('win_odds'))
        except (ValueError, TypeError): o = None
        raw = str(r.get('pos') or '').strip().upper()
        if not raw or raw.startswith('W') or raw in {'VOID', '退出'}: continue   # 同 starts.is_valid_start 一致
        out.append((d, surface(r.get('venue_track')), int(p) if p else None, str(r.get('distance')), o))
    runs[h['horse_id']] = sorted(out, key=lambda x: x[0])   # 最舊 → 最新
G = ['泥→沙田草', '泥→谷草', '草→泥(近績好)', '草→泥(近績差)', '混合', '初出/少仗']
def group(prior, cur, hv):
    rec = [r for r in prior if r[1]][-6:]
    if len(rec) < 2: return 5, None
    same = sum(r[1] == cur for r in rec); other = [r for r in rec if r[1] != cur]
    if not other: return None, None
    if (len(rec)-same)*3 >= 2*len(rec):
        rate = np.mean([(r[2] or 99) <= 3 for r in other]); good = rate >= .5
        return ((1 if hv else 0) if cur == 'turf' else (2 if good else 3)), same == 0
    return 4, None
races = []; cov = collections.Counter()
for line in open(ROOT/'results/base.jsonl', encoding='utf-8'):
    r = json.loads(line); assert START <= r['date'] <= END
    card = list((ROOT/'work/data/replay_dev'/r['meeting']).glob(f"* Race {r['race']} 排位表.md"))
    if len(card) != 1: continue
    ids = card_ids(card[0]); cur = 'awt' if r['awt'] else 'turf'; H = []
    for h in r['horses']:
        rr = runs.get(ids.get(h['n']), []); pr = [x for x in rr if x[0] < r['date']]
        g, zero = group(pr, cur, '跑馬地' in r['venue']); today = [x for x in rr if x[0] == r['date']]
        H.append((h['raw'], h['pos'], g, zero, today[0][4] if today else None, h['f'].get('form_score'), r['picks'].index(h['n']) if h['n'] in r['picks'] else 99))
    H = [x for x in H if x[1]]   # 剔走缺名次
    if sum(1 for x in H if x[1] <= 3) != 3: continue   # 剔走頭三平頭／不足
    races.append(dict(date=r['date'], cur=cur, H=H, straight=str(r['distance']) == '1000' and '沙田' in r['venue'] and cur == 'turf'))
days = sorted({r['date'] for r in races}); print('場', len(races), '賽日', len(days))
K = len(G)
def build(base):
    P = []
    for r in races:
        H = r['H']; pos = np.array([x[1] or 99 for x in H]); D = np.zeros((len(H), K))
        for i, x in enumerate(H):
            if x[2] is not None: D[i, x[2]] = 1
        if base == 'model': z = np.array([x[0] for x in H]) / 10
        else:
            o = np.array([x[4] or np.nan for x in H], float)
            if np.isnan(o).any(): continue
            z = -np.log(o)
        order = np.argsort(pos, kind='stable')[:3]
        P.append((r['date'], np.c_[z, D], order))
    return P
def fit(P, w=None):
    n = max(len(p[1]) for p in P); k = P[0][1].shape[1]
    X = np.zeros((len(P), n, k)); M = np.zeros((len(P), n)); O = np.array([p[2] for p in P])
    for i, p in enumerate(P): X[i, :len(p[1])] = p[1]; M[i, :len(p[1])] = 1
    w = np.ones(len(P)) if w is None else w; b = np.zeros(k); I = np.arange(len(P))
    for _ in range(12):
        g = np.zeros(k); Hs = np.eye(k)*1e-6; m = M.copy(); eta = X @ b
        for s in range(3):
            e = np.where(m > 0, np.exp(eta - eta.max(1, keepdims=True)), 0); p = e/e.sum(1, keepdims=True)
            mu = np.einsum('ij,ijk->ik', p, X); g += (w[:, None]*(X[I, O[:, s]] - mu)).sum(0)
            Hs += np.einsum('i,ij,ijk,ijl->kl', w, p, X, X) - np.einsum('i,ik,il->kl', w, mu, mu); m[I, O[:, s]] = 0
        st = np.linalg.solve(Hs, g); b += st
        if abs(st).max() < 1e-6: break
    return b
def report(name, P):
    b = fit(P); rng = np.random.default_rng(1); D = [p[0] for p in P]; u = {d: i for i, d in enumerate(sorted(set(D)))}; ix = np.array([u[d] for d in D])
    bs = np.array([fit(P, np.bincount(rng.integers(0, len(u), len(u)), minlength=len(u))[ix].astype(float)) for _ in range(B)])
    lo, hi = np.percentile(bs, [2.5, 97.5], axis=0); print(f'\n[{name}] 場 {len(P)}  斜率 {b[0]:.3f}')
    for i, g in enumerate(G): print(f'  {g:14s} {b[i+1]:+.3f} [{lo[i+1]:+.3f},{hi[i+1]:+.3f}]')
    return b
bm = report('對模型分', build('model')); report('對市場賠率（診斷）', build('market'))
# 人話版：實際入位率對「同名次、同場大細」平均入位率
exp = collections.defaultdict(list)
for r in races:
    n = min(14, len(r['H']))
    for x in r['H']: exp[(min(x[6], 13), n)].append((x[1] or 99) <= 3)
exp = {k: np.mean(v) for k, v in exp.items()}
for label, sel in (('全部', lambda x: True), ('模型頭三', lambda x: x[6] < 3)):
    print('\n', label, '組別 匹次 實際入位 預期（同名次平均） 差 狀態分均')
    for gi in [None]+list(range(K)):
        a = [((x[1] or 99) <= 3, exp[(min(x[6], 13), min(14, len(r['H'])))], x[5] or 60) for r in races for x in r['H'] if x[2] == gi and sel(x)]
        if a: a = np.array(a, float); print(f"  {'同跑道' if gi is None else G[gi]:14s} {len(a):6d} {a[:,0].mean():.3f} {a[:,1].mean():.3f} {(a[:,0]-a[:,1]).mean()*100:+.1f}pp {a[:,2].mean():.1f}")
z = [((x[1] or 99) <= 3, exp[(min(x[6], 13), min(14, len(r['H'])))]) for r in races for x in r['H'] if x[2] == 0 and x[3]]
if z: z = np.array(z, float); print('草←泥近績好＋近6仗零草地', len(z), z.mean(0))
