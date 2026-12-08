"""Durable, locked append-only learning event chains. Hashes provide integrity, not authenticity."""
from __future__ import annotations
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
from contextlib import contextmanager

ZERO = '0' * 64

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
        with self.lock.open('a') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield self

    def verify(self):
        rows = []
        prev = ZERO
        if self.log.exists():
            raw = self.log.read_bytes()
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
        for head in (self.head, self.backup):
            if not head.exists():
                if rows or self.head.exists() or self.backup.exists(): raise ValueError('missing chain head')
            else:
                try:
                    if json.loads(head.read_text()) != expected: raise ValueError('chain head mismatch')
                except (OSError, json.JSONDecodeError) as exc:
                    raise ValueError('invalid chain head') from exc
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
