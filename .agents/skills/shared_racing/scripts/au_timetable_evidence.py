"""Read-only AU schedule evidence for diagnostics. No effects on scoring or settlement."""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import stat
from zoneinfo import ZoneInfo

from fixed_q_evidence import _time
from sportsbet_race_times import RACE_START_TIMES_FILE

SYD = ZoneInfo('Australia/Sydney')
MAX_BYTES = 16 * 1024 * 1024


def _unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def _read_regular(path):
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    except FileNotFoundError:
        return 'board_missing', None
    except OSError:
        return 'board_unreadable', None
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
            return 'board_unreadable', None
        with os.fdopen(fd, 'rb', closefd=False) as handle:
            raw = handle.read(MAX_BYTES + 1)
        after, current = os.fstat(fd), os.lstat(path)
        if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                or (current.st_dev, current.st_ino) != (after.st_dev, after.st_ino)):
            return 'board_changing', None
        if len(raw) > MAX_BYTES:
            return 'board_unreadable', None
        return "ok", raw
    except OSError:
        return 'board_unreadable', None
    finally:
        os.close(fd)


def read_object(path):
    state, raw = _read_regular(path)
    if state != "ok":
        return state, None
    try:
        doc = json.loads(raw, object_pairs_hook=_unique_keys)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return "board_invalid", None
    return ("ok", doc) if isinstance(doc, dict) else ("board_invalid", None)


def timetable(folder, venue, races, now, day):
    """Require the entire stated race inventory, even for an estimated time window."""
    if not isinstance(now, datetime) or now.utcoffset() is None:
        return None
    state, times = read_object(folder / RACE_START_TIMES_FILE)
    if state != 'ok':
        return None
    starts, abandoned = times.get('races'), times.get('abandoned')
    if (times.get('source') != 'sportsbet-allracing' or times.get('venue') != venue
            or not isinstance(starts, dict) or not isinstance(abandoned, list)
            or any(type(n) is not int or n not in races for n in abandoned)
            or len(set(abandoned)) != len(abandoned)
            or set(starts) != {str(n) for n in races if n not in abandoned}):
        return None
    try:
        fetched = _time(times['fetched_at'])
        if fetched > now:
            return None
        if any(type(epoch) is not int or datetime.fromtimestamp(epoch, SYD).date().isoformat() != day
               for epoch in starts.values()):
            return None
        return starts, set(abandoned), fetched, times.get('events')
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def confirmed_abandoned(folder, now):
    """A cancellation may reduce expected results only for an identified, complete card.

    No remaining dated start, conflicting finishes, ambiguous venue, stale day,
    duplicate event or unreadable evidence leaves the original denominator in place.
    """
    folder = Path(folder)
    match = re.fullmatch(r'(\d{4}-\d\d-\d\d) (.+) Race 1-([1-9]\d?)', folder.name)
    if not match or folder.is_symlink() or folder.parent.is_symlink() or not folder.is_dir():
        return set()
    day, venue, count = match.groups()
    if (not isinstance(now, datetime) or now.utcoffset() is None
            or now.astimezone(SYD).date().isoformat() <= day):
        return set()
    races = range(1, int(count) + 1)
    info = timetable(folder, venue, races, now, day)
    if not info:
        return set()
    starts, cancelled, fetched, events = info
    if (not starts or not cancelled or fetched.astimezone(SYD).date().isoformat() != day
            or not isinstance(events, dict) or set(events) != {str(n) for n in races}
            # The producer stores only an event ID and optional Sky channel.
            # Contradictory status or scratch metadata is not evidence of cancellation.
            or any(not isinstance(row, dict) or set(row) - {"id", "sky"}
                   or type(row.get('id')) is not int or row['id'] <= 0
                   for row in events.values()) or len({x['id'] for x in events.values()}) != len(events)):
        return set()
    sheet = folder / 'Race_Results_Reflector.md'
    status, raw = _read_regular(sheet)
    if status not in ("ok", "board_missing"):
        return set()
    if status == "ok":
        try:
            sections = re.findall(r"^##[ \t]+Race[ \t]+(\d+)\b", raw.decode("utf-8-sig"), re.M | re.I)
            if any(int(n) in cancelled for n in sections):
                return set()
        except (UnicodeError, ValueError):
            return set()
    # Don't grant an exemption if either file changed across the inventory check.
    if (timetable(folder, venue, races, now, day) != info
            or _read_regular(sheet) != (status, raw)):
        return set()
    return cancelled
