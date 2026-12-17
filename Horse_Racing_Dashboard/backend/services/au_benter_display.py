"""Attach sealed, settled Betfair shadow probabilities to AU display only."""
import json
import math
import re
from pathlib import Path


def _name(value):
    if not isinstance(value, str):
        return ''
    return re.sub(r'\s*\([A-Za-z]{2,3}\)\s*$', '', value.strip()).strip().casefold()


def _number(value):
    value = str(value).strip()
    return str(int(value)) if value.isascii() and value.isdigit() and int(value) > 0 else ''


def _field_matches(row, horse, name):
    field = row.get('field')
    number = _number(horse.get('horse_number'))
    if not isinstance(field, dict) or not number or not name:
        return False
    matches = [(n, _name(v)) for n, v in field.items() if _number(n) == number]
    return len(matches) == 1 and matches[0][1] == name and sum(_name(v) == name for v in field.values()) == 1


def attach_benter(payload, root):
    def read(name):
        path = Path(root) / name
        if not path.exists():
            return []
        with path.open(encoding='utf-8') as f:
            return [json.loads(line) for line in f if line.strip()]

    # Do not retain stale values when rendering a reused snapshot.
    for entry in (payload.get('races') or {}).values():
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                for horse in race.get('horses') or []:
                    horse.pop('benter_stage2', None)
                    horse.pop('benter_place_stage2', None)
                    horse.pop('benter_win_preview', None)
                    horse.pop('benter_place_preview', None)
    try:
        results = read('AU_Benter_Stage2_Results.jsonl')
        predictions = read('AU_Benter_Stage2.jsonl')
    except (OSError, ValueError, TypeError):
        return payload
    if not all(isinstance(r, dict) for r in results + predictions):
        return payload

    def event_key(row):
        match = re.fullmatch(r'\d{4}-\d{2}-\d{2}\s+(.+?)(?:\s+Race\s+\d+-\d+)?', str(row.get('meeting') or ''), re.I)
        if not match:
            return None
        return (row.get('day'), match.group(1).casefold(), str(row.get('race')))

    settled = {event_key(r) for r in results if r.get('winner') and r.get('status', 'matched') == 'matched'}
    settled_records = {(r.get('day'), r.get('meeting'), str(r.get('race'))) for r in results
                       if r.get('winner') and r.get('status', 'matched') == 'matched'}
    void = {event_key(r) for r in results if not r.get('arm') and r.get('status') == 'void'}
    day_races = {}
    for row in predictions + results:
        key = event_key(row)
        if key:
            day_races.setdefault(key[:2], set()).add(key)
    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'au':
            continue
        day, venue = meeting.get('date'), meeting.get('venue')
        entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                key = (day, str(venue).casefold(), str(race.get('race_number')))
                day_races.setdefault(key[:2], set()).add(key)
                if race.get('abandoned') is True:
                    void.add(key)
    settled_days = {day for day, keys in day_races.items() if all(key in settled or key in void for key in keys)}
    try:
        preview = json.loads((Path(root) / 'AU_Benter_Preview.json').read_text(encoding='utf-8'))
        preview_rows = preview.get('races', []) if isinstance(preview, dict) else []
        if not isinstance(preview_rows, list):
            preview_rows = []
    except (OSError, ValueError, TypeError):
        preview_rows = []
    preview_entries = {}
    for row in preview_rows:
        if not isinstance(row, dict) or row.get('arm') not in ('bf_t10', 'bf_place_t10', 'sb_place_early'):
            continue
        key = event_key({**row, 'day': str(row.get('meeting') or '')[:10]})
        if key:
            preview_entries.setdefault((key, row['arm']), []).append(row)

    def preview_candidate(key, arms):
        candidates = []
        for arm in arms:
            rows = preview_entries.get((key, arm), [])
            if len(rows) != 1:
                continue
            row = rows[0]
            runners = row.get('runners')
            if not isinstance(runners, list) or not runners or not all(isinstance(r, dict) for r in runners):
                continue
            numbers = [_number(r.get('no')) for r in runners]
            names = [_name(r.get('name')) for r in runners]
            if not all(numbers) or not all(names) or len(set(numbers)) != len(numbers) or len(set(names)) != len(names):
                continue
            def valid(v):
                return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 1
            market = all(valid(r.get('pi')) for r in runners)
            if market or any(valid(r.get('f')) for r in runners):
                candidates.append((market, row))
        return next((row for market, row in candidates if market), candidates[0][1] if candidates else None)

    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'au':
            continue
        day, venue = meeting.get('date'), meeting.get('venue')
        if (day, str(venue).casefold()) in settled_days:
            continue
        entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                key = (day, str(venue).casefold(), str(race.get('race_number')))
                if key in settled or key in void:
                    continue
                for arms, field in ((('bf_t10',), 'benter_win_preview'),
                                    (('bf_place_t10', 'sb_place_early'), 'benter_place_preview')):
                    row = preview_candidate(key, arms)
                    if not row:
                        continue
                    for horse in race.get('horses') or []:
                        number = _number(horse.get('horse_number'))
                        name = _name(horse.get('horse_name_en') or horse.get('horse_name'))
                        matches = [r for r in row['runners'] if _number(r.get('no')) == number and _name(r.get('name')) == name]
                        if not number or not name or len(matches) != 1:
                            continue
                        runner = matches[0]
                        def value(v):
                            return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 1 else None
                        horse[field] = {'combined': value(runner.get('p')), 'market': value(runner.get('pi')),
                                        'model': value(runner.get('f')), 'arm': row['arm'],
                                        'k': row.get('k'), 'quote_ts': row.get('quote_at'),
                                        'calibration': row.get('warmup')}
    entries = {}
    for row in predictions:
        market_key = event_key(row)
        record_key = (row.get('day'), row.get('meeting'), str(row.get('race')))
        arm = row.get('arm')
        if arm not in ('bf_t10', 'bf_place_t10', 'sb_place_early') or record_key not in settled_records or market_key in void:
            continue
        key = (market_key, arm)
        if key in entries:
            entries[key] = None  # ambiguous seal: never guess
        else:
            entries[key] = row
    place_results = {}
    place_fields = {}
    for row in predictions:
        if row.get('arm') in ('bf_place_t10', 'sb_place_early'):
            place_fields.setdefault(event_key(row), []).append(row)
    for result in results:
        if result.get('arm') not in ('bf_place_t10', 'sb_place_early'):
            continue
        key = (result.get('day'), result.get('meeting'), str(result.get('race')), result['arm'])
        place_results.setdefault(key, []).append(result)

    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'au':
            continue
        day, venue = meeting.get('date'), meeting.get('venue')
        if (day, str(venue).casefold()) not in settled_days:
            continue
        entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                key = (day, str(venue).casefold(), str(race.get('race_number')))
                win = entries.get((key, 'bf_t10'))
                place = None
                for arm in ('bf_place_t10', 'sb_place_early'):
                    candidate = entries.get((key, arm))
                    if not candidate:
                        continue
                    rk = (candidate.get('day'), candidate.get('meeting'), str(candidate.get('race')), arm)
                    matches = place_results.get(rk, [])
                    if (len(matches) == 1 and matches[0].get('status') == 'matched'
                            and isinstance(candidate.get('k'), int) and not isinstance(candidate['k'], bool)
                            and candidate['k'] > 0 and matches[0].get('k') == candidate['k']):
                        place = candidate
                        break
                for horse in race.get('horses') or []:
                    name = _name(horse.get('horse_name_en') or horse.get('horse_name'))
                    for row, field in ((win, 'benter_stage2'), (place, 'benter_place_stage2')):
                        if not row or not name:
                            continue
                        if field == 'benter_place_stage2':
                            if not _field_matches(row, horse, name):
                                continue
                        elif any(not _field_matches(seal, horse, name) for seal in place_fields.get(key, [])):
                            continue
                        try:
                            matched = [[original for original in row[k] if _name(original) == name]
                                       for k in ('p', 'pi', 'f')]
                            if any(len(names) != 1 for names in matched):
                                continue
                            vals = [float(row[k][names[0]]) for k, names in zip(('p', 'pi', 'f'), matched)]
                            if not all(math.isfinite(v) and 0 <= v <= 1 for v in vals):
                                continue
                        except (KeyError, TypeError, ValueError):
                            continue
                        values = dict(zip(('combined', 'market', 'model'), vals))
                        if field == 'benter_place_stage2':
                            values.update(arm=row['arm'], k=row['k'],
                                          calibration=(row.get('coefficients') or {}).get('version'),
                                          quote_ts=(row.get('source') or {}).get('captured_at'))
                        horse[field] = values
    return payload
