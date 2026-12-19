"""Atomic cache updates shared by parallel HKJC race workers on macOS."""
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile


def read_records(path, *, merging=False):
    if os.environ.get("WC_HKJC_SHADOW") == "1":
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            records = json.load(f)
        return records if isinstance(records, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}
    except OSError:
        if merging:
            raise  # A temporary read error must never delete the last good cache.
        return {}


def merge_record(path, key, record, replace):
    # Lock a stable sibling, not the cache inode we replace. Read under that
    # lock and update exactly one record, never a stale worker's full image.
    if os.environ.get("WC_HKJC_SHADOW") == "1":
        return
    path = Path(path)
    temp = None
    try:
        with path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            records = read_records(path, merging=True)
            if not replace(records.get(key)):
                return
            records[key] = record
            with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
                temp = Path(tmp.name)
                json.dump(records, tmp, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(temp, path)
            temp = None
    except (OSError, ValueError, TypeError) as exc:
        print(f"⚠️ 未能保存資料快取 {path.name}（{type(exc).__name__}）", file=sys.stderr)
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
