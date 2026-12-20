"""Read-only timing extraction from buffered scheduler command logs.

Only fixed stage names, times and counts are emitted; raw lines, command
arguments, URLs, paths and data are never printed. No network or subprocesses.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re

STAMP = re.compile(r'^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d))\]\s+(.*)$')
STAGES = (('fetch', 'fetch_live_snapshot.py'), ('generate', 'generate_static.py'),
          ('deploy', 'deploy.sh'))


def parse(lines):
    current, intervals, invalid = None, [], 0
    for line in lines:
        match = STAMP.match(line)
        if not match:
            continue
        try:
            at = datetime.fromisoformat(match.group(1).replace('Z', '+00:00'))
        except ValueError:
            invalid += 1
            continue
        body = match.group(2)
        if body.startswith('$ '):
            if current is not None:
                intervals.append({**current, 'first_output': None, 'observed_seconds': None,
                                  'state': 'no_timestamped_output'})
            stage = next((name for name, needle in STAGES if needle in body), None)
            current = {'stage': stage, 'start': at.isoformat()} if stage else None
        elif body.startswith('|') and current is not None:
            start = datetime.fromisoformat(current['start'])
            seconds = (at - start).total_seconds()
            if seconds < 0:
                intervals.append({**current, 'first_output': None, 'observed_seconds': None,
                                  'state': 'nonmonotonic'})
            else:
                intervals.append({**current, 'first_output': at.isoformat(),
                                  'observed_seconds': seconds, 'state': 'first_output'})
            current = None
    if current:
        intervals.append({**current, 'first_output': None, 'observed_seconds': None,
                          'state': 'no_timestamped_output'})
    return {'intervals': intervals, 'invalid_timestamps': invalid,
            'interpretation': 'command start to first logged output; may be buffered, not an instrumented internal stage',
            'lock_wait': 'not measurable without explicit wait/acquire timestamps'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', type=Path)
    args = parser.parse_args()
    with args.log.open(encoding='utf-8', errors='replace') as source:
        print(json.dumps(parse(source), indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
