#!/usr/bin/env python3
"""Reject a publication that would remove a current or future live meeting."""
import argparse
import json
import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo


def missing_meetings(live, candidate, *, now=None, allow_hkjc_replacement=False, archived=()):
    now = now or datetime.now(ZoneInfo('UTC'))
    today = {'AU': now.astimezone(ZoneInfo('Australia/Sydney')).date(),
             'HKJC': now.astimezone(ZoneInfo('Asia/Hong_Kong')).date()}
    def key(m):
        region = str(m.get('region', '')).upper()
        return ('HKJC' if region == 'HK' else region, str(m.get('date', '')), str(m.get('venue', '')))
    present = {key(m) for m in candidate['meetings']}
    live_keys = {key(m) for m in live['meetings']}
    replacements = present - live_keys
    missing = []
    for meeting in live['meetings']:
        region, day, venue = key(meeting)
        if region not in today:
            continue
        try:
            meeting_day = date.fromisoformat(day)
        except ValueError:
            raise ValueError(f'invalid live meeting date: {region} {day} {venue}')
        if meeting_day < today[region] or (region, day, venue) in present:
            continue
        authorized = ((region, day, venue) in archived if region == 'AU'
                      else allow_hkjc_replacement)
        replaced = any(r == region and d >= day for r, d, _ in replacements)
        if authorized and (region == 'AU' or replaced):
            continue
        missing.append(f'{region} {day}|{venue}')
    return missing


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('live', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--allow-hkjc-replacement', action='store_true')
    parser.add_argument('--archived-au', action='append', default=[])
    args = parser.parse_args()
    archived = set()
    for entry in args.archived_au + json.loads(os.environ.get('WC_DASHBOARD_ARCHIVED_AU', '[]')):
        day, venue = entry.split('|', 1)
        archived.add(('AU', day, venue))
    missing = missing_meetings(json.loads(args.live.read_text()), json.loads(args.candidate.read_text()),
                               allow_hkjc_replacement=args.allow_hkjc_replacement, archived=archived)
    if missing:
        raise SystemExit('ERROR: deployment would remove live meetings: ' + ', '.join(missing))


if __name__ == '__main__':
    main()
