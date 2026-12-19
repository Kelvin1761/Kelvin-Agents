"""Read-only, bounded NBA daily-review health counts; never runs or repairs AI.

The caller supplies the *active NBA reviews directory* and explicit Sydney
calendar days. A numeric review is a prerequisite, not proof of a completed
postgame or permission to retry. Results intentionally contain no content.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
from zoneinfo import ZoneInfo

SYDNEY = ZoneInfo('Australia/Sydney')
MAX_BYTES = 2 * 1024 * 1024
MAX_DAYS = 3


def _read(path: Path):
    """Read one regular file without following its final symlink; detect mutation."""
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return 'missing', None
    except OSError:
        return 'unreadable', None
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
            return 'unreadable', None
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            raw = stream.read(MAX_BYTES + 1)
        after = os.fstat(fd)
        try:
            current = os.lstat(path)
        except OSError:
            return 'changing', None
        if ((current.st_dev, current.st_ino) != (after.st_dev, after.st_ino)
                or (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns)):
            return 'changing', None
        if len(raw) > MAX_BYTES:
            return 'unreadable', None
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError, RecursionError):
            return 'invalid', None
        return ('ok', data) if isinstance(data, dict) else ('invalid', None)
    except OSError:
        return 'unreadable', None
    finally:
        os.close(fd)


def _timestamp(value):
    try:
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return t if t.utcoffset() is not None else None
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None


def _present(path):
    try:
        os.lstat(path)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True  # Unknown is not absent.


def numeric_status(report, day, now):
    """Use the same dated NBA settlement checks for an audit or a pending writer."""
    if (not isinstance(report, dict) or report.get('version') != 'post-review-sports-v1'
            or report.get('domain') != 'nba' or report.get('date') != day
            or not isinstance(report.get('summary'), dict) or not isinstance(report.get('reconciliation'), dict)):
        return 'numeric_invalid'
    # Optional sections are consumed by the deterministic fact checker. Reject
    # malformed containers before any retry can send them to a writer.
    if any(key in report and not isinstance(report[key], dict)
           for key in ('meta', 'featured_summary')):
        return 'numeric_invalid'
    for key in ('cohorts', 'meetings'):
        rows = report.get(key, [])
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            return 'numeric_invalid'
    stamp = _timestamp(report.get('generated_at'))
    legs = report['summary'].get('legs')
    rec = report['reconciliation']
    settled, unsettled = rec.get('legs_settled'), rec.get('featured_unsettled')
    if (not stamp or stamp > now or stamp.astimezone(SYDNEY).date() < date.fromisoformat(day)
            or any(type(n) is not int or n < 0 for n in (legs, settled, unsettled))):
        return 'numeric_invalid'
    if legs == 0:
        return 'no_numeric_events'
    if rec.get('ok') is not True or legs != settled or unsettled != 0:
        return 'numeric_unverified'
    return 'numeric_ok'


def audit(root, days, *, now=None, grace_seconds=600, pending_seconds=3600):
    """Return aggregate reason counts only. All dates are Sydney calendar dates.

    No directory walk or archive discovery. Missing numeric files cannot prove
    either an expected event or a missing AI report. Caller owns scheduling.
    """
    now = now or datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError('now must be aware')
    if type(grace_seconds) is not int or not 0 <= grace_seconds <= 86400:
        raise ValueError('invalid grace')
    if type(pending_seconds) is not int or not 60 <= pending_seconds <= 86400:
        raise ValueError('invalid pending age')
    if not isinstance(days, (list, tuple)) or not days or len(days) > MAX_DAYS:
        raise ValueError('supply one to three distinct days')
    today = now.astimezone(SYDNEY).date()
    try:
        parsed = [date.fromisoformat(d) for d in days]
    except (ValueError, TypeError):
        raise ValueError('invalid day') from None
    if (len(set(parsed)) != len(parsed) or any(d.isoformat() != raw for d, raw in zip(parsed, days))
            or any(not 0 <= (today - d).days < MAX_DAYS for d in parsed)):
        raise ValueError('days must be unique and within the last three Sydney days')
    root = Path(root)
    counts = Counter()
    for day in days:
        # A lock vetoes judgment even when old; stale-lock recovery is not ours.
        if _present(root / f'.{day}.ai.lock'):
            counts['ai_in_progress_or_locked'] += 1
            continue
        state, report = _read(root / f'{day}.json')
        if state != 'ok':
            counts['numeric_' + state] += 1
            continue
        status = numeric_status(report, day, now)
        if status != 'numeric_ok':
            counts[status] += 1
            continue
        stamp = _timestamp(report['generated_at'])
        if (now - stamp).total_seconds() < grace_seconds:
            counts['numeric_recent'] += 1
            continue
        state, ai = _read(root / f'{day}.ai.json')
        # The lock may have appeared while we read the numeric/AI files.
        if _present(root / f'.{day}.ai.lock'):
            counts['ai_in_progress_or_locked'] += 1
            continue
        if state != 'ok':
            counts['ai_' + state] += 1
            continue
        at = _timestamp(ai.get('generated_at'))
        status = ai.get('status')
        if (ai.get('version') != 'review-ai-v2' or ai.get('domain') != 'nba' or ai.get('date') != day
                or not at or at > now or not isinstance(ai.get('narrative'), str)
                or not ai['narrative'].strip() or status not in ('ok', 'partial', 'fallback', 'gemini_failed')):
            counts['ai_invalid'] += 1
        elif at < stamp:
            counts['ai_older_than_numeric'] += 1
        elif status != 'ok' or ai.get('writer_pending') is True or ai.get('review_pending') is True:
            counts['ai_pending_old' if (now - at).total_seconds() >= pending_seconds else 'ai_pending_recent'] += 1
        else:
            counts['ai_ok'] += 1
    return {'domain': 'nba', 'days_checked': len(days), 'counts': dict(sorted(counts.items())),
            'diagnostic_only': True}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reviews-dir', type=Path, required=True, help='active NBA reviews directory')
    parser.add_argument('--day', action='append', required=True, help='Sydney YYYY-MM-DD; repeat at most three times')
    parser.add_argument('--grace-seconds', type=int, default=600)
    parser.add_argument('--pending-seconds', type=int, default=3600)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(audit(args.reviews_dir, args.day, grace_seconds=args.grace_seconds,
                               pending_seconds=args.pending_seconds), sort_keys=True))
    except ValueError as exc:
        parser.error(str(exc))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
