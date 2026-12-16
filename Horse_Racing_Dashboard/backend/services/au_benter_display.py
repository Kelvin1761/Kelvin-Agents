"""Attach sealed, settled Betfair shadow probabilities to AU display only."""
import json
import math
import re
from pathlib import Path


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
    try:
        results = read('AU_Benter_Stage2_Results.jsonl')
        predictions = read('AU_Benter_Stage2.jsonl')
    except (OSError, ValueError, TypeError):
        return payload
    settled = {(r.get('day'), r.get('meeting'), str(r.get('race'))) for r in results if r.get('winner')}
    entries = {}
    for row in predictions:
        key = (row.get('day'), row.get('meeting'), str(row.get('race')))
        if row.get('arm') != 'bf_t10' or key not in settled:
            continue
        match = re.fullmatch(r'\d{4}-\d{2}-\d{2}\s+(.+?)(?:\s+Race\s+\d+-\d+)?', str(row.get('meeting') or ''), re.I)
        if not match:
            continue
        market_key = (key[0], match.group(1).casefold(), key[2])
        if market_key in entries:
            entries[market_key] = None  # ambiguous meeting: never guess
        else:
            entries[market_key] = row
    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'au':
            continue
        day, venue = meeting.get('date'), meeting.get('venue')
        entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                row = entries.get((day, str(venue).casefold(), str(race.get('race_number'))))
                if not row:
                    continue
                for horse in race.get('horses') or []:
                    name = horse.get('horse_name_en') or horse.get('horse_name')
                    try:
                        vals = [float(row[k][name]) for k in ('p', 'pi', 'f')]
                        if not all(math.isfinite(v) and 0 <= v <= 1 for v in vals):
                            continue
                    except (KeyError, TypeError, ValueError):
                        continue
                    horse['benter_stage2'] = dict(zip(('combined', 'market', 'model'), vals))
    return payload
