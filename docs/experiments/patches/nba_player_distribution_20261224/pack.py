"""砌成 ≤20 個 CSV.gz（每個解壓後 <9.9MB）上載檔；由最新一季向後放，放唔落嘅最舊季唔要。pack.py <table> <out> [季…]"""
import gzip, io, sys
from pathlib import Path
import pandas as pd
T, OUT = Path(sys.argv[1]), Path(sys.argv[2]); OUT.mkdir(parents=True)                      # 一定要新資料夾，唔准混入舊檔
years = sorted((int(x) for x in sys.argv[3:]) if sys.argv[3:] else (int(p.name.split('.')[1]) for p in T.glob('feat.*.csv')), reverse=True)
CAP, parts, left = 9_900_000, [], 20
for y in years:
    f, l = pd.read_csv(T / f'feat.{y}.csv'), pd.read_csv(T / f'label.{y}.csv')
    w = l.pivot(index=['game_id', 'player_id'], columns='stat', values='y')[['MIN', 'PTS', 'REB', 'AST', 'FG3M']]
    if f.duplicated(['game_id', 'player_id']).any() or len(w) != len(f):
        raise ValueError('特徵同答案對唔齊')
    f = f.merge(w.reset_index(), on=['game_id', 'player_id'], how='left', validate='1:1')
    f['stat'] = 'MIN|PTS|REB|AST|FG3M'
    f['y'] = f[['MIN', 'PTS', 'REB', 'AST', 'FG3M']].astype(int).astype(str).agg('|'.join, axis=1)
    f = f.drop(columns=['MIN', 'PTS', 'REB', 'AST', 'FG3M'])
    exact = [c for c in f if c.startswith(('z_rate_s_', 'z_rate_k_')) or c == 'z_minutes_s']
    for c in f.select_dtypes('float'):
        f[c] = f[c].map(('%.5g' if c in exact else '%.3g').__mod__)
    text = f.to_csv(index=False)
    head, body = text.split('\n', 1)
    chunk, size, mine = [], len(head) + 1, []
    for row in body.splitlines():
        if size + len(row) + 1 > CAP:
            mine.append(chunk); chunk, size = [], len(head) + 1
        chunk.append(row); size += len(row) + 1
    mine.append(chunk)
    parts.append((y, head, mine))
    print(y, len(f), '行', len(text) // 1000, 'KB', flush=True)
# 尾嗰份細檔跨季夾埋：逐行順住排（新→舊），滿一個檔先開下一個
stream = [(y, r) for y, _, mine in parts for c in mine for r in c]
files, cur, size, head = [], [], len(parts[0][1]) + 1, parts[0][1]
assert all(p[1] == head for p in parts)
for y, r in stream:
    if size + len(r) + 1 > CAP:
        files.append(cur); cur, size = [], len(head) + 1
    cur.append((y, r)); size += len(r) + 1
files.append(cur)
if len(files) > 20:
    first_out = files[20][0][0]                                   # 未放得齊嗰季成季唔要
    files = [[(y, r) for y, r in c if y > first_out] for c in files[:20]]
    files = [c for c in files if c]
for i, c in enumerate(files):
    with gzip.GzipFile(OUT / f'nba.{i:02d}.csv.gz', 'wb', mtime=0) as g:
        g.write(('\n'.join([head, *(r for _, r in c)]) + '\n').encode())
print(len(files), '個檔', sum(map(len, files)), '行，最舊一季', min(y for c in files for y, _ in c))
