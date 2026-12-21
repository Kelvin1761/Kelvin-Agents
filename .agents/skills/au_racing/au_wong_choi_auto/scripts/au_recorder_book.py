"""Short-lived read index for AU Betfair recorded quotes. Never stores outcomes."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path


def _stamp(st):
    if not stat.S_ISREG(st.st_mode):
        raise OSError("recorder source is not a regular file")
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


class RecorderBook:
    """One run, one current file. Cache only original lines and proof of their complete source.

    Reopen on every call. Reject a file that changes while being read and never
    use an old file on a read failure. Large logs retain streaming behaviour.
    """

    MAX_BYTES = 64 * 1024 * 1024
    MAX_LINES = 100_000

    def __init__(self):
        self._entry = None

    def read(self, path: Path, markets, *, skip_blank=False):
        markets = dict.fromkeys(markets)
        path = Path(path)
        flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags), "rb") as src:
            stamp = _stamp(os.fstat(src.fileno()))
            keep = False
            if self._entry and self._entry[0] == (path, stamp):
                _, index, digest, size, blank = self._entry
            else:
                self._entry = None
                index, blank, size = {}, False, 0
                sha = hashlib.sha256()
                keep = stamp[2] <= self.MAX_BYTES
                for i, line in enumerate(src, 1):
                    sha.update(line)
                    size += len(line)
                    if keep and (size > self.MAX_BYTES or i > self.MAX_LINES):
                        keep = False
                        index = {k: v for k, v in index.items() if k in markets}
                    if not line.strip():
                        blank = True
                        continue
                    try:
                        market = json.loads(line).get("market")
                    except json.JSONDecodeError as exc:
                        # 記錄器追加緊：最後一行未寫完（冇換行）或者檔案已經變咗 → 交返重試
                        # （Astra 2026-12-21 port4 第二輪）。完整行壞咗先係真錯，照拋。
                        if not line.endswith(b"\n") or _stamp(path.lstat()) != stamp:
                            raise OSError("recorder changed during read") from exc
                        raise
                    if keep or market in markets:
                        index.setdefault(market, []).append(line)
                if size != stamp[2]:
                    raise OSError("recorder length changed")
                digest = sha.hexdigest()
            if blank and not skip_blank:
                raise ValueError("empty recorder line")
            rows = [json.loads(line) for k in markets for line in index.get(k, ())]
            if _stamp(os.fstat(src.fileno())) != stamp or _stamp(path.lstat()) != stamp:
                self._entry = None
                raise OSError("recorder changed during read")
            if keep:
                self._entry = ((path, stamp), index, digest, size, blank)
            return rows, digest, size
