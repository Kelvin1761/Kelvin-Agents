"""Build only the registered development baseline, using official snapshot selection."""
import json
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/shared_racing/scripts'))
import model_probability as M
import au_logloss_ruler as R

START, END = '2026-11-18', '2026-12-14'

def build(root):
    core = M._core()
    stats = Counter()
    races = []
    for meeting in M.meeting_list('au', Path(root)):
        day = meeting.name[:10]
        if not START <= day <= END:
            continue
        got, source = M.collect_meeting('au', meeting, core)
        stats[source] += 1
        races.extend(got)
    elig = R.eligible(races)
    days = sorted({r['date'] for r in elig})
    return {'races': elig}, {'meetings_by_source': dict(stats), 'paired_races': len(races),
        'paired_runners': sum(len(r['rows']) for r in races), 'eligible_races': len(elig),
        'eligible_runners': sum(len(r['rows']) for r in elig), 'eligible_days': len(days),
        'ruler_warmup_days': R.WARMUP_DAYS, 'scored_days': days[R.WARMUP_DAYS:],
        'scored_races': sum(r['date'] in set(days[R.WARMUP_DAYS:]) for r in elig),
        'scored_runners': sum(len(r['rows']) for r in elig if r['date'] in set(days[R.WARMUP_DAYS:]))}

if __name__ == '__main__':
    base, info = build(sys.argv[1])
    Path(sys.argv[2]).write_text(json.dumps(base, ensure_ascii=False, default=list), encoding='utf-8')
    print(json.dumps(info, ensure_ascii=False, indent=2))
