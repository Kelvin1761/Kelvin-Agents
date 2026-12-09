#!/usr/bin/env python3
"""Dev-only saved-Logic diagnostic, not a replay or certified pre-bet snapshot."""
import json, sys
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
import au_archive_calibrator as a
import au_dump_engine_leaves as d
stats = Counter()
for meeting in d._corpus_meeting_dirs(a.ARCHIVE_ROOT):
    day = a.detect_meeting_date(meeting)
    if not '2026-08-05' <= day <= '2026-10-26':
        continue
    for path in meeting.glob('Race_*_Logic.json'):
        try: race = json.loads(path.read_text(encoding='utf8'))
        except (ValueError, OSError):
            stats['unreadable'] += 1; continue
        stats['races'] += 1
        for horse in race.get('horses', {}).values():
            if not isinstance(horse, dict): continue
            auto = horse.get('python_auto') or {}
            fs = auto.get('feature_scores') or {}
            if not fs: continue
            stats['runners_scored'] += 1
            for key in ('sectional_score', 'pace_figure_score'):
                state = (auto.get('feature_evidence_state') or {}).get(key) or 'unknown'
                stats[key + '_state_' + str(state)] += 1
                if fs.get(key) == 60: stats[key + '_score_60'] += 1
print(json.dumps(stats, sort_keys=True))
