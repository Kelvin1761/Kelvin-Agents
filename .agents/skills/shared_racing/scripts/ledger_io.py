"""賽後診斷 ledger（JSONL）同報告檔嘅共用讀寫：揸鎖、原子寫入、壞行唔會靜靜抹走。

用家：`field_health.py`（<平台>_Field_Health.jsonl）、`miss_autopsy.py`（<平台>_Miss_Autopsy.jsonl、
Miss_Autopsy.json、Reflector report）。兩邊以前各自「讀晒 → 改 → 寫去固定 `<ledger>.tmp` → os.replace」：

* 冇鎖：兩個 process 同時寫同一個 ledger，後寫嗰個會蓋走先寫嗰個嘅新行，
  而且兩邊搶同一個 `.tmp`，可能 FileNotFoundError。
* 讀唔到嘅壞行（半行、損毀 JSON）會被 `continue` 跳過，之後 os.replace 就永久冇咗，冇任何警告。

呢度只改「點樣寫」，唔改寫咩內容；ledger 行嘅格式、排序、去重 key 全部由 caller 決定。
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Callable, Iterable

try:
    import fcntl
except ImportError:  # pragma: no cover — 非 POSIX
    fcntl = None


@contextlib.contextmanager
def locked(path: Path):
    """阻塞式 flock `<path>.lock`（同 wongchoi_roi._locked 一樣）。process 死咗鎖會自動放。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    with open(lock, "a+") as handle:
        if fcntl is not None:
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(handle, fcntl.LOCK_UN)


def atomic_write_text(path: Path, text: str) -> None:
    """每次用唯一臨時檔（同一目錄）再 os.replace；中途死咗舊檔原封不動。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def read_jsonl(path: Path, bad: list[str] | None = None) -> list:
    """逐行讀 JSONL。空行略過；讀唔到嘅行唔入結果，有傳 `bad` 就將原文放入去。"""
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                rows.append(json.loads(text))
            except json.JSONDecodeError:
                if bad is not None:
                    bad.append(text)
    return rows


def quarantine_path(path: Path) -> Path:
    path = Path(path)
    return path.with_name(path.name + ".corrupt")


def rewrite_jsonl(path: Path, build: Callable[[list], Iterable[dict]]) -> None:
    """揸鎖：讀舊行 → `build(舊行)` 出新全集 → 原子寫返。

    讀唔到嘅壞行先追加去 `<ledger>.corrupt`（寫低先至換檔），再喺 stderr 出警告 ——
    唔會再靜靜消失。
    """
    path = Path(path)
    with locked(path):
        bad: list[str] = []
        rows = list(build(read_jsonl(path, bad)))
        if bad:
            target = quarantine_path(path)
            with open(target, "a", encoding="utf-8") as handle:
                for text in bad:
                    handle.write(text + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            print(f"⚠️ {path.name}：{len(bad)} 行讀唔到，已抄去 {target.name}（唔再寫返 ledger）",
                  file=sys.stderr)
        atomic_write_text(path, "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
                                        for row in rows))
