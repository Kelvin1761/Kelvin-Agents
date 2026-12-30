"""Attach the meeting's frozen exotic shadow without changing rankings."""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


def ticket_snapshot(folder, seal):
    """If the first racecard clock is lost, only the seal's own verified snapshot can stand in."""
    from hkjc_shadow_monitor import _first_post_time, _prerace_snapshot
    skills = str(Path(__file__).resolve().parents[3] / '.agents/skills')
    if skills not in sys.path:
        sys.path.insert(0, skills)
    if not seal or seal.get('meeting') != folder.name or _first_post_time(folder) is not None:
        # The outgoing card is its own latest seal; this upload has no deployment receipt yet.
        return _prerace_snapshot(folder, prefer_deployed=False)
    from sealed_snapshot import SealedSnapshot, load_manifest
    from shared_wong_choi.learning_racing_time import sealed_race_times
    from wongchoi_paths import is_snapshot_staging_dir, prediction_snapshot_dir
    name = Path(seal['prediction_snapshot']).name
    snapshot = prediction_snapshot_dir(folder, 'Prediction_Snapshots') / name
    if not name or is_snapshot_staging_dir(snapshot) or snapshot.is_symlink():
        raise ValueError('invalid sealed ticket snapshot')
    manifest, raw = load_manifest(snapshot / 'manifest.json')
    bound = SealedSnapshot(snapshot)
    if (not bound.verified or manifest.get('immutable_prediction_snapshot') is not True
            or not (bound.manifest_sha256 == hashlib.sha256(raw).hexdigest() == seal['prediction_manifest_sha256'])):
        raise ValueError('ticket snapshot manifest mismatch')
    if bound.names('Race_Snapshot_Scope.json'):
        scope = json.loads(bound.read('Race_Snapshot_Scope.json'))
        if not isinstance(scope, dict) or scope.get('scope') == 'per_race':
            raise ValueError('ticket snapshot is not a meeting snapshot')
    times = sealed_race_times(bound.read('Race_Start_Times.sealed.json'), manifest['created_at'], 1)
    if (not times or times[1].astimezone(ZoneInfo('Asia/Hong_Kong')).date().isoformat() != folder.name[:10]
            or datetime.fromisoformat(manifest['created_at'].replace('Z', '+00:00')) >= times[1]):
        raise ValueError('unverified sealed first post')
    bound.verify()
    return snapshot, manifest


def sealed_ticket_starts(races, snapshot, manifest, day):
    """Recover missing race clocks from the timetable bound to the selected snapshot."""
    from hkjc_benter_stage2 import timestamp
    from shared_wong_choi.learning_racing_time import sealed_race_times
    missing = [r for r in races if r.get('start_time') is None and not r.get('abandoned')]
    if not missing:
        return {}
    name = 'Race_Start_Times.sealed.json'
    try:
        raw = (snapshot / name).read_bytes()
    except OSError:
        return {}
    if [f['sha256'] for f in manifest['files'] if f['name'] == name] != [hashlib.sha256(raw).hexdigest()]:
        return {}
    starts = {}
    for race in missing:
        times = sealed_race_times(raw, manifest['created_at'], race.get('race_number'))
        if (times and timestamp(manifest['created_at']) < times[1]
                and times[0].astimezone(ZoneInfo('Asia/Hong_Kong')).date().isoformat() == day):
            starts[str(race['race_number'])] = times[0].timestamp()
    return starts


def attach_exotic(meeting, races_data):
    """Return the seal, None if absent, or an empty dict if present but invalid."""
    folders = getattr(meeting, 'folder_paths', None) or {}
    by_analyst = races_data.get('races_by_analyst') or {}
    for races in by_analyst.values():
        for race in races:
            race.pop('exotic_shadow', None)
    try:
        scripts = Path(__file__).resolve().parents[3] / '.agents/skills/hkjc_racing/hkjc_daily_auto'
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        from hkjc_exotic_shadow import read_seal, matching_field, checked_quote_vetoes, refresh_prices
        for folder in folders.values():
            path = Path(folder)
            try:
                doc = read_seal(path / 'HKJC_Exotic_Shadow.json')
                break
            except FileNotFoundError:
                continue
        else:
            return None
        if doc.get('meeting') != path.name or doc.get('schema_version') != 1:
            return {}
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
    except (OSError, ValueError, TypeError, AttributeError, KeyError, ImportError, OverflowError, RecursionError):
        for races in by_analyst.values():
            for race in races:
                race.pop('exotic_shadow', None)
        return {}
