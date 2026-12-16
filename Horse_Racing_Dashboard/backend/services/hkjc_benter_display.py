"""Attach settled HKJC Benter shadow values to dashboard snapshots only."""
import json
import math
import re
from pathlib import Path

from services.meeting_detector import HKJC_FOLDER_VENUE_MAP


def _name(value):
    return re.sub(r'\s+', '', re.sub(r'\([A-Za-z]\d{3}\)', '', value)).casefold()


def _venue(value):
    value = str(value or '')
    return HKJC_FOLDER_VENUE_MAP.get(value, value).casefold()


def _number(value):
    return str(value).strip()


def attach_hkjc_benter(payload, root):
    for entry in (payload.get('races') or {}).values():
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                for horse in race.get('horses') or []:
                    horse.pop('hkjc_benter_stage2', None)
    try:
        with (Path(root) / 'HKJC_Benter_Stage2.jsonl').open(encoding='utf-8') as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
        if not all(isinstance(row, dict) for row in rows):
            return payload
    except (OSError, ValueError, TypeError):
        return payload

    events = {}
    for row in rows:
        if row.get('kind') not in ('seal', 'result', 'void', 'settle_error'):
            continue
        key = (row.get('date'), _venue(row.get('venue')), _number(row.get('race')))
        events.setdefault(key, {}).setdefault(row['kind'], []).append(row)
    # A day is publishable only after every non-void race has a result.
    # Include dashboard races as well as event rows so missing seals cannot
    # make an unfinished race disappear from the completeness check.
    day_races = {}
    for key in events:
        day_races.setdefault(key[0], set()).add(key)
    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'hkjc':
            continue
        day, venue = meeting.get('date'), meeting.get('venue')
        entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                day_races.setdefault(day, set()).add((day, _venue(venue), _number(race.get('race_number'))))
    settled_days = {
        day for day, keys in day_races.items()
        if all(events.get(key, {}).get('void') or len(events.get(key, {}).get('result', [])) == 1 for key in keys)
    }
    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'hkjc':
            continue
        day, venue = meeting.get('date'), meeting.get('venue')
        if day not in settled_days:
            continue
        entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                group = events.get((day, _venue(venue), _number(race.get('race_number')))) or {}
                if group.get('void') or group.get('settle_error') or len(group.get('seal', [])) != 1 or len(group.get('result', [])) != 1:
                    continue
                seal, result = group['seal'][0], group['result'][0]
                runners = seal.get('runners')
                if not isinstance(runners, list) or not all(isinstance(x, dict) for x in runners):
                    continue
                if seal.get('calibration') not in ('warmup', 'mle'):
                    continue
                alpha, beta = seal.get('alpha'), seal.get('beta')
                if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (alpha, beta)):
                    continue
                if not isinstance(seal.get('quote_ts'), str) or not seal['quote_ts']:
                    continue
                by_no = {_number(x.get('no')): x for x in runners}
                if len(by_no) != len(runners):
                    continue
                winner = by_no.get(_number(result.get('winner_no')))
                if not winner or not isinstance(winner.get('name'), str) or not isinstance(result.get('winner_name'), str) or not _name(winner['name']) or _name(winner['name']) != _name(result['winner_name']):
                    continue
                for horse in race.get('horses') or []:
                    runner = by_no.get(_number(horse.get('horse_number')))
                    name = horse.get('horse_name')
                    if not runner or not isinstance(name, str) or not isinstance(runner.get('name'), str) or not _name(name) or _name(name) != _name(runner['name']):
                        continue
                    values = [runner.get(k) for k in ('f', 'pi', 'p')]
                    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 1 for v in values):
                        continue
                    horse['hkjc_benter_stage2'] = {'model': values[0], 'market': values[1], 'combined': values[2], 'alpha': alpha, 'beta': beta,
                                                   'calibration': seal['calibration'], 'quote_ts': seal['quote_ts']}
    return payload
