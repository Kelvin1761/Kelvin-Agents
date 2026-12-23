"""由 au-tabicl v3 砌上載檔：剔走 sp 同馬名。用法：make.py <full_v3> <輸出>"""
import sys
from pathlib import Path
import pandas as pd
src, out = Path(sys.argv[1]), Path(sys.argv[2])
f = pd.read_csv(src / 'features.csv.gz').drop(columns='horse'); l = pd.read_csv(src / 'labels.csv.gz', usecols=['race_id', 'horse_no', 'finish_pos'])
d = f.merge(l, on=['race_id', 'horse_no'], how='left', validate='one_to_one').sort_values(['date', 'race_id', 'horse_no']); k = (len(d) + 2) // 3
for i in range(3): d.iloc[i * k:(i + 1) * k].to_csv(out / f'au_rows_{i}.csv', index=False)
print(len(d), d.race_id.nunique(), d.date.min(), d.date.max(), '有名次', int(d.finish_pos.notna().sum()))
