#!/usr/bin/env python3
"""Conservative dev-only wrapper: never open Logic outside the chosen date range."""
import csv, math, os, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
import au_dump_engine_leaves as dump
import au_archive_calibrator as cal
meetings = dump._corpus_meeting_dirs(cal.ARCHIVE_ROOT)
dates = sorted({cal.detect_meeting_date(p) for p in meetings if list(p.glob('Race_*_Logic.json'))})
# Leave an additional 14-day buffer: meeting inventory is not the canonical
# result-matched race inventory, so this is a conservative dev subset only.
from datetime import date, timedelta
cut = (date.fromisoformat(dates[-math.ceil(len(dates)*.15)-1]) - timedelta(days=14)).isoformat()
selected = [p for p in meetings if '2026-08-05' <= cal.detect_meeting_date(p) <= cut]
if os.environ.get('AU_PACE_LIMIT'):
    selected = selected[:int(os.environ['AU_PACE_LIMIT'])]
original = cal.HISTORICAL_RESULTS_CSV
with tempfile.TemporaryDirectory(prefix='au-pace-dev-') as tmp:
    filtered = Path(tmp) / 'results.csv'
    with original.open(encoding='utf-8-sig', newline='') as src, filtered.open('w', encoding='utf-8', newline='') as dst:
        reader = csv.DictReader(src); writer = csv.DictWriter(dst, fieldnames=reader.fieldnames); writer.writeheader()
        for row in reader:
            if '2026-08-05' <= row.get('Date', '') <= cut:
                writer.writerow(row)
    cal.HISTORICAL_RESULTS_CSV = filtered
    dump._corpus_meeting_dirs = lambda root: selected
    print('conservative dev through', cut, 'meetings', len(selected), flush=True)
    dump.main()
