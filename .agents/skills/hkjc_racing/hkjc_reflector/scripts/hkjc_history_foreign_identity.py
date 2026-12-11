"""Replay-only identity recovery from the same meeting's results."""
import json
import re


def attach(logic, meeting):
    files = sorted(meeting.glob('*全日賽果.json'))
    if not files:
        return 0
    try:
        results = json.loads(files[0].read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return 0
    day = meeting.name[:10]
    codes = {}
    for race in results.values():
        if not isinstance(race, dict) or race.get('racedate') != day:
            continue
        for row in race.get('results', []):
            match = re.fullmatch(r'(.+?)\(([A-Z]\d{3})\)', str(row.get('horse_name') or '').strip())
            if match:
                codes.setdefault(match.group(1).strip(), set()).add(match.group(2))
    matched = 0
    for horse in (logic.get('horses') or {}).values():
        found = codes.get(str(horse.get('horse_name') or '').strip(), set())
        if not horse.get('horse_code') and not horse.get('hkjc_horse_id') and len(found) == 1:
            horse['horse_code'] = next(iter(found))
            matched += 1
    return matched
