"""Detached bounded follow-up for existing review and health jobs; no network."""
import argparse
import fcntl
import json
import os
import signal
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone


def _record_failure(root, stage, exc):
    folder = Path(root) / 'learning'
    folder.mkdir(parents=True, exist_ok=True)
    payload = {'stage': stage, 'error': f'{type(exc).__name__}: {exc}'[:500],
               'at': datetime.now(timezone.utc).isoformat()}
    fd, name = tempfile.mkstemp(dir=folder, prefix='.research-failure-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False)
            f.write('\n')
        os.replace(name, folder / 'research_update_failure.json')
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _worker_running(root):
    """True if another worker holds the update lock right now (non-blocking probe)."""
    lock_path = Path(root) / 'learning' / '.research_update.lock'
    if not lock_path.exists():
        return False
    try:
        with lock_path.open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(lock, fcntl.LOCK_UN)
    except OSError:
        return False
    return False


def launch(root, *, mode):
    if mode not in ('health', 'all'):
        raise ValueError('invalid worker mode')
    # Tests never spawn background processes unless explicitly mocked.
    if os.environ.get('PYTEST_CURRENT_TEST'):
        return False
    if _worker_running(root):
        # 已有 worker 揸住鎖：唔再疊加進程，佢做完就會反映最新決定（Astra 12-21）。
        return False
    try:
        subprocess.Popen([sys.executable, '-B', __file__, '--root', str(root), '--mode', mode],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
    except OSError as exc:
        _record_failure(root, 'launch', exc)
        raise
    return True


def _bounded(call, seconds=45):
    """One isolated worker, one timer. Convert cancellation outside input handlers."""
    if type(seconds) is not int or seconds <= 0:
        raise ValueError('invalid research time budget')

    class _Deadline(BaseException):
        # TimeoutError is an OSError and is routinely caught by source readers.
        # The signal must also survive optional stages catching Exception.
        pass

    def timeout(_signum, _frame):
        raise _Deadline()

    if signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
        raise RuntimeError('another timer is active')
    old = signal.signal(signal.SIGALRM, timeout)
    try:
        signal.alarm(seconds)
        return call()
    except _Deadline:
        raise TimeoutError('research update task exceeded time budget') from None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def _research_config(root):
    """Optional local opt-in; paths are never inferred or fetched remotely."""
    path = Path(root) / 'learning' / 'research_config.json'
    if not path.exists():
        return None
    if path.stat().st_size > 16384:
        raise ValueError('research config too large')
    config = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(config, dict) or set(config) != {'nba_early_dev_pack'}:
        raise ValueError('invalid research config')
    value = config['nba_early_dev_pack']
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError('NBA dev pack path must be absolute')
    return config


def _write_status(path, value):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.research-update-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, sort_keys=True)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _screen_progress(screen):
    """Expose only known screen aggregates; triage is not a dev verdict."""
    states = {'blocked_no_verified_full_dev', 'empty', 'missing_queue', 'invalid_input'}
    count_keys = {'blocked_full_dev_unverified', 'blocked_no_dev_adapter', 'pending_review'}
    if not isinstance(screen, dict):
        return {'state': 'unknown', 'evaluated': None, 'triage_counts': None}
    state = screen.get('status')
    state = state if isinstance(state, str) and state in states else 'unknown'
    evaluated = screen.get('evaluated')
    if type(evaluated) is not int or evaluated < 0:
        evaluated = None
    counts = screen.get('counts')
    if (not isinstance(counts, dict) or any(key not in count_keys for key in counts)
            or any(type(value) is not int or value < 0 for value in counts.values())):
        counts = None
    else:
        counts = dict(sorted(counts.items()))
    return {'state': state, 'evaluated': evaluated, 'triage_counts': counts}


def run(root, *, mode='all', wait_seconds=90):
    root = Path(root)
    learning = root / 'learning'
    learning.mkdir(parents=True, exist_ok=True)
    status_path = learning / 'research_update_status.json'
    with (learning / '.research_update.lock').open('a') as lock:
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError('research update lock timed out')
                time.sleep(0.1)
        try:
            previous = json.loads(status_path.read_text(encoding='utf-8'))
            tasks = previous.get('tasks') if isinstance(previous, dict) else {}
            if not isinstance(tasks, dict):
                tasks = {}
        except (OSError, ValueError):
            tasks = {}
        result = {'version': 1, 'mode': mode, 'started_at': datetime.now(timezone.utc).isoformat(),
                  'tasks': tasks, 'status': 'running'}
        _write_status(status_path, result)
        try:
            import daily_data_health
            _bounded(lambda: daily_data_health.daily_refresh(root))
            result['tasks']['daily_data_health'] = {'status': 'ok', 'completed_at': datetime.now(timezone.utc).isoformat()}
        except Exception as exc:  # noqa: BLE001 - optional sidecar must remain observable
            result['tasks']['daily_data_health'] = {'status': 'error', 'error': f'{type(exc).__name__}: {exc}'[:500],
                                                     'completed_at': datetime.now(timezone.utc).isoformat()}
        if mode == 'all':
            try:
                import research_loop
                config = _research_config(root)
                report = _bounded(lambda: research_loop.daily_refresh(root, config=config)
                                  if config else research_loop.daily_refresh(root))
                screen_status = report['dev_screen']['status']
                failed = (screen_status == 'invalid_input' or report.get('approval_check') != 'ok' or
                          report.get('nba_early_dev_coverage', {}).get('status') == 'invalid_or_unavailable')
                result['tasks']['research_loop'] = {'status': 'error' if failed else 'ok',
                                                    'execution_status': 'error' if failed else 'ok',
                                                    'research_progress': _screen_progress(report['dev_screen']),
                                                    'screen_status': screen_status,
                                                    'approval_check': report.get('approval_check'),
                                                    'completed_at': datetime.now(timezone.utc).isoformat()}
            except Exception as exc:  # noqa: BLE001
                result['tasks']['research_loop'] = {'status': 'error', 'execution_status': 'error',
                                                  'research_progress': _screen_progress(None),
                                                  'error': f'{type(exc).__name__}: {exc}'[:500],
                                                  'completed_at': datetime.now(timezone.utc).isoformat()}
        result['completed_at'] = datetime.now(timezone.utc).isoformat()
        result['status'] = 'error' if any(x['status'] == 'error' for x in result['tasks'].values()) else 'ok'
        _write_status(status_path, result)
        return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--mode', choices=('all', 'health'), required=True)
    a = p.parse_args()
    try:
        result = run(a.root, mode=a.mode)
    except Exception as exc:  # noqa: BLE001 - detached process must expose fatal errors
        _record_failure(a.root, 'worker', exc)
        return 1
    return 0 if result['status'] == 'ok' else 1


if __name__ == '__main__':
    raise SystemExit(main())
