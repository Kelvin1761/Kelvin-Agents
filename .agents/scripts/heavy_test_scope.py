#!/usr/bin/env python3
"""今次改動使唔使跑最重嗰批測試（research-review＋launchd 安裝器）。

呢批佔 Shared Wong Choi suite 一半以上時間，而 2026-12-23 量度 150 個 commit 只有 24 個郁到相關 code。
規則：相關檔有改 → 跑；過去 24 小時冇全套通過紀錄 → 跑（每日第一個閘兜底）；有任何唔確定 → 跑。
輸出 `run：原因` 或者 `skip：原因`；`--record-pass` 喺嗰批通過之後寫紀錄。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SHARED = ".agents/skills/shared_wong_choi/"
HEAVY_TESTS = ("test_research_", "test_runtime_installer", "test_activation_installer_process")
MAX_AGE = timedelta(hours=24)


def receipt_path() -> Path:
    root = os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or Path.home() / "WongChoiData/WongChoiControl"
    return Path(root) / "heavy_tests.json"


def relevant(name: str) -> bool:
    if name.startswith(SHARED + "tests/"):
        base = name.rsplit("/", 1)[-1]
        return base.startswith(HEAVY_TESTS) or not base.startswith("test_")   # conftest、fixture、helper
    return (name.startswith(SHARED) or name.endswith((".sh", ".plist")) or "launchd" in name or "research" in name.lower()
            or name.startswith(".agents/skills/central_wong_choi/")
            or name in ("wongchoi_paths.py", "requirements.txt", "pytest.ini", "pyproject.toml", "conftest.py",
                        ".agents/scripts/heavy_test_scope.py"))


def changed_files(repo: Path) -> set[str]:
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True, timeout=60).stdout
    base = git("merge-base", "HEAD", "origin/main").strip()
    raw = git("diff", "--no-renames", "--name-only", "-z", base) + git("ls-files", "-o", "--exclude-standard", "-z")
    return {name for name in raw.split("\0") if name}


def decide(repo: Path = REPO, now: datetime | None = None) -> tuple[bool, str]:
    if os.environ.get("CI") or os.environ.get("WC_HEAVY_TESTS") == "always":
        return True, "指定全跑"
    try:
        hits = sorted(name for name in changed_files(repo) if relevant(name))
        if hits:
            return True, f"相關檔有改（{hits[0]} 等 {len(hits)} 個）"
        passed = datetime.fromisoformat(json.loads(receipt_path().read_text(encoding="utf-8"))["passed_at"])
        age = (now or datetime.now(timezone.utc)) - passed
        if not timedelta(0) <= age < MAX_AGE:
            return True, "過去 24 小時冇全套通過紀錄"
        return False, f"冇改相關檔；{age.total_seconds() / 3600:.1f} 小時前全套通過"
    except Exception as exc:  # noqa: BLE001 — 唔確定就跑，唔可以靜靜跳過
        return True, f"未能判斷（{type(exc).__name__}）"


def record_pass() -> None:
    path = receipt_path()
    if not path.parent.is_dir():
        return
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"passed_at": datetime.now(timezone.utc).isoformat(), "commit": commit}, handle)
    os.replace(tmp, path)


if __name__ == "__main__":
    if sys.argv[1:] == ["--record-pass"]:
        record_pass()
    else:
        needed, why = decide()
        print(("run" if needed else "skip") + "：" + why)
