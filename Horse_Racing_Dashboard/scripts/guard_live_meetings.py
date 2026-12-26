#!/usr/bin/env python3
"""Reject a publication that would remove a current or future live meeting."""
import argparse
import json
import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo


def _name(horse):
    return ' '.join(str((horse or {}).get('horse_name') or '').split()).casefold()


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
    def race_groups(snapshot, day, venue):
        return (snapshot.get('races', {}).get(f'{day}|{venue}', {})
                .get('races_by_analyst', {}))

    for meeting in live['meetings']:
        region, day, venue = key(meeting)
        if region not in today:
            continue
        try:
            meeting_day = date.fromisoformat(day)
        except ValueError:
            raise ValueError(f'invalid live meeting date: {region} {day} {venue}')
        if meeting_day < today[region] and (region, day, venue) not in present and not (region == 'HKJC' and replacements):
            continue
        if (region, day, venue) in present:
            old_groups = race_groups(live, day, venue)
            new_groups = race_groups(candidate, day, venue)
            for analyst, races in old_groups.items():
                old_numbers = {str(r['race_number']) for r in races}
                new_numbers = {str(r['race_number']) for r in new_groups.get(analyst, [])}
                if old_numbers - new_numbers:
                    missing.append(f'{region} {day}|{venue} {analyst}: missing races')
                new_by_number = {str(r['race_number']): r for r in new_groups.get(analyst, [])}
                for old in races:
                    new = new_by_number.get(str(old['race_number']))
                    if not new:
                        continue
                    if old.get('horses') and not new.get('horses'):
                        missing.append(f'{region} {day}|{venue} {analyst}: empty race {old["race_number"]}')
                    old_horses = {str(h.get('horse_number')): h for h in old.get('horses', [])}
                    for horse in new.get('horses', []):
                        previous = old_horses.get(str(horse.get('horse_number')), {})
                        if _name(previous) and _name(horse) and _name(previous) != _name(horse):
                            missing.append(f'{region} {day}|{venue} {analyst}: race {old["race_number"]} '
                                           f'#{horse.get("horse_number")} name changed')
                        for field in ('market_odds_captured_at', 'betfair_odds_captured_at'):
                            before, after = previous.get(field), horse.get(field)
                            if before:
                                try:
                                    old_time = datetime.fromisoformat(before.replace('Z', '+00:00'))
                                    new_time = datetime.fromisoformat(after.replace('Z', '+00:00')) if after else None
                                    stale = new_time is None or new_time < old_time
                                except (ValueError, TypeError, AttributeError):
                                    stale = True
                                if stale:
                                    missing.append(f'{region} {day}|{venue} {analyst}: older {field}')
            continue
        authorized = ((region, day, venue) in archived if region == 'AU'
                      else allow_hkjc_replacement)
        def usable_replacement(r, d, v):
            if r != region or d < day:
                return False
            groups = race_groups(candidate, d, v)
            if not groups:
                return False
            for group in groups.values():
                numbers = sorted(int(race.get('race_number') or 0) for race in group)
                if numbers != list(range(1, len(numbers) + 1)):
                    return False
                for race in group:
                    horses = race.get('horses') or []
                    if not horses or not all(h.get('horse_number') and _name(h) for h in horses):
                        return False
            return True
        replaced = any(usable_replacement(*replacement) for replacement in replacements)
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
