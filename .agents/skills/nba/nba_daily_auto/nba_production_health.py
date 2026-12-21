"""Read-only diagnostic for an NBA production seal; no publication decision."""
from datetime import date, datetime, time, timedelta
import hashlib
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

from wongchoi_paths import SnapshotArchiveOffline, prediction_snapshot_dir

_SKILLS = str(Path(__file__).resolve().parents[2])
if _SKILLS not in sys.path:
    sys.path.insert(0, _SKILLS)
from shared_wong_choi.nba_start_time import trusted_game
from nba.nba_daily_auto.nba_production_context import PRODUCTION_SLOTS, strict_json

SYDNEY = ZoneInfo('Australia/Sydney')
TAG = re.compile(r'[A-Z0-9]{2,4}_[A-Z0-9]{2,4}\Z')


def _timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed if parsed.utcoffset() is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


def _starts(tip, roster, payload, day, at):
    """Cross-check the published clocks with the sealed ESPN and bookmaker files.

    A separate schedule clock is only written for a tag present in the
    production schedule. Missing clocks cannot be inferred from a game count.
    """
    games, missing = tip.get('games'), tip.get('no_trusted_start')
    if (not isinstance(games, dict) or not isinstance(missing, list)
            or tip.get('status') != ('ok' if games else 'unavailable')
            or len(set(missing)) != len(missing) or set(games).intersection(missing)
            or set(games).union(missing) != set(roster) or _timestamp(tip.get('decision_at')) != at):
        raise ValueError('inconsistent start inventory')
    sources = tip.get('sources')
    candidates = tip.get('candidates')
    if (not isinstance(sources, dict) or set(sources) != set(games)
            or (candidates is not None and (not isinstance(candidates, dict)
                                           or set(candidates) != set(roster)))):
        raise ValueError('inconsistent clock sources')
    seen = {'espn': set(), 'sportsbet': set()}
    schedule_tags = set()
    for tag, item in games.items():
        espn, odds = payload[tag]
        actual = trusted_game(espn, odds, tag, day)
        starts = {'espn': _timestamp(actual['start']), 'sportsbet': _timestamp(actual['book_start'])}
        ids = {'espn': actual['espn_event_id'], 'sportsbet': actual['event_id']}
        hashes = {'espn': hashlib.sha256(espn).hexdigest(), 'sportsbet': hashlib.sha256(odds).hexdigest()}
        if (not isinstance(item, dict) or item.get('event_id') != tag
                or item.get('espn_event_id') != ids['espn']
                or sources[tag] != {f'nba_game_data_{tag}.json': hashes['espn'],
                                    f'Sportsbet_Odds_{tag}.json': hashes['sportsbet']}):
            raise ValueError('inconsistent event or source hash')
        for key, value in ids.items():
            if not value.strip() or value in seen[key]:
                raise ValueError('missing or repeated event ID')
            seen[key].add(value)
        if 'schedule_start_utc' in item:
            clock = _timestamp(item['schedule_start_utc'])
            if (clock is None or clock.astimezone(SYDNEY).date().isoformat() != day
                    or any(abs((clock - t).total_seconds()) > 900 for t in starts.values())):
                raise ValueError('schedule clocks disagree')
            schedule_tags.add(tag)
            starts['schedule'] = clock
        if candidates is not None:
            candidate = candidates[tag]
            clocks = candidate['times']
            if (not isinstance(clocks, dict) or set(clocks) != set(starts)
                    or any(_timestamp(clocks[k]) != v for k, v in starts.items())
                    or any(candidate.get(k + '_event_id') != ids[k]
                           or candidate.get(k + '_sha256') != hashes[k] for k in ids)):
                raise ValueError('conflicting candidate clocks')
        if _timestamp(item.get('start_utc')) != min(starts.values()) or min(starts.values()) <= at:
            raise ValueError('unverified decision cutoff')
    return len(missing), len(schedule_tags) == len(roster)


def inspect(folder, target_date, as_of, *, expected_tags=None, expected_count=None, run_context=None):
    """Return redacted status. Expected tags must be externally verified at production time.

    Count alone cannot prove fixture identity. A no-picks card is irrelevant.
    run_context is a list of externally verified closed production run receipts.
    Each receipt binds target_date, slot, attempt, start/end, scheduled_games,
    and snapshot_paths (paths explicitly recorded by that run). Unbound calls
    return unverified. This helper does not authenticate receipts itself.
    """
    day = date.fromisoformat(target_date)
    if day.isoformat() != target_date or not isinstance(as_of, datetime) or as_of.utcoffset() is None:
        raise ValueError('invalid target date or as_of')
    if expected_tags is not None:
        if not isinstance(expected_tags, (list, tuple, set, frozenset)):
            raise ValueError('invalid expected tags')
        tags = list(expected_tags)
        if any(not isinstance(t, str) or not TAG.fullmatch(t) or len(set(t.split('_'))) != 2 for t in tags) or len(set(tags)) != len(tags):
            raise ValueError('invalid expected tags')
        expected_tags = set(tags)
    if expected_count is not None and (type(expected_count) is not int or expected_count < 0):
        raise ValueError('invalid expected count')
    if expected_tags is not None and expected_count is not None and len(expected_tags) != expected_count:
        return {'status': 'unverified', 'reason': 'expected_evidence_conflict'}
    start = datetime.combine(day - timedelta(days=1), time.fromisoformat(PRODUCTION_SLOTS[0]), SYDNEY)
    if as_of < start:
        return {'status': 'not_due'}
    if not isinstance(run_context, list) or not run_context:
        return {'status': 'unverified', 'reason': 'production_run_evidence_missing'}
    try:
        root = prediction_snapshot_dir(Path(folder))
        if root.is_symlink():
            raise ValueError('linked snapshot root')
        root = root.resolve()
        bindings = {}
        counts = set()
        seen = set()
        for run in run_context:
            if not isinstance(run, dict) or run.get('target_date') != target_date:
                raise ValueError('run identity')
            slot = run.get('slot')
            attempt = run.get('attempt')
            begun, ended = _timestamp(run.get('started_at')), _timestamp(run.get('completed_at'))
            count = run.get('scheduled_games')
            paths = run.get('snapshot_paths')
            if (slot not in PRODUCTION_SLOTS or type(attempt) is not int or attempt < 1
                    or (slot, attempt) in seen or not begun or not ended or ended < begun or ended > as_of
                    or begun < datetime.combine(day - timedelta(days=1), time.fromisoformat(slot), SYDNEY)
                    or type(count) is not int or count < 0 or not isinstance(paths, list)
                    or run.get('schedule_verified') is not True
                    or run.get('snapshot_evidence_complete') is not True
                    or run.get('state') not in ('succeeded', 'failed', 'partial', 'dormant')):
                raise ValueError('invalid run context')
            # A run cannot be retroactively attributed to another calendar slate.
            if begun.astimezone(SYDNEY).date() not in (day - timedelta(days=1), day):
                raise ValueError('run date mismatch')
            seen.add((slot, attempt))
            counts.add(count)
            for raw_path in paths:
                if not isinstance(raw_path, str):
                    raise ValueError('invalid snapshot path')
                snapshot = Path(raw_path)
                if snapshot.is_symlink() or snapshot.parent.resolve() != root:
                    raise ValueError('snapshot outside root')
                key = snapshot / 'manifest.json'
                bindings.setdefault(key, []).append((begun, ended))
        if len(counts) != 1:
            return {'status': 'unverified', 'reason': 'run_schedule_count_conflict'}
        observed_count, = counts
        if expected_count is not None and expected_count != observed_count:
            return {'status': 'unverified', 'reason': 'expected_evidence_conflict'}
        if expected_tags is not None and len(expected_tags) != observed_count:
            return {'status': 'unverified', 'reason': 'expected_evidence_conflict'}
        zero_games = observed_count == 0
        manifests = sorted(bindings)
    except (OSError, ValueError, TypeError, SnapshotArchiveOffline):
        return {'status': 'unverified', 'reason': 'invalid_run_context_or_storage'}
    valid, partial, invalid = [], 0, 0
    missing_starts, with_schedule = 0, []
    for path in manifests:
        try:
            if path.is_symlink() or path.parent.is_symlink() or path.stat().st_size > 4_000_000:
                raise ValueError('invalid manifest')
            raw = path.read_bytes()
            manifest = strict_json(raw)
            if manifest.get('snapshot_role') != 'production':
                raise ValueError('bound snapshot is not production')
            at = _timestamp(manifest.get('created_at'))
            if not at or manifest.get('target_date') != target_date or manifest.get('domain') != 'nba':
                raise ValueError('invalid identity')
            if not any(begun <= at <= ended for begun, ended in bindings[path]) or at > as_of:
                raise ValueError('seal outside bound run')
            roster = manifest.get('game_tags')
            if (not isinstance(roster, list) or not roster or
                    any(not isinstance(t, str) or not TAG.fullmatch(t) or len(set(t.split('_'))) != 2 for t in roster)
                    or len(set(roster)) != len(roster)):
                raise ValueError('invalid tags')
            if manifest.get('completeness') == 'partial':
                partial += 1
                continue
            if manifest.get('completeness') != 'complete' or manifest.get('blocked_game_tags'):
                raise ValueError('invalid completeness')
            files = manifest.get('files')
            if not isinstance(files, list):
                raise ValueError('invalid file list')
            def checked(name):
                entries = [f for f in files if isinstance(f, dict) and f.get('name') == name]
                file = path.parent / name
                if len(entries) != 1 or file.is_symlink() or file.stat().st_size > 4_000_000:
                    raise ValueError('invalid file')
                data = file.read_bytes()
                if (len(data) != entries[0].get('bytes') or hashlib.sha256(data).hexdigest() != entries[0].get('sha256')
                        or file.read_bytes() != data):
                    raise ValueError('file mismatch')
                return data
            payload = {}
            for tag in roster:
                payload[tag] = (checked(f'nba_game_data_{tag}.json'), checked(f'Sportsbet_Odds_{tag}.json'))
                if not all(payload[tag]):
                    raise ValueError('missing clocks')
                text = checked(f'Game_{tag}_Full_Analysis.md').decode('utf-8', errors='replace')
                if len(text) < 2000 or '[FILL]' in text:
                    raise ValueError('incomplete report')
            for name in ('NBA_All_SGM_Report.txt', 'NBA_Banker_Report.txt'):
                if not checked(name):
                    raise ValueError('empty file')
            tip = strict_json(checked('Tip_Off_Times.sealed.json'))
            missing, witnessed = _starts(tip, roster, payload, target_date, at)
            if path.read_bytes() != raw:
                raise ValueError('changing manifest')
            missing_starts = max(missing_starts, missing)
            with_schedule.append(witnessed)
            valid.append(frozenset(roster))
        except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError, OverflowError):
            invalid += 1
    if zero_games:
        return ({'status': 'ambiguous', 'reason': 'zero_games_with_seal'} if valid or partial or invalid
                else {'status': 'zero_games', 'identity_verified': expected_tags is not None})
    if len(set(valid)) > 1:
        return {'status': 'ambiguous', 'reason': 'conflicting_production_seals'}
    if not valid:
        if invalid:
            return {'status': 'unverified', 'reason': 'invalid_seal', 'invalid_seals': invalid}
        if partial:
            return {'status': 'partial', 'partial_seals': partial}
        return {'status': 'missing', 'reason': 'no_production_seal', 'expected_games': observed_count}
    roster = valid[0]
    if invalid:
        return {'status': 'unverified', 'reason': 'invalid_competing_seal', 'invalid_seals': invalid}
    if len(roster) != observed_count:
        return {'status': 'unverified', 'reason': 'scheduled_count_mismatch',
                'expected_games': observed_count, 'sealed_games': len(roster)}
    if missing_starts:
        return {'status': 'unverified', 'reason': 'untrusted_starts', 'missing_starts': missing_starts,
                'expected_games': observed_count, 'sealed_games': len(roster)}
    if expected_tags is not None:
        return {'status': 'covered' if roster == expected_tags else 'mismatch',
                'expected_games': len(expected_tags), 'sealed_games': len(roster)}
    if all(with_schedule):
        return {'status': 'covered', 'evidence': 'paired_schedule_times',
                'expected_games': observed_count, 'sealed_games': len(roster)}
    return {'status': 'unverified', 'reason': 'expected_identities_unavailable',
            'expected_games': observed_count, 'sealed_games': len(roster)}
