"""Append-only shadow slip ledger.  Callers supply the isolated v1 root.

This module does not read legacy data or publish anything; adapters own those
boundaries.  A decision is immutable, while settlements are evidence events.
"""
from contextlib import contextmanager
from datetime import date, datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import warnings


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')


def evidence_hash(value):
    """Hash content, excluding ledger metadata, not evidence capture times."""
    return hashlib.sha256(_canonical({k: v for k, v in value.items()
                                      if k not in ('evidence_hash', 'recorded_at')})).hexdigest()


def slip_id(day, policy_version, book, slot):
    day = date.fromisoformat(day).isoformat()
    if any(not isinstance(x, str) or not x for x in (policy_version, book, slot)):
        raise ValueError('policy version, book and slot are required')
    return hashlib.sha256(_canonical([day, policy_version, book, slot])).hexdigest()


def _day(value):
    day = value.get('day')
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError('day must be an ISO date')
    return day


@contextmanager
def _lock(root, day, timeout=2.0):
    directory = Path(root) / 'locks'
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / (day + '.lock')).open('a') as stream:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError('shadow ledger lock timed out')
                time.sleep(min(.05, max(0, deadline - time.monotonic())))
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def _rows(path):
    if not path.exists():
        return []
    data = path.read_bytes()
    lines = data.splitlines(keepends=True)
    rows = []
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except (ValueError, UnicodeDecodeError):
            if index == len(lines) - 1 and not line.endswith(b'\n'):
                warnings.warn(f'incomplete JSONL tail ignored: {path}', RuntimeWarning)
                break
            raise
    return rows


def _append(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        stream.seek(0)
        data = stream.read()
        if data and not data.endswith(b'\n'):
            last = data.rfind(b'\n') + 1
            try:
                json.loads(data[last:])
            except (ValueError, UnicodeDecodeError):
                warnings.warn(f'incomplete JSONL tail removed: {path}', RuntimeWarning)
                stream.truncate(last)
            else:
                stream.write(b'\n')
        stream.write(_canonical(value) + b'\n')
        stream.flush()
        os.fsync(stream.fileno())


def _prepare(value):
    value = dict(value)
    day = _day(value)
    if not isinstance(value.get('slip_id'), str) or not value['slip_id']:
        raise ValueError('slip_id is required')
    digest = evidence_hash(value)
    if 'evidence_hash' in value and value['evidence_hash'] != digest:
        raise ValueError('incorrect evidence hash')
    value['evidence_hash'] = digest
    value['recorded_at'] = datetime.now(timezone.utc).isoformat()
    return day, value


def append_decision(root, decision):
    day, value = _prepare(decision)
    root = Path(root)
    with _lock(root, day):
        path = root / 'decisions' / (day + '.jsonl')
        for old in _rows(path):
            if old['slip_id'] == value['slip_id']:
                if old['evidence_hash'] == value['evidence_hash']:
                    return 'duplicate'
                _append(root / 'conflicts' / (day + '.jsonl'),
                        {'kind': 'decision', 'slip_id': value['slip_id'],
                         'existing_hash': old['evidence_hash'], 'incoming': value})
                return 'conflict'
        _append(path, value)
    return 'appended'


def append_settlement(root, event):
    day, value = _prepare(event)
    root = Path(root)
    with _lock(root, day):
        path = root / 'settlements' / (day + '.jsonl')
        for old in reversed(_rows(path)):
            if old['slip_id'] == value['slip_id']:
                if old['evidence_hash'] == value['evidence_hash']:
                    return 'duplicate'
                break
        _append(path, value)
    return 'appended'


def _instant(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('as_of must have a timezone')
    return parsed.astimezone(timezone.utc)


def project(root, day, as_of=None):
    day = _day({'day': day})
    cutoff = _instant(as_of) if as_of is not None else None
    with _lock(root, day):
        decisions = _rows(Path(root) / 'decisions' / (day + '.jsonl'))
        events = _rows(Path(root) / 'settlements' / (day + '.jsonl'))
    def visible(row):
        return cutoff is None or _instant(row['recorded_at']) <= cutoff
    latest = {}
    for event in events:
        if visible(event):
            latest[event['slip_id']] = event
    return [{'decision': row, 'settlement': latest.get(row['slip_id'])}
            for row in decisions if visible(row)]


def write_report(root, day, report):
    """Atomically replace a report while holding the same per-day lock."""
    day = _day({'day': day})
    with _lock(root, day):
        directory = Path(root) / 'reports'
        directory.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=directory, prefix='.' + day + '-')
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(_canonical(report) + b'\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, directory / (day + '.json'))
        finally:
            if os.path.exists(name):
                os.unlink(name)
