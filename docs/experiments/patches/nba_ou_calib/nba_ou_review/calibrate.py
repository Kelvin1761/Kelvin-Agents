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

L = lambda p: math.log(min(max(p, .01), .99)/(1-min(max(p, .01), .99)))
def fitw(rs):
    X = np.array([[1, L(r['p_fair']), L(r['p_model'])-L(r['p_fair'])] for r in rs]); y = np.array([r['y'] for r in rs], float); b = np.zeros(3)
    for _ in range(15): p = 1/(1+np.exp(-X@b)); b += np.linalg.solve((X*(p*(1-p))[:, None]).T@X+1e-6*np.eye(3), X.T@(y-p))
    return b
days = sorted({r['day'] for r in rows}); coef = {}
for i, dy in enumerate(days):
    if i >= 10: coef[dy] = fitw([r for r in rows if r['day'] < dy and r['side'] == 'over'])
test = sorted(coef); print('測試日', len(test), test[0], '首日係數', coef[test[0]].round(3), '末日', coef[test[-1]].round(3))
def cal(dy, side, pm, pf):
    a, b, c = coef[dy]; o, m = (pf, pm) if side == 'over' else (1-pf, 1-pm); p = 1/(1+math.exp(-(a+b*L(o)+c*(L(m)-L(o))))); return p if side == 'over' else 1-p
T = [r for r in rows if r['day'] in coef]
for r in T: r['pc'] = cal(r['day'], r['side'], r['p_model'], r['p_fair'])
ov = [r for r in T if r['side'] == 'over']; ll = lambda k: np.array([-math.log(r[k] if r['y'] else 1-r[k]) for r in ov]); d = np.array([r['day'] for r in ov])
print('逐線 log-loss 改善：校準對模型', boot(d, ll('p_model')-ll('pc')), '｜校準對市場', boot(d, ll('p_fair')-ll('pc')))
def card(rs, name, pk):
    d = np.array([r['day'] for r in rs]); g = lambda k: np.array([r[k] for r in rs], float)
    print(f"  {name} n={len(rs)} 預計 {g(pk).mean():.3f} 實際 {g('y').mean():.3f} 均價 {g('price').mean():.2f} 細 {np.mean([r['side']=='under' for r in rs]):.0%} ROI {boot(d, g('y')*g('price')-1)}")
def best(key, ok):
    m = {}
    for r in T:
        if ok(r) and (r['day'], r['tag']) not in m or ok(r) and key(r) > key(m[(r['day'], r['tag'])]): m[(r['day'], r['tag'])] = r
    return list(m.values())
print('\n精選')
v1 = best(lambda r: r['edge'], lambda r: r['edge'] >= .05 and r['price'] <= 3); card(v1, 'v1', 'p_model'); card([r for r in v1 if r['buf'] is not None and r['buf'] >= .5], 'v2 現行（近似）', 'p_model')
card(best(lambda r: r['pc']-r['p_fair'], lambda r: r['buf'] is not None and r['buf'] >= .5 and r['price'] <= 3 and r['pc']*r['price'] > 1), '校準版', 'pc')
card([r for r in T if r['pc']*r['price'] > 1 and r['price'] <= 3], '全部校準 EV>0 腿', 'pc')
yy = {(r['day'], r['tag'], r['player'], r['market'], r['ou_line'], r['side']): r['y'] for r in rows}
for hair in (.95, 1.0, 1.076):
    print(f'\nSGM 報價乘數 {hair}')
    for arm in S.ARMS:
        for mode in ('現行', '校準'):
            out = []
            for dy in test:
                items = []
                for (d0, tag), (odds, side) in games.items():
                    if d0 != dy: continue
                    if mode == '現行': lg = S.legs_for_arm(odds, side, arm)
                    else:
                        lg = S.legs_for_arm(odds, side, arm) if arm == S.BUFFER else [r for r in T if r['day'] == dy and r['tag'] == tag and r['price'] <= 3 and r['pc']*r['price'] > 1 and abs(r['ou_line'] % 1-.5) < 1e-9]
                        lg = [{**x, 'p_model': cal(dy, x['side'], x.get('p_model'), x['p_fair'])} for x in lg]
                    items += [{'game_tag': tag, 'legs': g, 'price': math.prod(x['price'] for x in g)*hair} for g in S.ranked_groups(lg, arm)]
                for t in S.select_quoted(items, arm):
                    ys = [yy.get((dy, t['game_tag'], x['player'], x['market'], x['ou_line'], x['side'])) for x in t['legs']]
                    if None not in ys: out.append((dy, t['price'], t['p_win'], sum(ys) == 3, sum(ys) == 2, np.mean([x['side'] == 'under' for x in t['legs']])))
            if len(out) < 5: print('  ', arm, mode, '單', len(out)); continue
            d = np.array([o[0] for o in out]); A = np.array([o[1:] for o in out], float); cash = A[:, 2]*A[:, 0]-1
            print(f"   {arm[11:]} {mode} 單 {len(out)}（{len(set(d))} 日）均價 {A[:,0].mean():.2f} 全中 預計 {A[:,1].mean():.3f} 實際 {A[:,2].mean():.3f} 細 {A[:,4].mean():.0%} ROI 計退款 {boot(d, cash+A[:,3]*S.REFUND)} 唔計 {boot(d, cash)}")
