#!/usr/bin/env python3
"""排程 job 輸出新鮮度（系統升級第 4 項，2026-11-25）：健康檢查睇「應該有嘅輸出出咗未」，唔係淨係睇退出碼。

點解：launchd 只記最後一次退出碼。舊嘅 75（EX_TEMPFAIL）／1 喺之後自癒咗都照嗌，人就學識咗唔睇警號；
相反一個 job 靜靜冇再寫輸出（退出碼 0、或者根本冇再跑）就冇人知。

規則（`健康.sh`「自動化排程」用）：
  * 有登記嘅 job：輸出過期 → ❌；退出碼非 0 而無崩潰時間證明恢復 → ⚠️。
  * 冇登記（冇可靠每次都寫嘅檔，例如 hkjc live、開機 job）→ 照舊睇退出碼。
  * 從未寫過輸出、而 plist 裝咗未夠最大年齡 → ✅「新裝、未到第一次排程」（2026-11-26：astra-audit
    11-25 裝、每週一先跑，被報 ❌）。一有輸出、或者 plist 舊過最大年齡，就照舊判。
  * 網球夜班唔經 control plane，log 又同其他班共用 → 優先睇佢自己嘅狀態檔；狀態檔舊過 log 最後一次夜班就唔信，改睇 log。
    寫住 running 但行程已死或者跑得太耐 = interrupted，當失敗。
  * 最新 manifest 係 blocked、而 run 自己報 skipped_locked（或 HKJC 嘅 scheduler_locked＋有效計數、連續 <5 次）→ ⚠️「撞鎖跳過」（下一轉會做返）；
    其他 failed／partial／blocked 照舊 ❌。
對照表由逐個 plist 追到 Python 入口查出嚟（2026-11-25），每項嘅最大年齡 = 排程最長間隔＋run 時間＋餘量。

    python3 job_freshness.py            # 印表
    python3 job_freshness.py --json
"""
from __future__ import annotations

import argparse
import ast
import glob
import json
import os
import plistlib
import re
import subprocess
import sys
from collections import Counter
from functools import lru_cache
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo
from xml.parsers.expat import ExpatError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "shared_wong_choi"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wongchoi_paths import HK_RACING
from hypothesis_judge import control_root
from runtime_launchd import paused_launchd_labels
from control_plane import Domain, FIXED_MODE_SLOTS, NBA_FINAL_REFRESH_SLOTS, NBA_ROLE_SLOTS
from wongchoi_paths import AU_RACING

HOME = Path.home()
PLIST_DIR = HOME / "Library" / "LaunchAgents"
CP = control_root() / "runs"
SCHED = Path(os.environ.get("WC_SCHEDULER_ROOT", "/Users/imac/wongchoi-scheduler"))
AUD = SCHED / ".agents/skills/au_racing/au_daily_auto"
HKD = SCHED / ".agents/skills/hkjc_racing/hkjc_daily_auto"
NBD = SCHED / ".agents/skills/nba/nba_daily_auto"
CWS = SCHED / ".agents/skills/central_wong_choi/scripts"
TLOG = Path("/Users/imac/Antigravity-repo/tennis-wong-choi/data/logs")

def _slot_glob(domain: str, mode: str, slot: str) -> str:
    return f"{CP}/{domain}/*/{mode}/{quote(slot, safe='')}/attempt-*.json"


def _midday_slot(plist_dir: Path | None = None) -> str | None:
    # The runner's explicit slot is the identity of its control-plane output.
    try:
        with (Path(plist_dir or PLIST_DIR) / "com.antigravity.au-wong-choi.midday.plist").open("rb") as f:
            args = plistlib.load(f)["ProgramArguments"]
        if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
            return None
        for flag in ("--slot", "--scheduled-slot"):
            if flag in args:
                slot = args[args.index(flag) + 1]
                if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", slot):
                    return slot
                return None
    except (OSError, ValueError, KeyError, IndexError, TypeError, ExpatError):
        pass
    return None


# label（去咗 com.antigravity.）→ (glob 列表（任何一個新就算）, 最大年齡（鐘）)
REGISTRY: dict[str, tuple[list[str], float]] = {
    "hkjc-wong-choi.benter-stage2": ([str(HK_RACING / "HKJC_Benter_Stage2.jsonl")], 336),
    "au-wong-choi.morning": ([_slot_glob("au", "morning", FIXED_MODE_SLOTS[(Domain.AU, "morning")])], 28),
    "au-wong-choi.midday": ([_slot_glob("au", "morning", _midday_slot() or "__unknown_midday_slot__")], 28),
    "au-wong-choi.evening-analyse": ([_slot_glob("au", "evening-analyse", FIXED_MODE_SLOTS[(Domain.AU, "evening-analyse")])], 30),
    "au-wong-choi.evening": ([_slot_glob("au", "evening", FIXED_MODE_SLOTS[(Domain.AU, "evening")])], 30),
    "au-wong-choi.benter-stage2": ([f"{AU_RACING}/AU_Benter_Stage2_Status.jsonl"], 72),
    "au-wong-choi.exotic-shadow": ([f"{AU_RACING}/* Race *-*/AU_Exotic_Shadow.json", f"{AU_RACING}/Archive/* Race *-*/AU_Exotic_Shadow.json"], 72),
    "au-wong-choi.healthcheck": ([f"{AUD}/logs/healthcheck.out"], 18),
    "au-wong-choi.mobile-sectionals": ([f"{AUD}/work/au-mobile-sectionals-fetch.json"], 28),
    "au-wong-choi.betfair-snapshot": ([f"{AUD}/logs/betfair-snapshot.out"], 0.5),
    "au-wong-choi.betfair-settle": ([f"{AUD}/work/au-betfair-log-status.json"], 28),
    "au-wong-choi.bot": ([f"{AUD}/logs/bot.out"], 0.5),
    "hkjc-wong-choi.watch": ([f"{CP}/hkjc/*/watch/*/attempt-*.json"], 15),
    "hkjc-wong-choi.prerace": ([f"{CP}/hkjc/*/prerace/*/attempt-*.json"], 13),
    "hkjc-wong-choi.lineup": ([f"{CP}/hkjc/*/lineup/*/attempt-*.json"], 15),
    "hkjc-wong-choi.recovery": ([f"{CP}/hkjc/*/recovery/*/attempt-*.json"], 1.5),
    "hkjc-wong-choi.postrace": ([f"{CP}/hkjc/*/postrace/*/attempt-*.json"], 28),
    "hkjc-wong-choi.intraday": ([f"{HKD}/logs/launchd-intraday.log", f"{HKD}/logs/hkjc_daily_schedule.log"], 1),
    "hkjc-wong-choi.weekly": ([f"{HKD}/logs/launchd-weekly.log"], 172),
    "nba-wong-choi.final-refresh": ([_slot_glob("nba", "pregame", slot) for slot in NBA_FINAL_REFRESH_SLOTS], 20),
    "nba-wong-choi.warmup": ([_slot_glob("nba", "pregame", NBA_ROLE_SLOTS["warmup"])], 28),
    "nba-wong-choi.warmup-retry": ([f"{NBD}/logs/launchd-warmup-retry.log"], 28),
    "nba-wong-choi.production": ([_slot_glob("nba", "pregame", NBA_ROLE_SLOTS["production"]), f"{NBD}/logs/launchd-production.log"], 28),
    "nba-wong-choi.bet-return": ([f"{NBD}/logs/run-*-bet-return.json"], 28),
    "nba-wong-choi.health": ([f"{CP}/nba/*/health/*/attempt-*.json"], 28),
    "nba-wong-choi.postgame": ([f"{CP}/nba/*/postgame/*/attempt-*.json"], 1),
    "tennis-wong-choi.betfair": ([f"{TLOG}/tennis_betfair_tick.log"], 1),
    "tennis-wong-choi.settle": ([f"{TLOG}/tennis_settle_tick.log"], 2),
    "tennis-wong-choi.preclose": ([f"{TLOG}/tennis_preclose_refresh.log"], 1.5),
    # 所有 slot：復原 run 寫喺其他 slot，最新一個 attempt 先反映到復原咗未（取代舊 Tennis 復原特例）
    "tennis-wong-choi.card": ([f"{CP}/tennis/*/card/*/attempt-*.json"], 28),
    "tennis-wong-choi.daily": ([f"{CP}/tennis/*/daily/*/attempt-*.json"], 28),
    "tennis-wong-choi.night": ([f"{TLOG}/tennis_night_status.json", f"{TLOG}/tennis_daily_schedule.log"], 26),
    "tennis-wong-choi.recovery": ([f"{TLOG}/tennis_card_recovery_state.json"], 26),
    "central-wong-choi.durability": ([f"{CWS}/logs/central-durability.out"], 28),
    "central-wong-choi.research-review": ([f"{CP}/central/*/research-review/*.json"], 28),
    "central-wong-choi.roi-summary": ([f"{CWS}/logs/roi-summary.out"], 28),
    "wongchoi.health": ([f"{AUD}/logs/health.out"], 172),
    # 每週一次；latest.json 每次都寫（succeeded／no_changes／skipped_quota／failed）
    # 每日一次；latest.json 每次探測都寫（全部正常都寫）
    "central-wong-choi.model-probe": ([f"{CP.parent}/model_probe/latest.json"], 28),
    # 每 30 分鐘；冇工即走；跑緊長工每 10 分鐘寫心跳
    "central-wong-choi.colab-queue": ([f"{control_root()}/colab_queue/latest.json"], 2),
    "central-wong-choi.astra-audit": ([f"{CP.parent}/astra_audit/latest.json"], 172),
    # 每週 AI 覆盤總結（2026-11-26）：review_ai.py weekly 寫 reviews/weekly/<日>.json
    "central-wong-choi.snapshot-observer": ([f"{control_root()}/learning/snapshot_observer_status.json"], 2),
    "central-wong-choi.quarterly-screen": ([f"{control_root()}/learning/screens/*/manifest.json"], 2400),
    "central-wong-choi.quarterly-seal": ([f"{control_root()}/learning/seal_runs/*/manifest.json"], 2400),
    "central-wong-choi.review-weekly": ([f"{CP.parent}/reviews/weekly/*.json"], 172),
    # 每週健康巡查（2026-11-26）：health_sweep.py 寫 health_sweep/<日>.json（AI 失敗唔寫 .json）
    "central-wong-choi.health-sweep": ([f"{CP.parent}/health_sweep/*.json"], 172),
    # 每 30 分鐘；live 寫 latest.json、dry-run 寫 latest-dryrun.json（任何一個新就算）。未安裝前唔會喺 LaunchAgents。
    "central-wong-choi.self-repair": ([f"{CP.parent}/self_repair/latest.json",
                                       f"{CP.parent}/self_repair/latest-dryrun.json"], 1.5),
    "central-wong-choi.self-repair-worker": ([f"{control_root()}/self_repair/worker-latest.json"], 1.5),
    "central-wong-choi.self-repair-saver": ([f"{control_root()}/self_repair/saver-latest.json"], 2.5),
    # 每日數據健康總檢（2026-11-30）：data_health_daily.py --write 每次都寫 latest.json
    "central-wong-choi.problem-board": ([f"{control_root()}/bugs/last_run.json"], 28),
    "central-wong-choi.data-health": ([f"{CP.parent}/data_health/latest.json"], 28),
    "central-wong-choi.offsite-backup": ([f"{CP.parent}/runs/central/*/offsite-backup/attempt-*.json", f"{CP.parent}/offsite_backup_state.json"], 30),
}

# 由其他 job 內部行嘅 step（冇自己 plist），健康檢查唔准當「未安裝」跳過（Astra 12-17 審計）。
STEP_LABELS = frozenset({"hkjc-wong-choi.benter-stage2", "au-wong-choi.benter-stage2", "au-wong-choi.exotic-shadow"})
# 冇可靠每次都寫嘅檔：只喺賽馬夜有輸出／淨係開機跑 → 照舊睇退出碼
UNREGISTERED_REASON = {
    "au-wong-choi.boot-recovery": "淨係開機／登入跑（只查被殺 evening run，無固定排程輸出）",
    "hkjc-wong-choi.live": "淨係 HK 賽馬夜先有輸出",
    "hkjc-wong-choi.startup": "淨係開機跑",
    "nba-wong-choi.startup": "淨係開機跑",
}
# 結束碼 1 = 搵到問題嘅數目（設計如此），唔係 job 壞
EXIT_1_BY_DESIGN = {"au-wong-choi.healthcheck", "wongchoi.health", "central-wong-choi.data-health"}


FAILED_STATES = {"failed", "partial", "blocked", "error", "interrupted"}
HEALTHY_STATES = {"succeeded", "dormant", "complete", "completed", "ok", "running"}
COMPLETED_HEALTHY_STATES = HEALTHY_STATES - {"running"}
SUPERSEDED_WINDOW_SECONDS = 6 * 3600
LOCK_STARVATION_STREAK = 5   # 同一工作範圍連續撞鎖 ≥5 次 = 餓死，唔再當 benign
AU_ODDS_ONLY_REASONS = {"odds_missing", "display_issues"}  # au_daily_schedule.finish_run 寫嘅 partial 原因
_AU_BAD_MEETING_STATUSES = {
    "pending_extraction", "refresh_deferred", "temporary_failure",
    "reflection_failed", "analysed_partial", "awaiting_source",
    "failed", "pending_results", "partial_results",
    "archive_blocked_corpus", "archive_conflict",
    "no_local_folder", "source_never_listed",
}


def _read_json(path: str) -> dict | None:
    if not path.endswith(".json"):
        return None
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _parse_iso_ts(val: str | None) -> float | None:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.astimezone()
        ts = dt.timestamp()
        datetime.fromtimestamp(ts).astimezone()  # 確保之後顯示本地時間都安全
        return ts
    except (ValueError, OverflowError, OSError):
        return None


def _epoch_ts(val) -> float | None:
    """Colab 隊列狀態檔用 Unix 秒數（started／finished）；非正數、布林、壞值當冇。"""
    if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
        try:
            datetime.fromtimestamp(val).astimezone()
            return float(val)
        except (ValueError, OverflowError, OSError):
            return None
    return None


def _iso_or_epoch_field(data: dict, iso_key: str, epoch_key: str):
    """ISO 欄位優先；冇就用 Unix 秒欄位轉成 ISO，畀只識讀 ISO 嘅下游（自動維修驗證）用。"""
    val = data.get(iso_key)
    if val:
        return val
    ts = _epoch_ts(data.get(epoch_key))
    return datetime.fromtimestamp(ts).astimezone().isoformat() if ts is not None else None


def has_work_evidence(label: str, fresh: dict, after: float | None = None) -> bool:
    """Colab 空轉唔算實跑；實跑時間須屬於當前 run，同時晚過指定界線。"""
    if label != "central-wong-choi.colab-queue":
        return True
    work = _parse_iso_ts(fresh.get("work_started_at"))
    start = _parse_iso_ts(fresh.get("started_at"))
    end = _parse_iso_ts(fresh.get("completed_at"))
    return bool(work is not None and start is not None and work >= start
                and (end is None or work <= end) and (after is None or work > after))


def _run_timestamp(data: dict | None, fallback_ts: float | None = None) -> float | None:
    if isinstance(data, dict):
        for key in ("completed_at", "started_at"):
            val = data.get(key)
            if val:
                ts = _parse_iso_ts(str(val))
                if ts is not None:
                    return ts
        for key in ("finished", "started"):
            ts = _epoch_ts(data.get(key))
            if ts is not None:
                return ts
    return fallback_ts


def _is_lock_blocked(run_json: dict) -> bool:
    if str(run_json.get("status") or "").lower() in {"skipped_locked", "locked"}:
        return True
    if str(run_json.get("reason") or "").lower() == "scheduler_locked":
        return True
    ops = run_json.get("operations")
    for op in ops if isinstance(ops, list) else []:
        if not isinstance(op, dict):
            continue
        if str(op.get("status") or "").lower() in {"skipped_locked", "locked"}:
            return True
        detail = op.get("detail")
        payload = detail.get("source_payload") if isinstance(detail, dict) else None
        if isinstance(payload, dict):
            if str(payload.get("status") or "").lower() in {"skipped_locked", "locked"}:
                return True
            if str(payload.get("reason") or "").lower() == "scheduler_locked":
                return True
    return False


def _au_source_payload(run_json: dict) -> dict | None:
    if isinstance(run_json.get("steps"), list):
        return run_json
    ops = run_json.get("operations")
    if not isinstance(ops, list) or not ops:
        return None
    found: dict | None = None
    for op in ops:
        if not isinstance(op, dict):
            continue
        op_status = str(op.get("status") or "").lower()
        if op_status in {"failed", "blocked", "error", "adapter_timeout"} or op_status.startswith("adapter_exception:"):
            return None
        detail = op.get("detail")
        payload = detail.get("source_payload") if isinstance(detail, dict) else None
        if isinstance(payload, dict):
            found = payload
    return found


def _is_au_odds_degraded_only(label: str, run_json: dict) -> bool:
    is_au = (
        label.startswith("au-wong-choi.")
        or label.startswith("au.")
        or str(run_json.get("domain") or "").lower() == "au"
    )
    if not is_au:
        return False
    payload = _au_source_payload(run_json)
    if not isinstance(payload, dict):
        return False
    if payload.get("errors") or payload.get("publication_rejected"):
        return False
    steps = payload.get("steps")
    if not isinstance(steps, list):
        return False
    prog = payload.get("progressive_publication")
    if isinstance(prog, dict) and (prog.get("complete") is not True or prog.get("pending")
                                   or prog.get("rejected") or prog.get("worker_error")):
        return False  # 逐批發佈未完成／有 pending／被拒 = 唔係「淨係 odds」
    has_odds_degraded = False
    reasons_ok = False
    verify_live_ok = False
    for s in steps:
        if not isinstance(s, dict):
            continue
        step_name = s.get("step")
        step_status = s.get("status")
        if step_name == "outcome" and step_status == "odds-degraded":
            has_odds_degraded = True
        elif step_name == "outcome" and step_status == "partial":
            # producer 一定要明寫全部 partial 原因，而且全部都係 odds；冇寫（舊 run）= 唔豁免
            reasons = s.get("reasons")
            if (s.get("retryable") or not isinstance(reasons, list) or not reasons
                    or not set(reasons) <= AU_ODDS_ONLY_REASONS):
                return False
            reasons_ok = True
        elif step_name == "outcome" and step_status == "needs-attention":
            return False
        elif step_name == "site-gate" and step_status == "tripped":
            return False
        elif step_name == "verify-live":
            if step_status == "ok":
                verify_live_ok = True
            elif step_status == "failed":
                return False
    if not has_odds_degraded or not reasons_ok:
        return False
    for m in payload.get("meetings_processed") or []:
        if isinstance(m, dict) and str(m.get("status") or "").lower() in _AU_BAD_MEETING_STATUSES:
            return False
    dv = payload.get("dashboard_validation")
    if isinstance(dv, dict) and dv.get("ok") is False:
        return False
    deploy = payload.get("cloudflare_deployment")
    if not isinstance(deploy, dict) or deploy.get("ok") is not True:
        return False
    verified = deploy.get("verified")
    if isinstance(verified, dict) and verified.get("ok") is not True:
        return False
    return (isinstance(verified, dict) and verified.get("ok") is True) or deploy.get("skipped") == "no-change" or verify_live_ok


def _scope(d: dict) -> tuple | None:
    """工作範圍 = (mode, target_date, slot)。mode／target_date 缺一就冇範圍（fail closed）。"""
    mode, day = d.get("mode"), d.get("target_date")
    if not mode or not day:
        return None
    return (str(mode), str(day), d.get("scheduled_slot"))


def _same_scope(a: tuple, b: tuple) -> bool:
    return a[0] == b[0] and a[1] == b[1] and (a[2] is None or b[2] is None or a[2] == b[2])


def _patterns_for(label: str, plist_dir: Path | None = None) -> list[str]:
    if label == "au-wong-choi.midday":
        slot = _midday_slot(plist_dir)
        return [_slot_glob("au", "morning", slot)] if slot else []
    return REGISTRY.get(label, ([], 0))[0]


def _blocked_streak(label: str, scope: tuple, t0: float, plist_dir: Path | None = None) -> int:
    """同一 label＋mode＋target_date、到 t0 為止，連續撞鎖嘅 run 數（中間有非撞鎖 run 就斷）。
    **唔睇 slot**：NBA postgame 呢類 job 每輪 slot 都唔同，按 slot 計永遠 =1（Sol 覆核 2026-11-30）。"""
    runs = []
    for pat in _patterns_for(label, plist_dir):
        for path in glob.iglob(pat):
            other = _read_json(path)
            sc = _scope(other) if other else None
            if not sc or sc[0] != scope[0] or sc[1] != scope[1]:
                continue
            ts = _run_timestamp(other, fallback_ts=None)
            if ts is not None and ts <= t0:
                st = str(other.get("state") or other.get("status") or "").lower()
                runs.append((ts, st == "blocked" and _is_lock_blocked(other)))
    streak = 0
    for _ts, blocked in sorted(runs, reverse=True):
        if not blocked:
            break
        streak += 1
    return streak


def lock_streak(label: str, run_json: dict | None, *, _run_ts: float | None = None, plist_dir: Path | None = None) -> int:
    """撞鎖連續次數嘅**唯一**定義（job_freshness.benign_failure 同 self_repair 共用）：
    取 manifest 自己寫嘅 consecutive_skips 同磁碟上同範圍連續撞鎖 run 數嘅較大者。"""
    if not isinstance(run_json, dict):
        return 0
    n = _payload_skips(run_json)
    t0 = _run_timestamp(run_json, fallback_ts=_run_ts)
    scope = _scope(run_json)
    if t0 is not None and scope is not None:
        n = max(n, _blocked_streak(label, scope, t0, plist_dir))
    return n


def _payload_skips(run_json: dict) -> int:
    best = 0
    for op in run_json.get("operations") or []:
        detail = op.get("detail") if isinstance(op, dict) else None
        payload = detail.get("source_payload") if isinstance(detail, dict) else None
        n = payload.get("consecutive_skips") if isinstance(payload, dict) else None
        if isinstance(n, int) and not isinstance(n, bool):
            best = max(best, n)
    return best


def benign_failure(label: str, run_json: dict | None, *, _run_ts: float | None = None, plist_dir: Path | None = None) -> str | None:
    """窄版可忽略失敗：(a) 撞鎖後 6 個鐘內、**同一工作範圍**（mode＋target_date＋slot）有 ok/succeeded，
    而且未連續撞鎖 ≥5 次；(b) AU partial 嘅原因（producer 明寫）淨係 odds 且部署驗證成功。"""
    if not isinstance(run_json, dict):
        return None
    state = str(run_json.get("state") or run_json.get("status") or "").lower()
    if state == "blocked" and _is_lock_blocked(run_json):
        t0 = _run_timestamp(run_json, fallback_ts=_run_ts)
        scope = _scope(run_json)
        if t0 is None or scope is None:
            return None
        if lock_streak(label, run_json, _run_ts=_run_ts, plist_dir=plist_dir) >= LOCK_STARVATION_STREAK:
            return None
        for pat in _patterns_for(label, plist_dir):
            for path in glob.iglob(pat):
                other = _read_json(path)
                if not other:
                    continue
                other_scope = _scope(other)
                # 成功 run 一定要有同樣嘅 slot：冇 scheduled_slot 嘅成功唔可以取代指定 slot
                if other_scope is None or not _same_scope(scope, other_scope) or other_scope[2] != scope[2]:
                    continue
                other_state = str(other.get("state") or other.get("status") or "").lower()
                if other_state not in {"ok", "succeeded"}:
                    continue
                try:
                    mtime = os.path.getmtime(path)
                except OSError:
                    mtime = None
                t1 = _run_timestamp(other, fallback_ts=mtime)
                if t1 is not None and 0 < (t1 - t0) <= SUPERSEDED_WINDOW_SECONDS:
                    return "superseded_blocked"
        return None
    if state == "partial" and _is_au_odds_degraded_only(label, run_json):
        return "odds_degraded_only"
    return None


def newest(patterns: list[str]) -> tuple[float, str] | None:
    best = None
    for pat in patterns:
        for path in glob.iglob(pat):
            try:
                m = os.path.getmtime(path)
            except OSError:
                continue
            if best is None or m > best[0]:
                best = (m, path)
    return best


def run_state(path: str) -> str | None:
    """control-plane manifest／run log 嘅 state 或 status；唔係 JSON 就 None。"""
    if not path.endswith(".json"):
        return None
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    v = d.get("state") or d.get("status") if isinstance(d, dict) else None
    return str(v) if v else None


def skipped_locked(path: str) -> bool:
    """control-plane manifest：有 operation（或佢嘅 source_payload）報 skipped_locked。"""
    if not path.endswith(".json"):
        return False
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    ops = d.get("operations") if isinstance(d, dict) else None
    for op in ops if isinstance(ops, list) else []:
        if not isinstance(op, dict):
            continue
        payload = (op.get("detail") or {}).get("source_payload") if isinstance(op.get("detail"), dict) else None
        if op.get("status") == "skipped_locked" or (isinstance(payload, dict) and payload.get("status") == "skipped_locked"):
            return True
        # HKJC 叫法唔同：blocked＋reason scheduler_locked＋consecutive_skips（只有 HKJC 寫呢個計數）＝另一個 HKJC job
        # 揸住鎖（例如賽日 prerace 跑近兩個鐘），下一轉會做返（Kelvin 2026-11-29：lineup 假警報）。
        # 冇計數（Tennis 都會報 scheduler_locked）或者計數唔係正整數 → 照舊當失敗，唔可以靜靜收埋長期撞鎖；
        # 連續 ≥5 次（30 分鐘一轉 ≈ 2.5 個鐘）＝真係餓死緊，照舊報（Sol 2026-11-29）。
        if isinstance(payload, dict) and payload.get("reason") == "scheduler_locked":
            skips = payload.get("consecutive_skips")
            if isinstance(skips, int) and not isinstance(skips, bool) and 1 <= skips < 5:
                return True
    return False


def plist_age_hours(label: str, now: float, plist_dir: Path | None = None) -> float | None:
    p = Path(plist_dir or PLIST_DIR) / f"com.antigravity.{label}.plist"
    try:
        return (now - p.stat().st_mtime) / 3600
    except OSError:
        return None


def _matching_control_result(path: str, manifest_path: str, manifest: dict | None) -> bool:
    """Match the latest control-plane completion to its attempt-specific manifest."""
    if not isinstance(manifest, dict):
        return False
    try:
        with open(path, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - 256 * 1024))
            lines = stream.read().decode("utf-8", errors="replace").splitlines()
        for line in reversed(lines):
            try:
                result = json.loads(line)
            except ValueError:
                continue
            if not isinstance(result, dict) or result.get("schema_version") != "wong-choi-control-result/v1":
                continue
            keys = ("domain", "mode", "target_date", "scheduled_slot", "state")
            artifacts = result.get("artifacts")
            if not all(isinstance(manifest.get(k), str) and manifest[k] for k in keys):
                return False
            key = ":".join(("wc", manifest["domain"], "run", manifest["target_date"],
                            quote(manifest["mode"].strip().lower(), safe="._-"),
                            quote(manifest["scheduled_slot"].strip().lower(), safe="._-")))
            attempt = manifest.get("attempt")
            return (all(result.get(k) is not None and result.get(k) == manifest.get(k) for k in keys)
                    and isinstance(artifacts, list) and manifest_path in artifacts
                    and isinstance(attempt, int) and not isinstance(attempt, bool) and attempt > 0
                    and Path(manifest_path).name == f"attempt-{attempt}.json"
                    and manifest.get("idempotency_key") == key
                    and manifest.get("run_id") == f"{key}:attempt-{attempt}")
    except OSError:
        pass
    return False


# 只扣有明確 Sleep → Wake/DarkWake 配對嘅時間；不完整資料絕不估算。
_PM_EVENT = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} [+-]\d{4})\s+(Sleep|Wake|DarkWake)\s{2,}\t")


def parse_sleep_windows(log: str) -> list[tuple[float, float]]:
    windows = []
    sleep_start = None
    seen = False
    last = None
    for line in log.splitlines():
        match = _PM_EVENT.match(line)
        if not match:
            if re.match(r"^\S+\s+\S+\s+\S+\s+(?:Sleep|Wake|DarkWake)\s{2,}\t", line):
                raise ValueError("malformed pmset event")
            continue
        seen = True
        ts = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S %z").timestamp()
        if last is not None and ts < last:
            raise ValueError("pmset events out of order")
        last = ts
        event = match.group(2)
        if event == "Sleep":
            # 重複 Sleep 代表資料不完整，不能多扣。
            sleep_start = ts
        else:
            if sleep_start is not None:
                windows.append((sleep_start, ts))
                sleep_start = None
    if not seen:
        raise ValueError("no sleep events")
    return windows


@lru_cache(maxsize=1)
def sleep_windows() -> list[tuple[float, float]] | None:
    try:
        result = subprocess.run(["pmset", "-g", "log"], capture_output=True, text=True,
                                timeout=20, check=True)
        return parse_sleep_windows(result.stdout)
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError):
        return None


def sleep_hours_between(start: float, end: float, windows: list[tuple[float, float]]) -> float:
    return sum(max(0.0, min(end, stop) - max(start, begin)) for begin, stop in windows) / 3600


def quarterly_due_quarter(label: str, now: float) -> str:
    local = datetime.fromtimestamp(now, ZoneInfo("Australia/Sydney"))
    q = (local.month - 1) // 3 + 1
    quarter_index = local.year * 4 + q - 1
    if label.endswith("quarterly-screen"):
        # The scheduled run is at 10:00 on day 8 of the first month.
        if local.month == 3 * q - 2 and (local.day < 8 or (local.day == 8 and local.hour < 10)):
            quarter_index -= 1
        quarter_index -= 1
    else:
        # Seal the coming quarter at 10:00 on day 20 of the last month.
        if local.month == 3 * q and (local.day > 20 or (local.day == 20 and local.hour >= 10)):
            quarter_index += 1
    year, index = divmod(quarter_index, 4)
    return f"{year}Q{index + 1}"


def quarterly_last_slot(label: str, now: float) -> float:
    """Most recent scheduled Sydney slot, including the current instant."""
    local = datetime.fromtimestamp(now, ZoneInfo("Australia/Sydney"))
    months = (1, 4, 7, 10) if label.endswith("quarterly-screen") else (3, 6, 9, 12)
    day = 8 if label.endswith("quarterly-screen") else 20
    slots = [datetime(year, month, day, 10, tzinfo=ZoneInfo("Australia/Sydney"))
             for year in (local.year - 1, local.year) for month in months]
    return max(slot.timestamp() for slot in slots if slot.timestamp() <= now)


TENNIS_NIGHT = "tennis-wong-choi.night"
NIGHT_STATES = ("running", "succeeded", "partial", "failed", "interrupted")
NIGHT_MAX_HOURS = 4      # 21:00 同 23:00 相隔兩個鐘，等鎖上限 40 分鐘；四個鐘仲未完就唔係正常跑緊
_NIGHT_START = re.compile(rb"^\[([^\]\n]+)\] (Starting NIGHT |NIGHT [^\n]*giving up)", re.M)


def _run_process_alive(data: dict) -> bool | None:
    """寫狀態檔嗰個行程仲喺唔喺度。PID 會俾人重用，所以對埋行程開始時間；核對唔到就 None。"""
    pid = data.get("pid")
    if type(pid) is not int or pid <= 1:
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OverflowError:
        return None
    except OSError:
        pass
    try:
        skills = str(Path(__file__).resolve().parents[1] / "skills")
        if skills not in sys.path:
            sys.path.insert(0, skills)
        from shared_wong_choi.research_liveness import probe_process_start_token
        current = probe_process_start_token(pid)
    except Exception:  # noqa: BLE001 — 核對工具用唔到，靠時間上限把關
        return None
    recorded = data.get("process_start_token")
    return current == recorded if current and recorded else None


def tennis_night_status(patterns: list[str], now: float) -> tuple[dict | None, float | None, str | None]:
    """→ (可信狀態, 時間, 提示)。狀態 None＝唔用得狀態檔，提示講原因（未有狀態檔就冇提示）。"""
    path = Path(next(p for p in patterns if p.endswith(".json")))
    if not path.exists():
        return None, None, None
    data = _read_json(str(path)) or {}
    state, done, note = data.get("state"), _parse_iso_ts(data.get("completed_at")), None
    started = _parse_iso_ts(data.get("started_at"))
    at = started if state == "running" else done
    if (state not in NIGHT_STATES or started is None or at is None or not started <= at <= now + 300
            or (state == "running" and done is not None)):
        return None, None, "夜班狀態檔讀唔到或者內容唔啱，改睇共用 log"
    if state == "running":
        hours = (now - at) / 3600
        if _run_process_alive(data) is False:
            state, note = "interrupted", "夜班開始咗但冇完成紀錄，行程已經唔喺度，當中斷"
        elif hours > NIGHT_MAX_HOURS:
            state, note = "interrupted", f"夜班開始咗 {hours:.1f} 個鐘都冇完成紀錄，當中斷或者卡死"
    log = Path(next(p for p in patterns if not p.endswith(".json")))
    try:
        found = [(_parse_iso_ts(stamp.decode("utf-8", "replace")), what) for file in (log, log.with_name(log.name + ".1"))
                 if file.exists() for stamp, what in _NIGHT_START.findall(file.read_bytes())]
    except OSError:
        return None, None, "共用 log 讀唔到，核對唔到夜班狀態檔係咪最新"
    # 同開始時間比：呢班行緊嗰陣，另一班可以等唔到鎖放棄，之後呢班先成功。呢班自己失敗嘅話，放棄嗰行唔可以遮住佢。
    newer = [ts for ts, what in found if ts is not None and ts <= now + 300 and
             ((what.startswith(b"Starting") and ts > started) or
              (not what.startswith(b"Starting") and state in HEALTHY_STATES and int(ts) >= int(started)))]
    if newer:
        return None, max(at, *newer), "夜班狀態檔舊過共用 log 最後一次夜班（狀態寫唔到，或者有一班等唔到鎖放棄咗），改睇共用 log"
    return {**data, "state": state}, at, note


def _tennis_daily_recovery(manifest, now):
    """Only a complete daily rerun for the same Sydney slot can supersede its temporary failure."""
    if (not isinstance(manifest, dict) or manifest.get("domain") != "tennis" or manifest.get("mode") != "daily"
            or manifest.get("scheduled_slot") != "18:00" or manifest.get("state") != "partial" or manifest.get("errors")):
        return None
    scripts = str(Path(__file__).resolve().parents[2] / "tennis-wong-choi/scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from verify_scheduled_runs import read_runs
    try:
        day = date.fromisoformat(manifest["target_date"])
        target = (day + timedelta(days=1)).isoformat()
        op, = manifest["operations"]
        detail = op["detail"]
        payload = detail["source_payload"]
        if (op["operation"] != "settle" or op["status"] != "partial" or detail["exit_code"] != 75
                or payload["exit_code"] != 75 or payload["status"] != "partial" or payload["mode"] != "daily"
                or payload["reason"] != "temporary_data_unavailable" or payload["target_date"] != target):
            return None
        failed = datetime.fromisoformat(manifest["completed_at"].replace("Z", "+00:00"))
        runs = read_runs(TLOG / "tennis_daily_schedule.log")
        daily = next(r for r in reversed(runs) if r["mode"] == "daily")
        if daily["daily_target"] != target or not daily["completed_at"] or not isinstance(daily["health"], dict):
            return None
        health = daily["health"]
        start = datetime.fromisoformat(daily["started_at"])
        end = datetime.fromisoformat(daily["completed_at"])
        checked = datetime.fromisoformat(daily["health_at"])
        zone = ZoneInfo("Australia/Sydney")
        if (health.get("date") == target and health.get("horizon") == "next_day"
                and health.get("severity") in ("ok", "warning", "expected_empty")
                and all(t.utcoffset() is not None for t in (failed, start, checked, end))
                and failed.astimezone(zone).date() == start.astimezone(zone).date() == day
                and failed < start <= checked <= end and end.timestamp() <= now):
            return end.timestamp()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, StopIteration, SystemExit):
        pass
    return None


def check(label: str, now: float | None = None, plist_dir: Path | None = None) -> dict:
    now = time.time() if now is None else now
    if label not in REGISTRY:
        return {"label": label, "registered": False, "reason": UNREGISTERED_REASON.get(label, "未登記")}
    patterns, max_age = REGISTRY[label]
    if label == "au-wong-choi.midday":
        slot = _midday_slot(plist_dir)
        if slot is None:
            return {"label": label, "registered": True, "slot_error": "plist 未能讀取、損毀或 slot 格式無效"}
        patterns = _patterns_for(label, plist_dir)
    night = note = None
    if label == TENNIS_NIGHT:
        night, night_at, note = tennis_night_status(patterns, now)
        patterns = [p for p in patterns if p.endswith(".json") == (night is not None)]
    quarterly = label in ("central-wong-choi.quarterly-screen", "central-wong-choi.quarterly-seal")
    expected_quarter = quarterly_due_quarter(label, now) if quarterly else None
    if quarterly:
        patterns = [p.replace("/*/manifest.json", f"/{expected_quarter}/manifest.json") for p in patterns]
    backup = None
    if label == "central-wong-choi.offsite-backup":
        # Journal updates and restore drills also rewrite the state file.
        # They are never evidence of a successful scheduled backup.
        from offsite_receipt import latest
        backup = latest(control_root(), now)
        if backup and backup["state"] == "invalid":
            return {"label": label, "registered": True, "slot_error": "最近一次備份紀錄無法核實"}
        hit = (backup["timestamp"], backup["path"]) if backup else None
        if hit is None:
            # Installations predating per-attempt receipts only have last_success.
            old = newest([p for p in patterns if p.endswith("/offsite_backup_state.json")])
            index = _read_json(old[1]) if old else None
            if old:
                try:
                    ts = datetime.fromisoformat(index["last_success"])
                    if ts.tzinfo is None or ts.timestamp() > now:
                        raise ValueError("invalid backup time")
                    hit = (ts.timestamp(), old[1])
                except (KeyError, TypeError, ValueError, OverflowError, OSError):
                    return {"label": label, "registered": True, "slot_error": "舊版備份最後成功時間無法核實"}
    elif label == TENNIS_NIGHT and night_at is not None:
        hit = (night_at, patterns[0])      # 用內容入面嘅時間；檔案時間可以俾還原或者抄寫改到
    else:
        hit = newest(patterns)
    if hit and label == "central-wong-choi.problem-board":
        heartbeat = _read_json(hit[1])
        timestamp = _parse_iso_ts(heartbeat.get("completed_at")) if heartbeat else None
        hit = (timestamp, hit[1]) if timestamp is not None else None
    age = None if hit is None else (now - hit[0]) / 3600
    # 唔需要扣睡眠就唔呼叫 pmset；未知資料時保留原本牆鐘時間判斷。
    windows = sleep_windows() if age is not None and age > max_age else None
    deducted = sleep_hours_between(hit[0], now, windows) if hit and windows is not None else 0.0
    effective_age = None if age is None else max(0.0, age - deducted)
    sleep_data_available = windows is not None
    pending = False
    if hit is None:
        installed = plist_age_hours(label, now, plist_dir)
        pending = (installed is not None and
                   (now - installed * 3600 > quarterly_last_slot(label, now) if quarterly else installed <= max_age))
    # 有 stdout 又有 manifest 嘅 job（NBA production）：run 資料一定讀 manifest，唔好俾較新嘅 stdout 遮住
    mhit = hit
    if hit and not hit[1].endswith(".json"):
        mhit = newest([p for pat in patterns for p in glob.glob(pat) if p.endswith(".json")]) or hit
    data = night or (_read_json(mhit[1]) if mhit else None)
    if backup and (not isinstance(data, dict) or data.get("state") != backup["state"]):
        return {"label": label, "registered": True, "slot_error": "備份狀態更新中或無法核實"}
    invalid_quarterly = quarterly and mhit and (not isinstance(data, dict) or data.get("quarter") != expected_quarter
        or not isinstance(data.get("domains"), dict) or set(data["domains"]) != {"au", "hkjc", "nba", "tennis"}
        or any(not isinstance(v, dict) or v.get("status") not in ("ok", "insufficient") for v in data["domains"].values())
        or data.get("status") != "ok")
    manifest_age = None if mhit is None else (now - mhit[0]) / 3600
    # 輸出新鮮度（任何輸出嘅 mtime）同狀態證據（manifest）分開：stdout 新鮮唔可以借俾已過期 manifest 嘅狀態
    # （Sol round 5）。manifest 自己過咗 max_age 就當狀態未知。
    manifest_ok = manifest_age is not None and manifest_age <= max_age
    # mtime 接近唔等於同一次 run；stderr-only 啟動失敗亦可能冇更新 stdout。
    current_evidence = bool(mhit and mhit[1].endswith('.json'))
    matched_result = bool(current_evidence and hit and hit[1] != mhit[1]
                          and _matching_control_result(hit[1], mhit[1], data))
    if current_evidence and hit and hit[1] != mhit[1] and hit[0] > mhit[0] and not matched_result:
        current_evidence = False
    daily_recovered = (_tennis_daily_recovery(data, now)
                       if label == "tennis-wong-choi.daily" and manifest_ok and current_evidence else None)
    if current_evidence:
        plist = Path(plist_dir or PLIST_DIR) / f"com.antigravity.{label}.plist"
        try:
            with plist.open('rb') as f:
                stderr = plistlib.load(f).get('StandardErrorPath')
            # 夜班失敗係寫完狀態檔先印 traceback；未寫完成嘅 run 行緊時亦會印嘢。成功就唔寬限，免得遮住下一次啟動崩潰。
            grace = (0 if not night or night["state"] in ("succeeded", "partial")
                     else 60 if night.get("completed_at") else 3600)
            if stderr and Path(stderr).stat().st_mtime > max(hit[0] if matched_result else mhit[0], daily_recovered or 0) + grace:
                current_evidence = False
        except (OSError, ValueError, plistlib.InvalidFileException, AttributeError, ExpatError):
            pass
    # 扣睡眠唔可以收埋最後一次明確失敗；但舊成功亦唔能夠證明退出碼已自癒。
    old_failure = (isinstance(data, dict) and
                   str(data.get("state") or data.get("status") or "").lower() in FAILED_STATES)
    adjusted_failure = (hit and mhit and hit[1] == mhit[1] and age is not None and age > max_age
                        and effective_age <= max_age and old_failure)
    sdata = data if isinstance(data, dict) and (manifest_ok or adjusted_failure) else None
    run_ts = _run_timestamp(data, fallback_ts=mhit[0]) if mhit else None
    benign = benign_failure(label, sdata, _run_ts=mhit[0], plist_dir=plist_dir) if (mhit and sdata) else None
    if daily_recovered and current_evidence:
        benign = "同一班 daily 已完整補跑"
    sstate = str((sdata or {}).get("state") or (sdata or {}).get("status") or "").lower()
    lock_blocked = bool(sdata) and sstate == "blocked" and _is_lock_blocked(sdata)
    return {"label": label, "registered": True, "max_age_hours": max_age,
            "age_hours": None if age is None else round(age, 2),
            "fresh": effective_age is not None and effective_age <= max_age,
            "effective_age_hours": None if effective_age is None else round(effective_age, 2),
            "sleep_hours": round(deducted, 2),
            "sleep_data_available": sleep_data_available if age is not None and age > max_age else None,
            "pending_first_run": pending,
            "state": (backup["state"] if backup else
                      "failed" if invalid_quarterly else night["state"] if night and sdata is not None else (run_state(mhit[1]) if mhit and sdata is not None else None)),
            "skipped_locked": bool(mhit) and manifest_ok and skipped_locked(mhit[1]),
            "lock_blocked": lock_blocked,
            "raw_state": (str(data.get("state") or data.get("status"))
                          if mhit and mhit[1].endswith(".json") and isinstance(data, dict)
                          and (data.get("state") or data.get("status")) else None),
            "fresh_manifest": manifest_ok,
            "current_run_evidence": current_evidence,
            "manifest_path": mhit[1] if (mhit and mhit[1].endswith(".json")) else None,
            "benign": benign,
            "lock_streak": lock_streak(label, sdata, _run_ts=mhit[0], plist_dir=plist_dir) if lock_blocked else 0,
            "note": note,
            "started_at": _iso_or_epoch_field(data, "started_at", "started") if isinstance(data, dict) else None,
            "completed_at": _iso_or_epoch_field(data, "completed_at", "finished") if isinstance(data, dict) else None,
            "work_started_at": _iso_or_epoch_field(data, "work_started_at", "work_started") if label == "central-wong-choi.colab-queue" and isinstance(data, dict) else None,
            "run_at": datetime.fromtimestamp(run_ts).astimezone().isoformat() if run_ts is not None else None}


@lru_cache(maxsize=1)
def _au_switch_day():
    """Use the stage-2 constant even when its optional imports are unavailable."""
    path = Path(__file__).resolve().parents[1] / 'skills/au_racing/au_wong_choi_auto/scripts/au_benter_stage2.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'SB_V2_SWITCH_DAY' for t in node.targets):
            return date.fromisoformat(ast.literal_eval(node.value))
    raise ValueError('SB_V2_SWITCH_DAY missing')


def _legacy_sb_timing(root, day, inventory):
    """Older receipts conflated missing files, ambiguous quotes and closed timing gaps."""
    scripts = str(Path(__file__).resolve().parents[1] / 'skills/au_racing/au_wong_choi_auto/scripts')
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    try:
        from au_sb_timing_audit import audit, stage
        # Full catalog resolution verifies HOT/WARM copies. Share it for this check only.
        if 'meetings' not in inventory:
            inventory['meetings'] = stage.model_probability.meeting_list('au', root)
        report = audit(day, root=root, check_field=True, meetings=inventory['meetings'])
        if not report['without_scoring_pool']:
            return {(meeting, race): reason for meeting, races in report['meetings'].items()
                    for race, reason in races.items()}
    except (ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError):
        pass
    return {}


def _au_benter_output_health(root: Path, today: date, lines: list[dict]) -> tuple[str, str] | None:
    """Check completed meetings against the latest status for each day."""
    from au_postrun_health import benter_race_key

    completed_meetings: dict[str, set[str]] = {}
    latest = {row.get('day'): row for row in lines if isinstance(row, dict)}
    switch_day = _au_switch_day()
    for base in (root, root / 'Archive'):
        for meeting in base.glob('????-??-??*'):
            if not meeting.is_dir():
                continue
            try:
                day = date.fromisoformat(meeting.name[:10])
            except ValueError:
                continue
            if (switch_day <= day <= today and (day < today or day.isoformat() in latest)
                    and (any(meeting.glob('Race_Results_*.json')) or (meeting / 'Race_Results_Reflector.md').is_file())):
                completed_meetings.setdefault(day.isoformat(), set()).add(meeting.name)
    summaries, warnings, errors, missing_summaries = [], [], [], []
    recent_days = sorted(completed_meetings)[-7:]
    for day, row in latest.items():
        try:
            parsed = date.fromisoformat(day)
        except (TypeError, ValueError):
            continue
        if day not in recent_days and 0 <= (today - parsed).days <= 30 and row.get('status') == 'offline':
            warnings.append(f'AU Benter {day} 未解決狀態：offline')
    try:
        seals = [json.loads(line) for line in (root / 'AU_Benter_Stage2.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
        if not all(isinstance(seal, dict) for seal in seals):
            raise ValueError('invalid seal')
    except FileNotFoundError:
        seals = []
    except (OSError, ValueError, TypeError):
        return 'bad', 'AU Benter 封印帳讀唔到或格式有錯'
    inventory = {}
    for day in recent_days:
        legacy_timing = None
        historical = date.fromisoformat(day) < today - timedelta(days=1)
        row = latest.get(day)
        if not row:
            errors.append(f'AU Benter {day} 有賽果但沒有 status')
            continue
        if row.get('status') != 'ok':
            warnings.append(f'AU Benter {day} 未解決狀態：{row.get("status") or "未知"}')
            continue
        if lost := row.get('missing_start'):
            # 賽日冇錄到開跑時間（例如斷網）：補唔返。翌日報一次警，之後只列數。
            note = f'{day} 開跑時間漏錄 {len(lost)} 場（補唔返）'
            missing_summaries.append(note) if historical else warnings.append('AU Benter ' + note)
        arms = row.get('arms')
        if not isinstance(arms, dict):
            errors.append(f'AU Benter {day} 沒有各臂 status')
            continue
        for arm in ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early'):
            counts = arms.get(arm)
            if not isinstance(counts, dict):
                errors.append(f'AU Benter {day} {arm} 沒有 status')
                continue
            n, written, skipped = (counts.get(k) for k in ('candidates', 'written', 'skipped'))
            reasons = counts.get('skip_reasons')
            if (any(type(x) is not int or x < 0 for x in (n, written, skipped)) or not n
                    or written + skipped != n or not isinstance(reasons, dict)
                    or any(not isinstance(k, str) or not k or type(v) is not int or v <= 0 for k, v in reasons.items())
                    or sum(reasons.values()) != skipped):
                errors.append(f'AU Benter {day} {arm} 候選或跳場紀錄不完整')
                continue
            breakdown = ''
            if 'no_probability_details' in counts:
                detail = counts['no_probability_details']
                labels = {'no_match': '來源或名單未能配對', 'no_quote': '無合資格報價',
                          'unknown_status': '出賽狀態未明', 'scoring_after_quote': '評分遲過報價',
                          'calibration_unavailable': '未能校準', 'unknown': '原因待查'}
                if (arm not in ('bf_t10', 'bf_place_t10') or not isinstance(detail, dict) or not detail
                        or any(k not in labels or type(v) is not int or v <= 0 for k, v in detail.items())
                        or sum(detail.values()) != reasons.get('no_probability')):
                    errors.append(f'AU Benter {day} {arm} 原因分類同缺少機率嘅場數不符')
                else:
                    breakdown = '（' + '、'.join(f'{labels[k]} {detail[k]}' for k in labels if k in detail) + '）'
            relevant = [s for s in seals if isinstance(s, dict) and s.get('day') == day and s.get('arm') == arm]
            prior = reasons.get('already_sealed', 0)
            try:
                keys = {benter_race_key(s, day) for s in relevant}
            except (KeyError, TypeError, ValueError):
                errors.append(f'AU Benter {day} {arm} 封印缺少有效場地或場次')
                continue
            if len(keys) != len(relevant):
                errors.append(f'AU Benter {day} {arm} 同一場重複封印')
            wrong_meetings = sorted({name for name, _ in keys if name not in completed_meetings[day]})
            if wrong_meetings:
                errors.append(f'AU Benter {day} {arm} 封印場地同已完成場次不符：' + ', '.join(wrong_meetings))
                continue
            if len(keys) != written + prior:
                # A rerun can append one new prediction as well as retaining earlier ones.
                # A single seal must never satisfy both counts.
                if len(keys) > written + prior:
                    warnings.append(f'AU Benter {day} {arm} 另有 {len(keys)-written-prior} 筆封存未能用本輪紀錄核實來源')
                else:
                    bucket = warnings if not written and prior else errors
                    bucket.append(f'AU Benter {day} {arm} 封印場數不符，見 {len(keys)}，已存 {prior} 加新增 {written}')
            gaps = reasons.keys() - {'already_sealed'}
            # 完整核數後，固定截點嘅缺口保留喺摘要；賽日同翌日第一次健康檢查仍出警報。
            sb_timing_gaps = {'score_after_quote', 'no_eligible_early_quote'}
            if arm.startswith('sb_'):
                fixed_gap = gaps <= sb_timing_gaps | {'scratched_field_mismatch'}
                if historical and gaps and gaps <= {'no_eligible_scoring_snapshot', 'runner_mismatch'}:
                    if legacy_timing is None:
                        legacy_timing = _legacy_sb_timing(root, day, inventory)
                    observed = Counter(legacy_timing.values())
                    timing = sum(observed[reason] for reason in sb_timing_gaps)
                    fixed_gap = (
                        len(legacy_timing) == n
                        and {name for name, _ in legacy_timing} == completed_meetings[day]
                        and {key for key, reason in legacy_timing.items() if reason == 'timing_match_only'} == keys
                        and timing == reasons.get('no_eligible_scoring_snapshot', 0)
                        and observed['scratched_field_mismatch'] == reasons.get('runner_mismatch', 0))
                    if fixed_gap:
                        detail = ', '.join(f'{reason} {count} 場' for reason, count in sorted(observed.items())
                                           if reason != 'timing_match_only')
                        breakdown = f'（原檔核實：{detail}）'
            else:
                fixed_gap = (gaps == {'no_probability'} and bool(breakdown)
                             and counts['no_probability_details'].keys() <= {'no_quote', 'scoring_after_quote'})
            if gaps and (not written or arm.startswith('sb_')) and not (historical and fixed_gap):
                other = ', '.join(f'{k} {v} 場' for k, v in sorted(reasons.items()) if k != 'already_sealed')
                added = f'今次新增 {written} 場' if written else '今次無新增'
                warnings.append(f'AU Benter {day} {arm} {n} 場候選，原有封印 {prior} 場，{added}，{other}{breakdown}')
            if skipped:
                summaries.append(f"{day} {arm} " + ', '.join(f'{k} {v} 場' for k, v in sorted(reasons.items())) + breakdown)
    if errors:
        return 'bad', '；'.join(errors + warnings + missing_summaries)
    if warnings:
        return 'warn', '；'.join(warnings + missing_summaries)
    summaries = missing_summaries + summaries
    if summaries:
        return 'ok', 'AU Benter 跳場：' + '；'.join(summaries)
    return None


def _hkjc_benter_win_health(root: Path, today: date) -> tuple[str, str]:
    """Postrace output must cover the latest completed meeting; grace only for first output."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/hkjc_racing/hkjc_daily_auto"))
    from hkjc_benter_stage2 import HKJC_WIN_V2_SWITCH_DAY, normalize_horse_name, settlement_conflict, verified_scratch_void, verify_dead_heat, verify_win_settlement

    switch_day = date.fromisoformat(HKJC_WIN_V2_SWITCH_DAY)
    path = root / "HKJC_Benter_Stage2.jsonl"
    meetings = []
    for meeting in root.glob("????-??-??_*"):
        try:
            day = date.fromisoformat(meeting.name[:10])
        except ValueError:
            continue
        if switch_day <= day <= today and any(meeting.glob("*全日賽果.json")):
            meetings.append((day, meeting.name[11:]))
    if not path.exists():
        if meetings:
            if all((today - day).days > 14 for day, _ in meetings):
                return "warn", "HKJC Benter shadow 超過 14 日未處理，需人手 --backfill-from <日期>：" + ", ".join(f"{d} {v}" for d, v in sorted(meetings))
            return "bad", "HKJC Benter shadow 已完成賽日沒有輸出"
        if today < date(2026, 12, 30):
            return "ok", "HKJC Benter shadow 首次輸出寬限至 12-29"
        return "bad", "HKJC Benter shadow 持續沒有首次輸出"
    try:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not rows:
            raise ValueError("empty")
        available = set()
        error_dates = set()
        # 作廢同結算錯誤要一直有官方檔撐住。
        orphans = {date.fromisoformat(r["date"]) for r in rows
                   if r.get("kind") in ("void", "settle_error")
                   and switch_day <= date.fromisoformat(r["date"]) <= today
                   and (date.fromisoformat(r["date"]), r.get("venue")) not in meetings}
        error_dates |= orphans
        for day, venue in meetings:
            meeting_rows = [r for r in rows if r.get("date") == day.isoformat() and r.get("venue") == venue]
            seals = [r for r in meeting_rows if r.get("kind") == "seal"]
            results = [r for r in meeting_rows if r.get("kind") == "result"]
            # 平頭冠軍：單一冠軍尺計唔到。每次由官方賽果重新證實先當已剔出，唔淨係信個標記。
            dead_heats = set()
            for race_no in {str(r.get("race")) for r in meeting_rows
                            if r.get("kind") == "void" and r.get("reason") == "dead_heat_winner"}:
                own = [r for r in meeting_rows if str(r.get("race")) == race_no]
                kinds = [r.get("kind") for r in own if r.get("kind") in ("seal", "result", "void", "settle_error")]
                own_seals = [r for r in own if r.get("kind") == "seal"]
                # 標記之後再有錯、有結果或者第二個 void，都唔算已解決。
                if (len(own_seals) == 1 and kinds.count("void") == 1 and kinds[-1] == "void"
                        and "result" not in kinds and verify_dead_heat(root, own_seals[0])):
                    dead_heats.add(race_no)
            voids = set(dead_heats)
            errors = set()
            for race_no in {str(r.get("race")) for r in meeting_rows if r.get("kind") in ("settle_error", "void")} - dead_heats:
                events = [r for r in meeting_rows if str(r.get("race")) == race_no and r.get("kind") in ("seal", "result", "void", "settle_error")]
                if verified_scratch_void(root, events):
                    voids.add(race_no)
                    continue
                matching_seals = [r for r in events if r.get("kind") == "seal"]
                matching_results = [r for r in events if r.get("kind") == "result"]
                try:
                    if settlement_conflict(events) or len(matching_seals) != 1 or len(matching_results) != 1:
                        raise ValueError("unresolved settlement")
                    verify_win_settlement(root, matching_seals[0], matching_results[0])
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    errors.add(race_no)
            if errors:
                error_dates.add(day)
            pairs = []
            for seal in seals:
                race_no = str(seal.get("race"))
                if race_no in voids or race_no in errors:
                    pairs.append(race_no)
                    continue
                matching = [r for r in results if str(r.get("race")) == race_no]
                runners = seal.get("runners") or []
                if len(matching) != 1 or len(runners) < 2:
                    continue
                result = matching[0]
                if (seal.get("model_version") and seal.get("snapshot_sha256") and seal.get("quote_sha256")
                        and any(str(r.get("no")) == str(result.get("winner_no")) and r.get("name")
                                and normalize_horse_name(r["name"]) == normalize_horse_name(result.get("winner_name", "")) for r in runners)):
                    pairs.append(str(seal.get("race")))
            result_path = next((root / f"{day.isoformat()}_{venue}").glob("*全日賽果.json"))
            official = json.loads(result_path.read_text(encoding="utf-8"))
            expected = set(map(str, official))
            if expected and set(pairs) == expected and len(pairs) == len(expected):
                available.add((day.isoformat(), venue))
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        return "bad", "HKJC Benter shadow 輸出損壞或空白"
    recent_days = set(sorted({day for day, _ in meetings} | orphans, reverse=True)[:3])
    if error_dates & recent_days:
        return "bad", "HKJC Benter shadow 結算異常：" + ", ".join(str(d) for d in sorted(error_dates))
    missing = [(d, v) for d, v in meetings if (d.isoformat(), v) not in available]
    recent_missing = [(d, v) for d, v in missing if (today - d).days <= 14]
    if recent_missing:
        day, venue = max(recent_missing)
        return "bad", f"HKJC Benter shadow 賽日 {day} {venue} 沒有輸出"
    if missing:
        message = "HKJC Benter shadow 超過 14 日未處理，需人手 --backfill-from <日期>：" + ", ".join(f"{d} {v}" for d, v in sorted(missing))
        if error_dates:
            message += "；舊結算異常：" + ", ".join(str(d) for d in sorted(error_dates))
        return "warn", message
    if error_dates:
        return "warn", "HKJC Benter shadow 舊結算異常：" + ", ".join(str(d) for d in sorted(error_dates))
    return "ok", "HKJC Benter shadow 已覆蓋已完成賽日"


def _hkjc_benter_place_health(root: Path, today: date) -> tuple[str, str]:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/hkjc_racing/hkjc_daily_auto"))
    from hkjc_result_position import settlement_conflict
    from hkjc_benter_stage2 import verified_scratch_void
    from hkjc_benter_place import verify_settlement
    path = root / "HKJC_Benter_Stage2.jsonl"
    if not path.exists():
        return "ok", "入位未有封印"
    try:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        seals = [r for r in rows if r.get("kind") == "place_seal"]
        for seal in seals:
            day = date.fromisoformat(seal["date"])
            if day > today:
                continue
            events = [r for r in rows if r.get("date") == seal["date"] and r.get("venue") == seal["venue"] and str(r.get("race")) == str(seal.get("race"))]
            if not any((root / f"{day.isoformat()}_{seal['venue']}").glob("*全日賽果.json")):
                if any(r.get("kind") in ("place_void", "place_result", "place_settle_error") for r in events):
                    return "bad", f"HKJC Benter 入位欠結算賽果：{day} 第 {seal['race']} 場"
                continue
            if any(r.get("kind") == "place_void" for r in events):
                if not verified_scratch_void(root, events, "place_"):
                    return "bad", f"HKJC Benter 入位作廢未能核實：{day} 第 {seal['race']} 場"
                continue
            if any(r.get("kind") == "place_settle_error" for r in events):
                results = [r for r in events if r.get("kind") == "place_result"]
                try:
                    if settlement_conflict(events, 'place_') or len(results) != 1:
                        raise ValueError("unresolved settlement")
                    verify_settlement(root, seal, results[0])
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    return "bad", f"HKJC Benter 入位結算異常：{day} 第 {seal['race']} 場"
            settled = [r for r in events if r.get("kind") in ("place_result", "place_void")]
            if len(settled) != 1:
                return "bad", f"HKJC Benter 入位未結算或重複：{day} 第 {seal['race']} 場"
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return "bad", "HKJC Benter 入位輸出損壞"
    return "ok", "HKJC Benter 入位結算正常"


def _hkjc_benter_health(root: Path, today: date) -> tuple[str, str]:
    win_status, win_message = _hkjc_benter_win_health(root, today)
    place_status, place_message = _hkjc_benter_place_health(root, today)
    rank = {"ok": 0, "warn": 1, "bad": 2}
    if place_status == "ok":
        return win_status, win_message
    return max((win_status, place_status), key=rank.get), win_message + "；" + place_message




# This is an output of prerace, not a separate launchd job. JSON is the
# actual r4 seal format, stored per meeting and updated in place on settlement.
EXOTIC_SHADOW_OUTPUT = "HKJC_Exotic_Shadow.json"
DEPENDENT_OUTPUTS = {"hkjc-wong-choi.prerace": [str(HK_RACING / "*" / EXOTIC_SHADOW_OUTPUT)]}
EXOTIC_ROLLOUT = date(2026, 12, 18)  # ed5671b3 12-17 先上線；12-16 跑馬地冇 shadow（Astra 12-17 審計）


def exotic_shadow_health(now: float, root: Path = None) -> tuple[str, str]:
    root = Path(root if root is not None else HK_RACING)
    today = datetime.fromtimestamp(now, ZoneInfo("Asia/Hong_Kong")).date()
    if not root.is_dir():
        return "warn", "HKJC exotic shadow：資料根無法讀取"
    meetings = []
    for folder in root.iterdir():
        if not folder.is_dir() or not re.fullmatch(r"\d{4}-\d{2}-\d{2}_(?:ShaTin|HappyValley)", folder.name):
            continue
        try:
            day = date.fromisoformat(folder.name[:10])
        except ValueError:
            continue
        if EXOTIC_ROLLOUT <= day < today:
            meetings.append(folder)
    # A scheduled run can prove a meeting was due even if its directory is missing.
    scheduled = set()
    for pattern in REGISTRY["hkjc-wong-choi.prerace"][0]:
        for path in glob.glob(pattern):
            run = _read_json(path)
            if not isinstance(run, dict):
                continue
            def collect(value):
                if isinstance(value, dict):
                    for key, item in value.items():
                        if key == "meeting" and isinstance(item, str):
                            match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[|_](ShaTin|HappyValley)", item)
                            if match:
                                scheduled.add((match.group(1), match.group(2)))
                        collect(item)
                elif isinstance(value, list):
                    for item in value:
                        collect(item)
            collect(run)
    existing_meetings = {(p.name[:10], p.name[11:]) for p in meetings}
    for raw_day, venue in scheduled:
        try:
            run_day = date.fromisoformat(raw_day)
        except ValueError:
            continue
        if EXOTIC_ROLLOUT <= run_day < today and (raw_day, venue) not in existing_meetings:
            return "bad", f"HKJC exotic shadow：{raw_day}_{venue} 有排程但缺少場次目錄"
    if not meetings:
        return "ok", "HKJC exotic shadow：暫無已完成賽日"
    latest = max(meetings, key=lambda p: p.name)
    for meeting in meetings:
        data = _read_json(str(meeting / EXOTIC_SHADOW_OUTPUT))
        if isinstance(data, dict) and isinstance(data.get('settlement'), dict) and data['settlement'].get('status') == 'settle_error':
            return 'bad', f'HKJC exotic shadow：{meeting.name} 結算錯誤'
    def valid(folder):
        data = _read_json(str(folder / EXOTIC_SHADOW_OUTPUT))
        if not isinstance(data, dict) or data.get("meeting") != folder.name:
            return False
        try:
            scripts = Path(__file__).resolve().parents[1] / "skills/hkjc_racing/hkjc_daily_auto"
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            from hkjc_exotic_shadow import refresh_prices
            refresh_prices(data, [], datetime.fromtimestamp(now, ZoneInfo("UTC")), folder.name[:10])
            races = data["races"]
            return bool(races) and all(all(race["pools"][pool]["rows"]
                                           for pool in ("Q", "QP", "TRIO"))
                                       for race in races.values())
        except (KeyError, TypeError, ValueError, AttributeError):
            return False
    invalid = [meeting for meeting in meetings if not valid(meeting)]
    if not invalid:
        return "ok", f"HKJC exotic shadow：{latest.name} 已封印"
    if today < EXOTIC_ROLLOUT + timedelta(days=14) and len(invalid) == len(meetings):
        return "warn", "HKJC exotic shadow：首次輸出寬限期內，未有封印"
    return "bad", f"HKJC exotic shadow：{invalid[-1].name} 未有有效封印"


def _classify_base(label: str, exit_code: int | None, now: float | None = None,
             plist_dir: Path | None = None) -> tuple[str, str]:
    """→ (等級 ok|warn|bad, 訊息)。健康.sh 用。"""
    if label == "hkjc-wong-choi.benter-stage2":
        today = datetime.fromtimestamp(now if now is not None else time.time(), ZoneInfo("Asia/Hong_Kong")).date()
        return _hkjc_benter_health(HK_RACING, today)
    if label == "au-wong-choi.exotic-shadow":
        local = datetime.fromtimestamp(now if now is not None else time.time(), ZoneInfo("Australia/Sydney"))
        if (local.hour, local.minute) < (10, 30):
            return "ok", f"{label}（未到 10:30）"
        if not any(p.is_dir() for base in (Path(AU_RACING), Path(AU_RACING) / "Archive")
                   for p in base.glob(f"{local.date().isoformat()} * Race *-*")):
            return "ok", f"{label}（今日未見 AU 場次）"
    c = check(label, now, plist_dir)
    if not c["registered"]:
        if exit_code in (None, 0):
            return "ok", label
        return "warn", f"{label} 上次退出碼 {exit_code}（{c['reason']}，冇輸出可以核對）"
    if label == "au-wong-choi.benter-stage2":
        today = datetime.fromtimestamp(now if now is not None else time.time(), ZoneInfo("Australia/Sydney")).date()
        status_path = Path(AU_RACING) / "AU_Benter_Stage2_Status.jsonl"
        try:
            lines = [json.loads(line) for line in status_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            if not lines:
                raise FileNotFoundError
            latest = lines[-1]
            output_health = _au_benter_output_health(Path(AU_RACING), today, lines)
            if output_health and output_health[0] in ('bad', 'warn'):
                return output_health
            if latest.get("status") == "offline":
                by_day = {date.fromisoformat(row["day"]): row["status"] for row in lines}
                day = date.fromisoformat(latest["day"])
                start = day
                while by_day.get(start - timedelta(days=1)) == "offline":
                    start -= timedelta(days=1)
                if (today - start).days > 3:
                    return "warn", f"{label} 持續離線超過 3 日（由 {start} 起）"
        except FileNotFoundError:
            output_health = _au_benter_output_health(Path(AU_RACING), today, [])
            if output_health:
                return output_health
            if today >= date(2026, 12, 17) + timedelta(days=14):
                return "warn", f"{label} 登記 14 日後仍無首次輸出"
            return "ok", f"{label}（首次輸出寬限期）"
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return "warn", f"{label} 狀態檔無法讀取"
    if c.get("slot_error"):
        return "bad", f"{label}：{c['slot_error']}"
    age = "從未寫過" if c["age_hours"] is None else f"{c['age_hours']:.1f} 鐘前"
    if c.get("pending_first_run") and (exit_code in (None, 0) or (exit_code == 1 and label in EXIT_1_BY_DESIGN)):
        return "ok", f"{label}（新裝、未到第一次排程；退出碼 {exit_code}）"
    sleep_note = (f"扣除睡眠 {c['sleep_hours']:.1f} 小時" if c.get("sleep_data_available")
                  else "冇睡眠資料" if c.get("sleep_data_available") is False else None)
    if not c["fresh"]:
        detail = (f"過期 {c['effective_age_hours']:.1f} 小時（{sleep_note}）"
                  if c['age_hours'] is not None else "從未寫過")
        return "bad", f"{label} 輸出過期：{detail}（上限 {c['max_age_hours']:g} 鐘；退出碼 {exit_code}）"
    if c.get("note") and not c.get("state"):
        return "warn", f"{label} {c['note']}（{age}；退出碼 {exit_code}）"
    if label == "nba-wong-choi.warmup-retry" and exit_code == 75:
        return "bad", f"{label} 補跑失敗或過咗截止（退出碼 75）"
    if (label == "nba-wong-choi.warmup" and (c.get("state") or "").lower() == "blocked"
            and c.get("skipped_locked") and Path(c.get("manifest_path") or "").name == "attempt-2.json"):
        return "bad", f"{label} 第二次撞鎖跳過（{age}；補跑失敗）"
    if label == "central-wong-choi.offsite-backup" and c.get("state") == "running":
        # A process may die after claiming a run. Exit 0 is not a completion receipt.
        reason = "暫時未能確認成功" if exit_code in (None, 0) else "冇 run 狀態可以證明已自癒"
        return "warn", f"{label} 未有完成紀錄（{age}，退出碼 {exit_code}），{reason}"
    if label == "tennis-wong-choi.daily" and c.get("state") == "partial" and exit_code not in (None, 0, 75):
        return "bad", f"{label} 最新退出碼 {exit_code} 同暫時失敗紀錄不符（{age}）"
    if c.get("benign") and (exit_code in (None, 0) or c.get("current_run_evidence")):
        return "ok", f"{label}（benign：{c['benign']}，{age}）"
    if (c.get("state") or "").lower() == "blocked" and c.get("skipped_locked"):
        streak = c.get("lock_streak") or 0
        if streak >= LOCK_STARVATION_STREAK:
            return "bad", f"{label} 連續 {streak} 輪撞鎖跳過（{age}；主排程長期揸住鎖，餓死緊）"
        if label == "hkjc-wong-choi.postrace":
            return "warn", f"{label} 最新 run 撞鎖跳過（{age}；每日一轉，賽後工作可能要等下一日）"
        return "warn", f"{label} 最新 run 撞鎖跳過（{age}；另一個 run 揸住鎖，下一轉會做返）"
    if (c.get("state") or "").lower() in FAILED_STATES:
        # 新鮮但最新一次 run 自己寫住失敗 —— 有跑唔等於有做到（例：research-review 11-21 起每日 failed）
        reason = f"：{c['note']}" if c.get("note") else ""
        return "bad", f"{label} 最新 run 狀態 {c['state']}（{age}；退出碼 {exit_code}）{reason}"
    ready_at = _parse_iso_ts(c.get("started_at"))
    if (c.get("state") or "").lower() == "ready" and ready_at is not None and (now or time.time()) - ready_at >= 300:
        # run manifest 停喺 ready = 登記咗但未開工就冇咗，退出碼 0 都唔算做過
        return "bad", f"{label} 最新 run 停喺 ready，未開工就中斷（{age}；退出碼 {exit_code}）"
    if exit_code in (None, 0) or (exit_code == 1 and label in EXIT_1_BY_DESIGN):
        if label == 'au-wong-choi.benter-stage2' and output_health:
            return output_health
        return "ok", f"{label}（輸出 {age}；扣除睡眠 {c['sleep_hours']:.1f} 小時後 {c['effective_age_hours']:.1f} 小時）" if sleep_note else f"{label}（輸出 {age}）"
    # 退出碼非 0：只有最新 run 自己寫住已完成並成功／休眠先算自癒；SIGKILL 殘留嘅 running 唔算自癒。
    if c.get("current_run_evidence") and (c.get("state") or "").lower() in COMPLETED_HEALTHY_STATES:
        return "ok", f"{label}（退出碼 {exit_code}，但最新 run {c['state']}、{age}，已自癒）"
    return "warn", f"{label} 上次退出碼 {exit_code}（輸出 {age}，但冇 run 狀態可以證明已自癒）"


def classify(label: str, exit_code: int | None, now: float | None = None,
             plist_dir: Path | None = None) -> tuple[str, str]:
    base = _classify_base(label, exit_code, now, plist_dir)
    if label != "hkjc-wong-choi.prerace":
        return base
    exotic = exotic_shadow_health(time.time() if now is None else now)
    return max((base, exotic), key=lambda result: {"ok": 0, "warn": 1, "bad": 2}[result[0]])


def _not_loaded(label: str) -> bool:
    """launchctl 明確答「冇呢個工作」（113）先算；逾時或者權限問題唔可以當冇載入。"""
    try:
        return subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{label}"],
                              capture_output=True, timeout=10, check=False).returncode == 113
    except (OSError, subprocess.SubprocessError):
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--classify", nargs=2, metavar=("LABEL", "EXIT"), help="健康.sh 用：印 等級<TAB>訊息")
    a = ap.parse_args(argv)
    if a.classify:
        label, code = a.classify
        level, msg = classify(label, int(code) if code.lstrip("-").isdigit() else None)
        print(f"{level}\t{msg}")
        return 0
    paused = paused_launchd_labels()
    # 有標記但又裝返／仲載入緊 = 唔算暫停，照報真狀態。
    rows = [{**check(k), "paused": label in paused and not (PLIST_DIR / f"{label}.plist").exists() and _not_loaded(label)}
            for k in sorted(REGISTRY) for label in [f"com.antigravity.{k}"]]
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        for r in rows:
            if r["paused"]:
                print(f"⏸ {r['label']:38s} 刻意暫停（paused-launchd）")
                continue
            if r.get("slot_error"):
                print(f"❌ {r['label']:38s} {r['slot_error']}")
                continue
            mark = ("🆕" if r.get("pending_first_run") else
                    "⚠️" if r["fresh"] and r.get("note") and not r["state"] else
                    "✅" if r["fresh"] and r.get("benign") else
                    "⚠️" if r["fresh"] and (r["state"] or "").lower() == "blocked" and r.get("skipped_locked") else
                    "✅" if r["fresh"] and (r["state"] or "").lower() not in FAILED_STATES else "❌")
            note = (f"扣除睡眠 {r['sleep_hours']:.1f} 小時，計算年齡 {r['effective_age_hours']:.1f} 小時"
                    if r['sleep_data_available'] else "冇睡眠資料" if r['sleep_data_available'] is False else "") or r.get("note") or ""
            print(f"{mark} {r['label']:38s} {r['age_hours']} / {r['max_age_hours']} 鐘  {r['state'] or ''} {note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
