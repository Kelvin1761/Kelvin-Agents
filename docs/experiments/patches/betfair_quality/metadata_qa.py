"""Metadata-only AU Betfair window audit; no outcome/price inputs or writes.

Accepts ONE already de-identified, outcome-free, dev-only metadata projection;
never opens the logger's raw catalogue, snapshots, or settle files. The date
must appear in an explicit allowlist, validated before payload use.
"""
from __future__ import annotations
import json
import os
import stat
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing/au_betfair'))
from au_betfair_logger import WINDOWS  # noqa: E402 -- canonical registered windows only

MAX_ROWS = 200_000
CAT_KEYS = frozenset({'market', 'type', 'start'})
SNAP_KEYS = frozenset({'market', 'start', 'ts', 'status', 'inplay', 'delayed'})


def _day(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _time(value):
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return value.astimezone(timezone.utc) if value.tzinfo is not None else None
    except ValueError:
        return None


def audit(day, allowlist, payload):
    """Return counts; do not render keys, timestamps, quote values or content."""
    if (not _day(day) or not isinstance(allowlist, (list, tuple, set, frozenset))
            or not allowlist or not all(_day(x) for x in allowlist) or day not in allowlist):
        return {'status': 'blocked', 'reason': 'dev_allowlist_required'}
    if (not isinstance(payload, dict) or set(payload) != {'date', 'catalogue', 'snapshots'}
            or payload['date'] != day):
        return {'status': 'blocked', 'reason': 'projection_scope_invalid'}
    cats, snaps = payload['catalogue'], payload['snapshots']
    if not isinstance(cats, list) or not isinstance(snaps, list) or max(len(cats), len(snaps)) > MAX_ROWS:
        return {'status': 'blocked', 'reason': 'projection_size_or_type'}
    # Reject extra fields, including all outcomes, prices, participants, names.
    if any(not isinstance(x, dict) or set(x) != CAT_KEYS for x in cats) or any(
            not isinstance(x, dict) or set(x) != SNAP_KEYS for x in snaps):
        return {'status': 'blocked', 'reason': 'projection_fields_invalid'}
    counts = {name: 0 for name in ('catalogue_rows', 'win_markets', 'nonwin_or_unknown_type',
        'invalid_market', 'duplicate_market', 'invalid_start', 'start_other_day', 'snapshot_rows',
        'unknown_market', 'invalid_snapshot_time', 'start_mismatch', 'inplay_true', 'inplay_unknown',
        'not_open', 'delay_unknown', 'delayed', 'window_t60', 'window_t15', 'window_t5',
        'all_three_windows')}
    counts['catalogue_rows'], counts['snapshot_rows'] = len(cats), len(snaps)
    index, seen = {}, set()
    for row in cats:
        market = row['market']
        if not isinstance(market, str) or not market or len(market) > 128:
            counts['invalid_market'] += 1
            continue
        if market in seen:
            counts['duplicate_market'] += 1
            index.pop(market, None)
            continue
        seen.add(market)
        if row['type'] != 'WIN':
            counts['nonwin_or_unknown_type'] += 1
            continue
        start = _time(row['start'])
        if not start:
            counts['invalid_start'] += 1
            continue
        if start.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() != day:
            counts['start_other_day'] += 1
            continue
        index[market] = start
    counts['win_markets'] = len(index)
    found = {key: set() for key in WINDOWS}
    for row in snaps:
        market = row['market']
        if not isinstance(market, str) or market not in index:
            counts['unknown_market'] += 1
            continue
        start = index[market]
        if _time(row['start']) != start:
            counts['start_mismatch'] += 1
            continue
        ts = row['ts']
        if type(ts) is not int or not 0 <= ts <= 253402300799999:
            counts['invalid_snapshot_time'] += 1
            continue
        if row['inplay'] is not False:
            counts['inplay_true' if row['inplay'] is True else 'inplay_unknown'] += 1
            continue
        if row['status'] != 'OPEN':
            counts['not_open'] += 1
            continue
        if row['delayed'] is True:
            counts['delayed'] += 1
        elif row['delayed'] is not False:
            counts['delay_unknown'] += 1
        delta_ms = int(start.timestamp() * 1000) - ts
        for window, (early, late) in WINDOWS.items():
            if late * 60_000 <= delta_ms <= early * 60_000:
                found[window].add(market)
    for window in WINDOWS:
        counts['window_' + window] = len(found[window])
    counts['all_three_windows'] = len(set.intersection(*(found[k] for k in WINDOWS)))
    return {'status': 'metadata_only', 'counts': counts,
            'not_verified': ['source_identity', 'source_quote_time', 'actual_start', 'settlement',
                             'bsp', 'spread', 'book_percentage', 'protocol_quality_gates', 'holdout_isolation'],
            'no_outcomes_read': True}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--control-root', required=True, help='sealed AU learning split control root')
    parser.add_argument('--day', required=True, help='explicit sealed AU dev date')
    parser.add_argument('--metadata', required=True, help='PRE-FILTERED, outcome-free metadata projection')
    args = parser.parse_args(argv)
    sys.path.insert(0, str(ROOT / '.agents/skills/shared_wong_choi'))
    try:
        from learning_split import read_split
        split = read_split(Path(args.control_root), 'au')
        if not _day(args.day) or args.day not in split['keys']:
            print(json.dumps({'status': 'blocked', 'reason': 'dev_allowlist_required'}))
            return 2
        path = Path(args.metadata)
        if path.is_symlink():
            raise ValueError('bad metadata path')
        fd = os.open(str(path), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > 8 * 1024 * 1024:
                raise ValueError('bad metadata size')
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                raw = stream.read(8 * 1024 * 1024 + 1)
                after = os.fstat(fd)
                if (st.st_size, st.st_mtime_ns, st.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
                    raise ValueError('metadata changed')
        finally:
            os.close(fd)
        def unique(pairs):
            out = {}
            for key, value in pairs:
                if key in out:
                    raise ValueError('duplicate key')
                out[key] = value
            return out
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError('bad metadata size')
        payload = json.loads(raw, object_pairs_hook=unique)
        result = audit(args.day, split['keys'], payload)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError, AttributeError, OverflowError):
        result = {'status': 'blocked', 'reason': 'input_unverified'}
    print(json.dumps(result, sort_keys=True))
    return 0 if result['status'] == 'metadata_only' else 2


if __name__ == '__main__':
    raise SystemExit(main())
