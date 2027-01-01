#!/usr/bin/env python3
"""Unattended-safe scheduler around the canonical NBA Wong Choi orchestrator.

This file owns scheduling, idempotency, immutable snapshots, post-game review,
health and deployment.  It deliberately does not implement prediction logic.
"""
from __future__ import annotations

import argparse
import csv
import datetime as _datetime
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time as _time
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parents[3]
NBA_SKILL = HERE.parent
ORCHESTRATOR = NBA_SKILL / "nba_orchestrator.py"
REVIEW_ARCHIVE = (
    NBA_SKILL / "nba_reflector" / "scripts" / "nba_daily_review_archive.py"
)
LOG_DIR = HERE / "logs"
STATE_DIR = HERE / "state"
NOTIFICATION_STATE = STATE_DIR / "telegram_notifications.json"
SYDNEY = ZoneInfo("Australia/Sydney")
TEMPORARY_FAILURE = 75
SLIPS_SHADOW = True

sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(NBA_SKILL))
from nba_schedule import canonical_game_tag, load_espn_events, load_espn_schedule  # noqa: E402
from nba_season import classify_nba_season  # noqa: E402
from wongchoi_paths import NBA_ANALYSIS, prediction_snapshot_dir, snapshot_offload_marker  # noqa: E402
from nba_research_evidence import (  # noqa: E402
    build_feature_projection,
    build_recommendation_projection,
    freeze_settlement_artifacts,
)
import nba_market_ledger as market_ledger  # noqa: E402
import nba_combo_roi  # noqa: E402
import nba_steady_policy as steady_policy  # noqa: E402
import nba_reliability  # noqa: E402
import nba_no_prediction as no_prediction  # noqa: E402
import nba_forward_tracker as forward_tracker  # noqa: E402
import nba_featured_card as featured_card  # noqa: E402
import nba_featured_availability as featured_availability  # noqa: E402
import nba_featured_shadow_record as featured_shadow_record  # noqa: E402

HOOK_DIR = (
    PROJECT_ROOT
    / ".agents"
    / "skills"
    / "shared_racing"
    / "post_success_hooks"
    / "scripts"
)
SHARED_DIR = PROJECT_ROOT / ".agents" / "skills" / "shared_racing" / "scripts"
sys.path.insert(0, str(HOOK_DIR))
sys.path.insert(0, str(SHARED_DIR))
from cloudflare_deploy_hook import run_post_success_cloudflare_deploy_result  # noqa: E402
import racing_telegram  # noqa: E402
from racing_telegram import send_message  # noqa: E402

DASHBOARD_BACKEND = PROJECT_ROOT / "Horse_Racing_Dashboard" / "backend"
sys.path.insert(0, str(DASHBOARD_BACKEND))
from services.multisport_exporter import export_nba_snapshot, nba_publication_firewall  # noqa: E402

SHARED_WC_DIR = PROJECT_ROOT / ".agents" / "skills"
sys.path.insert(0, str(SHARED_WC_DIR))
from shared_wong_choi.schedule_policy import (  # noqa: E402
    FreshnessRole,
    jobs_for,
    nba_pregame_role,
)
from shared_wong_choi.contracts import Domain  # noqa: E402
from shared_wong_choi.domain_evidence import (  # noqa: E402
    record_prediction_decision_if_configured,
    record_settlement_for_event,
)
from shared_wong_choi.evidence import DecisionState  # noqa: E402
from shared_wong_choi.scheduler_runtime import (  # noqa: E402
    LockSpec, every, lease, read_holder, write_holder,
)

CLAW_SPORTSBET = (
    NBA_SKILL / "nba_data_extractor" / "scripts" / "claw_sportsbet_odds.py"
)


class TemporaryFailure(RuntimeError):
    """A retryable source/deploy/results failure."""


class PlayerMarketsWaiting(TemporaryFailure):
    """Verified source waiting, distinct from a broken extraction or analysis."""

    reason = "player_markets_not_open"
    step = "player_markets"
    notification_key = "waiting-player-markets"
    title = "等待球員盤口"
    source_note = "Sportsbet 未開球員盤口；下次排程會重新抓取。"

    def __init__(self, games: list[str]) -> None:
        self.games = sorted(set(games))
        super().__init__(self.reason + ":" + ",".join(self.games))


class GameMarketsWaiting(PlayerMarketsWaiting):
    reason = "sportsbet_game_data_missing"
    step = "game_markets"
    notification_key = "waiting-game-markets"
    title = "等待賽事盤口資料"
    source_note = "Sportsbet 賽事資料未齊；下次排程會重新抓取。"


def _waiting_market_games(result: subprocess.CompletedProcess[str], status: str, reason: str) -> list[str]:
    if result.returncode != TEMPORARY_FAILURE:
        return []
    prefix = "NBA_PIPELINE_RESULT: "
    for line in reversed(result.stdout.splitlines()):
        if not line.startswith(prefix):
            continue
        try:
            payload = json.loads(line[len(prefix):])
        except ValueError:
            return []
        if not isinstance(payload, dict):
            return []
        games = payload.get("waiting_games")
        if (
            payload.get("status") == status
            and payload.get("reason") == reason
            and isinstance(games, list)
            and games
            and all(isinstance(tag, str) and tag for tag in games)
        ):
            return sorted(set(games))
        return []
    return []


class AnalysisGamesBlocked(TemporaryFailure):
    """Some games failed the per-game firewall; the others are publishable.

    Before 2026-10-14 one blocked game made the orchestrator exit 1 and the
    scheduler froze nothing at all, so postgame had no prediction to review
    (2026-10-10/11/12: ``live_analysis_has_no_prediction_snapshot``).
    """

    def __init__(self, blocked: list[str], passed: list[str], waiting: list[str] = ()) -> None:
        self.blocked = sorted(set(blocked))
        self.passed = sorted(set(passed))
        # orchestrator 明確話 player_markets_not_open 嘅場（其餘 blocked 係防火牆／pipeline 失敗）
        self.waiting = sorted(set(waiting) & set(self.blocked))
        super().__init__("games_blocked:" + ",".join(self.blocked))


def _valid_price(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return price > 1 and price != float("inf")


def player_markets_unopened(odds: Any, target_date: str) -> bool:
    """單場 Sportsbet 檔係咪「抓取成功、只係球員盤未開」。

    要齊：檔屬目標日、獨贏兩邊有價（證明頁面抓得到）、`two_way_capture.group_api` 係
    "no_tabs"（Sportsbet 真係冇球員盤 tab）或 "ok"（tab 正常讀到但係空），而且兩個方向
    （`player_props` 單邊／里程碑、`player_props_two_way`／`player_props_available_sides` 大細）
    每個類別都係空 dict。group_api 係 "failed"／"partial"／"skipped_live"／欄位缺失、球員盤有任何球員
    （就算一條價都解析唔到）、欄位唔係 dict、或者冇獨贏價 = 抓取／解析問題，**唔當未開盤**。
    只用嚟喺訊息加字，唔影響任何執行狀態。
    """
    if not isinstance(odds, dict):
        return False
    dates = [value for value in (odds.get("target_analysis_date"), odds.get("event_local_date")) if value]
    if not dates or any(value != target_date for value in dates):
        return False
    capture = odds.get("two_way_capture")
    if not isinstance(capture, dict) or capture.get("group_api") not in ("no_tabs", "ok"):
        return False
    lines = odds.get("game_lines")
    if not isinstance(lines, dict) or not (_valid_price(lines.get("ml_away")) and _valid_price(lines.get("ml_home"))):
        return False
    if "player_props" not in odds:
        return False
    for key in ("player_props", "player_props_two_way", "player_props_available_sides"):
        props = odds.get(key, {})
        if not isinstance(props, dict) or any(not isinstance(players, dict) or players for players in props.values()):
            return False
    return True


def split_unopened_games(
    folder: Path, target_date: str, blocked: Any, frozen_tags: Any,
) -> tuple[list[str], list[str]]:
    """→ (其餘場次, 未開盤場次)。只畀 pregame 喺失敗原因加「N 場 Sportsbet 未開球員盤」字句。

    未開盤 = 該場 `Sportsbet_Odds_<tag>.json` 符合 `player_markets_unopened`，而同一日有其他場次
    已經凍結（`frozen_tags` 非空 = 抓價同分析冇壞）。冇任何場次凍結 → 全部唔標。
    呼叫者要自己先篩走 orchestrator 冇講 waiting 嘅場（防火牆／管線失敗）。
    結果唔改任何狀態：partial／temporary_failure、退出碼、21:45 補跑、Bet Return 全部照舊。
    """
    blocked = sorted(set(blocked))
    if not set(frozen_tags or ()) - set(blocked):
        return blocked, []
    unopened = [tag for tag in blocked
                if player_markets_unopened(_read_json(folder / f"Sportsbet_Odds_{tag}.json", None), target_date)]
    return [tag for tag in blocked if tag not in unopened], unopened


def blocked_games_result(result: subprocess.CompletedProcess[str]) -> dict[str, Any] | None:
    """Parse the orchestrator's ``games_blocked`` outcome (exit 1 only)."""
    if result.returncode != 1:
        return None
    prefix = "NBA_PIPELINE_RESULT: "
    for line in reversed(result.stdout.splitlines()):
        if not line.startswith(prefix):
            continue
        try:
            payload = json.loads(line[len(prefix):])
        except ValueError:
            return None
        if not isinstance(payload, dict) or payload.get("status") != "games_blocked":
            return None
        blocked = payload.get("blocked_games")
        passed = payload.get("passed_games")
        if not (
            isinstance(blocked, list)
            and blocked
            and isinstance(passed, list)
            and all(isinstance(tag, str) and tag for tag in [*blocked, *passed])
        ):
            return None
        return {
            "blocked": sorted(set(blocked)),
            "passed": sorted(set(passed)),
            "sgm_ok": payload.get("sgm_ok") is True,
        }
    return None


def waiting_player_games(result: subprocess.CompletedProcess[str]) -> list[str]:
    return _waiting_market_games(result, "waiting_player_markets", "player_markets_not_open")


def waiting_game_markets(result: subprocess.CompletedProcess[str]) -> list[str]:
    return _waiting_market_games(result, "waiting_game_markets", "sportsbet_game_data_missing")


class RunLog:
    def __init__(self, mode: str, target_date: str) -> None:
        now = datetime.now(SYDNEY)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.path = LOG_DIR / f"run-{now:%Y%m%d-%H%M%S}-{mode}.json"
        self.payload: dict[str, Any] = {
            "task_name": "nba-wong-choi-daily",
            "mode": mode,
            "target_date": target_date,
            "timezone": "Australia/Sydney",
            "started_at": now.isoformat(),
            "completed_at": None,
            "status": "running",
            "steps": [],
            "errors": [],
            "warnings": [],
        }
        self.write()

    def step(self, name: str, status: str, **detail: Any) -> None:
        self.payload["steps"].append(
            {"step": name, "status": status, "at": datetime.now(SYDNEY).isoformat(), **detail}
        )
        self.write()

    def finish(self, status: str, **detail: Any) -> None:
        self.payload.update(detail)
        self.payload["status"] = status
        self.payload["completed_at"] = datetime.now(SYDNEY).isoformat()
        self.write()

    def write(self) -> None:
        temp = self.path.with_suffix(".tmp")
        temp.write_text(
            json.dumps(self.payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temp.replace(self.path)


def now_sydney() -> datetime:
    return datetime.now(SYDNEY)


def pregame_target(now: datetime) -> date:
    """Evening runs warm tomorrow; midnight/morning runs cover today."""
    return now.date() + timedelta(days=1) if now.timetz().replace(tzinfo=None) >= time(12) else now.date()


def live_dir(target_date: str) -> Path:
    return PROJECT_ROOT / f"{target_date} NBA Analysis"


# 歸檔之後 live 位置只會剩 `_prediction_snapshots`（研究證據記錄嘅絕對路徑指住佢，所以唔可以搬走，
# EXP-20261125-03）。「淨係得證據，而且嗰日已經有歸檔」= 證據殼，唔係 live —— 否則 catch-up 會對已歸檔
# 嘅日子重跑 postgame。冇歸檔嘅（例如快照寫咗但報告未出）照舊當 live。
EVIDENCE_ONLY_NAMES = frozenset({"_prediction_snapshots", "_prediction_snapshots.offloaded.json", ".DS_Store"})


def is_evidence_shell(folder: Path) -> bool:
    if not folder.is_dir():
        return False
    names = {child.name for child in folder.iterdir()}
    return (bool(names & {"_prediction_snapshots", "_prediction_snapshots.offloaded.json"}) and names <= EVIDENCE_ONLY_NAMES
            and bool(archived_dirs(folder.name[:10])))


def is_live(folder: Path) -> bool:
    return folder.is_dir() and not is_evidence_shell(folder)


def archived_dirs(target_date: str) -> list[Path]:
    if not NBA_ANALYSIS.is_dir():
        return []
    return sorted(NBA_ANALYSIS.glob(f"{target_date} NBA Analysis*"))


ORCHESTRATOR_BUDGET_WARN = 0.5
RUN_TIMEOUT = 7200
FEATURED_START_DATE = "2026-11-11"  # EXP-20261110-01 first forward target date
# Kelvin 2026-11-10 (later the same day, before any card was affected): the SGM card
# keeps going out every day; the 大細盤精選 paper card follows it, and the ROI board
# carries one line for each (`nba` = SGM, `nba_featured` = 精選 paper bets).
# Kelvin 2026-11-16 (EXP-20261116-09): SGM is track-only. Its content Telegram (21:00 card,
# partial card, morning slip update, availability alert, postgame SGM summary) stops; the
# dashboard keeps tracking it, the steady stop-loss still runs, and 大細盤精選 is the only
# content push. Set True to bring the SGM pushes back.
SGM_TELEGRAM = False

# 預設 7200：orchestrator 全 slate 跑法要俾夠時間（2026-10-26 七場要 61 分鐘，
# 舊嘅 3600 上限令 pregame 連日 TimeoutExpired）。要短嘅呼叫都有自己明確 timeout。
def _run(command: list[str], *, timeout: int = RUN_TIMEOUT) -> subprocess.CompletedProcess[str]:
    # ⚠️ 一定要 encoding="utf-8", errors="replace"。`text=True` 係嚴格 UTF-8，
    # 而 launchd 底下 locale 可能係 POSIX（會退去 ASCII）。2026-09-09 實測：
    # 一個 shell 錯誤訊息入面嘅孤立 0xef 就令 HKJC prerace 同 Tennis card
    # 兩個 run 死喺 UnicodeDecodeError，而個訊息連係邊條命令都冇講。
    # subprocess 輸出係俾人睇嘅 log，永遠唔應該有能力令 run 死。
    return subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        env=os.environ.copy(),
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return default


class StateFileUnreadable(RuntimeError):
    """收據／manifest 存在但讀唔到。刻意唔係 ValueError，免得被 `except ValueError` 當普通壞值吞走。"""


def _read_state_json(path: Path, default: Any) -> Any:
    """收據／manifest 專用：檔案唔存在先回 default；存在但讀壞就 raise —— 唔准當空，之後亦唔准覆寫原檔。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StateFileUnreadable(f"{path}: {type(exc).__name__}: {exc}") from exc


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp.replace(path)


# 收據檔（NOTIFICATION_STATE）由 pregame／postgame 排程同 forward tracker 背景程序共用，兩邊各自攞
# 唔同嘅工作鎖，所以收據本身要有自己嘅跨程序鎖：獨立 `<收據>.lock` 檔 flock，鎖住「讀→發→寫」成段。
# 等鎖有上限；等唔到就照發（唔可以令出單失敗），但唔寫共用收據，避免同持鎖寫手互相覆蓋。
NOTIFICATION_LOCK_WAIT_SECONDS = 60.0
NOTIFICATION_LOCK_POLL_SECONDS = 0.2


def _receipt_lock_path(path: Path) -> Path:
    return path.with_name(path.name + ".lock")


@contextmanager
def _notification_receipt_lock(path: Path):
    """yield True＝攞到鎖；False＝等夠上限／開唔到鎖檔（呼叫者照做，只係冇鎖保護）。永遠唔 raise。"""
    handle = None
    acquired = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(_receipt_lock_path(path), "a")
        deadline = None  # 第一次就攞到鎖（絕大部分情況）就唔使睇鐘
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                now = _time.monotonic()
                deadline = now + NOTIFICATION_LOCK_WAIT_SECONDS if deadline is None else deadline
                remaining = deadline - now
                if remaining <= 0:
                    break
                _time.sleep(min(NOTIFICATION_LOCK_POLL_SECONDS, remaining))
    except OSError as exc:
        print(f"NBA notify_once: receipt lock unavailable ({type(exc).__name__}); sending without lock",
              file=sys.stderr)
    else:
        if not acquired:
            print(f"NBA notify_once: receipt lock wait exceeded {NOTIFICATION_LOCK_WAIT_SECONDS:g}s; "
                  "sending without lock", file=sys.stderr)
    try:
        yield acquired
    finally:
        if handle is not None:
            try:
                if acquired:
                    fcntl.flock(handle, fcntl.LOCK_UN)
            except OSError:
                pass
            finally:
                handle.close()


def _write_json_atomic(path: Path, payload: Any) -> None:
    """唯一 tmp 名＋fsync＋os.replace：讀者永遠見到完整檔，兩個寫者亦唔會撞同一個 tmp。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def _read_receipts() -> dict[str, Any]:
    state = _read_state_json(NOTIFICATION_STATE, {})
    if not isinstance(state, dict):
        raise StateFileUnreadable(f"{NOTIFICATION_STATE}: not a JSON object")
    return state


def _record_receipt(state: dict[str, Any], key: str, audience: str, locked: bool,
                    result: dict[str, Any]) -> dict[str, Any]:
    """確認送達先寫舊收據（featured card 版本號等仍然讀呢份）；冇鎖唔寫，免得蓋走持鎖者嘅收據。"""
    if not locked:
        return result
    # 持鎖期間沿用第一次讀到嘅狀態，避免重讀失敗清走舊收據。
    state[key] = {"audience": audience, "sent_at": datetime.now(SYDNEY).isoformat(), "status": "sent"}
    try:
        _write_json_atomic(NOTIFICATION_STATE, state)
    except OSError as exc:
        print(f"NBA notify_once: receipt write failed ({type(exc).__name__}) for {key}", file=sys.stderr)
        result = {**result, "receipt_error": type(exc).__name__}
    return result


def _notify_two_state(state: dict[str, Any], key: str, message: str, audience: str,
                      locked: bool) -> dict[str, Any]:
    """三態狀態檔用唔到（控制根唔寫得等）而且一次都未發：退返舊兩態，寧可照發都唔好漏發。"""
    result = send_message(message, audience=audience)
    if not isinstance(result, dict):
        return {"ok": False, "status": "invalid_result"}
    result = {**result, "notice_state": "unavailable"}
    if result.get("ok") and result.get("status") == "sent":
        result = _record_receipt(state, key, audience, locked, result)
    return result


def notify_once(key: str, message: str, *, audience: str = "primary") -> dict[str, Any]:
    """Send one Telegram notification once（K221 三態，經 racing_telegram.notify_once）。

    - 舊收據（telegram_notifications.json）有呢個 key＝已發，唔郁共用狀態，回 duplicate_skipped。
    - 共用三態：sent＝傳輸確認全部送達；unsent＝肯定冇出街，下次照補；pending＝結果不明
      （逾時、部分送達、傳輸 raise），唔自動重發，`racing_telegram.py --pending-notices` 會列出，要人核實。
    - 確認送達照寫舊收據（兼容直接讀收據嘅 caller）。
    - 鎖語意不變：讀→發→寫成段喺跨程序收據鎖入面做（見 _notification_receipt_lock）；鎖攞唔到照發、唔寫舊收據。
      共用層另有每個 key 一把鎖（次序永遠係收據鎖→key 鎖）。
    - 收據存在但讀壞：唔發、唔寫（保留原檔畀人修），回 ok=False／receipt_unreadable 兼 stderr 報錯。
    - 共用狀態檔喺發送之前已經出事：退返舊兩態照發（唔可以漏發）；發送之後先出事：唔再發。
    """
    with _notification_receipt_lock(NOTIFICATION_STATE) as locked:
        try:
            state = _read_receipts()
        except StateFileUnreadable as exc:
            print(f"NBA notify_once: receipt unreadable, NOT sending or writing {key}: {exc}", file=sys.stderr)
            return {"ok": False, "status": "receipt_unreadable", "key": key, "error": str(exc)}
        if key in state:
            return {"ok": True, "status": "duplicate_skipped", "key": key}

        transport: dict[str, Any] = {}

        def sender(text: str, **kwargs: Any) -> Any:
            transport["called"] = True
            transport["result"] = send_message(text, **kwargs)
            return transport["result"]

        try:
            notice = racing_telegram.notify_once(key, message, audience=audience, sender=sender)
        except Exception as exc:  # noqa: BLE001 — 共用狀態檔出事唔可以令通知漏發
            if not transport.get("called"):
                print(f"NBA notify_once: notice state unavailable ({type(exc).__name__}) for {key}; "
                      "falling back to two-state receipt", file=sys.stderr)
                result = _notify_two_state(state, key, message, audience, locked)
                return result if locked else {**result, "receipt_lock": "unlocked"}
            # 已經發咗先出事（例如最終狀態寫唔到）：唔可以再發，照傳輸結果判斷
            print(f"NBA notify_once: notice state write failed after send ({type(exc).__name__}) for {key}",
                  file=sys.stderr)
            notice = (racing_telegram.NOTICE_SENT if racing_telegram.confirmed_sent(transport.get("result"))
                      else racing_telegram.NOTICE_PENDING)

        raw = transport.get("result")
        if notice == racing_telegram.NOTICE_SENT:
            if transport.get("called") and isinstance(raw, dict):
                result = {**raw, "notice_state": notice}
            else:  # 共用狀態早已記 sent（例如上次舊收據寫唔到）：唔發，順手補返舊收據
                result = {"ok": True, "status": "duplicate_skipped", "key": key, "notice_state": notice}
            result = _record_receipt(state, key, audience, locked, result)
        elif notice == racing_telegram.NOTICE_UNSENT and isinstance(raw, dict):
            result = {**raw, "notice_state": notice}
        else:
            result = {"ok": False, "status": "pending_unconfirmed", "key": key,
                      "notice_state": racing_telegram.NOTICE_PENDING}
            if isinstance(raw, dict) and raw.get("status"):
                result["transport_status"] = str(raw["status"])
            print(f"NBA notify_once: {key} unconfirmed (pending); not resent automatically, needs manual check",
                  file=sys.stderr)
        if not locked:
            result = {**result, "receipt_lock": "unlocked"}
        return result


def _pct(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "N/A"
    if abs(number) > 1:
        number /= 100
    return f"{number:.1%}"


def _odds(value: Any) -> str:
    try:
        return f"@{float(value):.2f}"
    except (TypeError, ValueError):
        return "@N/A"


def _no_banker_diagnostics(snapshot: dict[str, Any]) -> str:
    latest = snapshot.get("latest_analysis") or {}
    coverage = latest.get("coverage") or {}
    games = latest.get("games") or []
    strict = fallback = 0
    found = False
    for game in games:
        counts = (game.get("diagnostics") or {}).get("banker_pool") or {}
        if counts:
            found = True
            strict += counts.get("strict", 0)
            fallback += counts.get("fallback", 0)
    summary = f"分析：{coverage.get('analysed_games', 0)}/{coverage.get('scheduled_games', 0)} 場；正式穩膽 0。"
    if found:
        summary += (f"\n穩膽合格腿：主門檻 {strict} 條、fallback {fallback} 條；"
                    "之後仍需合法組合（每場 2–4 腿、單腿價乘積 ≥2.0）同真實組合價 ≥2.0。")
    else:
        summary += "\n原因：正式分析未有通過全部驗證嘅 NBA 組合；逐關診斷未齊，唔將原因一律歸咎門檻。"
    return summary


def published_leg_availability_alert(folder: Path, target_date: str, *, root: Path | None = None) -> str | None:
    """Warn when a player in a 21:00-published combo is now Out or Day-To-Day.

    Published = the latest pre-tip production sgm_obs per game in the ledger. Status = ESPN's
    in the refreshed game file (the only source since EXP-20261101-60). Never raises.
    """
    try:
        from nba_identity import availability_name_key as name_key
        from nba_availability import classify_injury_status
        rows = market_ledger.read_rows(root or market_ledger.ledger_root(), target_date)
        published: dict[str, dict] = {}
        for row in rows:
            if (row.get("row_type") == "sgm_obs" and row.get("snapshot_role") == market_ledger.BET_ROLE
                    and market_ledger._pre_tip(row)):
                key = row.get("game_tag")
                if key not in published or str(row.get("snapshot_created_at")) > str(published[key].get("snapshot_created_at")):
                    published[key] = row
        lines = []
        for tag, combo in sorted(published.items()):
            game = _read_json(folder / f"nba_game_data_{tag}.json", {})
            espn = game.get("injuries") or {}
            for leg in combo.get("legs") or []:
                name, team = leg.get("player"), leg.get("team")
                status = next((s for n, s in (espn.get(team) or {}).items()
                               if name_key(n) == name_key(name)), "")
                level = classify_injury_status(status)
                if level in ("out", "dtd"):
                    lines.append(f"{tag} {name} {str(leg.get('market', '')).upper()} {leg.get('line'):g}+：{status or level}")
        if not lines:
            return None
        return (f"⚠️ NBA {target_date} 21:00 已發佈組合有球員傷停變動\n" + "\n".join(lines)
                + "\nOut 嘅腳通常會被 void；Day-To-Day 有機會唔落場。推介冇重新發佈。")
    except Exception:
        return None


def nba_betting_message(target_date: str, snapshot: dict[str, Any]) -> str:
    """Render a Telegram card from the validated Dashboard NBA contract only."""
    status = str(snapshot.get("validation_status") or "unavailable")
    warnings = [str(value) for value in snapshot.get("warnings") or []]
    recommendations = [
        row
        for row in snapshot.get("recommendations") or []
        if isinstance(row, dict)
        and row.get("decision") == "BET"
        and row.get("validation_status") == "valid"
    ]
    safe_no_bet = (
        not recommendations
        and status == "blocked"
        and bool(warnings)
        and set(warnings) <= {"no_validated_nba_combos"}
    )
    if status != "valid" and not safe_no_bet:
        raise ValueError(f"telegram_betting_card_blocked:{status}:{','.join(warnings)}")
    if status == "valid" and not recommendations:
        raise ValueError("telegram_betting_card_blocked:valid:no_valid_bet_rows")

    if safe_no_bet:
        paused = steady_policy.paused_reason(policy=steady_policy.C_POLICY)
        return (
            f"🏀 NBA 旺財投注卡｜{target_date}\n"
            "⛔ 今日 NO BET\n"
            + (f"⛔ 正式穩膽 C 停損暫停中：{paused}；恢復要你決定（{steady_policy.C_PROTOCOL}）。\n" if paused else "")
            + "正式策略：steady 穩膽（C）；真實 SGM 價 ≥2.0，冇 EV 閘，模型預期 EV 為負。\n"
            + _no_banker_diagnostics(snapshot)
            + "\n" + nba_reliability.selection_message(snapshot.get("selection_health") or {})
            + "\n零出手亦需檢查機率、門檻及市場價；唔等於已證明模型有盈利優勢。"
        )

    bankers = [row for row in recommendations if row.get("category") == "banker"]
    combos = [row for row in recommendations if row.get("bet_type") == "combo"]
    lines = [f"🏀 NBA 旺財投注卡｜{target_date}", "✅ 只列已驗證 BET", f"📌 正式穩膽 C（EXP-20261129-10）：真報價 ≥2.0，固定 $1 平注，獨立停損。"]
    for row in bankers:
        metrics = row.get("metrics") or {}
        lines.extend(
            [
                "",
                f"🛡️ Banker｜{row.get('event_name') or 'NBA'}",
                f"{row.get('selection') or 'N/A'} {_odds(row.get('odds'))}",
                (
                    f"模型命中率 {_pct(metrics.get('model_probability'))}｜"
                    f"Edge {_pct(metrics.get('edge'))}｜EV {_pct(metrics.get('expected_value'))}"
                ),
            ]
        )
    for row in combos:
        metrics = row.get("metrics") or {}
        lines.extend(
            [
                "",
                f"🎰 SGM｜{row.get('event_name') or 'NBA'}｜{_odds(row.get('odds'))}",
                f"{row.get('selection') or 'N/A'}",
            ]
        )
        for index, leg in enumerate(row.get("legs") or [], start=1):
            leg_metrics = leg.get("metrics") or {}
            lines.append(
                f"{index}. {leg.get('selection') or 'N/A'} {_odds(leg.get('odds'))} "
                f"(P {_pct(leg_metrics.get('model_probability'))}, "
                f"EV {_pct(leg_metrics.get('expected_value'))})"
            )
        lines.append(
            f"組合模型率 {_pct(metrics.get('model_probability'))}｜"
            f"平均 Edge {_pct(metrics.get('average_edge'))}｜Risk {row.get('risk') or 'N/A'}"
        )
    lines.extend(
        [
            "",
            "⚠️ 賠率以訊息發出時嘅已抽取快照為準；落注前要再核對。",
            "資金管理：固定 $1 平注；模型唔保證盈利，預期 EV 為負。",
        ]
    )
    return "\n".join(lines)


def postgame_message(target_date: str, archive: Path) -> str:
    """Render a results-backed performance summary from reflector artifacts."""
    snapshot_path = archive / f"Reflector_Training_Snapshot_{target_date}.csv"
    rows: list[dict[str, str]] = []
    if snapshot_path.is_file():
        with snapshot_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
    run_summary = _read_json(archive / f"Reflector_Run_Summary_{target_date}.json", {})
    if (not rows and snapshot_path.is_file() and isinstance(run_summary, dict)
            and run_summary.get("verified_no_combos") is True
            and run_summary.get("rows_recorded") == 0):
        return (f"🏀 NBA 旺財賽後覆盤｜{target_date}\n"
                "已驗證分析完成，今日冇組合通過選擇門檻；賽果已歸檔。\n"
                "正式推薦：0｜命中率：N/A（冇推薦腿，唔計入命中率）。")
    if not rows:
        raise ValueError(f"postgame_training_snapshot_missing_or_empty:{snapshot_path}")
    settled = [row for row in rows if str(row.get("cleared") or "").strip() in {"0", "1"}]
    voids = [
        row for row in rows
        if "VOID" in str(row.get("status") or "").upper()
        or str(row.get("outcome") or "").lower() == "void"
    ]
    hits = sum(str(row.get("cleared") or "").strip() == "1" for row in settled)
    misses = len(settled) - hits

    proposal = _read_json(
        archive / f"Dashboard_Settlement_Proposal_{target_date}.json", {}
    )
    proposal_count = int(((proposal.get("summary") or {}).get("nba") or 0)) if isinstance(proposal, dict) else 0
    ml_summary = run_summary.get("ml_summary") or {} if isinstance(run_summary, dict) else {}

    lines = [
        f"🏀 NBA 旺財賽後覆盤｜{target_date}",
        f"已核實 legs：{len(settled) + len(voids)}/{len(rows)}｜命中 {hits}｜失手 {misses}｜作廢 {len(voids)}",
        f"命中率：{_pct(hits / len(settled)) if settled else 'N/A'}",
        f"Dashboard 結算 proposal：{proposal_count}（只生成，未自動套用）",
    ]
    if isinstance(ml_summary, dict) and ml_summary.get("status") == "ok":
        baseline = ml_summary.get("baseline") or {}
        model = ml_summary.get("ml_model") or {}
        lines.append(
            f"歷史評估 Brier：baseline {baseline.get('brier', 'N/A')}｜ML {model.get('brier', 'N/A')}"
        )
    unresolved = len(rows) - len(settled) - len(voids)
    if unresolved:
        lines.append(f"未落實 legs：{unresolved}（不計入命中率）")
    lines.append("📌 呢份係賽果核實摘要，唔會用未完成結果補數。")
    return "\n".join(lines)


def sportsbet_tags(folder: Path, target_date: str) -> list[str]:
    tags: list[str] = []
    for path in sorted(folder.glob("Sportsbet_Odds_*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        explicit_dates = [
            value
            for value in (
                payload.get("target_analysis_date"),
                payload.get("event_local_date"),
            )
            if value
        ]
        if explicit_dates and all(value == target_date for value in explicit_dates):
            tags.append(canonical_game_tag(path.stem.removeprefix("Sportsbet_Odds_")))
    return sorted(set(tags))


def schedule_coverage_problems(schedule_tags: set[str], verified_tags: list[str]) -> list[str]:
    """Require a one-to-one official schedule/odds match before publication."""
    verified = set(verified_tags)
    problems = [f"missing_official_game:{tag}" for tag in sorted(schedule_tags - verified)]
    problems.extend(f"unexpected_game:{tag}" for tag in sorted(verified - schedule_tags))
    return problems


def validate_analysis(folder: Path, target_date: str, tags: list[str]) -> list[str]:
    problems: list[str] = []
    if not tags:
        return ["no_verified_sportsbet_games"]
    for tag in tags:
        required = (
            folder / f"Sportsbet_Odds_{tag}.json",
            folder / f"nba_game_data_{tag}.json",
            folder / f"Game_{tag}_Full_Analysis.md",
        )
        for path in required:
            if not path.is_file() or path.stat().st_size == 0:
                problems.append(f"missing_or_empty:{path.name}")
        report = folder / f"Game_{tag}_Full_Analysis.md"
        if report.is_file():
            text = report.read_text(encoding="utf-8", errors="replace")
            if "[FILL]" in text:
                problems.append(f"fill_residual:{report.name}")
            if len(text) < 2000:
                problems.append(f"report_too_small:{report.name}")
    for name in ("NBA_All_SGM_Report.txt", "NBA_Banker_Report.txt"):
        path = folder / name
        if not path.is_file() or path.stat().st_size == 0:
            problems.append(f"missing_or_empty:{name}")
    return sorted(set(problems))


def snapshot_manifest(snapshot: Path) -> dict[str, Any]:
    return _read_state_json(snapshot / "manifest.json", {}) if snapshot.is_dir() else {}


def final_refresh_slot_start(now: datetime) -> datetime:
    """Start of the final-refresh slot `now` belongs to (schedule_policy times, Sydney)."""
    local = now.astimezone(SYDNEY)
    times = sorted(t for job in jobs_for(Domain.NBA) if job.freshness_role is FreshnessRole.FINAL_REFRESH
                   for t in job.times)
    due = [t for t in times if t <= local.time().replace(tzinfo=None)]
    start = due[-1] if due else times[0]
    return local.replace(hour=start.hour, minute=start.minute, second=0, microsecond=0)


def snapshot_covers_final_refresh_slot(snapshot: Path, now: datetime) -> bool:
    """A final_refresh snapshot only satisfies the slot it was taken in.

    Without this, the 06:30 snapshot made every later refresh (08:30-13:00) report
    "already_snapshotted" and skip the injury/odds re-read it exists for (2026-10-26).
    """
    try:
        created = datetime.fromisoformat(str(snapshot_manifest(snapshot).get("created_at")))
    except ValueError:
        return False
    if created.tzinfo is None:
        return False
    return created >= final_refresh_slot_start(now)


def snapshot_is_partial(snapshot: Path) -> bool:
    return snapshot_manifest(snapshot).get("completeness") == "partial"


def card_firewall(snapshot: Path):
    """Check the betting card at the freeze instant, as the dashboard does.

    The card is built after the deploy, about a minute after the freeze; on
    the wall clock a quote taken four minutes before the freeze had expired
    by then and blocked the whole card (2026-10-29 00:40, PHI_IND).  A quote
    captured after the freeze still fails, so live edits are not waved through.
    """
    try:
        frozen_at = datetime.fromisoformat(str(snapshot_manifest(snapshot).get("created_at")))
    except ValueError:
        return nba_publication_firewall
    if frozen_at.tzinfo is None:
        return nba_publication_firewall
    return lambda report, sportsbet=None: nba_publication_firewall(report, sportsbet, validation_time=frozen_at)


def latest_snapshot(
    folder: Path,
    *,
    role: FreshnessRole | None = None,
    include_partial: bool | None = None,
) -> Path | None:
    """Latest snapshot; role lookups (pregame idempotency) skip partial ones.

    A partial snapshot freezes the games that passed while others were
    blocked.  It is a real prediction for postgame/health, but it must not
    tell the next pregame run "already snapshotted": the blocked games still
    need their retry.
    """
    root = prediction_snapshot_dir(folder)
    snapshots = sorted(path for path in root.glob("*") if not (path.name.startswith(".") and path.name.endswith(".tmp")) and (path / "manifest.json").is_file())
    if include_partial is None:
        include_partial = role is None
    if not include_partial:
        snapshots = [path for path in snapshots if not snapshot_is_partial(path)]
    if role is not None:
        snapshots = [
            path
            for path in snapshots
            if snapshot_manifest(path).get("snapshot_role") == role.value
        ]
    return snapshots[-1] if snapshots else None


def _local_source_receipt(odds_raw, copied, observed, tag, target_date, event_id, live, start, cutoff):
    """Research only. A local freeze time is never independent provider time."""
    def unverified(reason):
        return {"status": "unverified", "reason": reason, "independent_time_proven": False}

    try:
        from nba_source_receipt import inspect as inspect_source
        name = f"Sportsbet_Odds_{tag}.json"
        if not observed or name not in observed:
            return unverified("missing_observation")
        # The sealed source is read again for game identity. Only reuse the
        # earlier read-completion time if the bytes are still exactly the same.
        if copied[name]["sha256"] != hashlib.sha256(odds_raw).hexdigest():
            return unverified("changed_after_read")
        if live is None or live != start:
            return unverified("schedule_not_confirmed")
        return inspect_source(
            odds_raw, expected_day=target_date, expected_tag=tag,
            expected_event_id=event_id, observed_at=observed[name],
            official_tip=start, cutoff_at=cutoff,
        )
    except Exception:  # noqa: BLE001 - optional diagnostics cannot block freezing
        return unverified("receipt_error")


def _seal_tip_offs(folder, temp, target_date, tags, event_starts, decision_at, copied,
                   *, odds_observed=None):
    """Freeze only starts independently supplied by the official schedule."""
    name = "NBA_Tip_Offs.json"
    seal = {"status": "unavailable", "decision_at": decision_at.isoformat(),
            "captured_at_utc": datetime.now(timezone.utc).isoformat(), "games": {}, "no_trusted_start": sorted(tags)}
    from shared_wong_choi.nba_start_time import trusted_game
    seal["status"] = "ok"
    seal["sources"] = {}
    seal["candidates"] = {}
    for tag in tags:
        # Preserve each independently observed clock, including rejected conflicts.
        candidate = {'times': {}, 'espn_event_id': '', 'sportsbet_event_id': ''}
        for source, filename, time_key, id_key in (
                ('espn', f'nba_game_data_{tag}.json', 'date', 'game_id'),
                ('sportsbet', f'Sportsbet_Odds_{tag}.json', 'event_start_time', 'sportsbet_event_id')):
            try:
                raw = (temp / filename).read_bytes()
                doc = json.loads(raw)
                data = doc['meta'] if source == 'espn' else doc
                candidate[source + '_sha256'] = hashlib.sha256(raw).hexdigest()
                candidate[source + '_event_id'] = str(data.get(id_key) or '')
                value = _datetime.datetime.fromisoformat(data[time_key].replace('Z', '+00:00'))
                if value.utcoffset() is not None:
                    candidate['times'][source] = value.astimezone(timezone.utc).isoformat()
            except (KeyError, TypeError, ValueError, OSError, AttributeError, OverflowError, UnicodeError, RecursionError):
                pass
        live = (event_starts or {}).get(tag)
        if isinstance(live, _datetime.datetime) and live.utcoffset() is not None:
            candidate['times']['schedule'] = live.astimezone(timezone.utc).isoformat()
        seal['candidates'][tag] = candidate
        try:
            espn_name = f"nba_game_data_{tag}.json"
            odds_name = f"Sportsbet_Odds_{tag}.json"
            espn_raw = (temp / espn_name).read_bytes()
            odds_raw = (temp / odds_name).read_bytes()
            game = trusted_game(espn_raw, odds_raw, tag, target_date)
            side = json.loads((temp / f"Game_{tag}_Full_Analysis.md{market_ledger.SIDECAR_SUFFIX}").read_bytes())
            start = datetime.fromisoformat(game['start'])
            side_start = datetime.fromisoformat(side['game_date'].replace('Z', '+00:00'))
            if (side_start != start or side.get('away') != game['away'] or side.get('home') != game['home']
                    or str(side.get('sportsbet_event_id') or '') != game['event_id']):
                continue
            starts = [start, datetime.fromisoformat(game['book_start'])]
            live = (event_starts or {}).get(tag)
            if live is not None:
                if live.utcoffset() is None or any(abs((live - t).total_seconds()) > 900 for t in starts):
                    continue
                starts.append(live)
            entry = {'event_id': tag, 'start_utc': min(starts).astimezone(timezone.utc).isoformat(),
                     'espn_event_id': game['espn_event_id']}
            if live is not None:
                entry['schedule_start_utc'] = live.astimezone(timezone.utc).isoformat()
            seal['games'][tag] = entry
            seal['sources'][tag] = {n: hashlib.sha256(raw).hexdigest() for n, raw in
                                     ((espn_name, espn_raw), (odds_name, odds_raw))}
            seal['no_trusted_start'].remove(tag)
            if odds_observed is not None:
                candidate["source_receipt"] = _local_source_receipt(
                    odds_raw, copied, odds_observed, tag, target_date,
                    side["sportsbet_event_id"], live, start, decision_at,
                )
        except (KeyError, TypeError, ValueError, OSError, AttributeError, OverflowError, UnicodeError, RecursionError):
            continue
    if not seal['games']:
        seal['status'] = 'unavailable'
    raw_seal = (json.dumps(seal, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    name = "Tip_Off_Times.sealed.json"
    (temp / name).write_bytes(raw_seal)
    copied[name] = {"sha256": hashlib.sha256(raw_seal).hexdigest(), "bytes": len(raw_seal)}


def create_prediction_snapshot(
    folder: Path,
    target_date: str,
    tags: list[str],
    *,
    role: FreshnessRole = FreshnessRole.PRODUCTION,
    refreshable_tags: list[str] | None = None,
    event_starts: dict[str, datetime] | None = None,
    blocked_tags: list[str] | None = None,
) -> Path:
    problems = validate_analysis(folder, target_date, tags)
    if problems:
        raise ValueError("analysis_not_snapshot_ready:" + ",".join(problems))

    root = folder / "_prediction_snapshots"
    if snapshot_offload_marker(folder).exists():
        raise ValueError("snapshot_offloaded_restore_before_writing")
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(SYDNEY).strftime("%Y%m%d-%H%M%S-%f")
    temp = root / f".{stamp}.tmp"
    final = root / stamp
    temp.mkdir()

    names = ["NBA_All_SGM_Report.txt", "NBA_Banker_Report.txt", "_nba_session_state.md",
             "NBA_Opportunity_Sources.json"]
    for tag in tags:
        names.extend(
            [
                f"Sportsbet_Odds_{tag}.json",
                f"nba_game_data_{tag}.json",
                f"Game_{tag}_Full_Analysis.md",
                # Optional market-evaluation sidecar; absent files are skipped.
                f"Game_{tag}_Full_Analysis.md{market_ledger.SIDECAR_SUFFIX}",
            ]
        )
    copied: dict[str, dict[str, Any]] = {}
    odds_observed = {}
    for name in names:
        source = folder / name
        if not source.is_file():
            continue
        destination = temp / name
        shutil.copy2(source, destination)
        copied[name] = {"sha256": _sha256(destination), "bytes": destination.stat().st_size}
        if name.startswith("Sportsbet_Odds_"):
            # After reading the entire copied payload for the manifest.
            odds_observed[name] = datetime.now(timezone.utc)

    cutoff = datetime.now(SYDNEY)
    _seal_tip_offs(folder, temp, target_date, tags, event_starts, cutoff, copied,
                   odds_observed=odds_observed)
    research_status: dict[str, str] = {"status": "blocked"}
    try:
        if event_starts is None:
            raise ValueError("NBA official schedule unavailable for research")
        projection = build_feature_projection(
            folder=folder,
            source_folder=temp,
            event_id=target_date,
            game_tags=tags,
            source_cutoff_at=cutoff,
            event_starts=event_starts,
        )
    except ValueError as exc:
        research_status["reason"] = str(exc)
    else:
        name = f"NBA_Feature_Evidence_{target_date}.json"
        destination = temp / name
        destination.write_bytes(projection)
        copied[name] = {"sha256": _sha256(destination), "bytes": len(projection)}
        research_status = {"status": "feature_verified", "monitoring_status": "pending"}
        try:
            recommendations = build_recommendation_projection(
                source_folder=temp, event_id=target_date, game_tags=tags,
                source_cutoff_at=cutoff,
            )
        except ValueError as exc:
            research_status["monitoring_status"] = "blocked"
            research_status["reason"] = str(exc)
        else:
            name = f"NBA_Recommendation_Evidence_{target_date}.json"
            destination = temp / name
            destination.write_bytes(recommendations)
            copied[name] = {"sha256": _sha256(destination), "bytes": len(recommendations)}
            research_status = {"status": "pregame_verified", "monitoring_status": "settlement_pending"}

    commit = _run(["git", "rev-parse", "HEAD"], timeout=30)
    manifest = {
        "schema_version": 1,
        "sport": "nba",
        "domain": "nba",
        "event_id": target_date,
        "target_date": target_date,
        "created_at": cutoff.isoformat(),
        "model_commit": commit.stdout.strip() if commit.returncode == 0 else "unknown",
        "game_tags": sorted(tags),
        "season_context": classify_nba_season(target_date),
        "snapshot_role": role.value,
        "refreshable_game_tags": sorted(refreshable_tags or tags),
        "completeness": "partial" if blocked_tags else "complete",
        # Aggregate SGM/Banker reports are copied as written and may still
        # mention a blocked game; consumers must filter by game_tags.
        "blocked_game_tags": sorted(blocked_tags or []),
        "append_only": True,
        "files": [{"name": name, **copied[name]} for name in sorted(copied)],
        "research_evidence": research_status,
    }
    (temp / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp.replace(final)
    return final


def _deploy(source: str, folder: Path) -> str:
    if os.environ.get("WC_DISABLE_POST_SUCCESS_DEPLOY", "").strip().lower() in {
        "1", "true", "yes", "on"
    }:
        return "disabled"
    result = run_post_success_cloudflare_deploy_result(
        source=source,
        target_dir=folder,
        allow_failure=True,
    )
    if not result.ok:
        message = f"cloudflare_deploy_failed: {result.detail}"
        if result.error_class == "auth":
            raise RuntimeError(message)
        raise TemporaryFailure(message)
    return "ok"


def _game_artifacts(folder: Path, tag: str) -> tuple[Path, ...]:
    return (
        folder / f"Sportsbet_Odds_{tag}.json",
        folder / f"nba_game_data_{tag}.json",
        folder / f"Game_{tag}_Full_Analysis.md",
    )


def _artifact_hashes(folder: Path, tags: set[str]) -> dict[str, str]:
    return {
        path.name: _sha256(path)
        for tag in sorted(tags)
        for path in _game_artifacts(folder, tag)
        if path.is_file()
    }


def _restore_bytes(path: Path, content: bytes) -> None:
    temp = path.with_suffix(path.suffix + ".restore.tmp")
    temp.write_bytes(content)
    temp.replace(path)


@contextmanager
def _timed_settlement(log: Any, name: str):
    """Record diagnostic timings even when a settlement operation raises."""
    started = _time.monotonic()
    status = "ok"
    try:
        yield
    except BaseException:
        status = "failed"
        raise
    finally:
        try:
            log.step(name, status, elapsed_s=round(_time.monotonic() - started, 3))
        except Exception as exc:  # Timing must never affect settlement.
            try:
                print(f"Warning: settlement timing could not be recorded: {type(exc).__name__}", file=sys.stderr)
            except Exception:
                pass


def _market_ledger(log: Any, action: str, call) -> None:
    """Run one forward market-ledger write; it can never fail or alter a run."""
    try:
        detail = call()
    except market_ledger.LedgerIsolationError as exc:
        log.step("market_ledger", "skipped", action=action, reason=str(exc))
    except Exception as exc:  # noqa: BLE001
        log.step("market_ledger", "failed", action=action, error=f"{type(exc).__name__}: {exc}")
    else:
        log.step("market_ledger", "ok", action=action, detail=detail)


def _sgm_value_step(log, snapshot, target_date, event_starts):
    """Research quotes are best effort, including timing and logging."""
    try:
        started = _time.monotonic()
        _market_ledger(log, "record_sgm_value", lambda: market_ledger.record_sgm_value(
            snapshot, target_date, event_starts=event_starts, step_started=started))
    except Exception:  # noqa: BLE001
        pass


def _record_no_prediction_ledger(
    written_off: "no_prediction.NoPredictionScope", target_date: str, log: Any
) -> None:
    """Re-assert the ledger exclusion (idempotent) so evaluation never counts it."""
    if not written_off.marked:
        return

    def call() -> dict[str, Any]:
        summary = written_off.summary()
        appended = market_ledger.record_no_prediction(
            target_date,
            game_tags=None if written_off.whole_date else sorted(written_off.game_tags),
            reason=str(summary.get("reason") or ""),
            marked_by=str(summary.get("marked_by") or ""),
            marked_at=str(summary.get("marked_at") or ""),
        )
        return {"status": "no_prediction_excluded", "appended": appended, **summary}

    _market_ledger(log, "no_prediction", call)


def _sgm_edge_step(day: str, log: Any, *, snapshot: Path | None = None, folder: Path | None = None) -> None:
    """Paper experiment only; errors cannot interrupt the existing card or postgame."""
    try:
        import nba_sgm_edge
        if snapshot is not None:
            result = nba_sgm_edge.record(day, snapshot, NBA_ANALYSIS, reference_folder=folder)
        else:
            result = nba_sgm_edge.settle(day, NBA_ANALYSIS, market_ledger.ledger_root())
        log.step('sgm_edge_record' if snapshot is not None else 'sgm_edge_settle', 'ok', result=result)
    except Exception as exc:  # noqa: BLE001
        try:
            log.step('sgm_edge_record' if snapshot is not None else 'sgm_edge_settle', 'failed',
                     error=f'{type(exc).__name__}: {exc}')
        except Exception:
            pass


def _sgm_buffer_step(day: str, log: Any, *, snapshot: Path | None = None) -> None:
    """Paper shadow only; failures never interrupt the existing NBA card."""
    step = 'sgm_buffer_record' if snapshot is not None else 'sgm_buffer_settle'
    try:
        import nba_sgm_buffer_shadow
        result = (nba_sgm_buffer_shadow.record(day, snapshot, NBA_ANALYSIS) if snapshot is not None
                  else nba_sgm_buffer_shadow.settle(day, NBA_ANALYSIS, market_ledger.ledger_root()))
        log.step(step, 'lock_timeout' if result == 'lock_timeout' else 'ok', result=result)
    except Exception as exc:  # noqa: BLE001
        try:
            log.step(step, 'failed', error=f'{type(exc).__name__}: {exc}')
        except Exception:
            pass


def _ou_sgm_step(day: str, log: Any) -> None:
    """Settle paper O/U SGM arms independently; failures never interrupt production or v1."""
    def sportsbet():
        from nba_daily_auto import nba_ou_sgm
        return nba_ou_sgm.settle(day, NBA_ANALYSIS, market_ledger.ledger_root(), nba_ou_sgm.BUFFER)

    def over():
        from nba_daily_auto import nba_ou_sgm
        return nba_ou_sgm.settle(day, NBA_ANALYSIS, market_ledger.ledger_root(), nba_ou_sgm.OVER)

    def ladbrokes():
        from nba_daily_auto import nba_ou_sgm_ladbrokes
        return nba_ou_sgm_ladbrokes.settle(day, NBA_ANALYSIS, market_ledger.ledger_root())

    # 各自 import：一邊載入失敗唔會連累另一邊結算。
    for settle, step in ((over, 'ou_sgm_over_settle'), (sportsbet, 'ou_sgm_buffer_settle'), (ladbrokes, 'ou_sgm_ladbrokes_settle')):
        try:
            result = settle()
            log.step(step, 'lock_timeout' if result == 'lock_timeout' else 'ok', result=result)
        except Exception as exc:  # noqa: BLE001
            try:
                log.step(step, 'failed', error=f'{type(exc).__name__}: {exc}')
            except Exception:
                pass


def _ou_coverage_notice(day: str, folder: Path, tags: list[str], log: Any) -> None:
    """21:00 逐場核對大細盤；有場次欠盤即刻通知 Kelvin（2026-12-22：12-21 晚靜靜漏咗先知）。"""
    try:
        problems = []
        for tag in sorted(tags):
            odds = _read_json(Path(folder) / f"Sportsbet_Odds_{tag}.json", None)
            if not isinstance(odds, dict):
                problems.append((tag, "冇盤口檔"))
                continue
            pairs = any((odds.get("player_props_two_way") or {}).values())
            status = (odds.get("two_way_capture") or {}).get("group_api")
            if status == "partial":
                problems.append((tag, "只抓到部分" if pairs else "抓盤失敗"))
            elif status == "failed" and not pairs:
                problems.append((tag, "抓盤失敗"))
            elif status == "failed":
                problems.append((tag, "只抓到部分"))
            elif status == "skipped_live":
                problems.append((tag, "Sportsbet 暫停報價，抓取被跳過"))
            elif not pairs:
                problems.append((tag, "Sportsbet 未開大細盤"))
        log.step("ou_coverage", "incomplete" if problems else "ok", games=len(tags), problems=problems)
        if problems:
            lines = "\n".join(f"• {tag.replace('_', ' @ ')}：{why}" for tag, why in problems)
            digest = hashlib.sha256(lines.encode()).hexdigest()[:12]
            notify_once(f"ou-coverage:{day}:{digest}",
                        f"⚠️ NBA {day} 大細盤未齊（{len(tags) - len(problems)}／{len(tags)} 場齊）\n{lines}\n"
                        "呢啲場次今晚未必有大細盤精選或者高緩衝 SGM。", audience="primary")
    except Exception as exc:  # noqa: BLE001 - 核對失敗唔可以影響出單
        try:
            log.step("ou_coverage", "failed", error=f"{type(exc).__name__}: {exc}")
        except Exception:
            pass


PAPER_SGM_WAIT_S = 420  # 主 deploy 最多等大細 SGM 幾耐（同側單鏈並行，之後先寫側單 marker）
PAPER_SGM_FINISH_S = 600  # 發佈之後最多再等幾耐；唔可以無限霸住 production 鎖


class _PaperSgmJob:
    """紙上 SGM（大細只揀大／混合、舊高緩衝、Ladbrokes 大細）喺背景問價，同精選／Bet Return 一次過發佈（Kelvin 2026-12-22）。

    RunLog 唔係 thread-safe，所以背景只收集結果，由主線程 `flush` 寫 log。"""

    # 「只揀大」係主力（EXP-20261222-22），行先；Ladbrokes 版要排喺 Sportsbet 兩版後面：佢會攞已揀嗰批單
    # 問同腳報價（EXP-20261222-08）。high value arm 已停（EXP-20261222-07）。
    ARMS = (("from nba_daily_auto import nba_ou_sgm as s; print(s.record(sys.argv[1], sys.argv[2], sys.argv[4], s.OVER))", 'ou_sgm_over_record'),
            ("from nba_daily_auto import nba_ou_sgm as s; print(s.record(sys.argv[1], sys.argv[2], sys.argv[4], s.BUFFER))", 'ou_sgm_buffer_record'),
            ("from nba_daily_auto import nba_ou_sgm_ladbrokes as s; print(s.record(*sys.argv[1:5]))", 'ou_sgm_ladbrokes_record'),
            ("import nba_sgm_buffer_shadow as s; print(s.record(sys.argv[1], sys.argv[2], sys.argv[4]))", 'sgm_buffer_record'))

    def __init__(self, day: str, snapshot: Path, folder: Path, side_slips: Any = None) -> None:
        self.day, self.snapshot, self.folder, self.side_slips = day, snapshot, folder, side_slips
        self.done: list[tuple[str, str, dict[str, Any]]] = []
        self.logged = 0
        self.published = 0  # 主 deploy 開始嗰刻已完成幾多個
        self.thread = threading.Thread(target=self.run, name="nba-paper-sgm", daemon=True)

    def run(self) -> None:
        for call, step in self.ARMS:
            if step == 'ou_sgm_ladbrokes_record' and self.side_slips is not None:
                try:  # Ladbrokes 盤口由側單鏈抓落嚟，未抓完唔好讀
                    self.side_slips.wait(timeout=900)
                except Exception:  # noqa: BLE001 — 冇盤口檔，record 自己會記錄缺口
                    pass
            try:
                code = f"import sys; sys.path[:0] = {[str(PROJECT_ROOT), str(NBA_SKILL)]!r}; " + call
                result = subprocess.run(
                    [sys.executable, '-c', code, self.day, str(self.snapshot), str(self.folder), str(NBA_ANALYSIS)],
                    cwd=HERE, capture_output=True, encoding="utf-8", errors="replace", timeout=600, check=True)
                outcome = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else 'unknown'
                self.done.append((step, 'failed' if outcome == 'ineligible_snapshot' else 'ok', {'result': outcome}))
            except subprocess.TimeoutExpired:
                self.done.append((step, 'shadow_timeout', {}))
            except subprocess.CalledProcessError as exc:
                if 'record_window_missed:' in (exc.stderr or ''):
                    self.done.append((step, 'failed', {'reason': 'record_window_missed'}))
                else:
                    self.done.append((step, 'failed', {'error': f'{type(exc).__name__}: {exc}'}))
            except Exception as exc:  # noqa: BLE001 — 紙上單失敗唔可以影響出單
                self.done.append((step, 'failed', {'error': f'{type(exc).__name__}: {exc}'}))

    def flush(self, log: Any) -> None:
        while self.logged < len(self.done):
            step, status, detail = self.done[self.logged]
            self.logged += 1
            try:
                log.step(step, status, **detail)
            except Exception:  # noqa: BLE001
                pass


def _start_paper_sgm(day: str, snapshot: Path, folder: Path, side_slips: Any, log: Any) -> Any:
    try:
        job = _PaperSgmJob(day, snapshot, folder, side_slips)
        job.thread.start()
        return job
    except Exception as exc:  # noqa: BLE001
        log.step('paper_sgm', 'failed', error=f'{type(exc).__name__}: {exc}')
        return None


def _wait_paper_sgm(job: Any, log: Any, timeout: float = PAPER_SGM_WAIT_S) -> None:
    """主 deploy 前等紙上 SGM（有上限）；趕唔切嗰啲由 `_finish_paper_sgm` 補發一次。"""
    if job is None:
        return
    job.thread.join(timeout)
    job.flush(log)
    if job.thread.is_alive():
        try:
            log.step('paper_sgm', 'late', waited_s=timeout, finished=len(job.done))
        except Exception:  # noqa: BLE001
            pass


def _finish_paper_sgm(job: Any, folder: Path, log: Any, timeout: float = PAPER_SGM_FINISH_S) -> None:
    """等齊紙上 SGM；只有主 deploy 開始之後先記錄到嘅單，先需要再 deploy 一次。"""
    if job is None:
        return
    job.thread.join(timeout)
    job.flush(log)
    if job.thread.is_alive():
        try:
            log.step('paper_sgm', 'abandoned', waited_s=timeout, finished=len(job.done))
        except Exception:  # noqa: BLE001
            pass
    # Ladbrokes 版冇入選單都可能寫咗「同單報價」，一樣要上板
    if any(detail.get('result') == 'recorded' or (step == 'ou_sgm_ladbrokes_record' and detail.get('result') == 'no_selections')
           for step, _, detail in job.done[job.published:]):
        try:
            log.step('paper_sgm_dashboard', _deploy('NBA paper SGM update', folder))
        except Exception as exc:  # noqa: BLE001
            try:
                log.step('paper_sgm_dashboard', 'failed', error=f'{type(exc).__name__}: {exc}')
            except Exception:  # noqa: BLE001
                pass


def _forward_tracker(log: Any) -> None:
    """EXP-20261109-04: forward tests — first time a checkpoint is reached, freeze + Telegram once."""
    receipt = {}
    try:
        root = market_ledger.ledger_root()
        report = forward_tracker.check(
            ledger=root / "ledger", analysis=NBA_ANALYSIS, reports=root / "reports",
            notify=lambda key, message: notify_once(key, message, audience="primary"),
            receipt=receipt,
        )
        log.step("forward_tracker", "ok", summary=forward_tracker.summary_line(report), tracker_receipt=receipt)
    except Exception as exc:  # noqa: BLE001 — a monitoring add-on must not fail postgame
        log.step("forward_tracker", "failed", error=f"{type(exc).__name__}: {exc}", tracker_receipt=receipt)


def _settle_market_ledger(archive: Path, target_date: str, log: Any) -> None:
    def call() -> dict[str, Any]:
        root = market_ledger.ledger_root()
        results = market_ledger.results_brief_for(archive, target_date)
        if not results.is_file():
            return {"status": "results_brief_missing", "path": results.name}
        with _timed_settlement(log, "settlement_ledger_settle"):
            settled = market_ledger.settle(target_date, results, root=root)
        if getattr(log, '_catch_up_defer_evaluation', False):
            log._catch_up_evaluation_needed = True
            return settled
        with _timed_settlement(log, "settlement_ledger_evaluate"):
            report = market_ledger.evaluate(root=root)
        with _timed_settlement(log, "settlement_ledger_write_evaluation"):
            market_ledger.write_evaluation(report, root=root)
        return {**settled, "verdict_status": report.get("verdict_status")}

    _market_ledger(log, "settle", call)


def _slips_shadow(target_date: str, root: Path, log: Any) -> None:
    """Best effort only; target_date is the postgame's previous game day."""
    if not SLIPS_SHADOW:
        return
    attempted = getattr(log, '_slips_shadow_attempted_days', set())
    if target_date in attempted:
        return
    attempted.add(target_date)
    log._slips_shadow_attempted_days = attempted
    try:
        if _time.monotonic() - getattr(log, '_postgame_started', _time.monotonic()) > 5400:
            log.payload['warnings'].append('slips shadow skipped: budget')
            log.step("slips_shadow", "skipped", reason="budget")
            return
        started = _time.monotonic()
        result = subprocess.run(
            [sys.executable, "-m", "nba_engine.slips.reconcile", "--day", target_date,
             "--root", str(root / "slips" / "v1"), "--write", "--independent", "--pending-only"],
            cwd=NBA_SKILL, capture_output=True, encoding="utf-8", errors="replace", timeout=90, check=False,
        )
        report = _last_json_line(result.stdout) or {}
        if result.returncode not in (0, 1) or report.get("status") not in ("matched", "different", "incomplete"):
            raise RuntimeError(f"reconcile exit {result.returncode}: {result.stderr[-500:]}")
        log.step("slips_shadow", report["status"],
                 duration_s=round(_time.monotonic()-started, 2),
                 differences=report.get("difference_count", 0),
                 incomplete_reasons=len(report.get("incomplete", [])))
    except Exception as exc:  # noqa: BLE001 — shadow failures and logging must never affect postgame
        try:
            log.payload["warnings"].append(f"slips shadow: {type(exc).__name__}: {exc}")
            log.step("slips_shadow", "failed", reason=type(exc).__name__)
        except Exception:  # noqa: BLE001
            pass


def refresh_sportsbet_odds(
    folder: Path,
    target_date: str,
    *,
    protected_tags: set[str],
    log: RunLog,
    event_starts: dict[str, datetime] | None = None,
    required_tags: set[str] | None = None,
) -> None:
    """Refresh odds while preserving every already-started game's exact bytes."""
    folder.mkdir(parents=True, exist_ok=True)
    existing = {
        path.name: path.read_bytes()
        for path in folder.glob("Sportsbet_Odds_*.json")
        if path.is_file()
    }
    command = [
            sys.executable,
            str(CLAW_SPORTSBET),
            "--outdir",
            str(folder),
            "--date",
            target_date,
        ]
    if required_tags is not None:
        for tag in sorted(required_tags):
            command.extend(["--required-tag", tag])
    result = _run(command, timeout=1800)
    log.step(
        "odds_refresh",
        "ok" if result.returncode == 0 else "failed",
        exit_code=result.returncode,
        protected_games=sorted(protected_tags),
        stdout_tail=result.stdout[-1200:],
        stderr_tail=result.stderr[-1200:],
    )
    if result.returncode != 0:
        for path in folder.glob("Sportsbet_Odds_*.json"):
            if path.name not in existing:
                path.unlink(missing_ok=True)
        for name, content in existing.items():
            _restore_bytes(folder / name, content)
        raise TemporaryFailure(f"sportsbet_refresh_exit_{result.returncode}")

    for tag in protected_tags:
        path = folder / f"Sportsbet_Odds_{tag}.json"
        previous = existing.get(path.name)
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _restore_bytes(path, previous)
    # Every successful scrape is a price observation, even when the analysis
    # later waits; this is what makes "earliest" and "close" observable.
    _market_ledger(
        log,
        "record_prices",
        lambda: market_ledger.record_prices(
            folder, target_date, event_starts=event_starts, context="odds_refresh"
        ),
    )


def _run_orchestrator_refresh(
    target_date: str,
    folder: Path,
    *,
    refreshable_tags: set[str],
    schedule_tags: set[str],
    log: RunLog,
) -> None:
    commands: list[list[str]] = []
    base = [
        sys.executable,
        str(ORCHESTRATOR),
        "--date",
        target_date,
        "--auto",
        "--skip-cloudflare-deploy",
    ]
    if refreshable_tags == schedule_tags:
        commands.append(base)
    else:
        for tag in sorted(refreshable_tags):
            commands.append([*base, "--game", tag])

    blocked: set[str] = set()
    passed: set[str] = set()
    waiting: set[str] = set()
    for command in commands:
        tag = command[-1] if "--game" in command else "all"
        # 量耗時用單調鐘：牆鐘相減遇夏令時轉換嗰晚會錯一個鐘（只影響下面慢警告）。時間戳照用悉尼牆鐘。
        started = _time.monotonic()
        try:
            result = _run(command)
        except subprocess.TimeoutExpired as exc:
            # 逾時唔係「壞咗」：每場嘅 extractor／報告都有 cache，下一個 slot 會
            # 由已完成嗰度續做。當 TemporaryFailure 重試，而唔係報 critical failed。
            done = sorted(path.name[5:-17] for path in folder.glob("Game_*_Full_Analysis.md"))
            log.step("orchestrator", "timeout", game=tag, timeout_seconds=exc.timeout,
                     games_with_reports=done)
            raise TemporaryFailure(
                f"orchestrator_timeout:{tag}:{len(done)}_reports_cached") from exc
        elapsed = _time.monotonic() - started
        if elapsed > ORCHESTRATOR_BUDGET_WARN * RUN_TIMEOUT:
            # 預警：用咗超過一半預算，下一個大 slate 就會逾時。
            log.step("orchestrator_slow", "warning", game=tag, elapsed_seconds=round(elapsed),
                     budget_seconds=RUN_TIMEOUT)
        game_markets = waiting_game_markets(result)
        waiting_games = game_markets or waiting_player_games(result)
        outcome = None if waiting_games else blocked_games_result(result)
        partial_ok = bool(outcome and outcome["sgm_ok"])
        log.step(
            "orchestrator",
            "waiting" if waiting_games
            else "ok" if result.returncode == 0
            else "games_blocked" if partial_ok
            else "failed",
            game=tag,
            exit_code=result.returncode,
            blocked_games=outcome["blocked"] if outcome else None,
            new_base_refresh=[line for line in result.stdout.splitlines() if line.startswith("NBA_NEW_BASE_REFRESH ")],
            stdout_tail=result.stdout[-2000:],
            stderr_tail=result.stderr[-2000:],
        )
        if game_markets:
            raise GameMarketsWaiting(game_markets)
        if waiting_games:
            waiting_set = set(waiting_games)
            if not waiting_set <= refreshable_tags or (tag != "all" and waiting_set != {tag}):
                raise PlayerMarketsWaiting(waiting_games)
            if tag == "all":
                if waiting_set == refreshable_tags:
                    raise PlayerMarketsWaiting(waiting_games)
                waiting.update(waiting_set)
                commands.extend([*base, "--game", game] for game in sorted(refreshable_tags - waiting_set))
            else:
                waiting.update(waiting_set)
            continue
        if outcome and partial_ok:
            # Keep going: in per-game mode the other games still need their run.
            blocked.update(outcome["blocked"])
            passed.update(outcome["passed"])
            continue
        if result.returncode != 0:
            raise TemporaryFailure(f"orchestrator_exit_{result.returncode}:{tag}")
        if tag != "all":
            passed.add(tag)
    # Single-game runs each write an aggregate for their own scope. Rebuild the
    # union once, after all refreshable games finish, without touching started games.
    if len(commands) > 1 and passed - blocked:
        compile_result = _run([
            sys.executable, str(ORCHESTRATOR), "--date", target_date,
            "--compile-only", "--games", *sorted(passed - blocked),
            "--skip-cloudflare-deploy",
        ])
        log.step("compile_refreshed_games", "ok" if compile_result.returncode == 0 else "failed",
                 game_tags=sorted(passed - blocked), exit_code=compile_result.returncode)
        if compile_result.returncode != 0:
            raise TemporaryFailure(f"compile_refreshed_games_exit_{compile_result.returncode}")
    if waiting and waiting == refreshable_tags:
        raise PlayerMarketsWaiting(sorted(waiting))
    blocked.update(waiting)
    if blocked:
        raise AnalysisGamesBlocked(sorted(blocked), sorted(passed - blocked), sorted(waiting))


def _freeze_partial_snapshot(
    folder: Path,
    target_date: str,
    blocked: AnalysisGamesBlocked,
    *,
    schedule_tags: set[str],
    refreshable_tags: set[str],
    freshness_role: FreshnessRole,
    event_starts: dict[str, datetime] | None,
    log: Any,
) -> Path | None:
    """Freeze the games that passed; return None when nothing can be frozen."""
    blocked_tags = set(blocked.blocked)
    tags = [tag for tag in sportsbet_tags(folder, target_date) if tag not in blocked_tags]
    problems = schedule_coverage_problems(schedule_tags - blocked_tags, tags)
    problems.extend(validate_analysis(folder, target_date, tags))
    if problems:
        log.step(
            "prediction_snapshot",
            "partial_blocked",
            problems=problems,
            blocked_games=sorted(blocked_tags),
        )
        return None
    current = _artifact_hashes(folder, set(tags))
    previous = latest_snapshot(folder, role=freshness_role, include_partial=True)
    if previous is not None and snapshot_is_partial(previous):
        manifest = snapshot_manifest(previous)
        frozen = {
            entry.get("name"): entry.get("sha256") for entry in manifest.get("files") or []
        }
        if (
            sorted(manifest.get("game_tags") or []) == sorted(tags)
            and sorted(manifest.get("blocked_game_tags") or []) == sorted(blocked_tags)
            and all(frozen.get(name) == sha for name, sha in current.items())
        ):
            log.step(
                "prediction_snapshot",
                "partial_unchanged",
                snapshot=str(previous),
                blocked_games=sorted(blocked_tags),
            )
            return previous
    snapshot = create_prediction_snapshot(
        folder,
        target_date,
        tags,
        role=freshness_role,
        refreshable_tags=sorted(refreshable_tags - blocked_tags),
        event_starts=event_starts,
        blocked_tags=sorted(blocked_tags),
    )
    log.step(
        "prediction_snapshot",
        "partial",
        snapshot=str(snapshot),
        games=len(tags),
        blocked_games=sorted(blocked_tags),
        freshness_role=freshness_role.value,
    )
    _market_ledger(
        log,
        "record_snapshot",
        lambda: market_ledger.record_snapshot(
            snapshot, target_date, event_starts=event_starts
        ),
    )
    return snapshot


# 精選卡讀快照 sidecar：讀唔到就短暫重試；重試完仍然唔齊而之前已發過一版，就唔發「更新」。
FEATURED_READ_ATTEMPTS = 3
FEATURED_READ_RETRY_SECONDS = 0.5


def _featured_snapshot_roots() -> list[Path]:
    """同 export_tracking 一樣嘅 workspace／runtime／archive 三個 root（首次發佈紀錄可以喺任何一個）。"""
    from services.nba_tracking import _tracking_roots
    return list(_tracking_roots(PROJECT_ROOT))


def _featured_snapshot_folder(target_date: str, snapshot: Path, snapshot_id: str) -> Path:
    """首次發佈快照 `<當日主目錄>/_prediction_snapshots/<snapshot_id>`：先睇今次快照隔籬，再跨 root 搵。"""
    local = snapshot.parent / snapshot_id
    if local.is_dir():
        return local
    for root in _featured_snapshot_roots():
        for day_folder in sorted(Path(root).glob(f"{target_date} NBA Analysis*")):
            candidate = day_folder / "_prediction_snapshots" / snapshot_id
            if candidate.is_dir():
                return candidate
    raise FileNotFoundError(f"搵唔到首次發佈快照 {snapshot_id}")


def _seal_featured_prices(target_date: str, snapshot: Path, records: list[dict], log: Any, *,
                          second_final: bool = True) -> None:
    """I429：正式精選卡出嗰刻封存每注實際價、來源、報價時間，連同線 Ladbrokes 價、模型版本、機率同當日候選。

    只抄唔揀（紀錄同張卡讀同一份首次發佈紀錄）；一注只封一次；失敗只記 log，唔阻出卡。
    逐注隔離：一注讀唔到只漏嗰注。Ladbrokes 檔喺當日主目錄（快照唔抄）。
    搵唔到 Ladbrokes 價一律封 pending，之後重跑可補一次；已封咗價嘅永遠唔覆寫。"""
    try:
        from services.nba_tracking import _with_ladbrokes_single
        from shared_wong_choi import bet_price_seal
        day_records = [r for r in records if r.get("day") == target_date]
        candidates = [{"game_tag": r.get("game_tag"), "player": (r.get("legs") or [{}])[0].get("player"),
                       "market": (r.get("legs") or [{}])[0].get("market"),
                       "side": (r.get("legs") or [{}])[0].get("side"),
                       "ou_line": (r.get("legs") or [{}])[0].get("ou_line"), "price": r.get("odds"),
                       "rule": r.get("rule"), "p_model": r.get("p_model"), "p_fair": r.get("p_fair"),
                       "edge": r.get("edge")}
                      for r in day_records]
        sealed, _notes = bet_price_seal.load("nba", target_date)
        bets, supplements, failed = [], [], []
        already = 0
        for record in day_records:
            try:
                leg = record["legs"][0]
                lad = record if record.get("ladbrokes_price") else None
                if lad is None:
                    day_folders = {snapshot.parent.parent}
                    try:
                        day_folders.add(_featured_snapshot_folder(target_date, snapshot, record["snapshot_id"]).parent.parent)
                    except FileNotFoundError:
                        pass
                    lad = _with_ladbrokes_single([record], sorted(day_folders))[0]
                if lad.get("ladbrokes_price"):
                    second = {"source": "ladbrokes", "price": lad["ladbrokes_price"], "line": leg["ou_line"],
                              "quoted_at": lad["ladbrokes_captured_at"]}
                else:
                    second = {"missing": "Ladbrokes 背景抓價未完成，完整 pregame 會補一次", "pending": True}
                if record["id"] in sealed:
                    already += 1
                    if (sealed[record["id"]].get("second_quote") or {}).get("pending") and "price" in second:
                        supplements.append((record["id"], second))
                    continue
                folder = _featured_snapshot_folder(target_date, snapshot, record["snapshot_id"])
                odds = json.loads((folder / f"Sportsbet_Odds_{record['game_tag']}.json").read_text(encoding="utf-8"))
                quoted = market_ledger._aware(odds.get("extraction_time"), naive_tz=market_ledger.SYDNEY)
                if quoted is None:
                    raise ValueError(f"{record['game_tag']}：Sportsbet 報價冇擷取時間")
                bets.append({
                    "bet_id": record["id"], "price": record["odds"], "source": "sportsbet",
                    "quoted_at": quoted.isoformat(), "start": record.get("start_time_utc"),
                    "line": leg["ou_line"], "side": leg["side"],
                    "selection": f"{leg.get('player')} {leg.get('market')} {leg['side']} {leg['ou_line']:g}",
                    "ref": {"game_tag": record["game_tag"], "player": leg.get("player"), "market": leg.get("market"),
                            "snapshot_id": record["snapshot_id"], "published_at": record.get("published_at"),
                            "p_fair": record.get("p_fair")},
                    "model_version": str(record.get("rule") or "unknown") + "/" + str(record.get("official_source") or "unknown"),
                    "prob": record.get("p_model"), "second_quote": second, "candidates": candidates})
            except Exception as exc:  # noqa: BLE001 — 一注壞唔可以令全日漏封
                failed.append(f"{record.get('id')}: {type(exc).__name__}: {exc}")
        written = kept = 0
        for bet in bets:                  # 逐注封：一注唔合格唔會拖累其他注（seal 係成批拒收）
            try:
                result = bet_price_seal.seal("nba", target_date, [bet])
                written, kept = written + result["written"], kept + result["kept"]
            except Exception as exc:  # noqa: BLE001
                failed.append(f"{bet['bet_id']}: {type(exc).__name__}: {exc}")
        supplemented = 0
        for bet_id, second in supplements:
            try:
                supplemented += bool(bet_price_seal.supplement_second("nba", target_date, bet_id, second))
            except Exception as exc:  # noqa: BLE001
                failed.append(f"{bet_id}: 補第二莊 {type(exc).__name__}: {exc}")
        if day_records:
            status = "ok" if not failed else ("partial" if written or kept or already else "failed")
            log.step("bet_price_seal", status, written=written, kept=kept + already,
                     supplemented=supplemented, **({"errors": failed} if failed else {}))
    except Exception as exc:  # noqa: BLE001 — 診斷用，唔准阻出卡
        try:
            log.step("bet_price_seal", "failed", error=f"{type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001 — logging must not block delivery
            pass


def _note_featured_changes(target_date: str, folder: Path, rows: list[dict], log: Any) -> None:
    """I429：精選原盤停盤或者轉線，喺落注價封存另寫一行連原因（只喺狀態啱啱轉嗰次寫）。失敗只記 log。"""
    try:
        from shared_wong_choi import bet_price_seal
        state = featured_availability.read(folder)
        reasons = {"withdrawn": "Sportsbet 收咗精選原盤（同場同項目其他球員仲有盤）",
                   "line_moved": "Sportsbet 原線原邊冇咗，球員仲有其他線（轉線）"}
        seen = {(n["bet_id"], n["kind"], datetime.fromisoformat(n["at"]))
                for n in bet_price_seal.load("nba", target_date)[1]}
        noted = 0
        for record in rows:
            entry = state.get(record.get("game_tag")) or {}
            checks = entry.get("checks") or []
            previous = None
            for check in checks:
                status = check.get("status")
                if status in reasons and status != previous:
                    key = (record["id"], status, datetime.fromisoformat(check["at"]))
                    if key not in seen:
                        bet_price_seal.note("nba", target_date, record["id"], status, reasons[status], at=check["at"])
                        seen.add(key)
                        noted += 1
                previous = status
        log.step("bet_price_seal_notes", "ok", noted=noted)
    except Exception as exc:  # noqa: BLE001 — 診斷用，唔准阻 refresh
        try:
            log.step("bet_price_seal_notes", "failed", error=f"{type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001
            pass


def _send_featured_card(target_date: str, snapshot: Path, log: Any, *, second_final: bool = True) -> None:
    """EXP-20261110-01 大細盤精選紙上盤 card; a failure never blocks the betting card.

    `second_final=False`：Ladbrokes 背景抓價未完成（partial 出卡），落注價封存唔准永久封走第二莊。"""
    if target_date < FEATURED_START_DATE:
        return
    try:
        manifest = snapshot_manifest(snapshot)
        tags = set(manifest.get("game_tags") or [])
        bases = {}
        records: list[dict] = []
        def read_picks(path: Path, *, published=False) -> tuple[list[dict], list[str]]:
            for attempt in range(FEATURED_READ_ATTEMPTS):
                errors: list[str] = []
                if published:
                    bases.clear()
                    records.clear()
                    rows = featured_card.published_picks(PROJECT_ROOT, target_date, manifest, errors=errors,
                                                         bases=bases, records=records)
                else:
                    rows = featured_card.snapshot_picks(path, errors=errors)  # legacy single-snapshot receipt
                if not errors:
                    break
                if attempt + 1 < FEATURED_READ_ATTEMPTS:
                    _time.sleep(FEATURED_READ_RETRY_SECONDS)
            return rows, errors

        picks, unreadable = read_picks(snapshot, published=True)
        if unreadable and not picks:
            log.step("telegram_featured_card", "update_skipped_read_error", unreadable=sorted(unreadable), picks=0)
            return
        _seal_featured_prices(target_date, snapshot, records, log, second_final=second_final)
        if (not unreadable and manifest.get("snapshot_role") == "production"
                and manifest.get("completeness") == "complete" and not manifest.get("blocked_game_tags")
                and tags and tags == bases.keys() and all(base["all_legacy"] for base in bases.values())):
            reasons = "、".join(sorted({base["reason"] for base in bases.values()}))
            notice = notify_once(f"featured-all-legacy:{target_date}",
                                 f"⚠️ NBA {target_date} 全部 {len(tags)} 場退回舊底：{reasons}", audience="primary")
            log.step("featured_all_legacy", str(notice.get("status")), games=len(tags), reason=reasons)
        def content_digest(rows: list[dict]) -> str:
            identity = sorted((p["game_tag"], p["player"], p["market"], p["side"], float(p["ou_line"]))
                              for p in rows)
            return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()

        digest = content_digest(picks)
        prefix = f"featured-card:{target_date}:content:"
        state = _read_receipts()  # 讀壞就 raise → 下面 except 記 failed，唔發
        versions = []
        if isinstance(state, dict):
            for key in state:
                if key.startswith(prefix):
                    version, sep, previous_digest = key[len(prefix):].partition(":")
                    if sep and version.isdigit():
                        versions.append((int(version), previous_digest))
        latest = max(versions, default=(0, ""))
        legacy_prefix = f"featured-card:{target_date}:"
        legacy = [(value.get("sent_at", ""), key) for key, value in state.items()
                  if key.startswith(legacy_prefix) and not key.startswith(prefix)
                  and isinstance(value, dict)] if isinstance(state, dict) else []
        if not latest[0] and legacy:
            legacy_key = max(legacy)[1]
            legacy_snapshot = snapshot.parent / legacy_key[len(legacy_prefix):]
            if not legacy_snapshot.is_dir():
                raise ValueError("previous featured snapshot unavailable")
            legacy_picks, legacy_unreadable = read_picks(legacy_snapshot)
            if legacy_unreadable:
                # 舊快照讀唔齊，個 digest 唔可信：寧可今次唔發，都唔好誤發「更新」
                log.step("telegram_featured_card", "update_skipped_read_error",
                         unreadable=sorted(legacy_unreadable), snapshot=str(legacy_snapshot))
                return
            previous_digest = content_digest(legacy_picks)
            if previous_digest == digest:
                log.step("telegram_featured_card", "duplicate_skipped", picks=len(picks))
                return
            latest = (0, previous_digest)
        if unreadable and latest[1] and latest[1] != digest:
            # 已經發過一版，今次快照有場讀唔到 → 少咗場唔等於內容變咗，唔發「更新」；下次讀到再比較
            log.step("telegram_featured_card", "update_skipped_read_error",
                     unreadable=sorted(unreadable), picks=len(picks))
            return
        version = latest[0] if latest[1] == digest else latest[0] + 1
        message = featured_card.card(target_date, picks, bases=bases)
        if latest[1] and latest[1] != digest:
            message = "🔄 更新｜" + message
        result = notify_once(f"{prefix}{version}:{digest}", message, audience="content")
        log.step("telegram_featured_card", str(result.get("status") or "unknown"), picks=len(picks))
    except Exception as exc:  # noqa: BLE001
        log.step("telegram_featured_card", "failed", error=f"{type(exc).__name__}: {exc}")


def _record_featured_shadow(target_date: str, folder: Path, snapshot: Path, log: Any) -> None:
    try:
        status = featured_shadow_record.record(target_date, folder, snapshot, NBA_ANALYSIS, nba_publication_firewall)
        log.step("featured_shadow_record", status)
    except Exception as exc:  # noqa: BLE001 — research must not block production
        log.step("featured_shadow_record", "failed", error=f"{type(exc).__name__}: {exc}")


def _settle_featured_shadow(target_date: str, sources: list[Path], log: Any) -> None:
    try:
        status = featured_shadow_record.settle(target_date, NBA_ANALYSIS, market_ledger.ledger_root() / 'ledger', sources)
        log.step("featured_shadow_settle", status)
    except Exception as exc:  # noqa: BLE001
        log.step("featured_shadow_settle", "failed", error=f"{type(exc).__name__}: {exc}")


def _settle_postgame(archive: Path, target_date: str, log: Any) -> None:
    """Run the same independent settlement steps for fresh and archived days."""
    for name, call in (
        ("ledger", lambda: _settle_market_ledger(archive, target_date, log)),
        ("featured", lambda: _settle_featured_shadow(target_date, [archive], log)),
        ("sgm_edge", lambda: _sgm_edge_step(target_date, log)),
        ("sgm_buffer", lambda: _sgm_buffer_step(target_date, log)),
        ("ou_sgm", lambda: _ou_sgm_step(target_date, log)),
        ("slips", lambda: _slips_shadow(target_date, market_ledger.ledger_root(), log)),
    ):
        try:
            call()
        except Exception as exc:  # One shadow failure must not block the other steps.
            log.step("postgame_settlement", "failed", action=name, error=f"{type(exc).__name__}: {exc}")


MARKET_LABEL = market_ledger.MARKET_LABEL


def _slip_text(legs, odds) -> str:
    def market(leg):
        return market_ledger.market_label(leg.get("market") or leg.get("category"))
    parts = [f"{l.get('player')} {market(l)} {l.get('line'):g}+"
             for l in legs or [] if isinstance(l.get("line"), (int, float))]
    price = f" @{odds:g}" if isinstance(odds, (int, float)) else ""
    return "、".join(parts) + price if parts else "—"


def morning_update_message(target_date: str, records: list[dict]) -> str | None:
    """Telegram text listing every SGM slip of `target_date` a morning refresh changed."""
    rows = [r for r in records if r.get("day") == target_date and r.get("morning_update")]
    if not rows:
        return None
    lines = [f"🔄 NBA {target_date} 朝早更新：{len(rows)} 張穩膽注單有改", ""]
    for r in sorted(rows, key=lambda r: str(r.get("game_tag"))):
        update = r["morning_update"]
        was = update.get("from") or {}
        lines.append(str(r.get("event_name") or r.get("game_tag")))
        lines.append(f"  21:00 原本：{_slip_text(was.get('legs'), was.get('odds'))}")
        lines.append("  而家：取消（冇合資格組合），作廢不計" if update.get("cancelled")
                     else f"  而家：{_slip_text(r.get('legs'), r.get('odds'))}")
    lines += ["", "Dashboard 已經換咗新版本；大細盤精選唔受影響（照 21:00 價）。"]
    return "\n".join(lines)


def _morning_update_text(target_date: str, log: Any) -> str | None:
    try:
        from services.nba_tracking import export_tracking
        return morning_update_message(target_date, export_tracking(PROJECT_ROOT, cards_only=True, target_date=target_date).get("records") or [])
    except Exception as exc:  # noqa: BLE001 — a notice must not fail the refresh
        log.step("morning_update", "failed", error=f"{type(exc).__name__}: {exc}")
        return None


def _captured_before_tipoff(odds_path: Path, starts_at: datetime, check_now: datetime) -> bool:
    if starts_at.tzinfo is None or starts_at <= check_now:
        return False
    try:
        payload = json.loads(odds_path.read_text(encoding="utf-8"))
        raw_cap = payload.get("captured_at_utc") or payload.get("event_start_checked_at")
        if raw_cap:
            cap_dt = datetime.fromisoformat(str(raw_cap).replace("Z", "+00:00"))
            if cap_dt.tzinfo is not None and cap_dt >= starts_at:
                return False
    except (OSError, ValueError, TypeError):
        return False
    return True


def _require_featured_availability(tracking):
    nba_combo_roi.require_featured_availability(tracking)   # 同 post_review_sports.recover_nba_day 共用


def _check_featured_availability(
    target_date: str,
    folder: Path,
    tags: set[str],
    log: Any,
    *,
    event_starts: dict[str, datetime] | None = None,
    now: datetime | None = None,
) -> None:
    """Kelvin 2026-11-17: a 精選 whose Sportsbet O/U market was pulled before tip-off is void.

    Runs after every pre-tip odds refresh (started games are excluded and their odds files are
    restored byte-for-byte). A new withdrawal redeploys the dashboard and tells Kelvin + Heison
    not to look for the bet. Never fails the refresh.
    """
    try:
        from services.nba_tracking import export_tracking
        check_now = now or now_sydney()
        eligible_tags = set(tags)
        if event_starts is not None:
            eligible_tags = {
                t for t in eligible_tags
                if t in event_starts and _captured_before_tipoff(folder / f"Sportsbet_Odds_{t}.json", event_starts[t], check_now)
            }
        try:
            checked = featured_shadow_record.check_availability(target_date, NBA_ANALYSIS, folder, eligible_tags, check_now)
            log.step("featured_shadow_availability", "ok", checked=checked)
        except Exception as exc:  # noqa: BLE001 — shadow must not block the live check
            log.step("featured_shadow_availability", "failed", error=f"{type(exc).__name__}: {exc}")
        try:
            # Shadow card uses the same frozen production picks, with its own silent record.
            import importlib.util
            script = PROJECT_ROOT / "docs/experiments/patches/nba_ms2_profit/evaluate.py"
            spec = importlib.util.spec_from_file_location("nba_ms2_availability", script)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            snap = module.snapshot(module.day_folders(folder.parent).get(target_date, []), target_date)
            if snap:
                from nba_engine.featured import daily_top
                shadow = []
                for side in snap.glob("*.market_legs.json"):
                    tag = side.name.split("_Full")[0].replace("Game_", "", 1)
                    data = json.loads(side.read_text(encoding="utf-8"))
                    shadow.extend(dict(p, game_tag=tag) for p in data.get("featured_legacy", []))
                featured_availability.check(folder, daily_top(shadow), eligible_tags, now=check_now,
                                            filename="Featured_Availability_Legacy.json")
        except Exception as exc:  # noqa: BLE001 — shadow must not block the live notice
            log.step("featured_availability_legacy", "failed", error=f"{type(exc).__name__}: {exc}")
        tracking = export_tracking(PROJECT_ROOT, cards_only=True, official_featured=True, target_date=target_date,
                                   settle_withdrawn=True)
        _require_featured_availability(tracking)
        rows = [r for r in tracking.get("featured_records") or []
                if r.get("day") == target_date and r.get("state") == "pending" and r.get("legs")]
        picks = [{**r["legs"][0], "game_tag": r.get("game_tag")} for r in rows]
        newly = featured_availability.check(folder, picks, eligible_tags, now=check_now)
        log.step("featured_availability", "ok", checked=len(picks),
                 withdrawn=sorted(str(p.get("game_tag")) for p in newly))
        diagnostic_rows = [r for r in tracking.get("featured_records") or []
                           if r.get("day") == target_date and r.get("legs")]
        _note_featured_changes(target_date, folder, diagnostic_rows, log)
        if not newly:
            return
        log.step("dashboard", _deploy("NBA Wong Choi featured market withdrawn", folder))
        text = featured_availability.message(target_date, newly)
        sent = notify_once(f"featured-withdrawn:{target_date}:{hashlib.sha256(text.encode()).hexdigest()[:16]}",
                           text, audience="content")
        log.step("telegram_featured_withdrawn", str(sent.get("status") or "unknown"))
    except Exception as exc:  # noqa: BLE001 — a tracking check must not fail the refresh
        log.step("featured_availability", "failed", error=f"{type(exc).__name__}: {exc}")


def _featured_postgame_text(target_date: str, log: Any) -> str | None:
    try:
        from services.nba_tracking import export_tracking
        tracking = export_tracking(PROJECT_ROOT, cards_only=True, official_featured=True, target_date=target_date,
                                   settle_withdrawn=True)
        _require_featured_availability(tracking)
    except Exception as exc:  # noqa: BLE001 — keep tracking failures distinct from verified zero picks
        log.step("featured_postgame", "failed", reason="tracking_read_failed", error=type(exc).__name__)
        return None

    try:
        # Diagnostics have no authority over the current publication or ROI.
        # Folder presence alone cannot prove a zero-pick day.
        from nba_featured_coverage import diagnose
        check = diagnose(tracking, target_date)
        log.step("featured_coverage", check["status"], reason=check["reason"],
                 observed=check["observed"], coverage=check["coverage"])
    except Exception as exc:  # noqa: BLE001 — optional diagnostic must not hide valid rows
        log.step("featured_coverage", "unknown", reason="diagnostic_failed", error=type(exc).__name__)

    try:
        return featured_card.postgame_lines(target_date, tracking.get("featured_records") or [])
    except Exception as exc:  # noqa: BLE001 — a reporting add-on must not fail postgame
        log.step("featured_postgame", "failed", reason="render_failed", error=type(exc).__name__)
        return None


SIDE_SLIP_WAIT_S = 360  # 主 deploy 最多等 Ladbrokes＋Bet Return 幾耐（Ladbrokes 自己 300 秒封頂）


def _side_slip_marker(folder: Path, snapshot: Path) -> Path:
    """主 pregame deploy 開始前寫；鏈尾見到就代表主 deploy 冇包到佢，要自己 deploy。"""
    return folder / f".pregame_deploy_started-{snapshot.name}"


def _ladbrokes_step(target_date: str, folder: Path, snapshot: Path, log: Any, *,
                    then_bet_return: bool = False) -> Any:
    """EXP-20261203-41：Ladbrokes 抓價＋紙上 SGM，喺背景獨立行，唔等、唔阻 pregame 發佈（Sol 2026-12-03）。

    子程序自己限時（nba_ladbrokes.MAX_RUNTIME_S，再過 HARD_KILL_GRACE_S 硬殺），輸出寫入當日資料夾 Ladbrokes_Capture.log。
    WC_NBA_LADBROKES_DISABLED=1（測試 conftest 設）= 唔開子程序：2026-12-09 發現 pregame 測試冇 mock 呢步，
    每次 gate 都真係開 Ladbrokes 抓取，其中一個空轉咗 25 個鐘。

    then_bet_return=True（完整 production snapshot 先傳）：Ladbrokes 抓完即刻喺同一條背景鏈行
    Bet Return job，令 Bet Return SGM 同精選／SGM／Ladbrokes 差唔多同一時間出（Kelvin 2026-12-13）。
    串行而唔係並行：兩邊都抓 Ladbrokes，唔好同時打。鏈入面兩步都唔自己 deploy，交返主 pregame：
    主 deploy 前最多等 SIDE_SLIP_WAIT_S（_wait_side_slips），咁一次 deploy 就包晒精選／SGM／Ladbrokes／Bet Return。
    等唔切就寫 marker 照 deploy，鏈尾 Bet Return job 見到 marker 先自己補 deploy（--deploy-if-marker）。
    2026-12-13 第一版各自 deploy：Ladbrokes deploy 排喺主 deploy 後面，Bet Return 21:15 先開始，dashboard 遲 10 分鐘。
    21:50 起嘅 launchd 照留做後備（已凍結就只補發）。partial snapshot 唔觸發（job 要完整 snapshot，否則報錯）。
    回傳背景 Popen（冇開就 None）。
    """
    if os.environ.get("WC_NBA_LADBROKES_DISABLED") == "1":
        log.step("ladbrokes", "skipped", reason="WC_NBA_LADBROKES_DISABLED")
        return None
    try:
        if snapshot_manifest(snapshot).get("snapshot_role") != "production":
            return None
        with (folder / "Ladbrokes_Capture.log").open("a", encoding="utf-8") as stream:
            stream.write(f"--- {datetime.now(SYDNEY).isoformat()} snapshot={snapshot.name}\n")
            stream.flush()
            command = [sys.executable, str(Path(__file__).with_name("nba_ladbrokes.py")),
                       "--folder", str(folder), "--date", target_date, "--snapshot", str(snapshot)]
            if then_bet_return:
                # 參數用位置參數傳入 sh，唔砌字串，免路徑有空格／引號出事。
                command = ["/bin/sh", "-c", 'd="$1"; m="$2"; shift 2; "$@"; exec "$0" --date "$d" --deploy-if-marker "$m"',
                           str(Path(__file__).with_name("run_nba_bet_return.sh")), target_date,
                           str(_side_slip_marker(folder, snapshot)), *command, "--no-deploy"]
            proc = subprocess.Popen(
                command,
                stdout=stream, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True,
            )
        log.step("ladbrokes", "started", pid=proc.pid, snapshot=snapshot.name, then_bet_return=then_bet_return)
        return proc
    except Exception as exc:
        log.step("ladbrokes", "failed", error=f"{type(exc).__name__}: {exc}")
        return None


def _wait_side_slips(proc: Any, folder: Path, snapshot: Path, log: Any, timeout: float = SIDE_SLIP_WAIT_S) -> None:
    """主 deploy 前等 Ladbrokes＋Bet Return 鏈（有上限），然後寫 marker。

    marker 一定要喺主 deploy 開始前寫：鏈喺主 deploy 開始前完成 = 主 deploy 包到；之後先完成 = 鏈尾見到 marker 自己 deploy。"""
    if proc is not None:
        try:
            proc.wait(timeout=timeout)
            log.step("side_slips", "ok" if proc.returncode == 0 else "failed", exit_code=proc.returncode)
        except subprocess.TimeoutExpired:
            log.step("side_slips", "late", waited_s=timeout)
        except Exception as exc:  # noqa: BLE001 — 等唔到都唔可以阻主發佈
            log.step("side_slips", "failed", error=f"{type(exc).__name__}: {exc}")
    try:
        _side_slip_marker(folder, snapshot).write_text(datetime.now(SYDNEY).isoformat())
    except OSError as exc:
        log.step("side_slips", "marker_failed", error=f"{type(exc).__name__}: {exc}")


def _side_slips_done(proc: Any) -> bool:
    """Ladbrokes 背景鏈有否成功結束；缺程序或失敗都唔當成功。"""
    if proc is None:
        return False
    try:
        return proc.poll() == 0
    except Exception:  # noqa: BLE001
        return False


def send_partial_betting_card(
    target_date: str, snapshot: Path, blocked_tags: list[str], log: Any
) -> None:
    """Send the frozen games' card now instead of waiting for the whole slate.

    Late games' player markets often open after 21:00, and one unopened game
    used to withhold every other game's card until all passed — on 2026-10-29
    that meant no bets before the next morning.  Only games frozen in this
    partial snapshot are listed; the blocked ones are named as pending and get
    their card when a later run freezes the full slate.
    """
    blocked = set(blocked_tags)
    exported = export_nba_snapshot(PROJECT_ROOT, target_date=target_date, firewall=card_firewall(snapshot))
    # Row ids are ``nba:<date>:<GAME_TAG>:combo:<n>``.
    recommendations = [
        row for row in exported.get("recommendations") or []
        if (str(row.get("id") or "").split(":") + ["", "", ""])[2] not in blocked | {""}
    ]
    warnings = [
        value for value in exported.get("warnings") or []
        if str(value).rsplit(":", 1)[-1] not in blocked
    ]
    exported.update(
        recommendations=recommendations,
        warnings=warnings,
        validation_status=("valid" if not warnings else "partial") if recommendations else "blocked",
    )
    if not recommendations and not warnings:
        exported["warnings"] = ["no_validated_nba_combos"]
    try:
        exported["selection_health"] = nba_reliability.selection_health(target_date)
    except Exception:
        exported["selection_health"] = {"status": "insufficient_data"}
    try:
        card = nba_betting_message(target_date, exported)
    except ValueError as exc:
        log.step("telegram_partial_betting_card", "blocked", reason=str(exc))
        # SGM is track-only; an unbuildable SGM card must not also withhold the featured card.
        _send_featured_card(target_date, snapshot, log, second_final=False)
        return
    title, _, body = card.partition("\n")
    card = f"{title}（部分場次）\n⏳ 未開盤／未通過：{', '.join(sorted(blocked))}；稍後完整卡會再發。\n{body}"
    result = (notify_once(f"pregame-card:{target_date}:{snapshot.name}", card, audience="content")
              if SGM_TELEGRAM else {"status": "track_only"})
    _send_featured_card(target_date, snapshot, log, second_final=False)   # Ladbrokes 背景啱啱開、未等
    log.step(
        "telegram_partial_betting_card",
        str(result.get("status") or "unknown"),
        recommendations=len(recommendations),
        pending_games=sorted(blocked),
    )


def run_pregame(
    target_date: str,
    log: RunLog,
    *,
    freshness_role: FreshnessRole = FreshnessRole.PRODUCTION,
    at: datetime | None = None,
    schedule_events: tuple[dict[str, datetime], bool] | None = None,
) -> str:
    now = at or now_sydney()
    season_context = classify_nba_season(target_date)
    if schedule_events is None:
        schedule_tags, reachable = load_espn_schedule(target_date)
        event_starts = {tag: now + timedelta(days=1) for tag in schedule_tags}
    else:
        event_starts, reachable = schedule_events
        schedule_tags = set(event_starts)
    log.step(
        "schedule",
        "ok" if reachable else "failed",
        games=len(schedule_tags),
        season_context=season_context,
        freshness_role=freshness_role.value,
    )
    if not reachable:
        raise TemporaryFailure("ESPN schedule source unavailable")
    if not schedule_tags:
        log.step("pregame", "dormant", reason="no_nba_games",
                 empty_confirmed=load_espn_events(target_date, confirm_empty=True) == ({}, True))
        return "dormant"
    if season_context["season_phase"] == "OFF_SEASON":
        raise TemporaryFailure("official_games_found_during_configured_off_season")

    folder = live_dir(target_date)
    written_off = no_prediction.scope(folder)
    if written_off.whole_date:
        # A written-off date must never grow a post-hoc snapshot.
        log.step("pregame", "no_prediction", **written_off.summary())
        return "no_prediction"
    refreshable_tags = (
        set(schedule_tags)
        if freshness_role is FreshnessRole.WARMUP
        else {
            tag
            for tag, starts_at in event_starts.items()
            if starts_at.tzinfo is not None and starts_at > now
        }
    )
    if not refreshable_tags:
        log.step(
            "pregame",
            "dormant",
            reason="all_games_started",
            freshness_role=freshness_role.value,
        )
        return "dormant"

    snapshot = latest_snapshot(folder, role=freshness_role)
    if (snapshot and freshness_role is FreshnessRole.FINAL_REFRESH
            and not snapshot_covers_final_refresh_slot(snapshot, now)):
        snapshot = None  # taken in an earlier refresh slot; this slot re-reads sources
    no_material_change = False
    if snapshot:
        tags = sportsbet_tags(folder, target_date)
        coverage = schedule_coverage_problems(schedule_tags, tags)
        if coverage:
            raise TemporaryFailure("schedule_coverage_failed:" + ",".join(coverage))
        log.step(
            "analysis",
            "already_snapshotted",
            snapshot=str(snapshot),
            freshness_role=freshness_role.value,
        )
    else:
        protected_tags = schedule_tags - refreshable_tags
        protected_before = _artifact_hashes(folder, protected_tags)
        material_before = _artifact_hashes(folder, refreshable_tags)
        # Every incomplete attempt needs a fresh source read, including warmup.
        # A cached moneyline-only file must not hide newly opened player markets.
        refresh_sportsbet_odds(
            folder,
            target_date,
            protected_tags=protected_tags,
            required_tags=refreshable_tags,
            log=log,
            event_starts=event_starts if schedule_events is not None else None,
        )
        if (freshness_role is not FreshnessRole.WARMUP
                and season_context["automation_mode"] != "shadow"):
            _check_featured_availability(
                target_date,
                folder,
                refreshable_tags,
                log,
                event_starts=event_starts if schedule_events is not None else None,
                now=now_sydney(),
            )
        try:
            _run_orchestrator_refresh(
                target_date,
                folder,
                refreshable_tags=refreshable_tags,
                schedule_tags=schedule_tags,
                log=log,
            )
        except AnalysisGamesBlocked as blocked:
            if _artifact_hashes(folder, protected_tags) != protected_before:
                raise TemporaryFailure("started_game_artifact_changed_during_refresh")
            partial = _freeze_partial_snapshot(
                folder,
                target_date,
                blocked,
                schedule_tags=schedule_tags,
                refreshable_tags=refreshable_tags,
                freshness_role=freshness_role,
                event_starts=event_starts if schedule_events is not None else None,
                log=log,
            )
            if (partial is not None and freshness_role is FreshnessRole.PRODUCTION
                    and season_context["automation_mode"] != "shadow"):
                _ladbrokes_step(target_date, folder, partial, log)
                send_partial_betting_card(target_date, partial, blocked.blocked, log)
                _record_featured_shadow(target_date, folder, partial, log)
            # Still a failure: no dashboard, and the next run retries the
            # blocked games.  The message is stable so Telegram dedupes it.
            # 只加字：orchestrator 講 waiting、檔案核實真係冇球員盤（group_api no_tabs／ok 而兩個方向都空）
            # 嘅場，喺原因後面寫明「N 場 Sportsbet 未開球員盤：…」。狀態照舊 temporary_failure（exit 75），
            # 21:00 slot 唔會變 succeeded，21:45 補跑同 Bet Return 照舊。
            note = ""
            if partial is not None:
                waiting = [tag for tag in blocked.blocked if tag in blocked.waiting]
                _, unopened = split_unopened_games(
                    folder, target_date, waiting, snapshot_manifest(partial).get("game_tags"))
                if unopened:
                    note = f"；{len(unopened)} 場 Sportsbet 未開球員盤：{','.join(unopened)}"
            raise TemporaryFailure(
                f"games_blocked:{','.join(blocked.blocked)}"
                + (":partial_snapshot_frozen" if partial else ":nothing_frozen")
                + note
            ) from blocked
        protected_after = _artifact_hashes(folder, protected_tags)
        if protected_after != protected_before:
            raise TemporaryFailure("started_game_artifact_changed_during_refresh")
        tags = sportsbet_tags(folder, target_date)
        problems = schedule_coverage_problems(schedule_tags, tags)
        problems.extend(validate_analysis(folder, target_date, tags))
        if problems:
            raise TemporaryFailure("analysis_gate_failed:" + ",".join(problems))
        material_after = _artifact_hashes(folder, refreshable_tags)
        no_material_change = (
            freshness_role is FreshnessRole.FINAL_REFRESH
            and bool(material_before)
            and material_after == material_before
        )
        if no_material_change:
            snapshot = latest_snapshot(folder, role=FreshnessRole.PRODUCTION) or latest_snapshot(folder)
            if snapshot is None:
                raise TemporaryFailure("final_refresh_has_no_prior_snapshot")
            log.step(
                "prediction_snapshot",
                "skipped_no_material_change",
                snapshot=str(snapshot),
                refreshable_games=sorted(refreshable_tags),
            )
        else:
            snapshot = create_prediction_snapshot(
                folder,
                target_date,
                tags,
                role=freshness_role,
                refreshable_tags=sorted(refreshable_tags),
                event_starts=event_starts if schedule_events is not None else None,
            )
            log.step(
                "prediction_snapshot",
                "ok",
                snapshot=str(snapshot),
                games=len(tags),
                freshness_role=freshness_role.value,
                refreshable_games=sorted(refreshable_tags),
            )

    side_slips = None
    if freshness_role is FreshnessRole.PRODUCTION:
        side_slips = _ladbrokes_step(target_date, folder, snapshot, log,
                                     then_bet_return=season_context["automation_mode"] != "shadow")
    paper_sgm = None
    if freshness_role is FreshnessRole.PRODUCTION and season_context["automation_mode"] != "shadow":
        paper_sgm = _start_paper_sgm(target_date, snapshot, folder, side_slips, log)

    recorded_snapshot = snapshot
    _market_ledger(
        log,
        "record_snapshot",
        lambda: market_ledger.record_snapshot(
            recorded_snapshot,
            target_date,
            event_starts=event_starts if schedule_events is not None else None,
        ),
    )
    if freshness_role is not FreshnessRole.WARMUP:
        # Sportsbet's own price for each published combo (ledger only).
        _market_ledger(
            log,
            "record_sgm_prices",
            lambda: market_ledger.record_sgm_prices(
                recorded_snapshot,
                target_date,
                event_starts=event_starts if schedule_events is not None else None,
            ),
        )

    decision_state = (
        DecisionState.SHADOW
        if freshness_role is FreshnessRole.WARMUP
        or season_context["automation_mode"] == "shadow"
        else DecisionState.RECOMMEND
    )
    try:
        evidence = record_prediction_decision_if_configured(
            domain=Domain.NBA,
            event_id=target_date,
            snapshot=snapshot,
            evidence_root=Path(
                os.environ.get(
                    "WONGCHOI_CONTROL_STATE_ROOT",
                    Path.home() / "WongChoiData" / "WongChoiControl",
                )
            )
            / "evidence",
            decision_state=decision_state,
        )
    except Exception as exc:  # noqa: BLE001
        evidence = {
            "status": "failed",
            "error": f"{type(exc).__name__}: {exc}",
        }
        log.payload["warnings"].append(
            f"prediction evidence not recorded: {type(exc).__name__}: {exc}"
        )
    log.step(
        "prediction_evidence",
        str(evidence.get("status") or "unknown"),
        prediction_id=evidence.get("prediction_id"),
        decision_state=decision_state.value,
    )

    if freshness_role is FreshnessRole.WARMUP:
        log.step("dashboard", "warmup_skipped")
        notify_once(
            f"pregame-warmup:{target_date}:{snapshot.name}",
            (
                f"🟡 NBA Wong Choi {target_date} warm-up完成\n"
                f"已驗證賽事：{len(schedule_tags)}\n"
                f"Prediction snapshot：{snapshot.name}\n"
                "21:00 production refresh前唔發投注Dashboard或content投注卡。"
            ),
            audience="primary",
        )
        return "warmup_complete"

    if no_material_change:
        log.step("dashboard", "refresh_skipped_no_material_change")
        _sgm_value_step(log, recorded_snapshot, target_date, event_starts if schedule_events is not None else None)
        return "complete"

    if freshness_role is FreshnessRole.FINAL_REFRESH:
        # The user bets the 21:00 publication (2026-10-26). Morning refreshes keep the
        # snapshot and ledger current for evaluation but never re-publish picks; they
        # only warn when a player in a published combo is now ruled out or doubtful.
        alert = published_leg_availability_alert(folder, target_date) if SGM_TELEGRAM else None
        if alert:
            sent = notify_once(f"pregame-availability:{target_date}:{hashlib.sha256(alert.encode()).hexdigest()[:16]}",
                               alert, audience="content")
            log.step("telegram_availability_alert", str(sent.get("status") or "unknown"))
        # Kelvin 2026-11-11: a morning refresh that changes an SGM slip replaces it on the
        # dashboard, and Kelvin + Heison are told which slips changed. 大細盤精選 stay frozen
        # at their 21:00 price (EXP-20261110-01).
        update = _morning_update_text(target_date, log)
        if update:
            log.step("dashboard", _deploy("NBA Wong Choi morning slip update", folder))
            sent = notify_once(f"pregame-morning-update:{target_date}:{hashlib.sha256(update.encode()).hexdigest()[:16]}",
                               update, audience="content") if SGM_TELEGRAM else {"status": "track_only"}
            log.step("telegram_morning_update", str(sent.get("status") or "unknown"))
        else:
            log.step("dashboard", "final_refresh_no_slip_change")
        _sgm_value_step(log, recorded_snapshot, target_date, event_starts if schedule_events is not None else None)
        return "complete"

    is_preseason = season_context["automation_mode"] == "shadow"
    # 先等紙上 SGM：側單 marker 要貼住主 deploy 先寫，否則側單鏈會以為主 deploy 已開始而自己多發一次
    _wait_paper_sgm(paper_sgm, log)
    if not is_preseason and side_slips is not None:
        _wait_side_slips(side_slips, folder, snapshot, log)
    if paper_sgm is not None:
        paper_sgm.published = len(paper_sgm.done)
        paper_sgm.flush(log)
    deploy = (
        "shadow_skipped"
        if is_preseason
        else _deploy("NBA Wong Choi scheduled pregame", folder)
    )
    log.step("dashboard", deploy)
    tags = sportsbet_tags(folder, target_date)
    operational = notify_once(
        f"pregame-ops:{target_date}:{snapshot.name}",
        (
            f"✅ NBA Wong Choi {target_date} 分析完成\n"
            f"已驗證賽事：{len(tags)}\n"
            f"階段：{season_context['season_phase']}\n"
            f"Prediction snapshot：{snapshot.name}\nDashboard：{deploy}"
        ),
        audience="primary",
    )
    log.step("telegram_operational", str(operational.get("status") or "unknown"))

    if is_preseason:
        shadow_notice = notify_once(
            f"pregame-preseason-shadow:{target_date}:{snapshot.name}",
            (
                f"🧪 NBA Wong Choi preseason shadow｜{target_date}\n"
                "分析同 snapshot 已完成，但 preseason 強制 NO BET；"
                "唔會發布 Dashboard 投注建議或 content 投注卡。"
            ),
            audience="primary",
        )
        log.step(
            "telegram_betting_card",
            "preseason_shadow",
            notify_status=shadow_notice.get("status"),
        )
        _sgm_value_step(log, recorded_snapshot, target_date, event_starts if schedule_events is not None else None)
        return "shadow_complete"

    exported = export_nba_snapshot(PROJECT_ROOT, target_date=target_date, firewall=card_firewall(snapshot))
    try:
        exported["selection_health"] = nba_reliability.selection_health(target_date)
    except Exception as exc:
        exported["selection_health"] = {"status": "insufficient_data"}
        log.step("selection_health", "failed", error=f"{type(exc).__name__}: {exc}")
    try:
        card = nba_betting_message(target_date, exported)
    except ValueError as exc:
        blocked = notify_once(
            f"pregame-card-blocked:{target_date}:{snapshot.name}",
            (
                f"⚠️ NBA Wong Choi {target_date} 投注卡已攔截\n"
                f"原因：{exc}\n分析已保存，但唔會發送投注建議。"
            ),
            audience="primary",
        )
        log.step(
            "telegram_betting_card",
            "blocked",
            reason=str(exc),
            notify_status=blocked.get("status"),
        )
    else:
        card_result = notify_once(
            f"pregame-card:{target_date}:{snapshot.name}",
            card,
            audience="content",
        ) if SGM_TELEGRAM else {"status": "track_only"}
        log.step(
            "telegram_betting_card",
            str(card_result.get("status") or "unknown"),
            validation_status=exported.get("validation_status"),
            recommendations=len(exported.get("recommendations") or []),
        )
    _send_featured_card(target_date, snapshot, log, second_final=_side_slips_done(side_slips))
    _ou_coverage_notice(target_date, snapshot, sorted(snapshot_manifest(snapshot).get("game_tags") or []), log)
    _record_featured_shadow(target_date, folder, snapshot, log)
    _sgm_edge_step(target_date, log, snapshot=snapshot, folder=folder)
    _sgm_value_step(log, recorded_snapshot, target_date, event_starts if schedule_events is not None else None)
    _finish_paper_sgm(paper_sgm, folder, log)
    return "complete"


def _last_json_line(output: str) -> dict[str, Any] | None:
    for line in reversed(output.splitlines()):
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _record_settlement_evidence(archive: Path, target_date: str, log: RunLog) -> None:
    try:
        with _timed_settlement(log, "settlement_freeze_artifacts"):
            artifacts = freeze_settlement_artifacts(folder=archive, event_id=target_date)
    except ValueError as exc:
        # Missing research provenance cannot undo a completed ordinary archive.
        settlement = {"status": "blocked", "reason": str(exc)}
    except OSError as exc:
        log.step("settlement_evidence", "failed", error=f"{type(exc).__name__}: {exc}")
        raise TemporaryFailure("settlement_capture_failed") from exc
    else:
        try:
            with _timed_settlement(log, "settlement_record_evidence"):
                settlement = record_settlement_for_event(
                    domain=Domain.NBA,
                    event_id=target_date,
                    evidence_root=Path(
                        os.environ.get(
                            "WONGCHOI_CONTROL_STATE_ROOT",
                            Path.home() / "WongChoiData" / "WongChoiControl",
                        )
                    ) / "evidence",
                    summary={"archive_status": "archived", "archive_path": str(archive)},
                    artifacts=artifacts,
                )
        except Exception as exc:  # noqa: BLE001
            log.step("settlement_evidence", "failed", error=f"{type(exc).__name__}: {exc}")
            raise TemporaryFailure("settlement_evidence_failed") from exc
    log.step(
        "settlement_evidence",
        str(settlement.get("status") or "unknown"),
        settlement_id=settlement.get("settlement_id"),
        reason=settlement.get("reason"),
    )


def _roi_board_text(log: RunLog) -> str | None:
    try:
        import wongchoi_roi
        # K221：用明確悉尼日期，唔再跟主機時區。主機時區唔係悉尼（日期唔同）就出聲。
        today = now_sydney().date()
        host_today = datetime.now(timezone.utc).astimezone().date()
        if host_today != today:
            log.step("telegram_roi_board", "host_timezone_mismatch",
                     host_date=host_today.isoformat(), sydney_date=today.isoformat())
        return wongchoi_roi.render(updated="nba", today=today.isoformat())
    except Exception as exc:  # noqa: BLE001 — a reporting add-on must not fail postgame
        log.step("telegram_roi_board", "failed", error=f"{type(exc).__name__}: {exc}")
        return None


def _record_roi_board(target_date: str, log: RunLog) -> bool:
    """Write the dashboard's bet tracking into the unified ROI ledger; never blocks postgame.

    2026-11-05 (Kelvin): every Wong Choi reports ROI in one format on one board
    (``wongchoi_roi``), so the postgame review no longer carries its own
    「📊 落注追蹤」 block. The numbers are still the dashboard's own records
    (first verified 21:00 publication, $1 flat), so the board and the dashboard
    always agree. Research ROI files are still written.
    """
    try:
        reports = nba_combo_roi.write_reports(target_date, market_ledger.ledger_root())
        log.step("combo_roi", "ok", combos=reports["daily"]["total"]["combos"],
                 settled=reports["daily"]["total"]["settled"])
    except Exception as exc:  # noqa: BLE001 — research files must not fail postgame
        log.step("combo_roi", "failed", error=f"{type(exc).__name__}: {exc}")
    try:
        import wongchoi_roi
        from services.nba_tracking import export_tracking
        tracking = export_tracking(PROJECT_ROOT, cards_only=True, official_featured=True, settle_withdrawn=True)
        _require_featured_availability(tracking)
        log.step("bet_tracking", str(tracking.get("status")), records=len(tracking.get("records") or []))
        nba_combo_roi.require_board_coverage(tracking, target_date)
        entry = wongchoi_roi.record_days("nba", nba_combo_roi.tracking_days(tracking), day=target_date,
                                         since=tracking.get("inception_date"))
        # 大細盤精選 paper bets get their own board line; never mixed into the SGM line.
        featured = wongchoi_roi.record_days(
            "nba_featured", nba_combo_roi.tracking_days({"records": tracking.get("featured_records") or []}),
            day=target_date, since=FEATURED_START_DATE)
        return bool((entry.get("latest") or {}).get("bets") or (featured.get("latest") or {}).get("bets"))
    except Exception as exc:  # noqa: BLE001 — a reporting add-on must not fail postgame
        log.step("bet_tracking", "failed", error=f"{type(exc).__name__}: {exc}")
        return False


def _steady_stop_text(target_date: str, log: RunLog) -> str:
    """EXP-20261027-21 stop-loss on the dashboard's tracking records.

    Pauses formal steady bets once a pre-registered rule trips; never resumes
    by itself, and a failed check leaves the state unchanged.
    """
    try:
        from services.nba_tracking import export_tracking
        tracking = export_tracking(PROJECT_ROOT, cards_only=True)
        if tracking.get("status") != "valid":
            log.step("steady_stop", "skipped", reason=f"tracking_{tracking.get('status')}")
            return "🛡️ 穩膽停損：追蹤記錄未齊，今次冇檢查；狀態不變。"
        state, newly, metrics = steady_policy.check(tracking.get("records") or [], policy=steady_policy.C_POLICY)
        log.step("steady_stop", state["status"], newly_paused=newly, bets=metrics["bets"],
                 profit=metrics["profit"], roi_upper_ci=metrics["roi_upper_ci"])
        if newly:
            notify_once(
                f"nba_steady_paused:{state.get('paused_at')}",
                f"⛔ NBA 正式穩膽 C 已自動暫停（{steady_policy.C_PROTOCOL}）\n原因：{state.get('reason')}\n"
                f"之後正式組合 1 一律 NO BET；研究記錄照寫。唔會自動恢復。\n"
                f"恢復：python3 .agents/skills/nba/nba_steady_policy.py --resume --policy c --actor <名> --reason \"…\"",
            )
        if metrics["review"]:
            notify_once(
                f"nba_steady_review:{steady_policy.C_POLICY}:{state.get('since') or 'start'}",
                f"🔎 NBA 正式穩膽 C 需要審查（{steady_policy.C_PROTOCOL} S3）：{metrics['review']}。"
                "唔會自動暫停；模型可能高估命中率。",
            )
        status = f"⛔ 暫停（{state.get('reason')}）" if state["status"] == "paused" else "✅ 運行中"
        return (f"🛡️ 正式穩膽 {steady_policy.C_POLICY}：{metrics['bets']} 注中 {metrics['hits']}，"
                f"{metrics['profit']:+.2f}u；停損 {steady_policy.STOP_UNITS:g}u｜{status}")
    except Exception as exc:  # noqa: BLE001 — a monitoring add-on must not fail postgame
        log.step("steady_stop", "failed", error=f"{type(exc).__name__}: {exc}")
        return "🛡️ 穩膽停損：今次檢查失敗（已記錄）；狀態不變。"


def _reliability_text(target_date: str, log: RunLog) -> str:
    """Rolling calibration of the live probability; never blocks the postgame summary."""
    try:
        report = nba_reliability.build(target_date, market_ledger.ledger_root())
        nba_reliability.write(report, market_ledger.ledger_root())
        log.step("reliability", report["status"], settled=report["overall"]["n"])
        return "\n".join(nba_reliability.message_lines(report))
    except Exception as exc:  # noqa: BLE001 — monitoring add-on must not fail postgame
        log.step("reliability", "failed", error=f"{type(exc).__name__}: {exc}")
        return "📐 機率校準：今次計算失敗（已記錄），唔影響上面賽果摘要。"


def results_due(folder: Path, target_date: str, now: datetime, *, rows=None, attempts=None) -> list[str]:
    """First poll tip+150m, then every 15m; settled games never need another fetch."""
    rows = market_ledger.read_rows(market_ledger.ledger_root(), target_date) if rows is None else rows
    attempts = attempts or {}
    exclusions = market_ledger.no_prediction_exclusions(rows)
    wanted, settled = {}, set()
    for row in rows:
        tag = row.get("game_tag")
        if market_ledger._excluded(row, exclusions):
            continue
        if row.get("row_type") == "settlement" and row.get("outcome") in {"hit", "miss", "void"}:
            settled.add(market_ledger._leg_key(row))
        elif (row.get("row_type") in {"model_obs", "sgm_obs", "sgm_value_obs"}
              and row.get("snapshot_role") in {"production", "final_refresh"}
              and market_ledger._pre_tip(row)):
            legs = row.get("legs", []) if row["row_type"] in {"sgm_obs", "sgm_value_obs"} else [row]
            for leg in legs:
                wanted.setdefault(tag, set()).add(market_ledger._leg_key({**leg, "game_tag":tag, "target_date":target_date}))
    due = []
    for path in folder.glob("Sportsbet_Odds_*.json"):
        odds = _read_json(path, {})
        tag = path.stem.removeprefix("Sportsbet_Odds_")
        if not wanted.get(tag) or wanted[tag].issubset(settled):
            continue
        tip = market_ledger._aware(odds.get("event_start_time"))
        if tip is None or now < tip + timedelta(minutes=150):
            continue
        # Postponed/missing games stay unresolved; nightly review handles late recovery.
        if now > tip + timedelta(hours=8):
            continue
        previous = market_ledger._aware(attempts.get(tag+":"+market_ledger._iso(tip)))
        if previous and now < previous + timedelta(minutes=15):
            continue
        due.append(tag)
    return sorted(set(due))


def _closing_prices_step(target_date: str, log: RunLog) -> None:
    """After settlement, still under the shared job lock. Only fetch into private scratch."""
    try:
        import nba_closing_prices
        now = now_sydney()
        if now.date().isoformat() != target_date:
            return
        def fetch(day, tag, folder, timeout):
            return _run([sys.executable, str(CLAW_SPORTSBET), "--outdir", folder, "--date", day,
                         "--required-tag", tag], timeout=timeout)
        end = (now.astimezone(timezone.utc) + nba_closing_prices.WINDOW).astimezone(SYDNEY)
        for day in sorted({target_date, end.date().isoformat()}):
            nba_closing_prices.record(day, live_dir(day), NBA_ANALYSIS, log, clock=now_sydney, fetch=fetch)
    except Exception as exc:  # optional observation cannot change the settlement result
        try:
            log.step("closing_prices", "skipped", reason=f"{type(exc).__name__}: {exc}")
        except Exception:
            print(f"closing_prices: {type(exc).__name__}: {exc}", file=sys.stderr)


def run_results_refresh(target_date: str, log: RunLog) -> str:
    """Incremental verified Final results only; never archive or touch D1 bets."""
    folder = live_dir(target_date)
    if not is_live(folder) or latest_snapshot(folder) is None:
        return "dormant"
    if no_prediction.covers_date(folder):
        return "no_prediction"
    now = now_sydney()
    state_path = STATE_DIR / f"results_attempts_{target_date}.json"
    attempts = _read_json(state_path, {})
    due = results_due(folder, target_date, now, attempts=attempts)
    pending_path = STATE_DIR / f"dashboard_pending_{target_date}.json"
    if not due:
        if pending_path.exists():
            deploy = _deploy("NBA verified Final results update", folder)
            log.step("dashboard", deploy)
            if deploy in {"ok", "disabled"}:
                pending_path.unlink(missing_ok=True)
            return "updated" if deploy == "ok" else "disabled"
        return "not_due"
    for tag in due:
        odds = _read_json(folder / f"Sportsbet_Odds_{tag}.json", {})
        tip = market_ledger._aware(odds.get("event_start_time"))
        attempts[tag+":"+market_ledger._iso(tip)] = now.isoformat()
    _write_json(state_path, attempts)
    fetcher = NBA_SKILL / "nba_reflector" / "scripts" / "fetch_nba_results.py"
    us_date = (date.fromisoformat(target_date) - timedelta(days=1)).isoformat()
    result = _run([sys.executable, str(fetcher), "--date", us_date, "--sydney-date", target_date, "--dir", str(folder), "--games", ",".join(due)], timeout=600)
    if result.returncode != 0:
        raise TemporaryFailure("incremental_results_fetch_failed")
    results = market_ledger.results_brief_for(folder, target_date)
    if not results.is_file():
        raise TemporaryFailure("incremental_results_brief_missing")
    settled = market_ledger.settle(target_date, results, root=market_ledger.ledger_root())
    log.step("incremental_results", "ok", **settled)
    if settled.get("appended", 0):
        _write_json(pending_path, {"target_date": target_date})
    if pending_path.exists():
        deploy = _deploy("NBA verified Final results update", folder)
        log.step("dashboard", deploy)
        if deploy in {"ok", "disabled"}:
            pending_path.unlink(missing_ok=True)
        return "updated" if deploy == "ok" else "disabled"
    return "unchanged"


POST_REVIEW_SPORTS = PROJECT_ROOT / ".agents" / "skills" / "shared_wong_choi" / "post_review_sports.py"
FIELD_HEALTH_SPORTS = PROJECT_ROOT / ".agents" / "skills" / "shared_wong_choi" / "field_health_sports.py"


def _post_review(target_date: str, log: RunLog) -> None:
    """自動覆盤（自學循環 L1，2026-11-26）：`<WongChoiControl>/reviews/nba/<日>.json/.md`＋content 摘要（每日一次）。
    只描述唔改模型；失敗只記 step，唔影響覆盤／部署。"""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("WC_DISABLE_POST_REVIEW"):
        log.step("post_review", "skipped", reason="test_or_disabled")
        return
    try:   # 欄位健康（2026-11-26）：每日記錄所有輸入欄、捉「死咗／變常數／成批少咗」→ primary
        fh = subprocess.run([sys.executable, str(FIELD_HEALTH_SPORTS), "--domain", "nba", "--date", target_date,
                             "--telegram"], cwd=str(PROJECT_ROOT), capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=600)
        log.step("field_health", "ok" if fh.returncode == 0 else "failed",
                 detail=((fh.stdout or "") + (fh.stderr or "")).strip()[-300:])
    except Exception as exc:  # noqa: BLE001
        log.step("field_health", "failed", error=f"{type(exc).__name__}: {exc}")
    try:
        proc = subprocess.run([sys.executable, str(POST_REVIEW_SPORTS), "--domain", "nba", "--date", target_date,
                               "--telegram"], cwd=str(PROJECT_ROOT), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=900)
        log.step("post_review", "ok" if proc.returncode == 0 else "failed",
                 detail=((proc.stdout or "") + (proc.stderr or "")).strip()[-300:])
    except Exception as exc:  # noqa: BLE001 —— 覆盤報告唔可以令 postgame 失敗
        log.step("post_review", "failed", error=f"{type(exc).__name__}: {exc}")


def _retry_archived_reports(target_date: str, log: RunLog) -> None:
    """Only the existing full postgame runs can repair a verified archive."""
    steps = getattr(log, "payload", {}).get("steps", [])
    evidence = next((s for s in reversed(steps) if s.get("step") == "settlement_evidence"), {})
    ledger = next((s for s in reversed(steps) if s.get("step") == "market_ledger"
                   and s.get("action") == "settle"), {})
    if (evidence.get("status") not in {"created", "duplicate"} or ledger.get("status") != "ok"
            or not (ledger.get("detail") or {}).get("verdict_status")
            or os.environ.get("WC_DISABLE_POST_REVIEW")):
        return
    if os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("WONGCHOI_CONTROL_STATE_ROOT"):
        return
    import wongchoi_roi as board
    reports = board.ledger_path().parent / "reviews" / "nba"
    attempts = STATE_DIR / f"report_recovery_{target_date}.json"

    def missing():
        domains = board.load()["domains"]
        return ([ext for ext in ("json", "md") if not (reports / f"{target_date}.{ext}").is_file()]
                + [k for k in ("nba", "nba_featured") if ((domains.get(k) or {}).get("day") or "") < target_date])

    try:
        gaps = missing()
        if not gaps:
            return
        count = int(_read_json(attempts, {"count": 0} if not attempts.exists() else {})["count"])
        if not 0 <= count < 2:
            log.step("report_recovery", "failed", reason="retry_limit", missing=gaps)
            return
        _write_json(attempts, {"count": count + 1, "missing": gaps})
        proc = subprocess.run([sys.executable, str(POST_REVIEW_SPORTS), "--domain", "nba", "--date",
                               target_date, "--recover-nba"], cwd=str(PROJECT_ROOT), capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=900)
        remaining = missing()
        if proc.returncode or remaining:
            log.step("report_recovery", "failed", attempt=count + 1, missing=remaining,
                     detail=(proc.stderr or "").strip()[-250:])
            return
        if os.environ.get("WC_DISABLE_POST_SUCCESS_DEPLOY", "").strip().lower() not in {"1", "true", "yes", "on"}:
            _write_json(STATE_DIR / f"dashboard_pending_{target_date}.json", {"target_date": target_date})
        log.step("report_recovery", "ok", attempt=count + 1, restored=gaps)
    except Exception as exc:  # A failed repair must not block ordinary deployment.
        log.step("report_recovery", "failed", error=f"{type(exc).__name__}: {exc}")


def run_postgame(target_date: str, log: RunLog) -> str:
    folder = live_dir(target_date)
    if not is_live(folder):
        archives = archived_dirs(target_date)
        if archives:
            if len(archives) == 1:
                written_off = no_prediction.scope(archives[0])
                if no_prediction.covers_date(archives[0]):
                    log.step("settlement_evidence", "skipped", reason="no_prediction")
                    _record_no_prediction_ledger(written_off, target_date, log)
                else:
                    _record_settlement_evidence(archives[0], target_date, log)
                    _record_no_prediction_ledger(written_off, target_date, log)
                    _settle_postgame(archives[0], target_date, log)
                    _retry_archived_reports(target_date, log)
                    _forward_tracker(log)
            else:
                log.step("settlement_evidence", "blocked", reason="ambiguous_archive_paths")
            pending_path = STATE_DIR / f"dashboard_pending_{target_date}.json"
            if pending_path.exists() and len(archives) == 1:
                deploy = _deploy("NBA Wong Choi scheduled postgame", archives[0])
                log.step("dashboard", deploy)
                if deploy in {"ok", "disabled"}:
                    pending_path.unlink(missing_ok=True)
            log.step("postgame", "already_archived")
            return "already_archived"
        log.step("postgame", "dormant", reason="no_live_analysis")
        return "dormant"

    written_off = no_prediction.scope(folder)
    date_written_off = no_prediction.covers_date(folder)
    if latest_snapshot(folder) is None:
        # Pregame creates the directory before odds discovery. A failed first
        # extraction can leave it empty; there is no prediction to review.
        # Keep the guard for partial analyses and lost snapshots.
        if not any(folder.iterdir()):
            log.step("postgame", "dormant", reason="no_prediction_artifacts")
            return "dormant"
        if not date_written_off:
            raise TemporaryFailure("live_analysis_has_no_prediction_snapshot")
        # Explicitly written off (mark-no-prediction): archive results only.
        log.step("prediction_snapshot", "no_prediction", **written_off.summary())
    result = _run([sys.executable, str(REVIEW_ARCHIVE), "--date", target_date], timeout=3600)
    summary = _last_json_line(result.stdout) or {}
    status = str(summary.get("status") or "unknown")
    log.step(
        "reflector_archive",
        "ok" if result.returncode == 0 else "failed",
        exit_code=result.returncode,
        result=status,
        detail=summary,
        stderr_tail=result.stderr[-2000:],
    )
    if result.returncode != 0:
        raise TemporaryFailure(f"postgame_exit_{result.returncode}")
    if status == "archive_skipped":
        raise TemporaryFailure(str(summary.get("message") or "results_not_ready"))
    if status != "archived":
        return status

    pending_path = STATE_DIR / f"dashboard_pending_{target_date}.json"
    if os.environ.get("WC_DISABLE_POST_SUCCESS_DEPLOY", "").strip().lower() not in {"1", "true", "yes", "on"}:
        _write_json(pending_path, {"target_date": target_date})
    else:
        pending_path.unlink(missing_ok=True)
    archive = Path(str(summary.get("archive_path") or ""))
    if date_written_off:
        log.step("settlement_evidence", "skipped", reason="no_prediction")
        _record_no_prediction_ledger(written_off, target_date, log)
    else:
        _record_settlement_evidence(archive, target_date, log)
        _record_no_prediction_ledger(written_off, target_date, log)
        _settle_postgame(archive if archive.is_dir() else folder, target_date, log)
        _forward_tracker(log)
        _post_review(target_date, log)
    board_has_bets = False
    if not date_written_off and archive.is_dir():
        board_has_bets = _record_roi_board(target_date, log)
    deploy_target = archive if archive.is_dir() else folder
    try:
        deploy = _deploy("NBA Wong Choi scheduled postgame", deploy_target)
    except Exception as exc:  # Deployment must not block stop-loss or postgame reporting.
        deploy = "failed"
        log.step("dashboard", deploy, error=f"{type(exc).__name__}: {exc}")
    else:
        log.step("dashboard", deploy)
    if deploy in {"ok", "disabled"}:
        pending_path.unlink(missing_ok=True)
    operational_text = f"✅ NBA Wong Choi {target_date} 覆盤完成並已歸檔\nDashboard：{deploy}"
    if date_written_off:
        operational_text = (
            f"✅ NBA Wong Choi {target_date} 已歸檔（no_prediction：冇 prediction snapshot，"
            f"只存賽果，唔計表現）\n原因：{written_off.summary().get('reason')}\nDashboard：{deploy}"
        )
    operational = notify_once(
        f"postgame-ops:{target_date}",
        operational_text,
        audience="primary",
    )
    log.step("telegram_operational", str(operational.get("status") or "unknown"))
    if date_written_off:
        log.step("telegram_performance", "skipped", reason="no_prediction")
    elif archive.is_dir():
        try:
            # Track-only SGM: its summary is not built, so a blocked SGM summary cannot hold back 精選.
            performance_message = postgame_message(target_date, archive) if SGM_TELEGRAM else ""
            # The stop-loss check runs either way (it can pause the policy); its line is SGM-only.
            steady_text = _steady_stop_text(target_date, log)
            featured_text = _featured_postgame_text(target_date, log)
            # Always refresh reliability_latest.json; only its Telegram line is SGM-only.  It used to be
            # computed inside `if SGM_TELEGRAM`, so the file froze at 2026-11-16 when SGM went track-only.
            reliability_text = _reliability_text(target_date, log)
            if SGM_TELEGRAM:
                performance_message += "\n\n" + steady_text
                if featured_text:
                    performance_message += "\n\n" + featured_text
                performance_message += "\n\n" + reliability_text
            else:
                performance_message = featured_text
        except ValueError as exc:
            warning = notify_once(
                f"postgame-performance-blocked:{target_date}",
                f"⚠️ NBA Wong Choi {target_date} 賽後摘要已攔截\n{exc}",
                audience="primary",
            )
            log.step(
                "telegram_performance",
                "blocked",
                reason=str(exc),
                notify_status=warning.get("status"),
            )
        else:
            performance = notify_once(
                f"postgame-performance:{target_date}",
                performance_message,
                audience="content",
            ) if performance_message else {"status": "skipped_unverified"}
            log.step("telegram_performance", str(performance.get("status") or "unknown"))
            board_text = _roi_board_text(log) if board_has_bets else None
            if board_text:
                board = notify_once(f"roi-board:{target_date}", board_text, audience="content")
                log.step("telegram_roi_board", str(board.get("status") or "unknown"))
    else:
        log.step("telegram_performance", "skipped", reason="archive_path_unavailable")
    return "archived"


CATCH_UP_DAYS = 7


def _catch_up_outputs(day: str) -> dict[str, str]:
    """Content fingerprints of settlement inputs shown on the dashboard."""
    root = market_ledger.ledger_root()
    paths = [root / 'ledger' / f'{day}.jsonl',
             NBA_ANALYSIS / 'research' / 'featured_shadow' / f'{day}.results.json']
    paths.extend((NBA_ANALYSIS / 'forward').glob('*.jsonl'))
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.is_file()}


def catch_up_postgame(target_date: str, log: RunLog) -> list[str]:
    """Re-run postgame for earlier days that kept a prediction but were never archived.

    A day is only reviewed by its own 18:30 / 21:30 runs. On 2026-10-29 both
    failed (results fetch, stats.nba.com blocked) and nothing ever came back to
    it: nine tracked cards stayed pending. Days without a prediction snapshot
    are left to mark-no-prediction; a failure here is logged, never raised.
    """
    done = []
    today = date.fromisoformat(target_date)
    # Archived days may still have a failed deployment. Keep retrying across days.
    for pending in sorted(STATE_DIR.glob("dashboard_pending_*.json")):
        try:
            day = pending.stem.removeprefix("dashboard_pending_")
            age = (today - date.fromisoformat(day)).days
        except ValueError:
            continue
        if age < 1:
            continue
        if age > 7:
            notice = notify_once(f"dashboard-pending-expired:{day}",
                                 f"⚠️ NBA {day} Dashboard 部署超過 7 日仍未完成，停止重試")
            if notice.get("ok"):
                pending.unlink(missing_ok=True)
            log.step("dashboard_pending_expired", "failed", date=day)
            continue
        archives = archived_dirs(day)
        if len(archives) != 1:
            continue
        try:
            deploy = _deploy("NBA Wong Choi pending postgame", archives[0])
            log.step("dashboard_pending", deploy, date=day)
            if deploy == "ok":
                pending.unlink(missing_ok=True)
        except (TemporaryFailure, RuntimeError) as exc:
            log.step("dashboard_pending", "failed", date=day, error=str(exc))
    log._catch_up_defer_evaluation = True
    log._catch_up_evaluation_needed = False
    for back in range(CATCH_UP_DAYS, 0, -1):
        day = (today - timedelta(days=back)).isoformat()
        folder = live_dir(day)
        archives = archived_dirs(day)
        if len(archives) == 1:
            try:
                if not no_prediction.covers_date(archives[0]):
                    results = market_ledger.results_brief_for(archives[0], day)
                    if results.is_file():
                        # Retry shadows even when the ledger already settled before a crash.
                        before = _catch_up_outputs(day)
                        pending_path = STATE_DIR / f"dashboard_pending_{day}.json"
                        already_pending = pending_path.exists()
                        if not already_pending:
                            _write_json(pending_path, {"target_date": day})
                        _settle_postgame(archives[0], day, log)
                        if not already_pending and _catch_up_outputs(day) == before:
                            pending_path.unlink(missing_ok=True)
            except Exception as exc:  # A stale archive must not block today's postgame.
                log.step("archived_ledger_retry", "failed", date=day, error=str(exc))
        if not is_live(folder) or latest_snapshot(folder) is None:
            continue
        try:
            status = run_postgame(day, log)
        except Exception as exc:  # Catch-up failures must not block today.
            log.step("postgame_catch_up", "failed", date=day, error=str(exc))
            continue
        log.step("postgame_catch_up", status, date=day)
        done.append(day)
    log._catch_up_defer_evaluation = False
    if log._catch_up_evaluation_needed:
        try:
            root = market_ledger.ledger_root()
            market_ledger.write_evaluation(market_ledger.evaluate(root=root), root=root)
        except Exception as exc:
            log.step("market_ledger", "failed", action="catch_up_evaluate", error=f"{type(exc).__name__}: {exc}")
    return done


def health_payload(target_date: str) -> tuple[dict[str, Any], int]:
    schedule_tags, reachable = load_espn_schedule(target_date)
    season_context = classify_nba_season(target_date)
    payload: dict[str, Any] = {
        "target_date": target_date,
        "schedule_reachable": reachable,
        "scheduled_games": len(schedule_tags),
        "season_context": season_context,
        "live_dir": str(live_dir(target_date)),
        "archive_root": str(NBA_ANALYSIS),
    }
    archives = archived_dirs(target_date)
    if len(archives) <= 1:
        evidence = archives[0] if archives else live_dir(target_date)
        warnings = market_ledger.missing_results_evidence(evidence, target_date)
        # Optional Sportsbet tabs degrade coverage but must not trigger retries.
        for path in sorted(evidence.glob("Sportsbet_Odds_*.json")):
            odds = _read_json(path, {})
            capture = odds.get("two_way_capture") if isinstance(odds, dict) else None
            status = capture.get("group_api") if isinstance(capture, dict) else None
            if status in ("failed", "partial", "no_tabs"):
                tag = path.stem.removeprefix("Sportsbet_Odds_")
                warnings.append(f"sportsbet_group_api:{tag}:{status}")
        payload["warnings"] = warnings
    if not reachable:
        payload["status"] = "degraded"
        payload["reason"] = "schedule_unavailable"
        return payload, TEMPORARY_FAILURE
    if not schedule_tags:
        payload["status"] = "dormant"
        payload["reason"] = "no_nba_games"
        return payload, 0
    folder = live_dir(target_date)
    if archived_dirs(target_date):
        payload["status"] = "archived"
        return payload, 0
    snapshot = latest_snapshot(folder)
    payload["snapshot"] = str(snapshot) if snapshot else None
    written_off = no_prediction.scope(folder)
    if written_off.marked:
        payload["no_prediction"] = written_off.summary()
    if snapshot is None and no_prediction.covers_date(folder):
        payload["status"] = "no_prediction"
        payload["reason"] = "marked_no_prediction:" + str(written_off.summary().get("reason"))
        return payload, 0
    if snapshot and snapshot_is_partial(snapshot):
        blocked = snapshot_manifest(snapshot).get("blocked_game_tags") or []
        if written_off.covers(blocked):
            payload["status"] = "ok"
            payload["reason"] = "blocked_games_marked_no_prediction:" + ",".join(blocked)
            return payload, 0
        payload["status"] = "partial_prediction"
        payload["reason"] = "blocked_games:" + ",".join(blocked)
        return payload, 1
    payload["status"] = "ok" if snapshot else "missing_prediction"
    return payload, 0 if snapshot else 1


def mark_no_prediction(
    target_date: str,
    *,
    reason: str,
    marked_by: str,
    game_tags: list[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Write off a date (or games) as no_prediction; never creates a snapshot.

    Writes ``_no_prediction.json`` in the date folder (live, or the single
    archive copy) and the matching market-ledger exclusion row(s).
    """
    folder = live_dir(target_date)
    if not is_live(folder):
        archives = archived_dirs(target_date)
        if len(archives) != 1:
            raise no_prediction.NoPredictionError(
                "analysis_folder_missing" if not archives else "ambiguous_archive_paths"
            )
        folder = archives[0]
    commit = _run(["git", "rev-parse", "HEAD"], timeout=30)
    result = no_prediction.mark(
        folder,
        target_date,
        reason=reason,
        marked_by=marked_by,
        now=now or now_sydney(),
        game_tags=[canonical_game_tag(tag) for tag in game_tags or []],
        model_commit=commit.stdout.strip() if commit.returncode == 0 else "unknown",
    )
    written_off = no_prediction.scope(folder)
    summary = written_off.summary()
    try:
        appended = market_ledger.record_no_prediction(
            target_date,
            game_tags=None if written_off.whole_date else sorted(written_off.game_tags),
            reason=str(summary.get("reason") or ""),
            marked_by=str(summary.get("marked_by") or ""),
            marked_at=str(summary.get("marked_at") or ""),
        )
    except market_ledger.LedgerIsolationError as exc:
        result["market_ledger"] = {"status": "skipped", "reason": str(exc)}
    else:
        result["market_ledger"] = {"status": "ok", "appended": appended}
    result["folder"] = str(folder)
    return result


def run_startup(log: RunLog) -> str:
    now = now_sydney()
    today = now.date()
    yesterday = (today - timedelta(days=1)).isoformat()
    if is_live(live_dir(yesterday)):
        try:
            run_postgame(yesterday, log)
        except TemporaryFailure as exc:
            log.payload["warnings"].append(f"startup postgame: {exc}")
            notify_once(
                f"startup-postgame-failure:{yesterday}:{exc}",
                f"⚠️ NBA Wong Choi startup 未能完成 {yesterday} 覆盤\n{exc}",
                audience="primary",
            )
    target = pregame_target(now).isoformat()
    return run_pregame(
        target,
        log,
        freshness_role=nba_pregame_role(now),
        at=now,
        schedule_events=load_espn_events(target),
    )


# 19:00 warmup 撞正 15 分鐘 postgame 揸住鎖就即刻 skipped_locked（11-22、11-23、11-26）。
# 淨係 warmup 有界等待；production／final_refresh／postgame 照舊一撞就跳，唔會被拖慢。
WARMUP_LOCK_WAIT_SECONDS = 600
WARMUP_LOCK_POLL_SECONDS = 15


def lock_wait_seconds(mode: str, freshness_role: str) -> float:
    """只有明寫 `--freshness-role warmup` 嘅 pregame（19:00 plist）先等。"""
    return WARMUP_LOCK_WAIT_SECONDS if mode == "pregame" and freshness_role == "warmup" else 0


def main() -> int:
    process_started = _time.monotonic()
    parser = argparse.ArgumentParser(description="NBA Wong Choi daily automation")
    parser.add_argument(
        "--mode",
        choices=("pregame", "postgame", "health", "startup", "mark-no-prediction"),
        required=True,
    )
    parser.add_argument("--incremental-results", action="store_true", help="Postgame: poll only due games (tip+150m, 15m retry); keep evening archive runs")
    parser.add_argument("--date", help="Override target Australia/Sydney date (YYYY-MM-DD)")
    parser.add_argument("--reason", help="mark-no-prediction: why this date/game has no prediction")
    parser.add_argument("--by", dest="marked_by", help="mark-no-prediction: who decided (e.g. Kelvin)")
    parser.add_argument(
        "--game",
        action="append",
        default=[],
        help="mark-no-prediction: limit to one game tag (repeatable); omit for the whole date",
    )
    parser.add_argument(
        "--freshness-role",
        choices=("auto", "warmup", "production", "final_refresh"),
        default="auto",
        help="Pregame snapshot role; auto derives it from the Sydney run time.",
    )
    parser.add_argument("--warmup-retry-deadline", action="store_true")
    args = parser.parse_args()
    if args.warmup_retry_deadline and (args.mode != "pregame" or args.freshness_role != "warmup" or not args.date):
        parser.error("warmup retry deadline requires dated pregame warmup")
    if args.mode == "mark-no-prediction" and not (args.date and args.reason and args.marked_by):
        parser.error("--mode mark-no-prediction requires --date, --reason and --by")

    now = now_sydney()
    if args.date:
        target_date = datetime.strptime(args.date, "%Y-%m-%d").date().isoformat()
    elif args.mode == "pregame":
        target_date = pregame_target(now).isoformat()
    else:
        target_date = now.date().isoformat()

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = STATE_DIR / "nba_daily_schedule.lock"
    wait = lock_wait_seconds(args.mode, args.freshness_role)
    with lease(LockSpec(lock_path, wait, every(WARMUP_LOCK_POLL_SECONDS))) as waited:
        if waited is None:
            holder = read_holder(lock_path)     # 只作診斷：最後一個寫低名嘅 run，唔靠佢解鎖
            print(json.dumps({"status": "skipped_locked", "mode": args.mode, "target_date": target_date,
                              **({"waited_seconds": wait} if wait else {}),
                              **({"last_holder": holder} if holder else {})}))
            return 0 if args.mode != "mark-no-prediction" else TEMPORARY_FAILURE
        write_holder(lock_path, mode=args.mode)
        if wait:
            now = now_sydney()  # 可能等咗幾分鐘；新鮮度用真正開工嗰刻

        if args.warmup_retry_deadline and now_sydney() > datetime.combine(
            date.fromisoformat(target_date) - timedelta(days=1), time(20, 40), tzinfo=SYDNEY
        ):
            print(json.dumps({"status": "warmup_retry_cutoff", "reason": "過咗截止", "target_date": target_date}, ensure_ascii=False))
            return 0

        if args.mode == "mark-no-prediction":
            # A manual audit action: no RunLog/Telegram, the marker is the record.
            try:
                result = mark_no_prediction(
                    target_date,
                    reason=args.reason,
                    marked_by=args.marked_by,
                    game_tags=args.game,
                )
            except no_prediction.NoPredictionError as exc:
                print(json.dumps({"status": "refused", "error": str(exc), "target_date": target_date},
                                 ensure_ascii=False))
                return 1
            print(json.dumps({**result, "target_date": target_date}, ensure_ascii=False, sort_keys=True))
            return 0

        log = RunLog(args.mode, target_date)
        log._postgame_started = process_started
        try:
            if args.mode == "pregame":
                # ESPN injuries/depth charts exist only as "today"; one capture a
                # day (research input, never read by the live pipeline).
                import nba_espn_snapshots
                snap = nba_espn_snapshots.take_daily()
                log.step("espn_daily_snapshot", snap.pop("status"), **snap)
                role = (
                    nba_pregame_role(now)
                    if args.freshness_role == "auto"
                    else FreshnessRole(args.freshness_role)
                )
                status = run_pregame(
                    target_date,
                    log,
                    freshness_role=role,
                    at=now,
                    schedule_events=load_espn_events(target_date),
                )
                _betting_run_done[:] = [role is not FreshnessRole.WARMUP and status == "complete"]
                _combo_day[:] = [target_date] if role is FreshnessRole.PRODUCTION and status == "complete" else []
            elif args.mode == "postgame":
                try:
                    if args.incremental_results and (now.hour, now.minute // 15) not in {(18, 2), (21, 2)}:
                        status = run_results_refresh(target_date, log)
                    else:
                        catch_up_postgame(target_date, log)
                        status = run_postgame(target_date, log)
                finally:  # 收市價過咗就冇：結算失敗都照抓，失敗狀態照舊拋出
                    if args.incremental_results:
                        _closing_prices_step(target_date, log)
            elif args.mode == "startup":
                status = run_startup(log)
            else:
                health, code = health_payload(target_date)
                health_detail = {key: value for key, value in health.items() if key != "status"}
                log.step("health", health["status"], **health_detail)
                if code != 0:
                    telegram = notify_once(
                        f"health:{target_date}:{health['status']}",
                        (
                            f"⚠️ NBA Wong Choi health 異常｜{target_date}\n"
                            f"狀態：{health['status']}\n"
                            f"原因：{health.get('reason') or 'missing prediction snapshot'}"
                        ),
                        audience="primary",
                    )
                    log.step("telegram_health", str(telegram.get("status") or "unknown"))
                log.finish(health["status"], health=health)
                print(json.dumps(health, ensure_ascii=False, sort_keys=True))
                return code
            log.finish(status)
            print(json.dumps({"status": status, "mode": args.mode, "target_date": target_date}))
            return 0
        except PlayerMarketsWaiting as exc:
            log.step(exc.step, "waiting", games=exc.games)
            log.finish("partial", reason=exc.reason, waiting_games=exc.games)
            notify_once(
                f"{exc.notification_key}:{target_date}",
                (
                    f"⏳ NBA Wong Choi {exc.title}｜{target_date}\n"
                    f"賽事：{', '.join(exc.games)}\n"
                    f"{exc.source_note}\n"
                    "完整分析同 prediction snapshot 尚未完成。"
                ),
                audience="primary",
            )
            print(json.dumps({
                "status": "partial",
                "reason": exc.reason,
                "waiting_games": exc.games,
                "target_date": target_date,
            }))
            return TEMPORARY_FAILURE
        except TemporaryFailure as exc:
            message = str(exc)
            log.payload["errors"].append(message)
            log.finish("temporary_failure")
            notify_once(
                f"failure:{args.mode}:{target_date}:{message}",
                f"⚠️ NBA Wong Choi {args.mode} 暫時失敗｜{target_date}\n{message}",
                audience="primary",
            )
            print(json.dumps({"status": "temporary_failure", "error": message, "target_date": target_date}))
            return TEMPORARY_FAILURE
        except Exception as exc:  # keep a durable run log before launchd retries
            message = f"{type(exc).__name__}: {exc}"
            log.payload["errors"].append(message)
            log.finish("failed")
            notify_once(
                f"failure:{args.mode}:{target_date}:{message}",
                f"❌ NBA Wong Choi {args.mode} 失敗｜{target_date}\n{message}",
                audience="primary",
            )
            print(json.dumps({"status": "failed", "error": message, "target_date": target_date}))
            return 1


_betting_run_done: list[bool] = []   # main() 今次真係行完一個正式／刷新班先係 [True]；撞鎖、重試、停賽日都唔係
_combo_day: list[str] = []   # 只有 21:00 production 班完成先填日子（合併盤純記錄用）
COMBO_PRICES = HERE / "nba_combo_prices.py"


def record_combo_prices_after_run(target_date: str, timeout: float = 90) -> None:
    """正式工作全部完咗先用獨立子程序記一次 PRA／PR／PA／RA；任何失敗只警告，唔改狀態同退出碼。"""
    try:
        market_ledger.ledger_root()  # 測試冇隔離帳本根就拋，唔會開子程序
        result = subprocess.run([sys.executable, str(COMBO_PRICES), "--date", target_date],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        print((result.stdout or "")[-1500:], (result.stderr or "")[-500:], file=sys.stderr)
        if result.returncode != 0:
            print(f"⚠️ NBA 合併盤純記錄退出碼 {result.returncode}（唔影響正式 run）", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - record-only, never affects the run
        print(f"⚠️ NBA 合併盤純記錄失敗（唔影響正式 run）: {type(exc).__name__}: {exc}", file=sys.stderr)


def run_and_keep_injury_news() -> int:
    """main() 完咗、放咗鎖之後先留低傷停新聞文字（研究用，I553）；結果唔影響個班嘅退出碼。"""
    _betting_run_done.clear()
    _combo_day.clear()
    code = main()
    if _betting_run_done == [True]:
        import nba_espn_snapshots
        print("espn_injury_news", nba_espn_snapshots.take_injury_news(), file=sys.stderr)
    for day in list(_combo_day) if code == 0 else []:
        record_combo_prices_after_run(day)
    return code


if __name__ == "__main__":
    raise SystemExit(run_and_keep_injury_news())
