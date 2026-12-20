#!/usr/bin/env python3
"""Check formguide number/name alignment against dev replay runners only."""
import collections
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
from au_racing_engine import full_time_speed as fts, sb_full_time as s2
BASE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-colab-dev')
AU = BASE / 'pack/corpus/au_dev_racing'
races = json.loads((BASE / 'job/au_dev_replay_rerun.json').read_text())['races']
assert len(races) == 4213 and all('2026-08-05' <= r['date'] <= '2026-11-23' for r in races)
c = collections.Counter()
for race in races:
    paths = list((AU / race['meeting']).glob(f'* Race {race["race"]} Formguide.md'))
    if len(paths) != 1:
        c['missing_formguide'] += 1
        continue
    text = paths[0].read_text(encoding='utf-8', errors='replace')
    headers = collections.defaultdict(list)
    for h in s2.HEADER_RE.finditer(text):
        headers[str(int(h[1]))].append(fts.norm(h[2]))
    for row in race['rows']:
        names = headers[str(row['n'])]
        c['rows'] += 1
        if len(names) != 1:
            c['missing_or_duplicate_number'] += 1
        elif names[0] != fts.norm(row['name']):
            c['mismatched_name'] += 1
print(json.dumps(dict(c), indent=2))
