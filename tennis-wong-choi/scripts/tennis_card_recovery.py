#!/usr/bin/env python3
"""Guarded recovery for a missed Tennis card or missed dashboard publish.

This job only retries the normal, deterministic scheduler.  It never edits
code, changes model rules, or treats a failed dashboard publish as a failed
card.  Two delayed launchd checks cover transient disk/network/provider
failures without repeatedly repricing a card that already completed.  When the
card exists but Cloudflare is stale, it republishes from the live race snapshot
and verifies the production alias; the model is not rerun.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import subprocess
import time
import urllib.request
from datetime import date, datetime
from pathlib import Path

try:  # package import under pytest
    from .tennis_daily_schedule import (
        LOG_DIR, PROJECT_DIR, disk_headroom, local_today, notify,
    )
    from .verify_scheduled_runs import read_runs
except ImportError:  # direct script execution under launchd
    from tennis_daily_schedule import (  # type: ignore
        LOG_DIR, PROJECT_DIR, disk_headroom, local_today, notify,
    )
    from verify_scheduled_runs import read_runs  # type: ignore


RUNNER = PROJECT_DIR / "scripts" / "run_tennis_daily_schedule.sh"
SCHEDULE_LOG = LOG_DIR / "tennis_daily_schedule.log"
LOCK_PATH = LOG_DIR / "tennis_daily_schedule.lock"
STATE_PATH = LOG_DIR / "tennis_card_recovery_state.json"
MAX_ATTEMPTS = 2
MAX_DASHBOARD_ATTEMPTS = 2
LIVE_URL = "https://wongchoi-dashboard.pages.dev/dashboard-data.json"
DASHBOARD_DEPLOY = PROJECT_DIR.parent / "deploy.sh"
RUNTIME_DIR = PROJECT_DIR / "data" / "runtime"
VERIFY_ATTEMPTS = 6
VERIFY_GAP_SECONDS = 15


def successful_card_for_day(log_path: Path, day: str) -> dict | None:
    """Return evidence of a completed priced card, regardless of deploy status."""
    try:
        runs = read_runs(log_path)
    except SystemExit:
        return None
    for run in reversed(runs):
        if run.get("mode") != "card" or str(run.get("started_at", ""))[:10] != day:
            continue
        health = run.get("health") or {}
        try:
            priced = int(health.get("priced") or 0)
        except (TypeError, ValueError):
            priced = 0
        if priced > 0 and health.get("severity") not in {"error", "retry"}:
            return run
    return None


def load_state(path: Path, day: str) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = {}
    if payload.get("day") != day:
        return {
            "day": day,
            "analysis_attempts": 0,
            "dashboard_attempts": 0,
            "low_disk_alerted": False,
        }
    # Migrate the first release's single counter without losing its guard.
    payload.setdefault("analysis_attempts", int(payload.pop("attempts", 0) or 0))
    payload.setdefault("dashboard_attempts", 0)
    payload.setdefault("low_disk_alerted", False)
    return payload


def save_state(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def runner_active(lock_path: Path) -> bool:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            try:
                fcntl.flock(lock_file, fcntl.LOCK_UN)
            except OSError:
                pass
    return False


def _live_payload(destination: Path | None = None) -> dict | None:
    """Read production with cache bypass; optionally persist the validated JSON."""
    url = f"{LIVE_URL}?cb={int(datetime.now().timestamp() * 1000)}"
    request = urllib.request.Request(url, headers={
        "User-Agent": "TennisWongChoi-Recovery/1.0",
        "Cache-Control": "no-cache, max-age=0",
        "Pragma": "no-cache",
    })
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
        payload = json.loads(raw)
        # This snapshot is the authority for race data.  Refuse to deploy from
        # an error page, empty object, or partial response.
        if not isinstance(payload, dict) or not payload.get("meetings") or not payload.get("races"):
            return None
        if destination is not None:
            destination.parent.mkdir(parents=True, exist_ok=True)
            temp = destination.with_suffix(destination.suffix + ".tmp")
            temp.write_bytes(raw)
            temp.replace(destination)
        return payload
    except (OSError, ValueError):
        return None


def live_tennis_status(day: str) -> dict | None:
    payload = _live_payload()
    if payload is None:
        return None
    tennis = (((payload.get("sports_feed") or {}).get("sports") or {}).get("tennis") or {})
    run_id = str(tennis.get("analysis_run_id") or "")
    status = str(tennis.get("validation_status") or "")
    return {
        "published": run_id == f"tennis:{day}" and status in {"valid", "partial"},
        "run_id": run_id,
        "status": status,
    }


def recover_dashboard(day: str) -> tuple[bool, str]:
    """Republish the current DB feed without rerunning Tennis analysis."""
    if not DASHBOARD_DEPLOY.is_file():
        return False, f"搵唔到 dashboard deploy script：{DASHBOARD_DEPLOY}"

    env = os.environ.copy()
    env.pop("WC_DASHBOARD_BASE_SNAPSHOT", None)
    env["WC_DASHBOARD_PUBLICATION_LOCK_TIMEOUT"] = "1200"
    try:
        process = subprocess.Popen(
            [str(DASHBOARD_DEPLOY)],
            cwd=PROJECT_DIR.parent,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
        try:
            stdout, stderr = process.communicate(timeout=1800)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            return False, "Cloudflare deploy 30 分鐘逾時"
    except OSError as exc:
        return False, f"Cloudflare deploy 啟動失敗：{exc}"
    if process.returncode != 0:
        output = "\n".join((stdout or "", stderr or "")).strip()
        return False, f"Cloudflare deploy exit {process.returncode}：{output[-500:]}"

    for attempt in range(1, VERIFY_ATTEMPTS + 1):
        live = live_tennis_status(day)
        if live and live["published"]:
            return True, f"production 已核實：{live['run_id']} / {live['status']}"
        if attempt < VERIFY_ATTEMPTS:
            time.sleep(VERIFY_GAP_SECONDS)
    last = live or {"run_id": "unreachable", "status": "unknown"}
    return False, ("deploy command 成功，但 production alias 未核實到新 Tennis feed："
                   f"{last['run_id']} / {last['status']}")


def _control_plane_duplicate(output: str) -> str | None:
    """control plane 有冇因為 manifest 已存在而乜都冇做？回個 status，冇就回 None。

    佢會印一行 `wong-choi-control-result/v1` JSON。`duplicate_skipped` 同
    `duplicate_active` 都代表「一步都冇行過」—— 對復原嚟講呢個唔算試過。
    """
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("{") or "wong-choi-control-result" not in line:
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        status = str(payload.get("status") or "")
        if status.startswith("duplicate"):
            return status
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Recover a missed Tennis betting card.")
    parser.add_argument("--today", help="Override Sydney date (YYYY-MM-DD).")
    parser.add_argument("--log", type=Path, default=SCHEDULE_LOG)
    parser.add_argument("--state", type=Path, default=STATE_PATH)
    parser.add_argument(
        "--manual",
        action="store_true",
        help=("Authenticated operator recovery. Keep the scheduled retry budget "
              "unchanged and record a separate manual attempt."),
    )
    parser.add_argument(
        "--control-json",
        action="store_true",
        help="Emit one final machine-readable control-plane outcome.",
    )
    args = parser.parse_args(argv)

    day = args.today or local_today().isoformat()

    def finish(code: int, status: str, reason: str) -> int:
        if args.control_json:
            print(
                json.dumps(
                    {
                        "status": status,
                        "mode": "recovery",
                        "target_date": day,
                        "exit_code": code,
                        "reason": reason,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
        return code

    state = load_state(args.state, day)
    card = successful_card_for_day(args.log, day)
    if card:
        live = live_tennis_status(day)
        if live and live["published"]:
            print(f"RECOVERY NOT NEEDED: {day} card and production dashboard are current.")
            # job_freshness 睇呢個 state 檔；健康路徑都要寫，否則越健康越報「輸出過期」（2026-11-30 假警報）
            state["last_checked_at"] = datetime.now().isoformat(timespec="seconds")
            state["last_outcome"] = "dormant"
            save_state(args.state, state)
            return finish(0, "dormant", "card_and_dashboard_current")
        if runner_active(LOCK_PATH):
            print("DASHBOARD RECOVERY DEFERRED: a Tennis scheduler run is already active.")
            return finish(0, "blocked", "scheduler_locked")
        counter = "manual_dashboard_attempts" if args.manual else "dashboard_attempts"
        attempts = int(state.get(counter) or 0)
        if not args.manual and attempts >= MAX_DASHBOARD_ATTEMPTS:
            if live is None:
                # I534：網站讀唔到 ≠ 網站錯，報暫時（75）。
                print(f"WARNING DASHBOARD UNVERIFIED: production unreachable; "
                      f"{attempts}/{MAX_DASHBOARD_ATTEMPTS} attempts used for {day}.")
                notify(
                    f"⚠️ Tennis Dashboard 未核實：{day}\n"
                    f"補發額度已用 {attempts}/{MAX_DASHBOARD_ATTEMPTS}，而網站暫時讀唔到。\n"
                    "未當失敗處理；需要另行覆查網站，當日未必有下一班自動覆查。"
                )
                return finish(75, "partial", "dashboard_unverified")
            print(f"DASHBOARD RECOVERY EXHAUSTED: {attempts}/{MAX_DASHBOARD_ATTEMPTS} "
                  f"attempts used for {day}.")
            return finish(1, "failed", "dashboard_recovery_exhausted")
        state[counter] = attempts + 1
        state["dashboard_last_started_at"] = datetime.now().isoformat(timespec="seconds")
        save_state(args.state, state)
        attempt_label = (
            f"manual attempt {state[counter]}"
            if args.manual
            else f"attempt {state[counter]}/{MAX_DASHBOARD_ATTEMPTS}"
        )
        print(f"DASHBOARD RECOVERY STARTED: {attempt_label} for {day}; "
              "analysis will not be rerun.")
        ok, detail = recover_dashboard(day)
        if ok:
            notify(f"✅ Tennis Dashboard 自動復原完成：{day}\n{detail}")
            print(f"DASHBOARD RECOVERY COMPLETE: {detail}")
            return finish(0, "succeeded", "dashboard_recovered")
        notify(
            f"🎾 Tennis Dashboard 自動復原未成功：{day}\n"
            f"{attempt_label}\n"
            f"{detail[-500:]}\n分析及投注咭仍然保留，下一個復原時段會再試。"
        )
        print(f"DASHBOARD RECOVERY FAILED: {detail}")
        return finish(75, "partial", "dashboard_recovery_failed")

    if runner_active(LOCK_PATH):
        print("RECOVERY DEFERRED: a Tennis scheduler run is already active.")
        return finish(0, "blocked", "scheduler_locked")

    counter = "manual_analysis_attempts" if args.manual else "analysis_attempts"
    attempts = int(state.get(counter) or 0)
    if not args.manual and attempts >= MAX_ATTEMPTS:
        print(f"RECOVERY EXHAUSTED: {attempts}/{MAX_ATTEMPTS} attempts used for {day}.")
        return finish(1, "failed", "analysis_recovery_exhausted")

    headroom = disk_headroom()
    if not headroom["ok"]:
        print(f"RECOVERY DEFERRED: disk headroom too low ({headroom['detail']}).")
        if not state.get("low_disk_alerted"):
            notify(
                "🎾 Tennis 自動復原暫停：磁碟空間不足\n"
                f"{headroom['detail']}\n"
                "系統冇刪除任何檔案；騰出空間後下一個復原時段會再試。"
            )
            state["low_disk_alerted"] = True
            save_state(args.state, state)
        return finish(75, "partial", "disk_headroom_low")

    state[counter] = attempts + 1
    state["last_started_at"] = date.today().isoformat()
    save_state(args.state, state)
    attempt_label = (
        f"manual attempt {state[counter]}"
        if args.manual
        else f"attempt {state[counter]}/{MAX_ATTEMPTS}"
    )
    print(f"RECOVERY STARTED: {attempt_label} for {day}.")
    env = os.environ.copy()
    env["TENNIS_NOTIFY_HEALTH"] = "1"
    # A recovered card is still the day's completed card. Send the same formal
    # recommendation content as the 09:00 pass, to both configured recipients.
    env["TENNIS_NOTIFY_BETS"] = "1"
    try:
        # ⚠️ `--force` 唔可以慳。control plane 嘅自動重試**只認 `PARTIAL`**，
        # 一個 `failed` 嘅 manifest 會令佢用返同一個 identity，然後
        # `command_adapter` 見到 manifest 已存在就即刻回 `duplicate_skipped`，
        # 一步都唔行。而復原 job 存在嘅唯一目的就係重試一個失敗咗嘅 run。
        # 2026-09-09 實測：09:00 網球咭 `failed`（UnicodeDecodeError），10:30 同
        # 12:30 兩個復原時段全部 `duplicate_skipped`，兩個 attempt 燒晒喺空跑，
        # 當日冇咭 —— 而個通知仲寫住「下一個復原時段會再試」。
        # `--force` 只係話「呢個係明確嘅復原調用，開一個新 attempt」，
        # 排程嘅自動重試政策一個字都冇改。
        completed = subprocess.run(
            [str(RUNNER), "--source", "recovery", "--refresh-today",
             "--today", day, "--force"],
            cwd=PROJECT_DIR,
            env=env,
            timeout=7200,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        notify(f"🎾 Tennis 自動復原逾時：{day}（{attempt_label}）")
        return finish(75, "partial", "analysis_recovery_timeout")

    output = completed.stdout or ""
    # 個 runner 嘅輸出本來直出 launchd log；而家要讀返佢嚟判斷，所以要原樣印返。
    if output:
        print(output, end="" if output.endswith("\n") else "\n")

    skipped = _control_plane_duplicate(output)
    if skipped:
        # 呢個 attempt 乜都冇做過 —— 唔可以當用咗一次，唔係嘅話兩個復原時段
        # 會喺完全冇試過嘅情況下耗盡，再報一個「未知錯誤」。
        state[counter] = attempts
        save_state(args.state, state)
        print(f"RECOVERY BLOCKED: control plane 回 {skipped} —— 冇行過，唔計 attempt。")
        notify(
            f"🎾 Tennis 復原俾 control plane 擋住：{day}\n"
            f"status={skipped} —— 上一個 run 嘅 manifest 已經終局，"
            f"而今次調用開唔到新 attempt。\n"
            "冇試過任何嘢，所以呢次唔計入復原次數。"
        )
        return finish(75, "partial", "analysis_recovery_duplicate_skipped")

    if completed.returncode == 0 and successful_card_for_day(args.log, day):
        print(f"RECOVERY COMPLETE: {day} card restored.")
        return finish(0, "succeeded", "card_recovered")

    notify(
        f"🎾 Tennis 自動復原未成功：{day}\n"
        f"exit={completed.returncode} · {attempt_label}\n"
        "系統保留所有原始資料，下一個復原時段會再試；未知錯誤唔會自動改 code。"
    )
    code = completed.returncode or 1
    return finish(
        code,
        "partial" if code in (75, 124) else "failed",
        "analysis_recovery_failed",
    )


if __name__ == "__main__":
    raise SystemExit(main())
