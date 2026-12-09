#!/usr/bin/env python3
"""EXP-20261209-01 dev-only meeting discovery; replay is not yet implemented.

The existing replay loader reads other seasons and a mixed-date profile archive.
This entry point deliberately refuses to run that loader.  --scan-only inspects
directory names only, before opening any race file.
"""
import argparse
from datetime import date
from pathlib import Path
import re

DEV_HASH = '7e151beab7227a172a07961d773471324a6ffdfbeb6b7414c8e07608e75ad8df'
DEV_START, DEV_END = '2020-09-01', '2024-07-31'
MEETING = re.compile(r'^(\d{4}-\d{2}-\d{2})_(?:ShaTin|HappyValley)$')


def dev_date(value):
    try:
        parsed = date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise argparse.ArgumentTypeError('date must be ISO YYYY-MM-DD') from exc
    if parsed != value or not DEV_START <= value <= DEV_END:
        raise argparse.ArgumentTypeError('date must be within the registered dev window')
    return value


def discover(root, since, until):
    dev_date(since)
    dev_date(until)
    if since > until:
        raise ValueError('since must not exceed until')
    return [p for p in sorted(root.iterdir()) if (m := MEETING.fullmatch(p.name))
            and since <= m.group(1) <= until and p.is_dir()]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--meeting-root', type=Path, required=True)
    ap.add_argument('--since', type=dev_date, default=DEV_START)
    ap.add_argument('--until', type=dev_date, default=DEV_END)
    ap.add_argument('--scan-only', action='store_true')
    args = ap.parse_args()
    if not args.scan_only:
        ap.error('replay disabled: a date-isolated PIT/profile loader and sample-hash verification are required')
    meetings = discover(args.meeting_root, args.since, args.until)
    print(f'dev directories: {len(meetings)}; target sample hash: {DEV_HASH} (not yet verified)')
    for path in meetings:
        print(path.name)


if __name__ == '__main__':
    main()
