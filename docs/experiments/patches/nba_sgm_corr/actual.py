"""EXP-20261222-16 A：兩腳實際一齊中倍數。只讀 2026-11-01..12-07。"""
import collections, glob, itertools, json, math, os, sys
import numpy as np
L = os.path.expanduser('~/WongChoiData/NBA_Market_Eval/ledger/'); T = {'pts': 'PTS', 'reb': 'REB', 'ast': 'AST', 'fg3m': '3PM'}
rows = []
for f in sorted(glob.glob(L+'2026-1[12]-*.jsonl')):
    day = os.path.basename(f)[:10]
    if day > '2026-12-07': break
    mo, act, team = {}, {}, {}
    for line in open(f):
        if '"row_type": "model_obs"' in line and '"snapshot_role": "production"' in line:
            r = json.loads(line)
            if r.get('post_tip') or r.get('late_write') or not r.get('price_at_model') or r.get('p_final') is None or r['market'] not in T: continue
            k = (r['game_tag'], r['player'], r['market'], float(r['line']))
            if r.get('team'): team[k[:2]] = r['team']
            if k not in mo or r['recorded_at'] < mo[k]['recorded_at']: mo[k] = r
        elif '"row_type": "settlement"' in line:
            r = json.loads(line)
            if r.get('actual') is not None and r.get('outcome') in ('hit', 'miss'): act[(r['game_tag'], r['player'], r['market'])] = float(r['actual'])
        elif '"row_type": "sgm_obs"' in line:
            for x in json.loads(line).get('legs') or []:
                if x.get('team'): team.setdefault((json.loads(line)['game_tag'], x['player']), x['team'])
    best = {}
    for k, r in mo.items():
        if k[:3] not in act or not 1.2 <= r['price_at_model'] <= 3: continue
        if k[:3] not in best or abs(r['p_final']-.6) < abs(best[k[:3]][1]['p_final']-.6): best[k[:3]] = (k, r)
    for (k, r) in best.values(): rows.append(dict(day=day, g=k[0], pl=k[1], m=T[k[2]], team=team.get(k[:2]), p=r['p_final'], o=r['price_at_model'], y=float(act[k[:3]] >= k[3])))
print('腿', len(rows), '冇隊名', sum(r['team'] is None for r in rows))
if __name__ == '__main__' and '--save' in sys.argv: json.dump(rows, open(sys.argv[-1], 'w'))
