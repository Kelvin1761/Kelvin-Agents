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

yy = {(r['day'], r['tag'], r['player'], r['market'], r['ou_line'], r['side']): r['y'] for r in rows}
KEYS = {'計退款 EV 最高（規則本身第一張）': lambda t: -t['ev_return'], '全中率最高': lambda t: -t['p_win']}
print('每晚一張 Bet Return（同一 v1 名單；日數少，只描述）')
for hair in (.905, 1.0, 1.076):
    for nm, key in KEYS.items():
        out = []
        for dy in sorted({k[0] for k in games}):
            items = []
            for (d0, tag), (odds, side) in games.items():
                if d0 == dy: items += [{'game_tag': tag, 'legs': g, 'price': math.prod(x['price'] for x in g)*hair} for g in S.ranked_groups(S.legs_for_arm(odds, side, S.BUFFER), S.BUFFER)]
            ts = sorted(S.select_quoted(items, S.BUFFER), key=key)
            for t in ts[:1]:
                ys = [yy.get((dy, t['game_tag'], x['player'], x['market'], x['ou_line'], x['side'])) for x in t['legs']]
                if None not in ys: out.append((dy, t['price'], t['p_win'], t['p_one_miss'], sum(ys) == 3, sum(ys) == 2))
        d = np.array([o[0] for o in out]); A = np.array([o[1:] for o in out], float); cash = A[:, 3]*A[:, 0]-1
        print(f"  ×{hair} {nm}: {len(out)} 晚 均價 {A[:,0].mean():.2f} 全中 預計 {A[:,1].mean():.3f} 實際 {A[:,3].mean():.3f}（{int(A[:,3].sum())} 張） 差一腳 預計 {A[:,2].mean():.3f} 實際 {A[:,4].mean():.3f} ROI 計退款 {boot(d, cash+A[:,4]*S.REFUND)} 唔計 {boot(d, cash)}")
