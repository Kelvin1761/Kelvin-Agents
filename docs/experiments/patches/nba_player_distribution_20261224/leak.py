"""洩漏測試：將 2025-12-05 當日及之後所有賽果數字亂改，嗰日或之前嘅特徵一個都唔准變。"""
import sys, runpy
from pathlib import Path
import numpy as np, pandas as pd
W, D, repo = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
real = pd.read_parquet
def fake(p, *a, **k):
    t = real(p, *a, **k); m = (t.game_date.astype(str) >= '2025-12-05') & (t.minutes.fillna(0) > 0)
    r = np.random.default_rng(1)
    for c in ['points', 'rebounds', 'assists', 'three_point_field_goals_made', 'field_goals_attempted', 'three_point_field_goals_attempted', 'free_throws_attempted',
              'field_goals_made', 'free_throws_made', 'offensive_rebounds', 'turnovers', 'fouls', 'minutes']:
        t.loc[m, c] = r.integers(1, 30, m.sum()).astype(float)
    t.loc[m, 'starter'] = r.random(m.sum()) < .5
    return t
pd.read_parquet = fake
sys.argv = ['build.py', D, repo, str(W / 'probe_leak'), '2026', '--limit', '45']
runpy.run_path(str(W / 'code/build.py'), run_name='x')
a, b = (pd.read_csv(W / q / 'feat.2026.csv').set_index(['game_id', 'player_id']) for q in ('probe', 'probe_leak'))
print('行數', len(a), len(b), '最後日', a.date.max(), '當日行', int((a.date == '2025-12-05').sum()))
print('唔同嘅欄', [c for c in a if not a[c].equals(b[c])])
