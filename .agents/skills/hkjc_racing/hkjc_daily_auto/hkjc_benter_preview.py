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
for directory in (ROOT, ROOT / '.agents/skills/shared_racing/scripts',
                  ROOT / '.agents/skills/shared_wong_choi',
                  ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))


def build_preview(meeting, now, *, data_root):
    import model_probability as model
    from wongchoi_paths import prediction_snapshot_dir

    if now.utcoffset() is None:
        raise ValueError('timezone required')
    meeting = Path(meeting)
    day, venue = meeting.name[:10], meeting.name[11:]
    if day != now.astimezone(win.HK).date().isoformat():
        raise ValueError('not today in Hong Kong')
    history = json.loads((meeting / 'HKJC_Odds_History.json').read_text(encoding='utf-8'))
    win.validate_history(history, day, venue)
    records = win._read_records(Path(data_root) / 'HKJC_Benter_Stage2.jsonl')
    version = model.model_id('hkjc')
    prior, _ = model.collect('hkjc', Path(data_root), until=day, fail_offline=True)
    prior = [r for r in prior if r['date'] < day]
    coefficients = {'hkjc_win_t10': win.fit_alpha_beta(records, day, version, Path(data_root)),
                    'hkjc_pla_t10': place.fit_records(records, day, version, Path(data_root))}
    candidates = win.scoring_candidates(prediction_snapshot_dir(meeting, 'Prediction_Snapshots'), as_of=now)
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
            if not scored:
                continue
            # 係數同封印一樣用已登記口徑；基本面機率就只准用同一個有效模型嘅往績，未夠日數照報冇。
            same_model = model.effective_model_races(prior, next(iter(scored.values()))['effective_id'])
            for arm, module in (('hkjc_win_t10', win), ('hkjc_pla_t10', place)):
                try:
                    result = module.compute_stage2(arm, {'model': model, 'model_version': version,
                        'prior': same_model, 'day': day, 'history': history, 'coef': coefficients[arm],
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
    return {'day': day, 'generated_at': now.isoformat(), 'label': 'Shadow・未驗證・未入分・賽前預覽', 'races': output}


def trigger_kv_flush():
    try:
        from benter_kv_push import spawn_flush
        spawn_flush()
    except Exception:
        pass  # Preview generation must remain independent of publication.


def write_preview(root, now=None):
    from hkjc_racing_engine.live_priors import hk_today
    now = now or datetime.now(win.HK)
    root = Path(root)
    day = hk_today().isoformat()
    success = True
    for meeting in root.glob(day + '_*'):
        if not meeting.is_dir():
            continue
        try:
            payload = build_preview(meeting, now, data_root=root)
            fd, name = tempfile.mkstemp(prefix='.benter-preview-', dir=meeting)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump(payload, f, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
                    f.write('\n')
                os.replace(name, meeting / 'HKJC_Benter_Preview.json')
                trigger_kv_flush()
            finally:
                if os.path.exists(name):
                    os.unlink(name)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            success = False
            print(f'Benter preview warning: {day}: {type(exc).__name__}', file=sys.stderr)
    return success


def throttled_worker(root, timeout=20, interval=120):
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
