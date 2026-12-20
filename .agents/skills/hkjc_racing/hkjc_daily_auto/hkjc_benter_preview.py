"""Read-only HKJC Benter preview; never writes sealed or training evidence."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import hkjc_benter_stage2 as win
import hkjc_benter_place as place

ROOT = Path(__file__).resolve().parents[4]
for directory in (ROOT, ROOT / '.agents/skills', ROOT / '.agents/skills/shared_racing/scripts',
                  ROOT / '.agents/skills/shared_wong_choi',
                  ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))


# 56 meetings took 20.5 s on first read. Give one isolated read + a final
# source check headroom, with no extension to any scoring or release deadline.
PREVIEW_TIMEOUT = 45


def _read_history(path):
    from shared_wong_choi.immutable_snapshot import bounded_regular_read
    return bounded_regular_read(path)


def _ledger_revision(path):
    try:
        state = path.stat()
    except FileNotFoundError:
        return None
    return state.st_dev, state.st_ino, state.st_size, state.st_mtime_ns, state.st_ctime_ns


def _unavailable(meeting, history, candidates, rows, now):
    """Veto stale identity, time and pool status without changing frozen prices."""
    import hkjc_exotic_shadow as shadow

    if not rows:
        return set()
    fields, invalid = {}, set()
    for row in rows:
        number = str(row["race"])
        try:
            runners = row["runners"]
            if not isinstance(runners, list) or not all(
                    isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip()
                    for item in runners):
                raise ValueError("invalid runner identity")
            numbers = [int(str(item["no"])) for item in runners]
            if len(numbers) < 2 or min(numbers) < 1 or len(set(numbers)) != len(numbers):
                raise ValueError("invalid runner numbers")
            field = {"horse_numbers": sorted(numbers),
                     "horse_names": {str(n): item["name"] for n, item in zip(numbers, runners)},
                     "start_at": candidates[row["race"]][0][1].isoformat()}
            if fields.setdefault(number, field) != field:
                invalid.add(number)
        except (ValueError, KeyError, IndexError, TypeError, OverflowError):
            invalid.add(number)
    for number in invalid:
        fields.pop(number, None)
    vetoed = invalid.union(shadow.quote_vetoes(meeting, fields, as_of=now) if fields else ())
    hidden = set()
    for row in rows:
        number = str(row["race"])
        if number in vetoed or not shadow._live_field(
                history, fields, number, now, need_place=row["arm"] != "hkjc_win_t10"):
            hidden.add((row["race"], row["arm"]))
    return hidden


def build_preview(meeting, now, *, data_root, clock=None, verify=None):
    import model_probability as model
    from wongchoi_paths import prediction_snapshot_dir

    if now.utcoffset() is None:
        raise ValueError('timezone required')
    meeting = Path(meeting)
    day, venue = meeting.name[:10], meeting.name[11:]
    if day != now.astimezone(win.HK).date().isoformat():
        raise ValueError('not today in Hong Kong')
    ledger = Path(data_root) / 'HKJC_Benter_Stage2.jsonl'
    ledger_revision = _ledger_revision(ledger)
    records = win._read_records(ledger)
    version = model.model_id('hkjc')
    prior, _ = model.collect('hkjc', Path(data_root), until=day, fail_offline=True)
    prior = [r for r in prior if r['date'] < day]
    coefficients = {'hkjc_win_t10': win.fit_alpha_beta(records, day, version, Path(data_root)),
                    'hkjc_pla_t10': place.fit_records(records, day, version, Path(data_root))}
    # Gather current observations after cold historical I/O, not before it.
    if clock:
        ready = clock()
        if ready.utcoffset() is None or ready < now or ready.astimezone(win.HK).date().isoformat() != day:
            raise ValueError('clock changed while reading history')
        now = ready
    path = meeting / 'HKJC_Odds_History.json'
    raw = _read_history(path)
    history = json.loads(raw)
    win.validate_history(history, day, venue)
    def current_snapshots(at):
        location = prediction_snapshot_dir(meeting, 'Prediction_Snapshots')
        return win.scoring_candidates(location, as_of=at)
    candidates = current_snapshots(now)
    output = []
    for number, snapshots in sorted(candidates.items()):
        post = snapshots[0][1]
        if post.astimezone(win.HK).date().isoformat() != day or now >= post:
            continue
        cutoff = min(now, post - timedelta(minutes=10))
        try:
            quote = win.select_quote(history, number, post, cutoff=cutoff)
            selected = win.select_scoring_snapshot(snapshots, quote)
            if selected is None:
                continue
            created, _, logic, _, logic_bytes = selected
            scored = model._hkjc_logic_rows(logic.parent, number, verified_bytes=logic_bytes)
            for arm, module in (('hkjc_win_t10', win), ('hkjc_pla_t10', place)):
                try:
                    result = module.compute_stage2(arm, {'model': model, 'model_version': version,
                        'prior': prior, 'day': day, 'history': history, 'coef': coefficients[arm],
                        'allow_uncalibrated': True},
                        {'scored': scored, 'number': number, 'post': post, 'created': created}, cutoff)
                    output.append({'meeting': meeting.name, 'race': number, 'arm': arm,
                        'quote_at': result['quote']['captured_at'], 'locked': now >= post - timedelta(minutes=10),
                        'k': result.get('k'), 'warmup': coefficients[arm].get('calibration', coefficients[arm].get('version')),
                        'runners': [{'no': n, 'name': name, 'f': result['f'][n] if result['f'] is not None else None,
                                     'pi': result['pi'][n], 'p': result['p'][n] if result['p'] is not None else None}
                                    for n, name in result['names'].items()]})
                except (ValueError, KeyError, TypeError, OverflowError):
                    continue
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            continue
    hidden = _unavailable(meeting, history, candidates, output, now)
    output = [row for row in output if (row["race"], row["arm"]) not in hidden]
    if verify is not None:
        selected = tuple(output)
        def confirm(at):
            if (at < now or current_snapshots(at) != candidates
                    or _ledger_revision(ledger) != ledger_revision
                    or model.model_id('hkjc') != version
                    or _unavailable(meeting, history, candidates, selected, at)
                    or _read_history(path) != raw):
                raise ValueError('inputs changed during preview')
        def recheck(read_clock):
            at = read_clock()
            confirm(at)
            checked = read_clock()
            if checked < at:
                raise ValueError('clock moved backward')
            if checked > at:
                confirm(checked)
            final = read_clock()
            # A later entry already in the feed may have become effective during either read.
            active = {str(row["race"]) for row in selected}
            if any(now < win.timestamp(snap["captured_at"]) <= final and active.intersection(snap["races"])
                   for snap in history["snapshots"]):
                raise ValueError('new quote effective during preview')
            if final < checked or final.astimezone(win.HK).date().isoformat() != day:
                raise ValueError('publication time changed')
            for row in selected:
                post = candidates[row["race"]][0][1]
                if final >= post or row["locked"] != (final >= post - timedelta(minutes=10)):
                    raise ValueError('race crossed cutoff during preview')
        verify.append(recheck)
    return {'day': day, 'generated_at': now.isoformat(), 'label': 'Shadow・未驗證・未入分・賽前預覽', 'races': output}


def trigger_kv_flush():
    try:
        from benter_kv_push import spawn_flush
        spawn_flush()
    except Exception:
        pass  # Preview generation must remain independent of publication.


def write_preview(root, now=None, *, clock=None):
    """Return False when an eligible meeting failed; the worker can retry."""
    from hkjc_racing_engine.live_priors import hk_today
    clock = clock or ((lambda: now) if now is not None else (lambda: datetime.now(win.HK)))
    root = Path(root)
    day = hk_today().isoformat()
    success = True
    for meeting in root.glob(day + '_*'):
        if not meeting.is_dir():
            continue
        try:
            if meeting.is_symlink():
                raise ValueError('linked meeting')
            checks = []
            payload = build_preview(meeting, clock(), data_root=root, clock=clock, verify=checks)
            fd, name = tempfile.mkstemp(prefix='.benter-preview-', dir=meeting)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump(payload, f, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
                    f.write('\n')
                if payload.get("races") and len(checks) != 1:
                    raise ValueError('unverified preview inputs')
                for check in checks:
                    check(clock)
                os.replace(name, meeting / 'HKJC_Benter_Preview.json')
                trigger_kv_flush()
            finally:
                if os.path.exists(name):
                    os.unlink(name)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
            success = False
            print(f'Benter preview warning: {day}: {type(exc).__name__}', file=sys.stderr)
    return success


def throttled_worker(root, timeout=PREVIEW_TIMEOUT, interval=120):
    import fcntl
    import subprocess
    import time
    root = Path(root)
    with (root / '.hkjc-benter-preview.lock').open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 'busy'
        lock.seek(0)
        saved = lock.read().strip()
        repeated = saved.startswith('failed:')
        try:
            last = float(saved.removeprefix('failed:'))
        except ValueError:
            last = 0
        now = time.time()
        # One prompt retry after a failure. Further failures use the normal interval.
        cooldown = min(30, interval) if last < 0 and not repeated else interval
        if 0 <= now - abs(last) < cooldown:
            return 'throttled'
        lock.seek(0)
        lock.truncate()
        lock.write(str(now))
        lock.flush()
        try:
            result = subprocess.run([sys.executable, __file__, '--compute', str(root)], timeout=timeout, check=True,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            if result.stderr:
                print(result.stderr.decode('utf-8', errors='replace'), file=sys.stderr, end='')
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, OSError) as exc:
            lock.seek(0)
            lock.truncate()
            end = time.time()
            lock.write(f'failed:{end}' if repeated or last < 0 else str(-end))
            lock.flush()
            # Forward only the child’s standard day/error notices. Never expose paths or tracebacks.
            import re
            details = getattr(exc, 'stderr', None)
            if isinstance(details, bytes):
                for line in details[-1500:].decode('utf-8', errors='replace').splitlines()[-4:]:
                    if re.fullmatch(r'Benter preview warning: [0-9]{4}-[0-9]{2}-[0-9]{2}: [A-Za-z]{1,48}', line):
                        print(line, file=sys.stderr)
            print(f'Benter preview warning: {type(exc).__name__} elapsed={max(0, time.time()-now):.1f}s', file=sys.stderr)
            return 'failed'
    return 'ok'


if __name__ == '__main__':
    if sys.argv[1] == '--compute':
        sys.exit(0 if write_preview(Path(sys.argv[2])) else 1)
    elif sys.argv[1] == '--worker':
        throttled_worker(Path(sys.argv[2]))
