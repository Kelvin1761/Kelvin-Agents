"""NBA 大細盤三條線體檢（只讀；探索性）。逐日取當晚 21:00 production 封存快照＋已核實賽果。"""
import collections, datetime as dt, itertools, json, math, os, sys
from pathlib import Path
from types import SimpleNamespace
import numpy as np
R = Path(__file__).resolve().parents[4]; sys.path.insert(0, str(R/'.agents/skills/nba')); sys.path.insert(0, str(R/'.agents/scripts'))
from nba_daily_auto import nba_ou_sgm as S
from nba_engine import featured as F
from nba_engine.featured_strategy_shadow import signed_buffer
from nba_engine.legs import MARKET
W = Path.home()/'WongChoiData'; rng = np.random.default_rng(20261222); rows = []; games = {}; quotes = []
stat = {v: k for k, v in MARKET.items()}; skip = collections.Counter()
for led in sorted((W/'NBA_Market_Eval/ledger').glob('2026-*.jsonl')):
    day = led.stem; act = {}
    for l in open(led):
        if '"settlement"' in l and '"sgm_value' not in l:
            r = json.loads(l)
            if r['row_type'] == 'settlement' and r['outcome'] in ('hit', 'miss') and isinstance(r.get('actual'), (int, float)): act[(r['game_tag'], r['player'], r['market'])] = r['actual']
        elif '"sgm_price_obs"' in l:
            r = json.loads(l)
            if r.get('status') == 'ok' and r.get('product_of_leg_prices') and not r['post_tip']: quotes.append((r['legs'], r['sportsbet_sgm_price']/r['product_of_leg_prices']))
    snaps = []
    for m in (W/'Wong Choi NBA Analysis'/f'{day} NBA Analysis/_prediction_snapshots').glob('*/manifest.json'):
        j = json.loads(m.read_text())
        if j.get('snapshot_role') == 'production': snaps.append((j['created_at'], m.parent, j))
    if not snaps or not act: skip['冇快照' if not snaps else '冇賽果'] += 1; continue
    _, d, j = min(snaps, key=lambda x: x[0])
    for tag in j.get('game_tags') or []:
        try: side = json.loads((d/f'Game_{tag}_Full_Analysis.md.market_legs.json').read_text()); odds = json.loads((d/f'Sportsbet_Odds_{tag}.json').read_text())
        except OSError: skip['缺檔'] += 1; continue
        legs = side['legs']; model = [SimpleNamespace(player=x['player'], stat=stat.get(x['market']), line=x['line'], team=x.get('team'), p_final=x.get('p_final'), availability=x.get('availability')) for x in legs if x['market'] in stat]
        for c in F.candidates(odds, model):
            a = act.get((tag, c['player'], c['market']))
            if a is None: skip['腿冇賽果'] += 1; continue
            c.update(day=day, tag=tag, y=int(a > c['ou_line'] if c['side'] == 'over' else a < c['ou_line']), buf=signed_buffer(c, legs), actual=a); rows.append(c)
        games[(day, tag)] = (odds, side)
print('日', len({r['day'] for r in rows}), rows[0]['day'], rows[-1]['day'], '場', len({(r['day'], r['tag']) for r in rows}), '線', len(rows)//2, dict(skip))
def boot(day, num, den=None, B=4000):
    u, ix = np.unique(day, return_inverse=True); den = np.ones(len(num)) if den is None else den
    a, b = np.bincount(ix, num), np.bincount(ix, den); i = rng.integers(0, len(u), (B, len(u))); q = a[i].sum(1)/np.maximum(b[i].sum(1), 1e-9)
    return f'{np.sum(num)/np.sum(den):+.3f} [{np.percentile(q,2.5):+.3f},{np.percentile(q,97.5):+.3f}]'
def show(name, rs):
    if len(rs) < 15: return print(f'  {name:26s} n={len(rs)} 太少')
    d = np.array([r['day'] for r in rs]); y = np.array([r['y'] for r in rs], float); g = lambda k: np.array([r[k] for r in rs], float)
    print(f"  {name:26s} n={len(rs):5d} 模型 {g('p_model').mean():.3f} 市場 {g('p_fair').mean():.3f} 實際 {y.mean():.3f}｜實際−模型 {boot(d, y-g('p_model'))}｜ROI {boot(d, y*g('price')-1)}")
print('\n[1] 模型揀嗰邊（每條線取 edge>0 嗰邊），按 edge')
pos = [r for r in rows if r['edge'] > 0]
for a, b in ((0, .02), (.02, .05), (.05, .08), (.08, .12), (.12, 1)): show(f'edge {a:.2f}–{b:.2f}', [r for r in pos if a <= r['edge'] < b])
print('\n[2] edge≥5pp、價≤3，按邊／項目'); e5 = [r for r in pos if r['edge'] >= .05 and r['price'] <= 3]
for s in ('over', 'under'): show(s, [r for r in e5 if r['side'] == s])
for m in ('pts', 'reb', 'ast', 'fg3m'): show(m, [r for r in e5 if r['market'] == m])
print('\n[3] 帶方向緩衝'); bf = [r for r in rows if r['buf'] is not None]
for a, b in ((-9, 0), (0, .5), (.5, 1), (1, 2), (2, 4), (4, 99)): show(f'緩衝 {a}–{b}', [r for r in bf if a <= r['buf'] < b])
print('\n[4] 緩衝≥0.5 × edge'); 
for a, b in ((-1, 0), (0, .05), (.05, 1)): show(f'緩衝≥0.5 edge {a}–{b}', [r for r in bf if r['buf'] >= .5 and a <= r['edge'] < b])
for s in ('over', 'under'): show(f'緩衝≥0.5 {s}', [r for r in bf if r['buf'] >= .5 and r['side'] == s])
print('\n[5] 模型喺市場之上有冇資訊：logit P(大) = a + b·市場 + c·(模型−市場)')
ov = [r for r in rows if r['side'] == 'over']; L = lambda p: np.log(np.clip(p, .01, .99)/(1-np.clip(p, .01, .99)))
pm, pf, y = (np.array([r[k] for r in ov], float) for k in ('p_model', 'p_fair', 'y')); d = np.array([r['day'] for r in ov]); X = np.c_[np.ones(len(ov)), L(pf), L(pm)-L(pf)]
def logit(X, y, w):
    b = np.zeros(X.shape[1])
    for _ in range(12): p = 1/(1+np.exp(-X@b)); H = (X*(w*p*(1-p))[:, None]).T@X; b += np.linalg.solve(H, X.T@(w*(y-p)))
    return b
u, ix = np.unique(d, return_inverse=True); b0 = logit(X, y, np.ones(len(y))); bs = np.array([logit(X, y, np.bincount(rng.integers(0, len(u), len(u)), minlength=len(u))[ix].astype(float)) for _ in range(400)])
for k, n in enumerate(('a', 'b 市場', 'c 模型')): print(f'  {n}: {b0[k]:+.3f} [{np.percentile(bs[:,k],2.5):+.3f},{np.percentile(bs[:,k],97.5):+.3f}]')
ll = lambda p: -(y*np.log(p)+(1-y)*np.log(1-p)); print('  log-loss 市場−模型（正 = 模型好）', boot(d, ll(np.clip(pf, .01, .99))-ll(np.clip(pm, .01, .99))))
print('\n[6] 同場兩腿殘差相關（已揀方向：緩衝≥0.5）'); acc = collections.defaultdict(list); by = collections.defaultdict(list)
for r in bf:
    if r['buf'] >= .5: by[(r['day'], r['tag'])].append(r)
for (dy, _), rs in by.items():
    for a, b in itertools.combinations(rs, 2):
        if a['player'] == b['player']: continue
        z = (a['y']-a['p_model'])*(b['y']-b['p_model'])/math.sqrt(a['p_model']*(1-a['p_model'])*b['p_model']*(1-b['p_model']))
        for k in ('全部', '同隊' if a['team'] == b['team'] else '對家', f"{'同隊' if a['team']==b['team'] else '對家'}・{'同向' if a['side']==b['side'] else '一大一細'}"): acc[k].append((dy, z))
for k, v in sorted(acc.items()): print(f'  {k}: n={len(v)} ρ={boot(np.array([x[0] for x in v]), np.array([x[1] for x in v]))}')
q3 = [q for n, q in quotes if n == 3]; print('\n[7] Sportsbet SGM 報價 ÷ 單腳乘積：2腳', np.round(np.median([q for n, q in quotes if n == 2]), 3), '3腳中位', np.round(np.median(q3), 3), 'n', len(q3), '四分位', np.round(np.percentile(q3, [25, 75]), 3))
hair = float(np.median(q3)); print(f'\n[8] 兩條 SGM 規則回放（報價 = 乘積 × {hair:.3f}，近似，冇真報價）')
yy = {(r['day'], r['tag'], r['player'], r['market'], r['ou_line'], r['side']): r['y'] for r in rows}
for arm in S.ARMS:
    out = []; cnt = collections.Counter()
    for dy in sorted({k[0] for k in games}):
        items = []
        for (d0, tag), (odds, side) in games.items():
            if d0 != dy: continue
            lg = S.legs_for_arm(odds, side, arm); cnt['場'] += 1; cnt['有≥3腿場'] += len({x['player'] for x in lg}) >= 3
            items += [{'game_tag': tag, 'legs': g, 'price': math.prod(x['price'] for x in g)*hair} for g in S.ranked_groups(lg, arm)]
        for t in S.select_quoted(items, arm):
            ys = [yy.get((dy, t['game_tag'], x['player'], x['market'], x['ou_line'], x['side'])) for x in t['legs']]
            if None in ys: cnt['作廢／缺賽果'] += 1; continue
            m = 3-sum(ys); out.append((dy, t['price'], t['p_win'], t['p_one_miss'], int(m == 0), int(m == 1), t['ev_return'], np.mean([x['side'] == 'under' for x in t['legs']]), sum(ys)/3, np.mean([x['p_model'] for x in t['legs']]), np.mean([x['p_fair'] for x in t['legs']])))
    if not out: print(arm, '冇單', dict(cnt)); continue
    A = np.array([o[1:] for o in out], float); d = np.array([o[0] for o in out]); pnl = A[:, 3]*A[:, 0]+A[:, 4]*S.REFUND-1; cash = A[:, 3]*A[:, 0]-1
    print(f"  {arm} 單 {len(out)}（{len(set(d))} 日）{dict(cnt)}\n    均價 {A[:,0].mean():.2f}｜全中 預計 {A[:,1].mean():.3f} 實際 {A[:,3].mean():.3f}｜差一腳 預計 {A[:,2].mean():.3f} 實際 {A[:,4].mean():.3f}｜單腿 模型 {A[:,8].mean():.3f} 市場 {A[:,9].mean():.3f} 實際 {A[:,7].mean():.3f}｜細 {A[:,6].mean():.0%}\n    預計 EV（計退款）{A[:,5].mean():+.3f}｜ROI 計退款 {boot(d, pnl)}｜唔計退款 {boot(d, cash)}")
