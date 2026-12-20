"""In-run memoization and per-day persistent cache for NBA ledger/postgame readers.

Two layers, both strictly read-through and lossless:
1. ``in_run_cache()``: process-local, context-scoped memoization for a single
   postgame / tracker / tracking pass. Keys include ``(realpath, dev, ino, size,
   mtime_ns, ctime_ns)`` so any mid-run file rewrite invalidates immediately.
   Because it uses ``ContextVar``, ``fork`` workers inherit warm parent entries
   copy-on-write without mutating parent state.
2. ``DayCache``: per-day JSON files under a sibling ``cache/<namespace>/``
   directory (never ``reports/`` or ``ledger/``). Every entry records full input
   file fingerprints ``(size, mtime_ns, sha256)`` and a code fingerprint hashing
   the relevant source files plus an explicit schema/version token. Any input
   edit, result correction, or code revision invalidates the entry automatically.
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

CACHE_SCHEMA = "nba-day-cache/v1"
_HASH_CHUNK_BYTES = 1 << 20
_MAX_IN_RUN_JSON_ENTRIES = 4096
_MAX_IN_RUN_DAY_CACHE_ENTRIES = 1024
_CODE_FILE_HASH_CACHE: dict[tuple[str, int, int], str] = {}


@dataclass
class _RunCache:
    sha256: dict[tuple[str, int, int, int, int, int], str] = field(default_factory=dict)
    json_docs: dict[tuple[str, int, int, int, int, int], Any] = field(default_factory=dict)
    day_cache: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    values: dict[tuple[Any, ...], Any] = field(default_factory=dict)


_ACTIVE_RUN_CACHE: contextvars.ContextVar[_RunCache | None] = contextvars.ContextVar(
    "nba_ledger_active_run_cache", default=None
)


def active_run_cache() -> _RunCache | None:
    return _ACTIVE_RUN_CACHE.get()


@contextlib.contextmanager
def in_run_cache() -> Iterator[_RunCache]:
    """Activate in-run memoization; nested calls reuse the active cache."""
    existing = _ACTIVE_RUN_CACHE.get()
    if existing is not None:
        yield existing
        return
    cache = _RunCache()
    token = _ACTIVE_RUN_CACHE.set(cache)
    try:
        yield cache
    finally:
        _ACTIVE_RUN_CACHE.reset(token)


def stat_key(path: Path) -> tuple[str, int, int, int, int, int] | None:
    """Return a strong stat identity for ``path``, or None if missing/unreadable."""
    try:
        st = Path(path).stat()
        resolved = os.path.realpath(path)
    except OSError:
        return None
    return (resolved, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of ``path`` (memoized within ``in_run_cache``)."""
    path = Path(path)
    run = _ACTIVE_RUN_CACHE.get()
    key = stat_key(path) if run is not None else None
    if run is not None and key is not None and key in run.sha256:
        return run.sha256[key]
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(_HASH_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    hex_digest = digest.hexdigest()
    if run is not None and key is not None:
        run.sha256[key] = hex_digest
    return hex_digest


def file_fingerprint(path: Path | None) -> dict[str, Any] | None:
    """Return ``{size, mtime_ns, sha256}`` for ``path``, or None if absent."""
    if path is None:
        return None
    path = Path(path)
    try:
        st = path.stat()
    except OSError:
        return None
    try:
        sha = file_sha256(path)
    except OSError:
        return None
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": sha}


def fingerprint_matches(path: Path | None, expected: Any) -> bool:
    """Verify ``path`` still matches a stored ``file_fingerprint``."""
    if path is None:
        return expected is None
    if not isinstance(expected, dict):
        return False
    path = Path(path)
    try:
        st = path.stat()
    except OSError:
        return False
    if st.st_size != expected.get("size") or st.st_mtime_ns != expected.get("mtime_ns"):
        return False
    try:
        return file_sha256(path) == expected.get("sha256")
    except OSError:
        return False


def _source_file_sha256(path: Path) -> str:
    resolved = os.path.realpath(path)
    st = Path(path).stat()
    key = (resolved, st.st_size, st.st_mtime_ns)
    cached = _CODE_FILE_HASH_CACHE.get(key)
    if cached is not None:
        return cached
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    _CODE_FILE_HASH_CACHE[key] = digest
    return digest


def code_fingerprint(namespace: str, *source_files: Path, version: str = "1") -> str:
    """Deterministic fingerprint of schema + explicit version + source file bytes."""
    h = hashlib.sha256()
    h.update(f"{CACHE_SCHEMA}|{namespace}|{version}\n".encode("utf-8"))
    all_files = {Path(__file__).resolve(), *(Path(p).resolve() for p in source_files)}
    for src in sorted(all_files, key=lambda p: str(p)):
        try:
            file_hash = _source_file_sha256(src)
        except OSError:
            file_hash = "missing"
        h.update(f"{src.name}:{file_hash}\n".encode("utf-8"))
    return h.hexdigest()


def read_json_cached(path: Path) -> Any:
    """Read and parse JSON from ``path``; memoized when ``in_run_cache`` is active.

    Callers must treat the returned object as read-only.
    """
    path = Path(path)
    run = _ACTIVE_RUN_CACHE.get()
    if run is None:
        return json.loads(path.read_text(encoding="utf-8"))
    key = stat_key(path)
    if key is not None and key in run.json_docs:
        return run.json_docs[key]
    data = json.loads(path.read_text(encoding="utf-8"))
    if key is not None:
        if len(run.json_docs) >= _MAX_IN_RUN_JSON_ENTRIES:
            run.json_docs.clear()
        run.json_docs[key] = data
    return data


def parse_utc_ts(value: Any) -> float | None:
    """Parse an aware ISO timestamp into UTC epoch seconds, or None."""
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc).timestamp()


def settlement_time_meta(timestamps: list[float], cutoff_utc: datetime) -> dict[str, Any]:
    """Summarize settlement timestamps relative to ``cutoff_utc``.

    If ``has_future_settlement`` is False and a later call's ``cutoff_utc`` is
    at or after ``max_settled_at_ts``, every ``settled_at <= cutoff`` predicate
    is guaranteed identical to when the entry was cached.
    """
    cutoff_ts = cutoff_utc.astimezone(timezone.utc).timestamp()
    if not timestamps:
        return {"max_settled_at_ts": None, "has_future_settlement": False}
    max_ts = max(timestamps)
    return {
        "max_settled_at_ts": max_ts,
        "has_future_settlement": max_ts > cutoff_ts,
    }


def settlement_time_meta_valid(meta: Mapping[str, Any] | None, cutoff_utc: datetime) -> bool:
    if not isinstance(meta, Mapping):
        return False
    if meta.get("has_future_settlement") is not False:
        return False
    max_ts = meta.get("max_settled_at_ts")
    if max_ts is None:
        return True
    if not isinstance(max_ts, (int, float)):
        return False
    return cutoff_utc.astimezone(timezone.utc).timestamp() >= float(max_ts)


def default_cache_root_for_ledger(ledger_dir: Path) -> Path | None:
    """Return sibling ``<market_root>/cache`` when ``ledger_dir`` is ``.../ledger``."""
    ledger_dir = Path(ledger_dir)
    if ledger_dir.name == "ledger":
        return ledger_dir.parent / "cache"
    return None


class DayCache:
    """Per-day atomic JSON cache keyed by input file fingerprints and code version."""

    def __init__(self, cache_root: Path | None, namespace: str) -> None:
        self.namespace = namespace
        self.folder = Path(cache_root) / namespace if cache_root is not None else None

    def _entry_path(self, key: str) -> Path | None:
        if self.folder is None:
            return None
        safe = key.replace("/", "_").replace("..", "_")
        return self.folder / f"{safe}.json"

    def get(
        self,
        key: str,
        input_paths: Mapping[str, Path | None],
        code_version: str,
    ) -> tuple[dict[str, Any], Any] | None:
        entry_path = self._entry_path(key)
        if entry_path is None:
            return None
        run = _ACTIVE_RUN_CACHE.get()
        mem_key = (os.path.realpath(entry_path), code_version) if run is not None else None
        doc: dict[str, Any] | None = None
        if run is not None and mem_key is not None and mem_key in run.day_cache:
            doc = run.day_cache[mem_key]
        else:
            try:
                raw = json.loads(entry_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            if not isinstance(raw, dict):
                return None
            doc = raw
        if doc.get("schema") != CACHE_SCHEMA or doc.get("code_version") != code_version:
            return None
        stored_inputs = doc.get("inputs")
        if not isinstance(stored_inputs, dict) or set(stored_inputs.keys()) != set(input_paths.keys()):
            return None
        for name, path in input_paths.items():
            if not fingerprint_matches(path, stored_inputs.get(name)):
                return None
        if "payload" not in doc:
            return None
        if run is not None and mem_key is not None:
            if len(run.day_cache) >= _MAX_IN_RUN_DAY_CACHE_ENTRIES:
                run.day_cache.clear()
            run.day_cache[mem_key] = doc
        meta = doc.get("meta")
        return (meta if isinstance(meta, dict) else {}, doc["payload"])

    def put(
        self,
        key: str,
        input_paths: Mapping[str, Path | None],
        code_version: str,
        payload: Any,
        *,
        meta: dict[str, Any] | None = None,
    ) -> None:
        entry_path = self._entry_path(key)
        if entry_path is None:
            return
        inputs = {name: file_fingerprint(path) for name, path in input_paths.items()}
        doc = {
            "schema": CACHE_SCHEMA,
            "code_version": code_version,
            "inputs": inputs,
            "meta": meta or {},
            "payload": payload,
        }
        tmp_path: Path | None = None
        try:
            entry_path.parent.mkdir(parents=True, exist_ok=True)
            serialized = json.dumps(doc, ensure_ascii=False, allow_nan=False)
            fd, tmp_name = tempfile.mkstemp(
                dir=entry_path.parent, prefix=f".{entry_path.name}.", suffix=".tmp"
            )
            tmp_path = Path(tmp_name)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(serialized)
            os.replace(tmp_path, entry_path)
            tmp_path = None
        except (OSError, TypeError, ValueError):
            return
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        run = _ACTIVE_RUN_CACHE.get()
        if run is not None:
            mem_key = (os.path.realpath(entry_path), code_version)
            if len(run.day_cache) >= _MAX_IN_RUN_DAY_CACHE_ENTRIES:
                run.day_cache.clear()
            run.day_cache[mem_key] = doc
