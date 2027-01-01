"""Read-only AU schedule evidence. No effects on scoring.
`confirmed_abandoned` 亦係 au_betting 封存注單結算認「逐場取消」嘅唯一證據（AU-2）。"""
from contextlib import ExitStack
from datetime import date, datetime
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
# 夜班（核賽果之前）另外抓一次 AllRacing 記低嘅當日中途取消；只補原檔冇列嘅場次。
EVENING_ABANDONED_FILE = 'Race_Abandoned_Evening.json'
EVENING_KEYS = {'source', 'venue', 'fetched_at', 'events', 'abandoned'}


def _unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def _read_regular(path, *, dir_fd=None, strict=False):
    source = path.name if dir_fd is not None else path
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except FileNotFoundError:
        return 'board_missing', None
    except OSError:
        if strict:
            raise
        return 'board_unreadable', None
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
            if strict:
                raise OSError('證據檔唔可讀')
            return 'board_unreadable', None
        with os.fdopen(fd, 'rb', closefd=False) as handle:
            raw = handle.read(MAX_BYTES + 1)
        after, current = os.fstat(fd), os.lstat(source, dir_fd=dir_fd)
        if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                or (current.st_dev, current.st_ino) != (after.st_dev, after.st_ino)):
            if strict:
                raise OSError('證據檔讀取期間改變')
            return 'board_changing', None
        if len(raw) > MAX_BYTES:
            return 'board_unreadable', None
        return "ok", raw
    except OSError:
        if strict:
            raise
        return 'board_unreadable', None
    finally:
        os.close(fd)


def read_object(path):
    state, raw = _read_regular(path)
    if state != "ok":
        return state, None
    return _object(raw)


def _object(raw):
    try:
        doc = json.loads(raw, object_pairs_hook=_unique_keys)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return "board_invalid", None
    return ("ok", doc) if isinstance(doc, dict) else ("board_invalid", None)


def timetable(folder, venue, races, now, day):
    """Require the entire stated race inventory, even for an estimated time window."""
    return _timetable(read_object(folder / RACE_START_TIMES_FILE), venue, races, now, day)


def _timetable(document, venue, races, now, day):
    if not isinstance(now, datetime) or now.utcoffset() is None:
        return None
    state, times = document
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


def meeting_id(value):
    """Calendar day, verbatim venue and last race number from a single directory name."""
    if not isinstance(value, str) or not value.isprintable():
        return None
    match = re.fullmatch(r'([0-9]{4}-[0-9]{2}-[0-9]{2}) ([^/\\]+) Race 1-([1-9][0-9]?)', value)
    if not match:
        return None
    day, venue, count = match.groups()
    if not venue.strip() or venue != venue.strip():
        return None
    try:
        date.fromisoformat(day)
    except ValueError:
        return None
    return day, venue, int(count)


def _same_directory(path, fd):
    current = os.lstat(path)
    return stat.S_ISDIR(current.st_mode) and os.path.samestat(current, os.fstat(fd))


def confirmed_abandoned(folder, now, *, strict=False):
    """Only unambiguous prior-day cancellations may reduce the expected results."""
    folder = Path(folder)
    identity = meeting_id(folder.name)
    if not identity or not isinstance(now, datetime) or now.utcoffset() is None:
        return set()
    day, venue, count = identity
    if now.astimezone(SYD).date().isoformat() <= day:
        return set()
    try:
        # Pin the containing directory and meeting across reads. Reject a moved directory,
        # including a swap to a link that points back to the very same inode.
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        with ExitStack() as cleanup:
            parent = os.open(folder.parent, flags)
            cleanup.callback(os.close, parent)
            fd = os.open(folder.name, flags, dir_fd=parent)
            cleanup.callback(os.close, fd)
            confirmed = _confirmed(folder, fd, day, venue, count, now, strict=strict)
            if _same_directory(folder.parent, parent) and _same_directory(folder, fd):
                return confirmed
            if strict:
                raise OSError("證據目錄讀取期間改變")
    except (OSError, ValueError, NotImplementedError, AttributeError):
        if strict:
            raise
    return set()


def _confirmed(folder, fd, day, venue, count, now, *, strict=False):
    races = range(1, count + 1)
    board = folder / RACE_START_TIMES_FILE
    state, record = _read_regular(board, dir_fd=fd, strict=strict)
    if state != "ok":
        return set()
    document = _object(record)
    if strict and document[0] != "ok":
        raise ValueError("時間表格式無效")
    info = _timetable(document, venue, races, now, day)
    if not info:
        return set()
    starts, cancelled, fetched, events = info
    # 原檔冇列取消時，成個原檔其他條件照樣要過晒，先至睇夜班新檔。
    if (not starts or fetched.astimezone(SYD).date().isoformat() != day
            or not isinstance(events, dict) or set(events) != {str(n) for n in races}
            # The producer stores only an event ID and optional Sky channel.
            # Contradictory status or scratch metadata is not evidence of cancellation.
            or any(not isinstance(row, dict) or set(row) - {"id", "sky"}
                   or type(row.get('id')) is not int or row['id'] <= 0
                   or (row.get("sky") is not None and (not isinstance(row["sky"], str)
                       or not row["sky"].isprintable() or not row["sky"] or row["sky"].strip() != row["sky"]))
                   for row in events.values()) or len({x['id'] for x in events.values()}) != len(events)):
        return set()
    # 夜班新檔：壞咗／缺咗／讀唔到一律當冇證據（唔跟 strict 拋錯），只補原檔冇列嘅場次。
    evening = folder / EVENING_ABANDONED_FILE
    late_state, late_raw = _read_regular(evening, dir_fd=fd)
    extra = (_evening(late_raw, venue, races, now, day, events) - cancelled) if late_state == "ok" else set()
    if not cancelled and not extra:
        return set()
    sheet = folder / 'Race_Results_Reflector.md'
    status, raw = _read_regular(sheet, dir_fd=fd, strict=strict)
    if status not in ("ok", "board_missing"):
        return set()
    if status == "ok":
        try:
            sections = {int(n) for n in re.findall(
                r"^##[ \t]+Race[ \t]+(\d+)\b", raw.decode("utf-8-sig").replace("\r", "\n"), re.M | re.I)}
        except (UnicodeError, ValueError):
            return set()
        if sections & cancelled:
            return set()
        if sections & extra:        # 賽果有嗰場 = 新檔唔可信，成份新檔作廢
            extra = set()
    # Don't grant an exemption if either file changed across the inventory check.
    if (_read_regular(board, dir_fd=fd, strict=strict) != (state, record)
            or _read_regular(sheet, dir_fd=fd, strict=strict) != (status, raw)):
        return set()
    if extra and _read_regular(evening, dir_fd=fd) != (late_state, late_raw):
        extra = set()
    return cancelled | extra


def _evening(raw, venue, races, now, day, events):
    """夜班新檔 → 取消場號；任何唔合格 = set()。events id 要同原檔逐場完全一致。"""
    state, doc = _object(raw)
    if state != "ok" or set(doc) != EVENING_KEYS:
        return set()
    abandoned, rows = doc['abandoned'], doc['events']
    if (doc['source'] != 'sportsbet-allracing' or doc['venue'] != venue
            or not isinstance(abandoned, list) or not abandoned
            or any(type(n) is not int or n not in races for n in abandoned)
            or len(set(abandoned)) != len(abandoned)
            or not isinstance(rows, dict) or set(rows) != set(events)
            or any(not isinstance(rows[k], dict) or set(rows[k]) != {'id'}
                   or type(rows[k]['id']) is not int or rows[k]['id'] != events[k]['id'] for k in events)):
        return set()
    try:
        fetched = _time(doc['fetched_at'])
        if fetched > now or fetched.astimezone(SYD).date().isoformat() != day:
            return set()
    except (TypeError, ValueError, OverflowError):
        return set()
    return set(abandoned)
