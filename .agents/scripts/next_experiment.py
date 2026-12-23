#!/usr/bin/env python3
"""攞下一個實驗編號：掃晒全部分支同全部 worktree（包括未 commit 嘅檔），免得兩個 session 撞號。

    python3 .agents/scripts/next_experiment.py            # 今日（悉尼）
    python3 .agents/scripts/next_experiment.py 20261224

⚠️ 只睇到本機已知嘅嘢：攞到號即刻開檔（空檔都得），下一個人先會見到。
"""
from __future__ import annotations

import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

FOLDER = "docs/experiments"


def used_numbers(names, day: str) -> set[int]:
    """檔名／資料夾名 → 用咗嘅號；`EXP-<日>-21-…-21-to-31.md` 當 21 至 31 全部用咗。"""
    used: set[int] = set()
    for name in names:
        found = re.search(rf"EXP-{day}-(\d+)", name)
        if not found:
            continue
        first = int(found[1])
        until = re.search(rf"-{first}-to-(\d+)", name[found.end():])
        used.update(range(first, max(first, int(until[1]) if until else first) + 1))
    return used


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def known_names(repo: Path, day: str) -> list[str]:
    names = _git("log", "--all", "--diff-filter=AR", "--name-only", "--format=", "--", f"{FOLDER}/EXP-{day}-*",
                 cwd=repo).splitlines()
    for line in _git("worktree", "list", "--porcelain", cwd=repo).splitlines():
        if line.startswith("worktree "):
            names += [p.name for p in (Path(line[9:]) / FOLDER).glob(f"EXP-{day}-*")]
    return names


def main(argv: list[str]) -> int:
    day = argv[0] if argv else f"{datetime.now(ZoneInfo('Australia/Sydney')):%Y%m%d}"
    if not re.fullmatch(r"\d{8}", day):
        raise SystemExit("日期要寫 YYYYMMDD")
    used = used_numbers(known_names(Path(__file__).resolve().parents[2], day), day)
    print(f"EXP-{day}-{max(used, default=0) + 1:02d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
