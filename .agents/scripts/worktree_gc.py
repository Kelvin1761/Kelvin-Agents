#!/usr/bin/env python3
"""每日自動清走用完嘅 git worktree。每個約 100MB；2026-12-23 積到 135 個、13GB。

  python3 worktree_gc.py          只列出
  python3 worktree_gc.py --apply  真清

只清晒符合以下條件嘅（清咗一行 code 都唔會少，隨時可以由 git 攞返）：
  - 唔係主 checkout、唔係生產 scheduler、冇 lock
  - 冇未 commit 改動、冇未追蹤檔，HEAD 已經喺 GitHub
  - 已入 main 而且 24 個鐘冇郁過；未入 main 就要 3 日
  - 冇程式喺入面行緊
入面被 gitignore 嘅輸出（log、狀態檔）先抄去外置碟 worktree-leftovers/；碟冇插就留返唔清。
分支本身唔刪，分支交畀 整理.sh。
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import unsaved_work_audit as audit  # noqa: E402
from offload_prediction_snapshots import archive_ready  # noqa: E402

os.environ["GIT_OPTIONAL_LOCKS"] = "0"
SCHEDULER = Path(os.environ.get("WC_AU_PRODUCTION_ROOT", Path.home() / "wongchoi-scheduler"))
LEFTOVERS = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/worktree-leftovers")
MERGED_HOURS, PUSHED_HOURS = 24, 3 * 24
REBUILDABLE = re.compile(r"(^|/)(\.wongchoi_\w+root|__pycache__|\.pytest_cache|\.ruff_cache|\.DS_Store|node_modules|\.venv|\.wrangler)(/|$)|\.pyc$")


def idle_hours(path: Path) -> float:
    """最後一次有人用（checkout、commit、頂層加減檔）到而家幾多個鐘。"""
    git = Path(audit._git(path, "rev-parse", "--absolute-git-dir").stdout.strip())
    times = [p.stat().st_mtime for p in (path, git / "HEAD", git / "logs" / "HEAD") if p.exists()]
    return (time.time() - max(times)) / 3600


def working_dirs() -> list[str] | None:
    """所有程式而家喺邊個資料夾；查唔到就 None（寧願唔清）。"""
    try:
        done = subprocess.run(["lsof", "-d", "cwd", "-Fn"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return [line[1:] for line in done.stdout.splitlines() if line.startswith("n")] or None


def leftovers(path: Path) -> list[str]:
    out = audit._git(path, "status", "--porcelain=v1", "-z", "--ignored", "-uall").stdout.split("\0")
    return [e[3:] for e in out if e.startswith("!! ") and not REBUILDABLE.search(e[3:])]


def why_keep(path: Path, primary: Path, cwds: list[str]) -> str | None:
    real = path.resolve()
    if real in (primary.resolve(), SCHEDULER.resolve()):
        return "主 checkout／生產"
    if real.parts[:2] == ("/", "Volumes"):
        return "喺外置碟，唔食 Mac 位"
    state = audit.inspect(path)
    if state.error:
        return f"掃唔到：{state.error}"
    if state.dirty or state.unpushed:
        return audit.describe(state)
    merged = audit._git(path, "merge-base", "--is-ancestor", "HEAD", "origin/main").returncode == 0
    idle, need = idle_hours(path), MERGED_HOURS if merged else PUSHED_HOURS
    if idle < need:
        return f"{idle:.0f} 個鐘前先用過（要 {need}）"
    if any(c == str(real) or c.startswith(f"{real}/") for c in cwds):
        return "有程式行緊"
    return None


def remove(path: Path, primary: Path, store: Path) -> str | None:
    """清走一個；返 None = 成功，否則係留低嘅原因。"""
    extra = leftovers(path)
    if extra:
        problem = archive_ready(store)
        if problem:
            return f"有 {len(extra)} 個輸出檔要先抄走：{problem}"
        for name in extra:
            target = store / f"{path.name}-{time.strftime('%Y%m%d')}" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path / name, target, follow_symlinks=False)
    done = audit._git(primary, "worktree", "remove", str(path))     # 唔用 --force：有改動或者 lock 住 git 會拒絕
    return done.stderr.strip()[:200] or "git 拒絕" if done.returncode else None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--primary", type=Path, default=audit.PRIMARY)
    parser.add_argument("--leftovers", type=Path, default=LEFTOVERS)
    args = parser.parse_args(argv)
    cwds = working_dirs()
    if cwds is None:
        print("⚠️ 查唔到邊個程式行緊，今次唔清")
        return 0
    audit._git(args.primary, "fetch", "--quiet", "origin")
    gone = kept = 0
    for path in audit.worktrees(args.primary):
        try:
            reason = why_keep(path, args.primary, cwds)
            if reason is None and args.apply:
                reason = remove(path, args.primary, args.leftovers)
        except (OSError, subprocess.TimeoutExpired) as exc:
            reason = f"{type(exc).__name__}: {exc}"
        gone, kept = gone + (reason is None), kept + (reason is not None)
        print(f"{'KEEP' if reason else 'GONE' if args.apply else 'CAN'}\t{path}\t{reason or ''}")
    print(f"✅ {'清走' if args.apply else '可以清'} {gone} 個 worktree，保留 {kept} 個")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
