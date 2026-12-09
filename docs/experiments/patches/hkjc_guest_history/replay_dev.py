#!/usr/bin/env python3
"""EXP-20261209-01 dev-only meeting discovery; replay is not yet implemented.

The existing replay loader reads the full results database and a mixed-date profile archive.
This entry point refuses to run it until the inputs are isolated to dev.  --scan-only inspects
directory names only, before opening any race file.
"""
import argparse
import hashlib
import json
import math
from datetime import date
from pathlib import Path
import re

DEV_HASH = '7e151beab7227a172a07961d773471324a6ffdfbeb6b7414c8e07608e75ad8df'
DEV_START, DEV_END = '2020-09-01', '2024-07-31'
WARMUP_START = '2019-08-01'
CUTOFF = '2024-08-01'
MEETING = re.compile(r'^(\d{4}-\d{2}-\d{2})_(?:ShaTin|HappyValley)$')


def dev_date(value):
    try:
        parsed = date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise argparse.ArgumentTypeError('date must be ISO YYYY-MM-DD') from exc
    if parsed != value or not DEV_START <= value <= DEV_END:
        raise argparse.ArgumentTypeError('date must be within the registered dev window')
    return value


def checked_date(value):
    """Reject any date outside the authorised corpus before opening a file."""
    parsed = date.fromisoformat(value).isoformat()
    if parsed != value or not WARMUP_START <= parsed < CUTOFF:
        raise ValueError(f'date outside authorised warmup/dev corpus: {value}')
    return parsed


def discover(root, since, until):
    dev_date(since)
    dev_date(until)
    if since > until:
        raise ValueError('since must not exceed until')
    return [p for p in sorted(root.iterdir()) if (m := MEETING.fullmatch(p.name))
            and since <= m.group(1) <= until and p.is_dir()]


def sample_hash(meetings):
    """Reconstruct the harness sample identity from dated meeting results."""
    samples = []
    for meeting in meetings:
        match = MEETING.fullmatch(meeting.name)
        if not match:
            raise ValueError(f'undated meeting: {meeting}')
        day = checked_date(match.group(1))
        results = sorted(p for p in meeting.glob('*全日賽果.json') if not p.name.startswith('._'))
        if len(results) != 1:
            raise ValueError(f'expected one results file: {meeting}')
        data = json.loads(results[0].read_text(encoding='utf-8'))
        for path in meeting.glob('Race_*_Logic.json'):
            race = re.fullmatch(r'Race_(\d+)_Logic\.json', path.name)
            if not race:
                continue
            number = int(race.group(1))
            rows = data.get(str(number), {}).get('results', [])
            if any(re.fullmatch(r'(\d+)(?:\s+平頭馬)?', str(row.get('pos', '')).strip())
                   and str(row.get('horse_no', '')).isdigit() for row in rows):
                samples.append((meeting.name, number, day))
    dates = [day for _, _, day in sorted(samples)]
    unique = sorted(set(dates))
    if not unique:
        raise ValueError('no eligible races')
    terminal_dates = set(unique[-max(1, math.ceil(len(unique) * .15)):])
    payload = {'dates': dates,
               'development': [i for i, day in enumerate(dates) if day not in terminal_dates],
               'terminal': [i for i, day in enumerate(dates) if day in terminal_dates]}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return digest, len(dates), len(unique)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--meeting-root', type=Path, required=True)
    ap.add_argument('--since', type=dev_date, default=DEV_START)
    ap.add_argument('--until', type=dev_date, default=DEV_END)
    ap.add_argument('--scan-only', action='store_true')
    args = ap.parse_args()
    meetings = discover(args.meeting_root, args.since, args.until)
    if args.scan_only:
        print(f'dev directories: {len(meetings)}; target sample hash: {DEV_HASH} (not yet verified)')
        return
    digest, races, days = sample_hash(meetings)
    print(f'preflight sample hash: {digest}; {races} races, {days} days; target: {DEV_HASH}', flush=True)
    if digest != DEV_HASH:
        raise SystemExit('sample hash mismatch; replay stopped before scoring')
    raise SystemExit('replay blocked: harness reads the full results database and mixed-date profile archive; a verified dev-only bundle is required')


if __name__ == '__main__':
    main()
