"""Read one offsite attempt independently of drill, journal and cleanup writes."""
from __future__ import annotations

import json
import os
import re
import stat
from datetime import date, datetime
from pathlib import Path

_ATTEMPT = re.compile(r"attempt-([1-9][0-9]{0,8})\.json")


def _unique(pairs):
    doc = dict(pairs)
    if len(doc) != len(pairs):
        raise ValueError("duplicate attempt member")
    return doc


def latest(root: Path, now: float, day: date | None = None) -> dict | None:
    """Latest *start* by scheduler day and numeric attempt. Never return error text."""
    root = Path(root)
    try:
        directory = root / "runs/central"
        try:
            children = list(directory.iterdir())
        except FileNotFoundError:
            return None
        for folder in sorted(children, key=lambda p: p.name, reverse=True):
            if not re.fullmatch(r"\d{4}-\d\d-\d\d", folder.name):
                continue
            if day is not None and folder.name != day.isoformat():
                continue
            target = folder / "offsite-backup"
            if folder.is_symlink() or target.is_symlink():
                raise ValueError("redirected attempt")
            try:
                paths = [p for p in target.iterdir() if p.name.startswith("attempt-") and p.suffix == ".json"]
            except FileNotFoundError:
                continue
            if not paths:
                continue
            receipt_day = date.fromisoformat(folder.name)
            if any(not _ATTEMPT.fullmatch(p.name) for p in paths):
                raise ValueError("unknown attempt")
            path = max(paths, key=lambda p: int(_ATTEMPT.fullmatch(p.name).group(1)))
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    raise ValueError("unexpected receipt type")
                raw = f.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("oversized attempt")
            doc = json.loads(raw, object_pairs_hook=_unique)
            state = doc["state"]
            started = datetime.fromisoformat(doc["started_at"])
            if (state not in {"ok", "failed", "running"} or doc.get("status", state) != state
                    or started.tzinfo is None or started.date() != receipt_day or started.timestamp() > now):
                raise ValueError("inconsistent receipt")
            if state == "running":
                if doc.get("completed_at") is not None:
                    raise ValueError("incomplete update")
                end = started
            else:
                if state == "ok" and (doc.get("error") or doc.get("error_class")):
                    raise ValueError("conflicting result")
                end = datetime.fromisoformat(doc["completed_at"])
                if end.tzinfo is None or not started.timestamp() <= end.timestamp() <= now:
                    raise ValueError("completion time")
            return {"state": state, "timestamp": end.timestamp(), "path": str(path)}
        return None
    except (OSError, KeyError, ValueError, TypeError, OverflowError, RecursionError):
        return {"state": "invalid"}
