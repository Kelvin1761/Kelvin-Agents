#!/usr/bin/env python3
"""Tennis Wong Choi scheduled runs (Sydney time; launchd templates in ../launchd).

  --night [auto|21:00|23:00]  21:00 prices TOMORROW and records 精選 silently;
                              23:00 re-prices and always sends the main card
                              (every 精選 frozen so far, Kelvin 2026-11-20).
  --refresh-today             09:00 backup: prices TODAY, sends 補充精選 if any.
  (default)                   18:00 daily: review yesterday, archive, warm tomorrow.

The night job runs outside the control plane; the 09:00/18:00 jobs run through
it (``--control-json`` prints the outcome it reads). One lock serialises them.
Log lines ``run_source=… mode=…`` and ``HEALTH_JSON {…}`` are read by
tennis_card_recovery.py / verify_scheduled_runs.py. The night job also writes
``tennis_night_status.json`` for job_freshness.py, because the log is shared.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import tempfile
import sqlite3
import subprocess
import sys
import time
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR / "src"))

LOG_DIR = Path(os.environ.get("TENNIS_LOG_DIR") or (PROJECT_DIR / "data" / "logs"))
LOCK_NAME = "tennis_daily_schedule.lock"
NIGHT_STATUS_NAME = "tennis_night_status.json"
TIMEZONE = "Australia/Sydney"
MAX_LOG_BYTES = 8 * 1024 * 1024
LOG_BACKUPS = 5
NIGHT_LOCK_WAIT_SECONDS = 40 * 60
DASHBOARD_SETTLEMENT = PROJECT_DIR.parent / "Horse_Racing_Dashboard" / "settle_dashboard_bets.py"


class TemporaryDataUnavailable(RuntimeError):
    """Live data missing for now; retry later (exit 75)."""


class AnalysisBoardMissing(RuntimeError):
    """The board is absent on a day it cannot legitimately be (exit 70)."""


# --------------------------------------------------------------------------- plumbing

def local_today() -> date:
    return datetime.now(ZoneInfo(TIMEZONE)).date()


def _rotate(path: Path) -> None:
    try:
        if path.stat().st_size < MAX_LOG_BYTES:
            return
    except OSError:
        return
    oldest = path.with_suffix(path.suffix + f".{LOG_BACKUPS}")
    if oldest.exists():
        oldest.unlink()
    for index in range(LOG_BACKUPS - 1, 0, -1):
        source = path.with_suffix(path.suffix + f".{index}")
        if source.exists():
            source.rename(path.with_suffix(path.suffix + f".{index + 1}"))
    path.rename(path.with_suffix(path.suffix + ".1"))


def log(message: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    line = f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    path = LOG_DIR / "tennis_daily_schedule.log"
    _rotate(path)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


# --------------------------------------------------------------------------- night status

_NIGHT_ERRORS: list[dict] = []


def _night_error(message: str, exc: BaseException | None = None, *, alerted: bool = False) -> None:
    """Remember a failure for the status file. Text only: a kept exception would pin DB handles.

    ``alerted=True``: the caller already sent its own primary warning, so the 09:00 card won't repeat it.
    """
    _NIGHT_ERRORS.append({"message": message, "alerted": alerted, "traceback": "".join(
        traceback.format_exception(type(exc), exc, exc.__traceback__)) if exc else ""})


def _warn_card_errors(match_date: str) -> None:
    """09:00 card：publish() 食咗嘅錯 -> primary 警告。班次狀態照舊 succeeded：

    補班（tennis_card_recovery）靠退出 0 認分析成功，報 partial 會令佢誤報「自動復原未成功」。
    """
    fresh = [e["message"] for e in _NIGHT_ERRORS if not e.get("alerted")]
    if fresh:
        try:
            _shared_skills()
            from shared_wong_choi import run_log
            text = run_log.redact("；".join(fresh))
        except Exception:  # noqa: BLE001 - 遮唔到就唔貼原文，只講數量
            text = f"{len(fresh)} 項錯誤（詳情睇 log）"
        notify(f"⚠️ Tennis 09:00 補充精選部分失敗（{match_date}）：{text[:300]}", audience="primary")


def _shared_skills() -> None:
    skills = str(PROJECT_DIR.parent / ".agents" / "skills")
    if skills not in sys.path:
        sys.path.insert(0, skills)


def _process_start() -> str | None:
    """Tells a live run from a reused PID; without it the reader falls back to the run's age."""
    try:
        _shared_skills()
        from shared_wong_choi.research_liveness import probe_process_start_token
        return probe_process_start_token(os.getpid())
    except Exception:  # noqa: BLE001
        return None


def _write_night_status(row: dict) -> None:
    """Call it holding the scheduler lock. Atomic; a failed write is logged and never changes the run's outcome.

    job_freshness.py ignores a status older than the last night line in the log,
    so a missed write cannot pass an earlier success off as this run's.
    """
    try:
        _shared_skills()
        from shared_wong_choi import run_log
        # Only this text can hold a secret; masking the whole row would also blank process_start_token.
        text = run_log.redact_all({
            "errors": [e["message"] for e in _NIGHT_ERRORS],
            "traceback": run_log.clip("\n".join(e["traceback"] for e in _NIGHT_ERRORS if e["traceback"]), 4000)})
        out = {**row, **text, "errors": [e[:500] for e in text["errors"]]}        # mask first, then cut
        path = LOG_DIR / NIGHT_STATUS_NAME
        temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        with temp.open("w", encoding="utf-8") as handle:
            json.dump(out, handle, ensure_ascii=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        temp.replace(path)
    except Exception as exc:  # noqa: BLE001
        try:
            log(f"NIGHT status file not written: {type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001 - e.g. disk full; log() has already printed the line
            pass


def _night_now() -> str:
    return datetime.now(ZoneInfo(TIMEZONE)).isoformat()


def notify(text: str, *, audience: str = "primary") -> bool:
    from tennis_wc.publish.telegram import notify as send

    return send(text, audience=audience)


def _vacuum_headroom_ok(db_path) -> bool:
    """VACUUM 要寫一份完整暫存庫＋journal：要 2×DB＋2GiB 空位（同一卷；SQLite 暫存喺 TMPDIR，亦喺內置碟）。"""
    try:
        db_bytes = Path(db_path).stat().st_size
        free = min(shutil.disk_usage(Path(db_path).parent).free,
                   shutil.disk_usage(tempfile.gettempdir()).free)
    except OSError:
        return False
    return free >= int(db_bytes * 2.0) + 2 * 1024 ** 3


def disk_headroom(db_path: Path | None = None) -> dict:
    """Twice the database (VACUUM/backup) and at least 2GB must be free."""
    try:
        db_bytes = (db_path or PROJECT_DIR / "tennis_wc.db").stat().st_size
    except OSError:
        db_bytes = 0
    required = max(int(db_bytes * 2.0), 2 * 1024 ** 3)
    free = shutil.disk_usage((db_path or PROJECT_DIR / "tennis_wc.db").parent).free
    return {"ok": free >= required, "free_bytes": free, "required_bytes": required,
            "detail": f"{free / 1024 ** 3:.1f}GB free, {required / 1024 ** 3:.1f}GB required "
                      f"for a {db_bytes / 1024 ** 3:.1f}GB database"}


def preflight() -> None:
    from tennis_wc.config import get_settings
    from tennis_wc.store.migrations import init_db
    from tennis_wc.diagnostics import format_network_failure, run_network_check

    check = run_network_check()
    if check.get("diagnosis") != "network_ready":
        raise TemporaryDataUnavailable(
            f"live network preflight failed ({format_network_failure(check)})"
        )
    settings = get_settings()
    mock = [name for name in ("tennis_provider", "odds_provider")
            if str(getattr(settings, name) or "mock").lower() == "mock"]
    if mock:
        raise AnalysisBoardMissing(f"live provider config invalid: {', '.join(mock)} resolved to mock")
    init_db()
    log(f"Preflight passed. tennis={settings.tennis_provider} odds={settings.odds_provider}")


# --------------------------------------------------------------------------- analysis

_CONTROL_ANALYSES: list[dict] = []
_CONTROL_MAINTENANCE: dict = {}


def weekly_vacuum(today: date, *, db_path: Path | None = None,
                  min_free_bytes: int = 200 * 1024 ** 2) -> dict:
    """Reclaim free pages on Sunday; maintenance never fails the daily run."""
    result = {"status": "skipped", "reason": "weekday"}
    conn = None
    from tennis_wc.store.db import is_busy_error
    try:
        if today.weekday() != 6:
            return result
        from tennis_wc.store.db import get_db_path
        path = db_path if db_path is not None else get_db_path()
        conn = sqlite3.connect(path, timeout=1)
        conn.execute("PRAGMA busy_timeout = 1000")
        def free_bytes():
            return conn.execute("PRAGMA freelist_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]
        result = {"status": "skipped", "freelist_before_bytes": free_bytes()}
        if result["freelist_before_bytes"] < min_free_bytes:
            result["reason"] = "below_threshold"
        elif not _vacuum_headroom_ok(path):
            result["reason"] = "disk_headroom_low"
        else:
            for attempt in range(2):
                try:
                    conn.execute("VACUUM")
                    result.update(status="completed", freelist_after_bytes=free_bytes())
                    break
                except sqlite3.OperationalError as exc:
                    if not is_busy_error(exc):
                        raise
                    if attempt == 0:
                        time.sleep(1)
                    else:
                        result["reason"] = "busy"
    except Exception as exc:  # noqa: BLE001 - optional maintenance
        busy = is_busy_error(exc)
        result.update(status="skipped", reason="busy" if busy else "error", error=f"{type(exc).__name__}: {exc}")
    finally:
        # 關庫／寫 log 失敗都唔准拖死每日 run（Sol 12-12）
        try:
            if conn is not None:
                conn.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            log("VACUUM " + json.dumps(result, sort_keys=True))
        except Exception:  # noqa: BLE001
            pass
    return result


def analyse(match_date: str, *, today: str) -> dict:
    """Price one date; raise when readiness says the board is broken or incomplete."""
    from tennis_wc import run
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.maintenance import (archive_settled_feature_snapshots, prune_raw_response_bodies,
                                              prune_superseded_feature_snapshots)

    log(f"Running analysis for {match_date} (horizon={run.horizon(match_date, today)})")
    payload = run.price_day(match_date, today=today)
    errors, warnings = payload["source_errors"], payload["source_warnings"]
    _CONTROL_ANALYSES.append({"date": match_date, "imports": payload.get("source_imports", {}),
                              "errors": errors, "warnings": warnings, "stage_timings": payload.get("stage_timings", []),
                              "error_count": len(errors), "warning_count": len(warnings)})
    log(f"Analysis complete. matches={payload['matches_analysed']} valid={payload['valid_feature_snapshots']} "
        f"props={payload['props_priced']} report={payload['report_path']}")
    if errors:
        log(f"WARNING: {len(errors)} source(s) failed: {json.dumps(errors, ensure_ascii=False)[:2000]}")
    if warnings:
        log(f"WARNING: {len(warnings)} source(s) degraded: {json.dumps(warnings, ensure_ascii=False)[:2000]}")
    try:
        with get_connection() as conn:
            pruned = prune_raw_response_bodies(conn, keep_days=7, dry_run=False)
            prune_superseded_feature_snapshots(conn, keep_days=7, dry_run=False)
            archive_settled_feature_snapshots(conn, keep_days=30, dry_run=False)
        if pruned.get("rows"):
            log(f"Compacted {pruned['rows']} superseded API payloads losslessly.")
    except Exception as exc:  # noqa: BLE001 - retention never fails a run
        log(f"Retention step skipped: {exc}")
    ready = payload["readiness"]
    coverage = payload.get("odds_coverage") or {}
    ranking_fallbacks = []
    for warning in warnings:
        if warning.get("warning") != "rankings_cache_fallback":
            continue
        ranking_date = warning.get("cached_latest_ranking_date")
        try:
            age_days = (date.fromisoformat(today) - date.fromisoformat(ranking_date)).days
        except (TypeError, ValueError):
            age_days = None
        ranking_fallbacks.append({"source": warning.get("source"), "ranking_date": ranking_date,
                                  "age_days": age_days})
    health_severity = "warning" if ready["severity"] in ("ok", "expected_empty") and ranking_fallbacks else ready["severity"]
    log("HEALTH_JSON " + json.dumps({
        "date": match_date, "horizon": ready["horizon"], "severity": health_severity,
        "fixtures": coverage.get("fixtures"), "priced": coverage.get("priced_matches"),
        "analysed": payload["matches_analysed"], "props": payload["props_priced"],
        "source_errors": len(errors), "source_warnings": len(warnings),
        "ranking_fallbacks": ranking_fallbacks}, ensure_ascii=False))
    observed = "; ".join(ready["observed"]) or "none"
    if ready["severity"] == "error":
        raise AnalysisBoardMissing(f"analysis for {match_date} is BROKEN, not merely early: {observed}")
    if ready["severity"] == "retry":
        raise TemporaryDataUnavailable(f"analysis for {match_date} is incomplete: {observed}")
    if ready["severity"] == "expected_empty":
        log(f"Book not open for {match_date} yet ({observed}).")
    return payload


def publish(match_date: str, label: str, *, main: bool, payload: dict | None = None,
            send: bool = True) -> list[dict]:
    """Record 精選, deploy the dashboard, then send Telegram (in that order).

    ``send=False`` records and deploys only (the silent 21:00 pass).
    """
    from tennis_wc.publish.telegram import publish_featured

    deployed = []

    def deploy() -> None:
        deployed.append(True)
        publish_dashboard(match_date, payload)

    try:
        return publish_featured(match_date, label, main=main, before_send=deploy, send=send)
    except Exception as exc:  # noqa: BLE001 - never mask the run outcome
        log(f"精選 {label} failed: {exc}")
        _night_error(f"精選 {label} failed: {type(exc).__name__}: {exc}", exc)
        return []
    finally:
        if not deployed:
            deploy()


def publish_dashboard(match_date: str, payload: dict | None) -> None:
    """Report, evidence and dashboard deploy, AFTER 精選 so they carry the picks."""
    from tennis_wc import run

    if payload is None:
        log(f"Dashboard deploy skipped for {match_date}: no completed analysis.")
        return
    try:
        out = run.publish_day(match_date, payload)
        result = out.get("cloudflare_deploy") or {}
        log(f"Dashboard deploy: {json.dumps(result, ensure_ascii=False)}")
        if result.get("status") == "failed":
            _night_error(f"Dashboard deploy failed: {result}", alerted=True)
            notify(f"⚠️ Tennis dashboard 發佈失敗（{match_date}）：{result}", audience="primary")
    except Exception as exc:  # noqa: BLE001 - a dashboard failure never fails the run
        log(f"Dashboard deploy failed: {type(exc).__name__}: {exc}")
        _night_error(f"Dashboard deploy failed: {type(exc).__name__}: {exc}", exc, alerted=True)
        notify(f"⚠️ Tennis dashboard 發佈失敗（{match_date}）：{type(exc).__name__}: {exc}", audience="primary")


# --------------------------------------------------------------------------- the three jobs

def night(today: date, label: str) -> int:
    """Tomorrow's 精選: 21:00 records silently, 23:00 sends the main card. Never raises.

    Kelvin 2026-11-20: the main card moved 21:00 -> 23:00. In the week before,
    21:00 saw 15-30 priced props and 23:00 40-80, and 21:00 found no pick on
    four nights running. 21:00 still runs and freezes picks at its price, so
    the forward test (EXP-20261105-10) is unchanged; only the message moved.
    """
    target = (today + timedelta(days=1)).isoformat()
    main = label == "23:00"
    failure = None
    payload = None
    try:
        preflight()
        payload = analyse(target, today=today.isoformat())
    except Exception as exc:  # noqa: BLE001 - still publish what was priced
        failure = f"{type(exc).__name__}: {exc}"
        log(f"NIGHT {label}: analysis failed: {failure}")
        _night_error(failure, exc)
    if main:
        # The main card goes out even after a failed pass: it lists the picks
        # frozen at 21:00, which are still good.
        added = publish(target, label, main=True, payload=payload)
    else:
        added = publish(target, label, main=False, payload=payload, send=False)
    if main:
        try:
            from tennis_wc.select.earliest_price import seal_earliest_price
            seal_earliest_price(today.isoformat(), datetime.now(ZoneInfo(TIMEZONE)))
        except Exception as exc:  # noqa: BLE001 - research seal never blocks the card
            log(f"earliest-price seal skipped: {exc}")
    if failure and main:
        notify(f"⚠️ Tennis 23:00 精選抓盤失敗（{target}）：{failure[:300]}\n"
               f"主 card 照發已記錄嘅 {len(added)} 注新精選連 21:00 嗰批；明朝 09:00 會再試。")
    log(f"NIGHT {label}: done, +{len(added)} 精選")
    return 1 if failure else 0


def card(today: date) -> None:
    """09:00 backup: price today, top up 精選."""
    payload = None
    try:
        preflight()
        payload = analyse(today.isoformat(), today=today.isoformat())
    finally:
        publish(today.isoformat(), "09:00", main=False, payload=payload)


def daily(today: date) -> None:
    """18:00: review + settle yesterday, ROI board, archive; warm tomorrow."""
    from tennis_wc import run
    from tennis_wc.publish.telegram import forward_milestone, gate_forward_milestone, send_roi_board, shadow_forward_milestones

    yesterday = (today - timedelta(days=1)).isoformat()
    preflight()
    history = _lowtier_corpus(yesterday)
    log(f"Reviewing previous day: {yesterday}")
    review = run.review_day(yesterday)
    review.setdefault("source_errors", []).extend({"source": "tennisexplorer_history", **e}
                                   for e in (history or {}).get("errors", []))
    _CONTROL_ANALYSES.append({"date": yesterday, "stage": "review", "errors": review["source_errors"],
                              "error_count": len(review["source_errors"])})
    if review["source_errors"]:
        log(f"WARNING: review source_errors: {json.dumps(review['source_errors'], ensure_ascii=False)}")
    try:
        from tennis_wc.publish.telegram import tennis_source_alert
        tennis_source_alert(LOG_DIR, review["source_errors"])
    except Exception as exc:  # noqa: BLE001
        log(f"Tennis source alert failed: {exc}")
    log(f"Review: graded={review['settlement']['graded']} voided={review['settlement']['voided']} "
        f"pending_for_date={review['pending_for_date']}")
    if os.environ.get("TENNIS_NOTIFY_PERFORMANCE") == "1":
        try:
            send_roi_board(yesterday, today.isoformat())
        except Exception as exc:  # noqa: BLE001
            log(f"ROI board skipped: {exc}")
    try:
        forward_milestone(LOG_DIR)
    except Exception as exc:  # noqa: BLE001
        log(f"精選 forward milestone check skipped: {exc}")
    try:
        shadow_forward_milestones(LOG_DIR)
    except Exception as exc:  # noqa: BLE001
        log(f"精選 shadow milestone check skipped: {exc}")
    try:
        gate_forward_milestone(LOG_DIR)
    except Exception as exc:  # noqa: BLE001
        log(f"精選數據門檻判決 check skipped: {exc}")
    try:
        from tennis_wc.select import betfair_clv
        from tennis_wc.store.db import get_connection
        with get_connection() as clv_conn:
            log(f"Betfair CLV diagnostic: {betfair_clv.record(clv_conn)}")
    except Exception as exc:  # noqa: BLE001
        log(f"Betfair CLV diagnostic skipped: {exc}")
    try:
        from tennis_wc.publish.telegram import earliest_price_milestone
        earliest_price_milestone(LOG_DIR)
    except Exception as exc:  # noqa: BLE001
        log(f"earliest-price milestone skipped: {exc}")
    try:
        from tennis_wc.publish.telegram import publish_forward_board
        publish_forward_board(LOG_DIR)
    except Exception as exc:  # noqa: BLE001
        log(f"forward 總板 skipped: {exc}")
    _dashboard_settlements(yesterday)
    _post_review(yesterday)
    if run.results_extracted(review):
        _archive(yesterday)
    tomorrow = (today + timedelta(days=1)).isoformat()
    payload = analyse(tomorrow, today=today.isoformat())
    _CONTROL_MAINTENANCE.update(weekly_vacuum(today))
    publish_dashboard(tomorrow, payload)
    if today.weekday() == 6:
        try:
            from tennis_wc.publish.weekly import send_weekly

            send_weekly(today.isoformat())
            log("Weekly review sent.")
        except Exception as exc:  # noqa: BLE001
            log(f"Weekly review skipped: {exc}")


POST_REVIEW_SPORTS = PROJECT_DIR.parent / ".agents" / "skills" / "shared_wong_choi" / "post_review_sports.py"
FIELD_HEALTH_SPORTS = PROJECT_DIR.parent / ".agents" / "skills" / "shared_wong_choi" / "field_health_sports.py"


def _post_review(match_date: str) -> None:
    """自動覆盤（自學循環 L1，2026-11-26）：`<WongChoiControl>/reviews/tennis/<日>.json/.md`＋content 摘要（每日一次）。
    只描述唔改模型；失敗只寫 log。"""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("WC_DISABLE_POST_REVIEW"):
        return
    try:   # 欄位健康（2026-11-26）：每日記錄所有輸入欄、捉「死咗／變常數／成批少咗」→ primary
        fh = subprocess.run([sys.executable, str(FIELD_HEALTH_SPORTS), "--domain", "tennis", "--date", match_date,
                             "--telegram"], cwd=str(PROJECT_DIR.parent), capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=600)
        log(f"Field health: rc={fh.returncode} {((fh.stdout or '') + (fh.stderr or '')).strip()[-300:]}")
    except Exception as exc:  # noqa: BLE001
        log(f"WARNING: field health failed: {exc}")
    try:
        proc = subprocess.run([sys.executable, str(POST_REVIEW_SPORTS), "--domain", "tennis", "--date", match_date,
                               "--telegram"], cwd=str(PROJECT_DIR.parent), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600)
        log(f"Post review: rc={proc.returncode} {((proc.stdout or '') + (proc.stderr or '')).strip()[-300:]}")
    except Exception as exc:  # noqa: BLE001
        log(f"WARNING: post review failed: {exc}")


def _lowtier_corpus(match_date: str) -> dict:
    """TennisExplorer scoreboard -> history (the only ITF source)."""
    from tennis_wc.sources.ingest_tennisexplorer_history import ingest_tennisexplorer_history

    try:
        summary = ingest_tennisexplorer_history(match_date, None)
        log(f"Lower-tier corpus: {summary.get('matches')} matches, {summary.get('players_created')} new players")
        return summary
    except Exception as exc:  # noqa: BLE001
        log(f"WARNING: lower-tier corpus top-up failed: {exc}")
        return {"errors": [{"error": f"{type(exc).__name__}: {exc}"}]}


def _dashboard_settlements(match_date: str) -> None:
    if not DASHBOARD_SETTLEMENT.is_file():
        return
    try:
        result = subprocess.run([sys.executable, str(DASHBOARD_SETTLEMENT), "--date", match_date, "--apply"],
                                cwd=str(PROJECT_DIR.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                encoding="utf-8", errors="replace", timeout=90)
        if result.returncode != 0:      # 只寫 WARNING，唔令 18:00 正式班失敗
            log(f"WARNING: dashboard auto-settlement exited {result.returncode}: {result.stdout.strip()[-1200:]}")
        elif result.stdout.strip():
            log(f"Dashboard settlement: {result.stdout.strip()[-1200:]}")
    except Exception as exc:  # noqa: BLE001
        log(f"WARNING: dashboard auto-settlement failed: {exc}")


def _archive(match_date: str) -> None:
    """Move the Drive analysis folder into 'Archieve Tennis Analysis' once results are in."""
    from tennis_wc.publish.report import drive_dir

    source = drive_dir(match_date)
    destination = source.parent / "Archieve Tennis Analysis" / source.name
    if not source.exists():
        return
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            destination = destination.with_name(f"{source.name} rerun {datetime.now():%Y%m%d-%H%M%S}")
        shutil.move(str(source), str(destination))
        log(f"Archived {source.name} -> {destination}")
    except OSError as exc:
        log(f"Archive deferred for {source.name}: {exc}")


# --------------------------------------------------------------------------- entry

def _lock(path: Path, wait_seconds: int):
    handle = path.open("w")
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except BlockingIOError:
            if time.monotonic() >= deadline:
                handle.close()
                return None
            time.sleep(30)


def _night_run(today: date, label: str, source: str) -> int:
    """Run night() and leave its outcome in the status file; exit code and exception pass through."""
    lock = _lock(LOG_DIR / LOCK_NAME, NIGHT_LOCK_WAIT_SECONDS)
    if lock is None:
        # The status file belongs to the lock holder; job_freshness reads this line from the log instead.
        log(f"NIGHT {label}: scheduler busy for 40 min; giving up.")
        notify(f"⚠️ Tennis {label} 精選未能開始：排程塞住 40 分鐘。")
        return 75
    with lock:
        log(f"Starting NIGHT {label} for {today + timedelta(days=1)}. run_source={source} mode=night")
        _NIGHT_ERRORS.clear()
        row = {"job": "tennis-night", "state": "running", "label": label, "source": source,
               "target_date": (today + timedelta(days=1)).isoformat(), "pid": os.getpid(),
               "process_start_token": _process_start(), "started_at": _night_now(),
               "completed_at": None, "exit_code": None}
        _write_night_status(row)
        try:
            code = night(today, label)
            # Exit 0 with a swallowed publish error is not a clean success.
            row.update(state="failed" if code else "partial" if _NIGHT_ERRORS else "succeeded", exit_code=code)
            return code
        except BaseException as exc:
            _night_error(f"{type(exc).__name__}: {exc}", exc)
            row["state"] = "failed" if isinstance(exc, Exception) else "interrupted"
            raise
        finally:
            row["completed_at"] = _night_now()
            _write_night_status(row)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--today", help="Override today's Sydney date (YYYY-MM-DD).")
    parser.add_argument("--source", default="manual", help="launchd / recovery / manual (logged).")
    parser.add_argument("--refresh-today", action="store_true", help="09:00 backup pass for today.")
    parser.add_argument("--night", nargs="?", const="auto", choices=("auto", "21:00", "23:00"))
    parser.add_argument("--control-json", action="store_true", help="Print the control-plane outcome.")
    parser.add_argument("--force", action="store_true", help=argparse.SUPPRESS)  # passed by recovery
    args = parser.parse_args(argv)
    _CONTROL_ANALYSES.clear()
    _CONTROL_MAINTENANCE.clear()

    today = date.fromisoformat(args.today) if args.today else local_today()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if args.night:
        label = args.night
        if label == "auto":
            label = "21:00" if datetime.now(ZoneInfo(TIMEZONE)).hour < 22 else "23:00"
        return _night_run(today, label, args.source)

    mode = "card" if args.refresh_today else "daily"
    target = (today if args.refresh_today else today + timedelta(days=1)).isoformat()

    def done(code: int, status: str, reason: str | None = None) -> int:
        if args.control_json:
            out = {"status": status, "mode": mode, "target_date": target, "exit_code": code}
            if reason:
                out["reason"] = reason
            if _CONTROL_MAINTENANCE:
                out["vacuum"] = _CONTROL_MAINTENANCE
            if _CONTROL_ANALYSES:
                out["source_analyses"] = _CONTROL_ANALYSES
            print(json.dumps(out, ensure_ascii=False, sort_keys=True))
        return code

    headroom = disk_headroom()
    if not headroom["ok"]:
        log(f"DISK HEADROOM TOO LOW: {headroom['detail']} -- refusing to start.")
        return done(75, "partial", "disk_headroom_low")
    lock = _lock(LOG_DIR / LOCK_NAME, 0)
    if lock is None:
        log("Another Tennis Wong Choi run is already active; exiting.")
        return done(0, "blocked", "scheduler_locked")
    with lock:
        log(f"Starting {mode} for {target}. run_source={args.source} mode={mode}")
        _NIGHT_ERRORS.clear()
        try:
            if args.refresh_today:
                card(today)
            else:
                daily(today)
        except AnalysisBoardMissing as exc:
            log(f"BOARD MISSING: {exc}")
            notify(f"🎾 Tennis Wong Choi — 出唔到咭\n{exc}")
            return done(70, "failed", "analysis_board_missing")
        except TemporaryDataUnavailable as exc:
            log(f"TEMPORARY DATA FAILURE: {exc}")
            return done(75, "partial", "temporary_data_unavailable")
        except Exception as exc:  # noqa: BLE001
            log(f"{mode} failed: {type(exc).__name__}: {exc}")
            return done(1, "failed", f"{type(exc).__name__}: {exc}")
        log(f"{'Same-day refresh' if args.refresh_today else 'Scheduled workflow'} complete.")
        if args.refresh_today:
            _warn_card_errors(target)
        return done(0, "succeeded")


if __name__ == "__main__":
    raise SystemExit(main())
