"""Build conservative production seal audit context from existing local receipts."""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
import sys
from urllib.parse import quote
from zoneinfo import ZoneInfo

from wongchoi_paths import SnapshotArchiveOffline, prediction_snapshot_dir

_SKILLS = str(Path(__file__).resolve().parents[2])
if _SKILLS not in sys.path:
    sys.path.insert(0, _SKILLS)
from shared_wong_choi.control_plane import NBA_NEXT_DAY_SLOTS, NBA_ROLE_SLOTS

PRODUCTION_SLOTS = tuple(sorted(NBA_NEXT_DAY_SLOTS - {NBA_ROLE_SLOTS["warmup"]}))
SYDNEY = ZoneInfo('Australia/Sydney')


def _time(value):
    result = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if result.utcoffset() is None:
        raise ValueError('naive time')
    return result


def _unique(pairs):
    payload = {}
    for key, value in pairs:
        if key in payload:
            raise ValueError('duplicate field')
        payload[key] = value
    return payload


def strict_json(raw):
    return json.loads(raw, object_pairs_hook=_unique)


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4_000_000:
        raise ValueError('invalid receipt')
    raw = path.read_bytes()
    if path.read_bytes() != raw:
        raise ValueError('changing receipt')
    value = strict_json(raw)
    if not isinstance(value, dict):
        raise ValueError('invalid receipt object')
    return value


def collect(target_date, control_root, log_dir, analysis_folder, as_of):
    """Return helper-compatible run_context and redacted evidence facts.

    Roots are explicit: control_root contains runs/, log_dir NBA run-*.json,
    analysis_folder is the target's live or sole verified archive folder.
    Missing/ambiguous or in-progress evidence remains unverified.
    """
    day = date.fromisoformat(target_date)
    if day.isoformat() != target_date or not isinstance(as_of, datetime) or as_of.utcoffset() is None:
        raise ValueError('invalid target or as_of')
    result = {'status': 'unverified', 'reason': 'no_verified_context', 'run_context': [],
              'facts': {'production_manifests': 0, 'bound_runs': 0, 'unmatched_runs': 0}}
    facts = result['facts']
    try:
        root = prediction_snapshot_dir(Path(analysis_folder))
        if root.is_symlink():
            raise ValueError('linked snapshot root')
        snaproot = root.resolve()
        paths = sorted(root.glob('*/manifest.json'))
        if len(paths) > 500:
            raise ValueError('too many snapshots')
        catalog = set()
        recorded = set()
        for path in paths:
            try:
                manifest = _read(path)
                at = _time(manifest.get('created_at'))
                if (not path.parent.is_symlink() and manifest.get('domain') == 'nba'
                        and manifest.get('snapshot_role') == 'production' and manifest.get('target_date') == target_date
                        and at <= as_of):
                    catalog.add(path.parent.resolve())
                    facts['production_manifests'] += 1
            except (OSError, ValueError, TypeError, AttributeError):
                facts['invalid_snapshot_manifests'] = facts.get('invalid_snapshot_manifests', 0) + 1
        used_logs = set()
        for slot in PRODUCTION_SLOTS:
            directory = Path(control_root) / 'runs' / 'nba' / target_date / 'pregame' / quote(slot, safe='._-')
            if directory.is_symlink():
                raise ValueError('linked attempts')
            attempts = sorted(directory.glob('attempt-*.json'))
            if len(attempts) > 50:
                raise ValueError('too many attempts')
            for attempt_path in attempts:
                try:
                    attempt = _read(attempt_path)
                    match = re.fullmatch(r'attempt-(\d+)\.json', attempt_path.name)
                    number = attempt.get('attempt')
                    start, end = _time(attempt['started_at']), _time(attempt['completed_at'])
                    if (not match or type(number) is not int or number < 1 or number != int(match[1])
                            or attempt.get('schema_version') != 'wong-choi-run-manifest/v1'
                            or attempt.get('domain') != 'nba' or attempt.get('mode') != 'pregame'
                            or attempt.get('target_date') != target_date or attempt.get('scheduled_slot') != slot
                            or attempt.get('state') not in ('succeeded', 'failed', 'partial', 'dormant')
                            or start > end or end > as_of
                            or start.astimezone(SYDNEY).date() not in (day - timedelta(days=1), day)
                            or start.astimezone(SYDNEY) < datetime.combine(day - timedelta(days=1), datetime.strptime(slot, '%H:%M').time(), SYDNEY)
                            or end.astimezone(SYDNEY).date() > day):
                        raise ValueError('invalid attempt')
                    # Exact candidate time interval plus target/mode and production role
                    # must identify one log. Never guess from the newest log on disk.
                    logs = []
                    for calendar in {start.astimezone(SYDNEY).date(), end.astimezone(SYDNEY).date()}:
                        for path in sorted(Path(log_dir).glob(f'run-{calendar:%Y%m%d}-*-pregame.json')):
                            match_name = re.fullmatch(r'run-(\d{8}-\d{6})-pregame\.json', path.name)
                            if not match_name or path.is_symlink():
                                continue
                            wall = datetime.strptime(match_name[1], '%Y%m%d-%H%M%S').replace(tzinfo=SYDNEY)
                            if not any(start.timestamp() - 2 <= wall.replace(fold=f).timestamp() <= end.timestamp() + 1 for f in (0, 1)):
                                continue
                            log = _read(path)
                            began, finished = _time(log.get('started_at')), _time(log.get('completed_at'))
                            if (log.get('target_date') == target_date and log.get('mode') == 'pregame'
                                    and start <= began <= finished <= end):
                                item = path.stat()
                                logs.append(((item.st_dev, item.st_ino), log))
                    if len(logs) != 1:
                        raise ValueError('ambiguous run log')
                    log_id, log = logs[0]
                    if log_id in used_logs:
                        raise ValueError('log already bound to another attempt')
                    used_logs.add(log_id)
                    operations = attempt.get('operations')
                    if not isinstance(operations, list):
                        raise ValueError('missing operation')
                    prediction = [o for o in operations if isinstance(o, dict) and o.get('operation') == 'predict']
                    if len(prediction) != 1 or not isinstance(prediction[0].get('detail'), dict):
                        raise ValueError('ambiguous operation')
                    source = prediction[0]['detail'].get('source_payload')
                    if (not isinstance(source, dict) or source.get('target_date') != target_date
                            or source.get('status') != log.get('status')
                            or prediction[0].get('status') != source.get('status')):
                        raise ValueError('source receipt mismatch')
                    steps = log.get('steps')
                    if not isinstance(steps, list):
                        raise ValueError('missing steps')
                    began, finished = _time(log['started_at']), _time(log['completed_at'])
                    if any(not isinstance(s, dict) or not began <= _time(s.get('at')) <= finished for s in steps):
                        raise ValueError('invalid step clock')
                    schedules = [s for s in steps if s.get('step') == 'schedule']
                    if (len(schedules) != 1 or schedules[0].get('status') != 'ok'
                            or schedules[0].get('freshness_role') != 'production'
                            or type(schedules[0].get('games')) is not int or schedules[0]['games'] < 0):
                        raise ValueError('unverified schedule')
                    count = schedules[0]['games']
                    records = [s for s in steps if (s.get('step') == 'prediction_snapshot'
                               and s.get('status') in ('ok', 'partial', 'partial_unchanged')) or
                               (s.get('step') == 'analysis' and s.get('status') == 'already_snapshotted')]
                    if count == 0:
                        if records or not any(s.get('step') == 'pregame' and s.get('status') == 'dormant'
                                              and s.get('reason') == 'no_nba_games' for s in steps):
                            raise ValueError('unverified zero games')
                    elif not records:
                        # A crash can occur between writing the seal and logging it.
                        raise ValueError('seal path not recorded')
                    snapshots = []
                    for step in records:
                        if not isinstance(step.get('snapshot'), str):
                            raise ValueError('missing seal path')
                        path = Path(step['snapshot'])
                        if path.is_symlink() or path.parent.resolve() != snaproot:
                            raise ValueError('unbound seal path')
                        # Validate creation and identity now; helper rechecks payload.
                        manifest = _read(path / 'manifest.json')
                        if (manifest.get('domain') != 'nba' or manifest.get('target_date') != target_date
                                or manifest.get('snapshot_role') != 'production' or _time(manifest['created_at']) > as_of):
                            raise ValueError('wrong seal')
                        created = _time(manifest['created_at'])
                        if created > _time(step['at']):
                            raise ValueError('future seal')
                        if (step.get('status') not in ('already_snapshotted', 'partial_unchanged')
                                and created < _time(schedules[0]['at'])):
                            raise ValueError('schedule after seal')
                        recorded.add(path.resolve())
                        if str(path) not in snapshots:
                            snapshots.append(str(path))
                    result['run_context'].append({'target_date': target_date, 'slot': slot, 'attempt': number,
                        'started_at': attempt['started_at'], 'completed_at': attempt['completed_at'],
                        'state': attempt['state'], 'scheduled_games': count, 'snapshot_paths': snapshots,
                        'schedule_verified': True, 'snapshot_evidence_complete': True})
                    facts['bound_runs'] += 1
                except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
                    facts['unmatched_runs'] += 1
        if facts['unmatched_runs']:
            result['reason'] = 'attempt_or_log_unmatched'
        elif result['run_context'] and (catalog != recorded or facts.get('invalid_snapshot_manifests')):
            result['reason'] = 'unbound_or_unreadable_snapshot'
        elif result['run_context']:
            result['status'], result['reason'] = 'context_available', 'schedule_count_only'
        elif facts['production_manifests']:
            result['reason'] = 'production_manifest_without_bound_run'
    except (OSError, ValueError, TypeError, SnapshotArchiveOffline, OverflowError, RecursionError):
        result['reason'] = 'source_unavailable'
        result['run_context'] = []
    return result
