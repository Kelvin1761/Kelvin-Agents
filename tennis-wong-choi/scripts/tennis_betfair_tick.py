#!/usr/bin/env python3
"""Every 15 min: Betfair tennis MATCH_ODDS price capture.

EXP-20261116-23 (Sportsbet-vs-Betfair paper decisions) was stopped 2026-11-30;
the prices are kept as the benchmark for the 精選 diagnostic (EXP-20261130-01,
`select/betfair_clv.py`). Read-only on Betfair (the AU client refuses any non-read
method). Writes only `betfair_markets`, `betfair_price_snapshots` and `betfair_results` (winners
of closed markets, kept because TennisExplorer stopped carrying low-tier results 2026-12-16); the card,
精選, dashboard and every replay never read them. Never sends Telegram (the 18:00 daily run sends the milestones) and never
touches the daily run's lock or control-plane slots.

I429 追加（2026-12-29）：同一班亦會為開賽前 15 分鐘內嘅精選場補一次 Sportsbet 報價（`late_sportsbet`，
同 30 分鐘 preclose 班共用 `refresh_pre_start_markets`，只寫 preclose 表；每場最多一次），等收市價
盡量貼近開賽。張卡、精選、重播照舊唔讀 preclose 表。Betfair 心跳 log 先寫、本班鎖先放，之後先抓；
同 preclose 班共用 `tennis_preclose_refresh.lock`（攞唔到就跳過），每輪最多 8 場、總時間 120 秒。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR / "src"))

try:  # package import under pytest
    from .tennis_daily_schedule import LOG_DIR, _rotate, disk_headroom, local_today
    from .tennis_preclose_refresh import OWN_LOCK as PRECLOSE_LOCK
    from .tennis_preclose_refresh import run_tick as preclose_tick
except ImportError:  # direct script execution under launchd
    from tennis_daily_schedule import LOG_DIR, _rotate, disk_headroom, local_today  # type: ignore
    from tennis_preclose_refresh import OWN_LOCK as PRECLOSE_LOCK  # type: ignore
    from tennis_preclose_refresh import run_tick as preclose_tick  # type: ignore

from tennis_wc.store.db import is_busy_error

OWN_LOCK = LOG_DIR / "tennis_betfair_tick.lock"
LOG_PATH = LOG_DIR / "tennis_betfair_tick.log"


def log(message: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    line = f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    _rotate(LOG_PATH)
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def run_tick(conn, *, snapshot=None, results=None) -> dict:
    from tennis_wc.sources import betfair_prices

    snapshot = snapshot or betfair_prices.snapshot
    out: dict = {}
    try:
        out["betfair"] = snapshot(conn)
    except sqlite3.OperationalError as exc:
        conn.rollback()
        if is_busy_error(exc):
            out["betfair_skipped"] = "database_busy"
        else:
            out["betfair_error"] = f"{type(exc).__name__}: {exc}"
    except Exception as exc:  # noqa: BLE001 -- a tick must report, not die
        conn.rollback()
        out["betfair_error"] = f"{type(exc).__name__}: {exc}"
    try:      # 賽果收集失敗唔可以影響收價
        out["results"] = (results or betfair_prices.collect_results)(conn)
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        out["results_error"] = f"{type(exc).__name__}: {exc}"
    return out


LATE_LEAD_MINUTES = 15   # 同本班間隔一樣：每場最後一個 tick（開賽前 0–15 分鐘）補一次
LATE_MAX_EVENTS = 8      # 每輪（今日＋聽日兩個賽日合計）最多抓幾多場
LATE_RESULT = "LATE_SPORTSBET_RESULT "
LATE_WORKER_GRACE_SECONDS = 10.0   # 開程序同收尾；抓取本身仍然係下面嘅總時間
LATE_BUDGET_SECONDS = 120.0   # 每輪總時間上限，包括已開始嘅抓取


def late_sportsbet(today: str, *, refresh=None, clock=None, sleep=None) -> dict:
    """開賽前 LATE_LEAD_MINUTES 分鐘內嘅精選場補一次 Sportsbet 價；已有就唔再抓。失敗只回報。
    每輪最多 LATE_MAX_EVENTS 場、總時間 LATE_BUDGET_SECONDS 秒。"""
    if os.environ.get("TENNIS_PRECLOSE_DISABLED") == "1":
        return {"skipped": "TENNIS_PRECLOSE_DISABLED"}
    if refresh is None:
        import time as _time

        from tennis_wc.sources import ingest_odds

        clock = clock or _time.monotonic
        sleep = sleep or _time.sleep
        deadline = clock() + LATE_BUDGET_SECONDS
        used = 0

        def over_budget() -> bool:
            return used >= LATE_MAX_EVENTS or clock() >= deadline

        def fetch(ref, match_id):
            nonlocal used
            if over_budget():
                raise TimeoutError("late_sportsbet_budget_exhausted")
            used += 1
            return ingest_odds.ingest_event_odds(ref, match_id, preclose=True)

        def pause(seconds):
            if not over_budget():
                sleep(min(seconds, max(0.0, deadline - clock())))

        def refresh(match_date):
            if over_budget():
                return {"date": match_date, "skipped": "late_sportsbet_budget_exhausted"}
            return ingest_odds.refresh_pre_start_markets(
                match_date, lead_min_minutes=0, lead_max_minutes=LATE_LEAD_MINUTES,
                max_events=LATE_MAX_EVENTS - used, fetcher=fetch, sleeper=pause)
    if clock is None:
        return preclose_tick(today, refresh=refresh)
    # Interrupt the current fetch too, including slow market-group tabs.
    class BudgetExpired(BaseException):
        pass
    previous = signal.getsignal(signal.SIGALRM)
    def timeout(_signum, _frame):
        raise BudgetExpired()
    signal.signal(signal.SIGALRM, timeout)
    signal.setitimer(signal.ITIMER_REAL, LATE_BUDGET_SECONDS)
    try:
        return preclose_tick(today, refresh=refresh)
    except BudgetExpired:
        return {"skipped": "late_sportsbet_budget_exhausted"}
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def late_sportsbet_locked(today: str, *, command: list[str] | None = None) -> dict:
    """同 30 分鐘 preclose 班共用一把鎖：佢喺度抓緊就跳過，唔會兩班同時打 Sportsbet。

    用全新程序行：SIGALRM 打斷唔到卡喺 SQLite／HTTP 底層嘅呼叫；fork 又唔得，因為呢班之前用過
    SQLite，macOS 上 fork 出嚟再用 SQLite 會即刻 segfault（2026-12-30 實測）。
    """
    PRECLOSE_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with PRECLOSE_LOCK.open("w") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"skipped": "preclose_lock_busy"}
        process = subprocess.Popen(
            command or [sys.executable, str(Path(__file__).resolve()), "--late-worker", today],
            cwd=PROJECT_DIR, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", start_new_session=True,
            pass_fds=(lock_file.fileno(),))  # 本班意外被殺，鎖都會跟住 worker 直到佢完
        try:
            stdout, stderr = process.communicate(timeout=LATE_BUDGET_SECONDS + LATE_WORKER_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            if process.poll() is None:   # worker 真係仲跑緊
                return {"skipped": "late_sportsbet_budget_exhausted"}
            # worker 已退出，只係佢開落嘅程序仲揸住輸出管道：清走佢哋，照常睇退出碼同結果
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                stdout, stderr = process.communicate(timeout=1.0)
            except subprocess.TimeoutExpired:
                stdout, stderr = "", "worker 已退出，但輸出管道仍被佔住"
        finally:
            try:  # worker 自己退咗都要清埋佢開落嘅程序；早已冇晒就算
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            process.stdout.close()
            process.stderr.close()
            process.wait()
        out = None
        for line in reversed(stdout.splitlines()):
            if line.startswith(LATE_RESULT):
                try:
                    out = json.loads(line[len(LATE_RESULT):])
                except ValueError:
                    pass
                break
        if process.returncode or not isinstance(out, dict):
            return {"error": f"late_sportsbet_worker_exited rc={process.returncode}: {stderr.strip()[-300:]}"}
        return out


def late_worker(today: str) -> int:
    try:
        out = late_sportsbet(today)
    except Exception as exc:  # noqa: BLE001 -- report worker failures to the tick
        out = {"error": f"{type(exc).__name__}: {exc}"}
    print(LATE_RESULT + json.dumps(out, ensure_ascii=False, default=str), flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--late-worker", metavar="YYYY-MM-DD", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.late_worker:
        return late_worker(args.late_worker)
    if os.environ.get("TENNIS_BETFAIR_DISABLED") == "1":
        log("betfair tick disabled by TENNIS_BETFAIR_DISABLED=1")
        return 0
    headroom = disk_headroom()
    if not headroom["ok"]:
        log(f"betfair tick skipped: DISK HEADROOM TOO LOW: {headroom['detail']}")
        return 75
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with OWN_LOCK.open("w") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("betfair tick skipped: previous tick still running")
            return 0
        from tennis_wc.store.db import get_connection

        try:
            with get_connection() as conn:
                summary = run_tick(conn)
        except sqlite3.OperationalError as exc:
            if not is_busy_error(exc):
                raise
            summary = {"betfair_skipped": "database_busy"}
        # 心跳先寫、Betfair 鎖先放：Sportsbet 慢唔可以拖住下一輪 Betfair tick 或 log 新鮮度
        log("betfair tick " + json.dumps(summary, ensure_ascii=False, sort_keys=True))
    try:
        late = late_sportsbet_locked(local_today().isoformat())
    except Exception as exc:  # noqa: BLE001 -- 診斷補價唔可以令 tick 失敗
        late = {"error": f"{type(exc).__name__}: {exc}"}
    log("late sportsbet " + json.dumps(late, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
