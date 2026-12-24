"""Attach the meeting's frozen exotic shadow without changing rankings."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path


def attach_exotic(meeting, races_data):
    folders = getattr(meeting, 'folder_paths', None) or {}
    by_analyst = races_data.get('races_by_analyst') or {}
    for races in by_analyst.values():
        for race in races:
            race.pop('exotic_shadow', None)
    path = next((Path(f) for f in folders.values() if (Path(f) / 'HKJC_Exotic_Shadow.json').is_file()), None)
    if path is None:
        return None
    try:
        doc = json.loads((path / 'HKJC_Exotic_Shadow.json').read_bytes())
        if doc.get('meeting') != path.name or doc.get('schema_version') != 1:
            return None
        scripts = Path(__file__).resolve().parents[3] / '.agents/skills/hkjc_racing/hkjc_daily_auto'
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        from hkjc_exotic_shadow import matching_field, checked_quote_vetoes, refresh_prices
        refresh_prices(doc, [], datetime.now(timezone.utc), path.name[:10])
        vetoes = checked_quote_vetoes(path, doc['prediction']['races'])
        doc['quote_vetoes'] = vetoes
        settlements = (doc.get('settlement') or {}).get('rows', [])
        for analyst in folders:
            for race in by_analyst.get(analyst, []):
                number = str(race.get('race_number'))
                forecast = (doc.get('races') or {}).get(number, {})
                horses = race.get('horses')
                if (number in vetoes or number in doc.get('failed_races', ()) or
                        number in doc.get('excluded_races', ()) or
                        race.get('abandoned') or not isinstance(horses, list) or
                        not matching_field(forecast, ((h.get('horse_number'), h) for h in horses))):
                    continue
                pools = forecast.get('pools', {})
                output = {}
                for pool in ('Q', 'QP'):
                    rows = []
                    for row in (pools.get(pool) or {}).get('rows', [])[:5]:
                        copy = dict(row)
                        match = next((s for s in settlements if str(s.get('race')) == number
                                      and s.get('pool') == pool
                                      and sorted(s.get('combo', [])) == sorted(row.get('combination', []))), None)
                        if match is not None:
                            copy['status'] = match.get('status')
                            copy['hit'] = match.get('hit')
                            copy['dividend'] = match.get('dividend')
                        rows.append(copy)
                    if rows:
                        output[pool] = rows
                if output:
                    race['exotic_shadow'] = output
        return doc
    except (OSError, ValueError, TypeError, AttributeError, KeyError, ImportError, OverflowError):
        for races in by_analyst.values():
            for race in races:
                race.pop('exotic_shadow', None)
        return None
