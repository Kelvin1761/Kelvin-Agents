#!/usr/bin/env python3
"""Dev-only descriptive reconstruction; refuse other dates, verify baseline fidelity."""
import collections
import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
from au_racing_engine import data_prep, full_time_speed as fts, sb_full_time as s2, speed

BASE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-colab-dev')
AU = BASE / 'pack/corpus/au_dev_racing'
with gzip.open(AU / 'AU_SB_FullTime_Events.json.gz', 'rt') as f:
    events = json.load(f)['events']
event_map = collections.defaultdict(list)
for event in events:
    for row in event['rows']:
        event_map[(tuple(event['key']), row['horse'])].append(row)
with open(BASE / 'job/au_dev_replay_rerun.json') as f:
    races = json.load(f)['races']
assert len(races) == 4213 and all('2026-08-05' <= r['date'] <= '2026-11-23' for r in races)
c = collections.Counter()
for i, race in enumerate(races):
    day, number = race['date'], race['race']
    folder = AU / race['meeting']
    fg = list(folder.glob(f'* Race {number} Formguide.md'))
    logic_path = folder / f'Race_{number}_Logic.json'
    c['races'] += 1
    if len(fg) != 1 or not logic_path.exists():
        c['missing_files'] += 1
        continue
    text = fg[0].read_text(encoding='utf-8', errors='replace')
    logic = json.loads(logic_path.read_text())
    horses = logic.get('horses', {})
    parsed = data_prep._parse_formguide_pf_metrics(logic_path, formguide_text=text, target_date=day)
    blocks = s2.formguide_blocks(text)
    block_count = collections.Counter(name for name, _ in blocks)
    bodies = dict(blocks)
    base_field, cand_field, overlap_by_no = {}, {}, {}
    for n, h in horses.items():
        name = fts.norm(h.get('horse_name'))
        entry = parsed.get(str(n), ((h.get('_data') or {}).get('pf_metrics') or {}))
        runs = [r for r in entry.get('pf_runs', []) if r.get('run_kind') != 'trial']
        source = (entry.get('pf_aggregates') or {}).get('source', '')
        validkeys = []
        if block_count[name] == 1:
            validkeys = [k for k in s2.block_runs(bodies[name], day) if len(event_map[(k, name)]) == 1][:6]
        elif block_count[name] > 1:
            c['ambiguous_names'] += 1
        # Match PF tokens to uniquely identified formguide event lines; never infer by date alone.
        by_date = collections.defaultdict(list)
        if block_count[name] == 1:
            for line in bodies[name].splitlines():
                m = fts.RUN.match(line)
                if m and data_prep._PF_TOKEN_RE.search(line) and not s2.TRIAL_RE.search(line) and 'ResultStatus:NON_STANDARD' not in line:
                    key = (fts.normalize_venue_name(m[1]), m[3], int(m[2]), int(m[4]))
                    if key[1] < day:
                        by_date[key[1]].append(key)
        modified = []
        overlaps = 0
        for run in runs:
            item = dict(run)
            if speed.run_values(run, source)[0] is not None:
                c['eligible_runs'] += 1
                keys = by_date.get(run.get('run_date'), [])
                if len(keys) == 1 and keys[0] in validkeys:
                    overlaps += 1
                    c['overlap_runs'] += 1
                    # preserve own eligibility, replace only this margin contribution
                    item['margin'] = 0.0
                elif len(keys) > 1:
                    c['ambiguous_run_dates'] += 1
            modified.append(item)
        base_field[str(n)] = speed.horse_speed(runs, source)
        cand_field[str(n)] = speed.horse_speed(modified, source)
        overlap_by_no[str(n)] = overlaps
    bs, cs = speed.field_scores(base_field), speed.field_scores(cand_field)
    for row in race['rows']:
        n = str(row['n'])
        c['rows'] += 1
        if n not in bs:
            c['missing_horse'] += 1
            continue
        diff = abs(bs[n].score - float(row['pf_original']))
        c['baseline_gt_001'] += diff > .01
        c['baseline_gt_1'] += diff > 1
        c['overlap_horses'] += overlap_by_no[n] > 0
        c['affected_pf_001'] += abs(bs[n].score - cs[n].score) > .01
        c['affected_pf_000001'] += abs(bs[n].score - cs[n].score) > .000001
    if (i + 1) % 250 == 0:
        print(i + 1, dict(c), flush=True)
print(json.dumps(dict(c), ensure_ascii=False, indent=2))
