"""Optional, bounded timing events on a caller-supplied anonymous file descriptor."""
import json
import math
import os
import signal
import stat
import time
from datetime import datetime, timezone

ENV = 'WC_HKJC_SHADOW_TIMER_FD'
_STEPS = {'copy', 'extract', 'facts', 'freeze_stats', 'logic', 'auto_scoring', 'data_health', 'compliance', 'drift_review'}
_ARMS = {'new', 'legacy'}
_MAX_LINE = 512
_MAX_BYTES = 64 * 1024


def stop_owned_group(process):
    """Only for a child launched via start_new_session=True, never an inherited group."""
    pid = process.pid
    if type(pid) is not int or pid <= 1 or pid == os.getpgrp():
        raise ValueError('invalid isolated shadow group')
    try:
        # A worker can exit without waiting for its own descendants.
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _timer_ns():
    # macOS Python 3.9 time.monotonic_ns() uses a different epoch per
    # interpreter. Parent, runner and orchestrator need a common clock.
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC)


def pass_fds():
    """Return only a pre-opened anonymous writable regular file."""
    import fcntl
    try:
        raw = os.environ.get(ENV, '')
        if not raw.isascii() or not raw.isdigit():
            return ()
        fd = int(raw)
        if fd <= 2:
            return ()
        info = os.fstat(fd)
        flags = fcntl.fcntl(fd, fcntl.F_GETFL)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 0 or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) & 0o077 or flags & os.O_ACCMODE == os.O_RDONLY):
            return ()
        return (fd,)
    except (OSError, ValueError, OverflowError):
        return ()


def _emit(arm, step, event, ok=None):
    try:
        if arm not in _ARMS or step not in _STEPS or (event == 'end' and type(ok) is not bool):
            return
        fds = pass_fds()
        if not fds:
            return
        row = {'arm': arm, 'step': step, 'event': event,
               'at': datetime.now(timezone.utc).isoformat(), 'monotonic_ns': _timer_ns()}
        if event == 'end':
            row['ok'] = ok
        raw = (json.dumps(row, separators=(',', ':'), allow_nan=False) + '\n').encode('ascii')
        if len(raw) <= _MAX_LINE:
            os.write(fds[0], raw)
    except (OSError, ValueError, TypeError, OverflowError):
        pass


def begin(arm, step):
    _emit(arm, step, 'begin')


def end(arm, step, *, ok=True):
    _emit(arm, step, 'end', ok)


def collect(file, *, timed_out=False):
    """Strictly decode paired events; malformed or ambiguous input raises ValueError."""
    if type(timed_out) is not bool:
        raise ValueError('invalid timeout flag')
    try:
        file.seek(0)
        raw = file.read(_MAX_BYTES + 1)
        if isinstance(raw, str):
            raw = raw.encode('utf-8')
        if not isinstance(raw, bytes) or len(raw) > _MAX_BYTES:
            raise ValueError('invalid timing data size')
        if raw and not raw.endswith(b'\n'):
            raise ValueError('incomplete timing data')
        events = []
        seen = set()
        active = None
        last_ns = -1
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError('duplicate timing field')
                result[key] = value
            return result
        for line in raw.splitlines():
            if not line or len(line) + 1 > _MAX_LINE:
                raise ValueError('invalid timing line')
            row = json.loads(line, object_pairs_hook=unique)
            if not isinstance(row, dict) or row.get('event') not in {'begin', 'end'}:
                raise ValueError('invalid timing event')
            expected = {'arm', 'step', 'event', 'at', 'monotonic_ns'} | ({'ok'} if row['event'] == 'end' else set())
            if (set(row) != expected or row['arm'] not in _ARMS or row['step'] not in _STEPS
                    or type(row['monotonic_ns']) is not int or row['monotonic_ns'] < 0 or row['monotonic_ns'] < last_ns
                    or (row['event'] == 'end' and type(row['ok']) is not bool)):
                raise ValueError('invalid timing fields')
            if not isinstance(row['at'], str):
                raise ValueError('invalid timing timestamp')
            stamp = datetime.fromisoformat(row['at'].replace('Z', '+00:00'))
            if stamp.utcoffset() is None or stamp.utcoffset().total_seconds() != 0:
                raise ValueError('invalid timing timestamp')
            last_ns = row['monotonic_ns']
            key = (row['arm'], row['step'])
            if row['event'] == 'begin':
                if active is not None or key in seen:
                    raise ValueError('ambiguous timing begin')
                seen.add(key)
                active = row
            else:
                if active is None or (active['arm'], active['step']) != key:
                    raise ValueError('unpaired timing end')
                if stamp < datetime.fromisoformat(active['at'].replace('Z', '+00:00')):
                    raise ValueError('reversed wall clock')
                seconds = (row['monotonic_ns'] - active['monotonic_ns']) / 1e9
                if not math.isfinite(seconds):
                    raise ValueError('invalid duration')
                events.append({'name': 'scratched_' + '_'.join(key), 'started_at': active['at'],
                               'finished_at': row['at'], 'seconds': seconds,
                               'result': 'complete' if row['ok'] else 'failed'})
                active = None
        if active:
            # The collection time is an upper bound, not the exact kill time.
            end_ns = _timer_ns()
            ended = datetime.now(timezone.utc)
            if end_ns < active['monotonic_ns'] or ended < datetime.fromisoformat(active['at'].replace('Z', '+00:00')):
                raise ValueError('invalid timing clock')
            events.append({'name': 'scratched_' + '_'.join((active['arm'], active['step'])),
                           'started_at': active['at'], 'finished_at': ended.isoformat(),
                           'seconds': (end_ns - active['monotonic_ns']) / 1e9,
                           'result': 'timeout' if timed_out else 'interrupted'})
        return events
    except (OSError, TypeError, KeyError, UnicodeError, OverflowError, json.JSONDecodeError) as exc:
        raise ValueError('invalid timing data') from exc
