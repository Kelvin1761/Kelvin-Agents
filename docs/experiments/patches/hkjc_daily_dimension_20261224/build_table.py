"""EXP-20261224-01 砌輸入表（本機）：build_table.py <x_base.jsonl 混合分回放> <features.csv.gz> <輸出資料夾>
全部出賽馬都留低：場內平均同馬匹數用賽前全場計；未完成嘅馬 y 留空，只唔計分。冇馬名、冇今仗賠率、冇上仗賠率欄。"""
import hashlib, json, sys
from pathlib import Path
import numpy as np, pandas as pd
src, feat, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
rows = []; rid = 0
for x in map(json.loads, open(src, encoding='utf-8')):
    if 'horses' not in x: continue
    rid += 1                                    # 特徵檔 race = 四季流水號
    if '2021-09-01' <= x['date'] <= '2024-07-31':
        rows += [dict(date=x['date'], unit=rid, n=h['n'], pos=h['pos'] or np.nan, raw=h['raw']) for h in x['horses']]
d = pd.DataFrame(rows)
f = pd.read_csv(feat).rename(columns=dict(race='unit', pos='fpos', date='fdate')).drop(columns='raw')
m = d.merge(f, on=['unit', 'n'], how='left', validate='1:1')
assert m.fdate.notna().all() and (m.date == m.fdate).all() and (m.pos.fillna(-1) == m.fpos.where(m.fpos < 99).fillna(-1)).all()
g = m.groupby('unit'); size = g.n.transform('size')
m['y'] = np.where(m.pos.notna(), (m.pos <= 3).astype(float), np.nan)
m['b1'] = m.raw - g.raw.transform('mean'); m['b2'] = np.log(3 / (size.clip(lower=4) - 3))
m = m[g.y.transform('sum') >= 3]
m = m[['date', 'unit', 'y', 'b1', 'b2'] + [c for c in m if c.startswith(('m_', 'x_', 'f_')) and c not in ('fpos', 'fdate') and '_odds' not in c]].round(5)
out.mkdir(parents=True, exist_ok=True)
for i in range(-(-len(m) // 7000)): m.iloc[i * 7000:(i + 1) * 7000].to_csv(out / f'hkjc.{i}.csv.gz', index=False)
print(len(m), '匹', m.unit.nunique(), '場', m.y.isna().sum(), '匹未完成')
print(json.dumps({p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.glob('hkjc.*.csv.gz'))}))
