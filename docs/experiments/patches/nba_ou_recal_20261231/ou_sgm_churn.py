"""大細 SGM：真班封存入面將 p_final 換做 p_official，合資格腳同三腳組變幾多。唔讀賽果。"""
import copy, glob, json, math, os, sys
sys.path.insert(0, os.path.expanduser('~/wongchoi-scheduler/.agents/skills/nba')); sys.path.insert(0, os.path.expanduser('~/wongchoi-scheduler/.agents/skills'))
from nba_daily_auto import nba_ou_sgm as S
from nba_engine.slips.joint import outcomes
R = os.path.expanduser('~/WongChoiData/Wong Choi NBA Analysis'); K = lambda x: (x['player'], x['market'], x['ou_line'], x['side'])
tot = {}
for d in ('2026-12-28', '2026-12-29', '2026-12-30', '2026-12-31', '2027-01-01'):
    c = [s for s in sorted(glob.glob(f'{R}/{d} NBA Analysis/_prediction_snapshots/*-21*')) if json.load(open(s + '/manifest.json')).get('snapshot_role') == 'production']
    if not c: print(d, '冇'); continue
    s = c[0]; n = dict(場=0, 有新底腿=0, 腿=0, 舊腳=0, 新腳=0, 同腳=0, 舊大=0, 新大=0, 舊組=0, 新組=0, 同組=0, 出單舊=0, 出單新=0, 反邊=0)
    for f in glob.glob(s + '/*.market_legs.json'):
        t = os.path.basename(f)[5:].split('_Full')[0]; o = f'{s}/Sportsbet_Odds_{t}.json'
        if not os.path.exists(o): continue
        odds, a = json.load(open(o)), json.load(open(f)); b = copy.deepcopy(a); n['場'] += 1
        for r in b.get('legs') or []:
            n['腿'] += 1
            if isinstance(r.get('p_official'), (int, float)): n['有新底腿'] += r['p_official'] != r['p_final']; r['p_final'] = r['p_official']
        z = [S.legs_for_arm(odds, x, S.BUFFER) for x in (a, b)]; A, B = [{K(x) for x in q} for q in z]
        n['舊腳'] += len(A); n['新腳'] += len(B); n['同腳'] += len(A & B); n['舊大'] += sum(k[3] == 'over' for k in A); n['新大'] += sum(k[3] == 'over' for k in B)
        n['反邊'] += len({k[:3] for k in A} & {k[:3] for k in B if (*k[:3], 'over' if k[3] == 'under' else 'under') in A})
        g = [[q for q in S.ranked_groups(q, S.BUFFER)] for q in z]; G = [{frozenset(map(K, q)) for q in x} for x in g]
        n['舊組'] += len(G[0]); n['新組'] += len(G[1]); n['同組'] += len(G[0] & G[1])
        for i, w in enumerate(('出單舊', '出單新')): n[w] += sum(outcomes([x['p_model'] for x in q])[0] * math.prod(x['price'] for x in q) * .905 > 1 for q in g[i])
    print(d, n)
    for k, v in n.items(): tot[k] = tot.get(k, 0) + v
print('合計', tot)
