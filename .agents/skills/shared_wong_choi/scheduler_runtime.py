"""四個旺財排程共用嘅等鎖同佔鎖紀錄（I50 第 0 步，未接線：暫時冇任何排程 import）。

設計：`<WongChoiControl>/handover/2026-12-24-shared-scheduler-design.md`。
每線自己決定用邊把鎖、等幾耐、撞鎖之後做乜；呢度只管「點等、點攞、點放、邊個揸住」。
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Optional

# 「部分完成／跳過」原因嘅唯一字眼；第 1 步先會寫入 payload，唔改狀態同退出碼。
REASONS = frozenset({"locked", "awaiting_source", "odds_missing", "display_issue", "publish_failed", "fault"})


def every(seconds: float) -> Callable[[int], float]:
    """固定間距（AU 30 秒、NBA 15 秒、網球 30 秒）。"""
    return lambda attempt: seconds


def backoff(first: float, cap: float) -> Callable[[int], float]:
    """逐次加倍到上限（HKJC：0.5 秒起，最多 15 秒）。"""
    return lambda attempt: min(cap, first * 2 ** min(attempt, 32))


@dataclass(frozen=True)
class LockSpec:
    path: Path                                  # 一定用返各線原有路徑：換咗就會有兩個 run 一齊跑
    wait_seconds: float = 0.0                   # 0 = 試一次
    poll: Callable[[int], float] = every(30.0)  # 第 n 次撞鎖（由 0 數起）之後等幾耐


@contextlib.contextmanager
def lease(spec: LockSpec, *, sleep=time.sleep, clock=time.monotonic) -> Iterator[Optional[float]]:
    """攞到鎖 → 等咗幾秒（即刻攞到都係 0.0 以上，所以要用 `is None` 判斷）；等夠都攞唔到 → None。

    開唔到鎖檔會直接拋 OSError：唔准退去另一把鎖，否則兩個 run 會各自「成功」。
    """
    descriptor = os.open(spec.path, os.O_RDWR | os.O_CREAT, 0o644)     # 唔會清空鎖檔
    try:
        start = clock()
        deadline = start + max(0.0, spec.wait_seconds)
        attempt = 0
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                remaining = deadline - clock()
                if remaining <= 0:
                    attempt = -1
                    break
                sleep(min(spec.poll(attempt), remaining))
                attempt += 1
        if attempt < 0:
            yield None
            return
        owner = os.getpid()
        try:
            yield max(0.0, clock() - start)
        finally:
            if os.getpid() == owner:       # fork 出嚟嘅子程序共用同一把鎖：佢退出唔准幫父程序解鎖
                fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def holder_path(lock_path: Path) -> Path:
    return lock_path.with_name(lock_path.name + ".holder")


def write_holder(lock_path: Path, *, mode: str) -> None:
    """記低邊個揸住。純診斷：寫唔到唔可以搞冧個 run，亦**永遠唔准**靠佢解鎖。"""
    target = holder_path(lock_path)
    draft = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        draft.write_text(json.dumps({"mode": mode, "pid": os.getpid(),
                                     "since": datetime.now(timezone.utc).isoformat(timespec="seconds")},
                                    ensure_ascii=False), encoding="utf-8")
        os.replace(draft, target)
    except OSError:
        with contextlib.suppress(OSError):
            draft.unlink()


def read_holder(lock_path: Path) -> Optional[dict]:
    """{"mode", "pid", "since", "alive"}；冇紀錄或者讀唔明 → None。"""
    try:
        data = json.loads(holder_path(lock_path).read_text(encoding="utf-8"))
        pid = int(data["pid"])
        if pid <= 0:
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    try:
        os.kill(pid, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    except (PermissionError, OverflowError):
        alive = True
    return {"mode": data.get("mode"), "pid": pid, "since": data.get("since"), "alive": alive}
