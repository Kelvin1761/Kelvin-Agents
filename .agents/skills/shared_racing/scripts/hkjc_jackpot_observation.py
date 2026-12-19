"""Bounded best-effort wrapper for a single HKJC pre-race observation."""
from datetime import datetime, timedelta, timezone
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import hkjc_jackpot_capture as capture


def observe(folder, root, now, *, max_seconds=55):
    """Return only an enumerated status/detail; never request work outside the window."""
    started = time.monotonic()
    try:
        if (type(max_seconds) not in (int, float) or not math.isfinite(max_seconds)
                or not 0 < max_seconds <= 55):
            return {'status': 'skipped', 'detail': 'invalid_limit'}
        if not isinstance(now, datetime) or now.utcoffset() is None:
            return {'status': 'skipped', 'detail': 'invalid_clock'}
        now = now.astimezone(timezone.utc)
        folder = capture._folder(folder)
        root = capture._folder(root)
        day, _, starts = capture._schedule(folder)
        if not starts or now.astimezone(capture.HK).date() != day:
            return {'status': 'skipped', 'detail': 'outside_day'}
        first = min(starts)
        if first.utcoffset() is None:
            return {'status': 'skipped', 'detail': 'invalid_schedule'}
        left = (first - now).total_seconds() - (time.monotonic() - started)
        if left <= max_seconds:
            return {'status': 'skipped', 'detail': 'outside_window'}
        try:
            existing = capture.read_summary(folder, root=root, now=now)
        except (ValueError, OSError):
            return {'status': 'skipped', 'detail': 'invalid_receipt'}
        if existing is not None:
            return {'status': 'skipped', 'detail': 'already_observed'}
        left = (first - now).total_seconds() - (time.monotonic() - started)
        if left <= max_seconds:
            return {'status': 'skipped', 'detail': 'outside_window'}
        process = subprocess.Popen([sys.executable, str(Path(capture.__file__).resolve()), str(folder),
                                    '--root', str(root), '--owner-pid', str(os.getpid()),
                                    '--limit', str(max_seconds)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
        timed_out = False
        try:
            code = process.wait(timeout=max_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            code = None
        finally:
            if timed_out:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                # Do not block the caller indefinitely if the OS cannot reap.
                return {'status': 'failed', 'detail': 'reap_failed'}
        if timed_out:
            return {'status': 'failed', 'detail': 'timeout'}
        if code != 0:
            return {'status': 'failed', 'detail': 'capture_failed'}
        after = now + timedelta(seconds=time.monotonic() - started)
        try:
            current = capture.read_summary(folder, root=root, now=after)
        except (ValueError, OSError):
            return {'status': 'failed', 'detail': 'invalid_receipt'}
        return ({'status': 'ok', 'detail': 'observed'} if current is not None
                else {'status': 'failed', 'detail': 'missing_receipt'})
    except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError,
            subprocess.SubprocessError):
        return {'status': 'failed', 'detail': 'unavailable'}
