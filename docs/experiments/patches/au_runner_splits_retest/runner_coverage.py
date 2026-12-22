"""Conservative capture screening and name-only *upper bound* on runner coverage."""
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from coverage_precheck import FIRST_SOURCE, END, classify, mobile, REPO
sys.path.insert(0, str(REPO / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
from au_sectional_split_quality import segments
from au_sectional_sentinel import tail_placeholder

def norm(s):
    return re.sub(r'[^a-z0-9]', '', (s or '').lower())

def audit(root, base):
    by_name = defaultdict(list)
    c = Counter()
    day = FIRST_SOURCE
    while day <= END:
        for page in mobile.load_day(day.isoformat(), Path(root)):
            if page.get('day') != day.isoformat():
                c['misplaced_pages'] += 1
                continue
            c['pages'] += 1
            for horse in page.get('runners', []):
                name = norm(horse.get('name'))
                if not name:
                    continue
                for run in horse.get('runs', []):
                    try:
                        history = date.fromisoformat(run['date'])
                    except (KeyError, TypeError, ValueError):
                        c['invalid_history'] += 1
                        continue
                    if history >= day:
                        c['history_not_before_source_page_event'] += 1
                        continue
                    by_name[name].append((day, page.get('fetched_at'), run))
        day += timedelta(days=1)
    for race in base['races']:
        target = date.fromisoformat(race['date'])
        names = Counter(norm(row.get('name')) for row in race['rows'])
        for row in race['rows']:
            c['target_runners'] += 1
            name = norm(row.get('name'))
            if not name or names[name] != 1:
                c['target_ambiguous_name'] += 1
                continue
            has = set()
            for source_day, fetched, run in by_name[name]:
                status = classify({'date': source_day.isoformat()}, {'fetched_at': fetched}, target)
                c['reference_' + status] += 1
                if status != 'eligible_run_upper_bound':
                    continue
                # Source history and capture both precede target. Identity is name-only.
                v = segments(run)
                if all(x in v for x in ('400m', '200m', 'Fnsh')) and not tail_placeholder(run):
                    has.add('tail600')
                if 'Fnsh' in v:
                    has.add('last200')
                # Mobile parser explicitly says the starting section is never recorded.
            for k in has:
                c['runner_upper_' + k] += 1
    return dict(sorted(c.items()))

if __name__ == '__main__':
    print(json.dumps(audit(sys.argv[1], json.loads(Path(sys.argv[2]).read_text())), indent=2))
