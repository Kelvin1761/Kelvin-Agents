import csv, gzip, json, sys
from collections import defaultdict
from pathlib import Path

root = Path('/private/tmp/wc-claude-hkjc-front-resid')
sys.path.insert(0, str(root / '.agents/skills/hkjc_racing/hkjc_race_extractor/scripts'))
sys.path.insert(0, str(root / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from backfill_history import parse_sectional
from hkjc_racing_engine.pit_sections import ft_values, CLASS_CODE

arc = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive')
base = arc / 'scratch/hkjc-1213-fix-20261216/colab/results/base.jsonl'
table = json.loads((arc / 'scratch/hkjc-1213-fix-20261216/colab/work/data/pit_sections_dev.json').read_text())
races = {}
with base.open() as f:
    for line in f:
        x = json.loads(line)
        if 'horses' not in x: continue
        assert '2020-09-01' <= x['date'] <= '2024-07-31'
        races[(x['date'], int(x['race']))] = {int(h['n']): h.get('pos') for h in x['horses']}
venues = {}
with gzip.open(arc / 'scratch/hkjc-1213-fix-20261216/colab/work/data/pit_rows_dev.csv.gz', 'rt') as f:
    for row in csv.DictReader(f):
        venues[row['Date']] = 'HV' if '跑馬地' in row['Venue'] else 'ST'
paths = []
for y in range(2019, 2025):
    for p in (arc / f'hkjc-history/raw/sectional/{y}').glob('*.html.gz'):
        date = p.name[:10]
        if '2019-09-01' <= date <= '2024-07-31': paths.append(p)
paths.sort()
history = defaultdict(list)
matched = valid = invalid = mismatch = 0
prevdate = None
pending = []
for p in paths:
    date = p.name[:10]
    if date != prevdate:
        for code, run in pending: history[code].insert(0, run)
        pending = []
        prevdate = date
    with gzip.open(p, 'rt', encoding='utf-8', errors='ignore') as f: sec = parse_sectional(f.read())
    if not sec or not sec.get('race_no') or not sec.get('distance'): continue
    key = (date, sec['race_no'])
    cls = CLASS_CODE.get(str(sec.get('class') or ''), 'OT')
    if date not in venues: continue
    track = 'AWT' if sec['surface'] == '全天候' else venues[date]
    for h in sec['horses']:
        code = h.get('code'); no = h.get('horse_no'); secs = [x.get('time') for x in h['sections']]
        if not code or not str(no).isdigit(): continue
        if key in races and int(no) in races[key]:
            matched += 1
            finish = str(h.get('finish', '')).split()[0]
            if finish.isdigit() and races[key][int(no)] and int(finish) != int(races[key][int(no)]): mismatch += 1
            first, _ = ft_values(history[code], date, cls, table)
            valid += first is not None
        if len(secs) >= 3 and all(x is not None for x in secs):
            pending.append((code, {'date': date, 'track': track, 'dist': sec['distance'], 'cls': cls, 'secs': secs}))
        else: invalid += 1
denom = sum(map(len, races.values()))
print(json.dumps({'raw_files': len(paths), 'baseline_races': len(races), 'baseline_horses': denom, 'matched': matched, 'finish_mismatches': mismatch, 'first_v_available': valid, 'first_v_share_all_baseline': valid / denom, 'top_quartile_coverage': valid / denom / 4, 'invalid_historical_sections': invalid}, indent=2))
