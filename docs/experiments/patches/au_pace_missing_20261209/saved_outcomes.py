#!/usr/bin/env python3
"""Descriptive outcomes for dev dates, saved feature evidence states only."""
import csv, json, sys, tempfile
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
import au_archive_calibrator as a
import au_dump_engine_leaves as d
stats = Counter()
with tempfile.TemporaryDirectory(prefix='au-pace-results-') as tmp:
    f = Path(tmp) / 'results.csv'
    with a.HISTORICAL_RESULTS_CSV.open(encoding='utf-8-sig', newline='') as src, f.open('w', newline='') as dst:
        reader = csv.DictReader(src); writer = csv.DictWriter(dst, fieldnames=reader.fieldnames); writer.writeheader()
        for row in reader:
            if '2026-08-05' <= row.get('Date', '') <= '2026-10-26': writer.writerow(row)
    results = a.load_historical_results(f)
for meeting in d._corpus_meeting_dirs(a.ARCHIVE_ROOT):
    day = a.detect_meeting_date(meeting)
    if not '2026-08-05' <= day <= '2026-10-26': continue
    for path in meeting.glob('Race_*_Logic.json'):
        try: race = json.loads(path.read_text(encoding='utf8'))
        except (ValueError, OSError): continue
        track = a.detect_meeting_track(meeting, race)
        no = a.parse_int((race.get('race_analysis') or {}).get('race_number')) or a.parse_int(path.stem.split('_')[1])
        rows = a.choose_track_rows(results.get((day, no), []), track)
        lookup = {a.normalize_horse_name(row['horse_slug']): row for row in rows}
        for horse in race.get('horses', {}).values():
            if not isinstance(horse, dict): continue
            auto = horse.get('python_auto') or {}; fs = auto.get('feature_scores') or {}
            row = lookup.get(a.normalize_horse_name(a.get_true_horse_name(horse)))
            if not row or not fs: continue
            stats['matched'] += 1
            for key in ('sectional_score', 'pace_figure_score'):
                state = (auto.get('feature_evidence_state') or {}).get(key) or 'unknown'
                cohort = key + '_' + state
                stats[cohort + '_n'] += 1
                stats[cohort + '_placed'] += int(int(row['pos']) <= 3)
print(json.dumps(stats, sort_keys=True))
