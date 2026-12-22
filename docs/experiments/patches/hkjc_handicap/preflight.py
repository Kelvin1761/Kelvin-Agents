#!/usr/bin/env python3
"""只核對研究文件和純 dev baseline 路徑；不讀賽果或計功效。"""
from pathlib import Path
import subprocess

root = Path(__file__).resolve().parents[4]
experiments = root / 'docs/experiments'
ids = ('20261115-15', '20261117-02', '20261010-07', '20261123-05',
       '20261111-14', '20261218-05', '20261218-06', '20261222-01')
for identifier in ids:
    hits = sorted(experiments.glob(f'EXP-{identifier}*.md'))
    print(f'EXP-{identifier}: ' + (', '.join(p.name for p in hits) if hits else '缺檔'))
base = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-guest-measure-20261209/base_dev.jsonl')
print('既有 dev baseline:', '存在' if base.is_file() else '缺檔', str(base))
print('本 worktree HEAD:', subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip())
print('功效及結果：未執行；先補齊指定研究並核實新假設、PIT 和功效輸入。')
