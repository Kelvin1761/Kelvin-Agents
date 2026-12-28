"""接新模型機率（EXP-20261224-47 final.pkl 嘅 2026-27 預測）。用法：join.py <pred27.npz> <player_box_2027.parquet> <out.csv> <in.csv…>"""
import sys, unicodedata
from collections import Counter, defaultdict
from datetime import date, timedelta
import numpy as np, pandas as pd
def key(n):
    n = unicodedata.normalize('NFKD', str(n)).encode('ascii', 'ignore').decode().lower()
    return ''.join(x for x in ''.join(c for c in n if c.isalpha() or c == ' ').split() if x not in ('jr','sr','ii','iii','iv'))
z = np.load(sys.argv[1]); Z = {s: z[s] for s in ('PTS','REB','AST','FG3M')}
idx = {(d, int(p)): i for i, (d, p) in enumerate(zip(z['date'], z['player_id']))}
b = pd.read_parquet(sys.argv[2], columns=['game_date','athlete_id','athlete_display_name']); b = b[b.game_date.astype(str) < '2026-12-01']
who = defaultdict(set)
for d, a, n in zip(b.game_date.astype(str), b.athlete_id, b.athlete_display_name): who[d, key(n)].add(int(a))
d = pd.concat([pd.read_csv(f, dtype=str, keep_default_na=False) for f in sys.argv[4:]], ignore_index=True)
assert d.date.max() < '2026-12-01'
P, R, c = [], [], Counter()
for r in d.itertuples():
    why, p = r.why, ''
    if not why and r.outcome in ('', 'bad'): why = 'no_verified_settlement'
    if not why:
        us = str(date.fromisoformat(r.date) - timedelta(1)); a = who.get((us, key(r.player)), set())
        i = idx.get((us, next(iter(a)))) if len(a) == 1 else None
        if i is None: why = 'dnp_no_new' if r.outcome == 'void' else 'new_model_no_player'
        else: p = float(Z[r.stat][i][int(float(r.line)):].sum())
    c[why or 'ok', r.outcome] += 1; P.append(p); R.append(why)
d['p_new'], d['exclude_reason'] = P, R
e = d[(d.date >= '2026-11-05')]; e.to_csv(sys.argv[3], index=False)
print(len(e), dict(c))
