"""Durable, locked append-only learning event chains. Hashes provide integrity, not authenticity."""
from __future__ import annotations
import fcntl
import hashlib
import json
import os
import re
import stat
from pathlib import Path
import tempfile
from contextlib import contextmanager

ZERO = '0' * 64
MAX_CHAIN_BYTES = 128 * 1024 * 1024

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)

def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def atomic_replace(path, raw):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '.')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
        fsync_dir(path.parent)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

class Chain:
    def __init__(self, root, name):
        self.dir = Path(root) / 'learning'
        self.log = self.dir / (name + '.jsonl')
        self.head = self.dir / (name + '.head.json')
        self.backup = self.dir / (name + '.head.bak.json')
        self.lock = self.dir / ('.' + name + '.lock')

    @contextmanager
    def locked(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        # Repeat sync on retries: a prior mkdir may have succeeded before fsync failed.
        for directory in (self.dir, self.dir.parent, self.dir.parent.parent): fsync_dir(directory)
        with self.lock.open('a') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield self

    def verify(self, *, repair_head=False):
        rows = []
        prev = ZERO
        try:
            fd = os.open(self.log, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        except FileNotFoundError:
            fd = None
        if fd is not None:
            try:
                before = os.fstat(fd)
                if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_CHAIN_BYTES:
                    raise ValueError('invalid chain log')
                chunks, count = [], 0
                while True:
                    chunk = os.read(fd, min(1024 * 1024, MAX_CHAIN_BYTES - count + 1))
                    if not chunk: break
                    chunks.append(chunk); count += len(chunk)
                    if count > MAX_CHAIN_BYTES: raise ValueError('chain log too large')
                after = os.fstat(fd)
                if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) or count != before.st_size:
                    raise ValueError('chain log changed during read')
                raw = b''.join(chunks)
            finally:
                os.close(fd)
            if raw and not raw.endswith(b'\n'): raise ValueError('truncated chain')
            for line in raw.splitlines():
                try:
                    row = json.loads(line)
                    h = row.pop('hash')
                    if row['seq'] != len(rows) + 1 or type(row['seq']) is not int or row['prev_hash'] != prev:
                        raise ValueError('invalid sequence or previous hash')
                    expected = hashlib.sha256((prev + canonical(row)).encode()).hexdigest()
                    if h != expected: raise ValueError('invalid event hash')
                    row['hash'] = h
                    if line != canonical(row).encode(): raise ValueError('noncanonical chain event')
                    rows.append(row); prev = h
                except (KeyError, TypeError, json.JSONDecodeError) as exc:
                    raise ValueError('invalid chain event') from exc
        expected = {'seq': len(rows), 'hash': prev}
        heads = []
        for head in (self.head, self.backup):
            try:
                mode = os.lstat(head).st_mode
            except FileNotFoundError:
                heads.append(None)
                continue
            except OSError as exc:
                raise ValueError('invalid chain head') from exc
            if not stat.S_ISREG(mode):
                raise ValueError('invalid chain head')
            else:
                try:
                    value = json.loads(head.read_text())
                    if (not isinstance(value, dict) or set(value) != {'seq', 'hash'}
                            or type(value['seq']) is not int or value['seq'] < 0
                            or not isinstance(value['hash'], str)
                            or not re.fullmatch(r'[0-9a-f]{64}', value['hash'])):
                        raise ValueError('invalid chain head')
                    heads.append(value)
                except (OSError, json.JSONDecodeError) as exc:
                    raise ValueError('invalid chain head') from exc
        if heads != [expected, expected]:
            previous = {'seq': len(rows) - 1, 'hash': rows[-2]['hash'] if len(rows) > 1 else ZERO}
            if repair_head and rows and (heads == [previous, expected] or
                                         (len(rows) == 1 and heads == [None, expected])):
                atomic_replace(self.head, (canonical(expected) + '\n').encode())
            elif heads != [None, None] or rows:
                raise ValueError('chain head mismatch')
        return rows

    def checkpoint(self, rows):
        head = {'seq': len(rows), 'hash': rows[-1]['hash'] if rows else ZERO}
        raw = (canonical(head) + '\n').encode()
        atomic_replace(self.backup, raw)
        atomic_replace(self.head, raw)

    def append(self, rows, event):
        prev = rows[-1]['hash'] if rows else ZERO
        row = dict(event, seq=len(rows) + 1, prev_hash=prev)
        row['hash'] = hashlib.sha256((prev + canonical(row)).encode()).hexdigest()
        with self.log.open('ab') as f:
            f.write((canonical(row) + '\n').encode()); f.flush(); os.fsync(f.fileno())
        fsync_dir(self.dir)
        rows.append(row)
        self.checkpoint(rows)
        return row

def verify_chain(root, name='registrations'):
    """Verify a chain while holding its writer lock."""
    chain = Chain(root, name)
    with chain.locked():
        return chain.verify()
