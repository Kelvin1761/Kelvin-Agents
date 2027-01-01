#!/usr/bin/env python3
"""AU Wong Choi 每日自動排程 runner —— 三個 mode，一個入口。

    --mode evening-analyse  19:00 Australia/Sydney
                     1. 分析下一個可用賽日
                     2. 封存預測證據（寫本機；唔 deploy dashboard、唔發 content Telegram）
    --mode evening   22:30 Australia/Sydney
                     1. 覆盤 + 歸檔今日已完成嘅場次
                     2. 即時抓索引、完整分析下一個可用賽日全部場次（唔重用 19:00 輸出）
                     3. 驗證 + 發佈 dashboard + 原有 Telegram
    --mode morning   10:00 Australia/Sydney
                     1. 重新確認場地狀況 / 退出馬 / 換騎師 / 檔位 / 馬匹數
                     2. 有實質變動先重新評分
                     3. 驗證 + 發佈 dashboard

設計取向：**呢個檔淨係做編排**。抽取、Facts/Logic、評分、賽果、覆盤、dashboard
合併、Cloudflare 發佈全部 shell out 去現有命令，所以手動跑同排程跑係同一條路，
唔會有第二套邏輯靜靜咁行開。

⚠️ 網絡紀律（見 `au_wong_choi/SKILL.md`）：sportsbetform 對密集請求會 403，而個
封鎖係**持續**嘅（唔係即時恢復）。所以：預設 25 秒節奏、硬下限 12 秒、撞到穩定
非 200 即刻停低唔重試、抓過一定落 cache。快少少嘅代價唔係「慢啲」，係「今日之
內做唔到嘢」。

⚠️ 賽果嚟源：Sportsbet 賽事頁嘅往績第一行就係嗰場賽果，所以**賽後要重抓一次**
賽事頁（賽前 cache 冇賽果行）。重抓會覆蓋 cache，但 `write_meeting` 本身會丟走
賽後嗰行防洩漏，所以覆蓋唔會污染日後嘅重抽。
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import csv
import fcntl
import hashlib
import io
import json
import math
import os
import re
import errno
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

HERE = Path(__file__).resolve().parent
AU_SKILL = HERE.parent
PROJECT_ROOT = HERE.parents[3]
for _p in (str(PROJECT_ROOT), str(AU_SKILL)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from wongchoi_paths import (  # noqa: E402
    is_snapshot_staging_dir,
    prediction_snapshot_dir,
    AU_RACING,
    AU_RACING_MIRROR,
    atomic_write_text,
    collapse_postponed_sb_meetings,
    sb_archive_meeting_ids_cache_path,
    sb_archive_meeting_ids_read_path,
)

AU_AUTO_SCRIPTS = AU_SKILL / "au_wong_choi_auto" / "scripts"
if str(AU_AUTO_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(AU_AUTO_SCRIPTS))
from au_racing_engine.data_prep import normalise_synthetic_going  # noqa: E402
from au_venue_state import STATE_TIMEZONES, venue_state_exact  # noqa: E402
from au_horse_meetings import (  # noqa: E402
    AWAITING_ARCHIVE, _au_horse_meetings, _venue_key, corpus_contains_meeting,
    corpus_meeting_key, normalise, race_page_plan, venue_from_folder,
)

SHARED_WC = PROJECT_ROOT / ".agents" / "skills"
if str(SHARED_WC) not in sys.path:
    sys.path.insert(0, str(SHARED_WC))
SHARED_RACING_SCRIPTS = SHARED_WC / "shared_racing" / "scripts"
if str(SHARED_RACING_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_RACING_SCRIPTS))
from sportsbet_race_times import (  # noqa: E402
    RACE_START_TIMES_FILE, find_venue, race_times_by_venue, write_race_start_times)
from shared_wong_choi.contracts import Domain  # noqa: E402
from shared_wong_choi.dashboard_publish_lock import inherited_fds, publication_lock, serialized_publication  # noqa: E402
from shared_wong_choi.dashboard_payload_digest import dashboard_digest, payload_digest  # noqa: E402
from shared_wong_choi.domain_evidence import (  # noqa: E402
    ScoringCSVMismatch,
    record_prediction_decision_if_configured,
    record_settlement_for_event,
    scoring_recommendations,
)
from shared_wong_choi.evidence import DecisionState, SettlementState  # noqa: E402
from shared_wong_choi.immutable_snapshot import create_immutable_snapshot, bounded_regular_read  # noqa: E402
from au_run_summary import blend_outcomes  # noqa: E402
import blend_receipt  # noqa: E402  （混合排名收據；冇收據 = 全部照原函數）
from au_research_evidence import (  # noqa: E402
    PROJECTION_NAME,
    SETTLEMENT_STATUS_NAME,
    SETTLEMENT_STATUS_SCHEMA,
    build_feature_projection,
    validate_snapshot_projection,
    capture_settlement_evidence,
    resolve_settlement_evidence,
)

# Observational only: these records are never consulted by publication gates.
SHADOW_ONLY = True


def _shadow_error(runlog, message):
    try:
        counts = runlog.data.setdefault("au_race_versions_shadow", {"errors": 0})
        counts["errors"] += 1
        runlog.warn(("AU race versions shadow: " + message).encode(
            "utf-8", errors="backslashreplace").decode("utf-8"))
    except Exception:  # logging itself must not affect the publishing path
        pass


def _shadow_candidates(runlog, folder, receipt, *, start_folder=None):
    if not SHADOW_ONLY:
        return
    try:
        from au_race_versions import INDEX_PATH, RaceVersions
        manifest = json.loads((Path(receipt["snapshot"]) / "manifest.json").read_text(encoding="utf-8"))
        captured = datetime.fromisoformat(manifest["created_at"])
        try:
            starts = json.loads(((start_folder or folder) / RACE_START_TIMES_FILE).read_text(encoding="utf-8"))["races"]
        except (OSError, ValueError, KeyError) as exc:
            starts = {}
            _shadow_error(runlog, f"{folder.name}: timetable unavailable: {exc}")
        index = RaceVersions(INDEX_PATH, timeout=0)
        for item in receipt["races"]:
            try:
                names = [f"Race_{item['race']}_{suffix}" for suffix in
                         ("Logic.json", "Auto_Analysis.md", "Auto_Scoring.csv")]
                hashes = {row["name"]: row.get("sha256") for row in manifest["files"]}
                item["input_hashes"] = {name: hashes.get(name) for name in names}
                raw_start = starts.get(str(item["race"]))
                start = (datetime.fromtimestamp(float(raw_start), tz=captured.tzinfo)
                         if raw_start is not None else None)
                current = index.get_published(folder.name, item["race"])
                item["expected_id"] = current["prediction_id"] if current else None
                index.write_candidate(folder, item["race"], item["prediction_id"],
                                      Path(receipt["snapshot"]).name, item["manifest_sha256"],
                                      captured, start_at=start)
                if start is not None:
                    item["start_at"] = start.isoformat()
                else:
                    _shadow_error(runlog, f"{folder.name} R{item['race']}: start time missing")
            except Exception as exc:  # noqa: BLE001
                _shadow_error(runlog, f"{folder.name} R{item['race']}: {type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001
        _shadow_error(runlog, f"{folder.name}: {type(exc).__name__}: {exc}")


def _shadow_evidence_dir(meeting_name: str, receipt: dict | None) -> Path | None:
    """Return the meeting directory owning snapshots for a shadow receipt."""
    if not isinstance(receipt, dict):
        return None
    raw = receipt.get("evidence_dir")
    if raw:
        return Path(raw)
    snapshot = receipt.get("snapshot")
    if snapshot:
        candidate = Path(snapshot).parent.parent
        if candidate.name == meeting_name:
            return candidate
    return None


def _shadow_input_matches(folder, item, index=None, entry=None, *, evidence_dir=None):
    hashes = item.get("input_hashes", {})
    if len(hashes) != 3 or not all(hashes.values()):
        return False
    if index is not None or entry is not None:
        from au_race_versions import check_candidate_race
        names = {f"Race_{item['race']}_{s}" for s in ("Logic.json", "Auto_Analysis.md", "Auto_Scoring.csv")}
        if set(hashes) != names:
            return False
        kwargs = ({"evidence_dir": evidence_dir}
                  if evidence_dir is not None and Path(evidence_dir) != Path(folder) else {})
        check_candidate_race(index, folder, item, entry, **kwargs)
    return all(Path(name).name == name and hashlib.sha256((Path(folder) / name).read_bytes()).hexdigest() == sha
               for name, sha in hashes.items())


def _shadow_live_matches_deployment(receipt):
    """Compare verify-live's full payload with this deployment's receipt."""
    return bool(receipt) and dashboard_digest(WORK_DIR / "verify-live.json") == receipt


def _shadow_publish(runlog, meeting_dirs, payload):
    if not SHADOW_ONLY:
        return
    try:
        from au_race_versions import INDEX_PATH, RaceVersions
        receipts_by_meeting: dict[str, dict[str, dict]] = {}
        evidence_by_meeting: dict[str, Path] = {}
        evidence_by_item: dict[tuple[str, str], Path] = {}
        for receipt in runlog.data.get("au_shadow_receipts", []):
            meeting_name = receipt["meeting"]
            bucket = receipts_by_meeting.setdefault(meeting_name, {})
            ev_dir = _shadow_evidence_dir(meeting_name, receipt)
            if ev_dir is not None:
                evidence_by_meeting[meeting_name] = ev_dir
            for item in receipt.get("races", []):
                race_key = str(item["race"])
                bucket[race_key] = item
                if ev_dir is not None:
                    evidence_by_item[(meeting_name, race_key)] = ev_dir
        index = RaceVersions(INDEX_PATH, timeout=0)
        for folder in meeting_dirs:
            folder_path = Path(folder)
            key = archive_dashboard_key(folder_path.name)
            races = race_numbers_in_snapshot((payload.get("races") or {}).get(key))
            items = receipts_by_meeting.get(folder_path.name, {})
            for race in races:
                item = items.get(str(race))
                updated = (runlog.data.get("per_race_refreshed") or {}).get(folder_path.name)
                if (item is None and isinstance(updated, list) and updated
                        and all(type(n) is int and n > 0 and str(n) in items for n in updated)
                        and str(race).isdigit() and int(race) not in updated):
                    # The other races in a partial refresh deliberately have no new
                    # receipt. Only a full match to the previous version is sufficient.
                    try:
                        from au_race_versions import check_carried_race
                        ev_dir = evidence_by_meeting.get(folder_path.name)
                        kwargs = ({"evidence_dir": ev_dir}
                                  if ev_dir is not None and ev_dir != folder_path else {})
                        check_carried_race(index, folder, int(race), payload["races"][key], **kwargs)
                        counts = runlog.data.setdefault("au_race_versions_shadow", {"errors": 0})
                        counts["prior_verified"] = counts.get("prior_verified", 0) + 1
                    except Exception as exc:  # optional audit must not break publication
                        _shadow_error(runlog, f"{folder_path.name} R{race}: matching evidence missing ({type(exc).__name__})")
                    continue
                if not item or "start_at" not in item or "expected_id" not in item:
                    _shadow_error(runlog, f"{folder_path.name} R{race}: matching evidence missing")
                    continue
                try:
                    ev_dir = (evidence_by_item.get((folder_path.name, str(race)))
                              or evidence_by_meeting.get(folder_path.name))
                    kwargs = ({"evidence_dir": ev_dir}
                              if ev_dir is not None and ev_dir != folder_path else {})
                    if not _shadow_input_matches(folder, item, index, payload["races"][key], **kwargs):
                        _shadow_error(runlog, f"{folder_path.name} R{race}: matching evidence missing or inputs changed")
                        continue
                    starts = json.loads((folder_path / RACE_START_TIMES_FILE).read_text(encoding="utf-8"))["races"]
                    start = datetime.fromtimestamp(float(starts[str(race)]), tz=timezone.utc)
                    index.publish(folder_path.name, item["race"], item["prediction_id"],
                                  expected_id=item["expected_id"], start_at=start)
                except Exception as exc:  # noqa: BLE001
                    _shadow_error(runlog, f"{folder_path.name} R{race}: {type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001
        _shadow_error(runlog, f"publish: {type(exc).__name__}: {exc}")


def _shadow_receipt(runlog, folder, snapshot, recommendations, record):
    """All optional shadow work is isolated from the legacy evidence receipt."""
    if not SHADOW_ONLY:
        return
    try:
        races = validate_snapshot_projection(snapshot, recommendations)
        sha = hashlib.sha256((snapshot / "manifest.json").read_bytes()).hexdigest()
        receipt = {"meeting": folder.name, "snapshot": str(snapshot),
                   "evidence_dir": str(folder),
                   "races": [{"race": race, "prediction_id": record.get("prediction_id"),
                              "manifest_sha256": sha} for race in races]}
        json.dumps(receipt)  # optional data must never break a later runlog flush
        if not getattr(runlog, "_au_defer_shadow_candidates", False):
            _shadow_candidates(runlog, folder, receipt)
        runlog.data.setdefault("au_shadow_receipts", []).append(receipt)
    except Exception as exc:  # noqa: BLE001
        _shadow_error(runlog, f"{folder.name}: {type(exc).__name__}: {exc}")

ARCHIVE_ROOT = AU_RACING / "Archive"
# 兩個 CSV 係歸檔之後改嘅歷史庫；鏡像要連佢哋一齊，Drive 邊先算真副本。
MIRRORED_ROOT_FILES = ("AU_Historical_Raw_Race_Results.csv",
                       "AU_Backfill_Race_Results.csv")
DASHBOARD_DIR = PROJECT_ROOT / "Horse_Racing_Dashboard"
LOG_DIR = HERE / "logs"
WORK_DIR = HERE / "work"

CLAW = AU_SKILL / "claw_sportsbet_form.py"
SB_RESULTS = AU_SKILL / "sb_results.py"
_DEFAULT_MEETING_IDS = AU_SKILL / "data" / "sb_archive_meeting_ids.json"
MEETING_IDS = _DEFAULT_MEETING_IDS
AU_ORCH = AU_SKILL / "au_wong_choi" / "scripts" / "au_orchestrator.py"
AU_AUTO_ORCH = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_auto_orchestrator.py"
# Reports can be written before validation fails; only a successful retry clears this.
ANALYSIS_PENDING = ".analysis_pending"
# 19:00 evening-analyse 預熱完成：照寫 `.analysis_pending`（內容以 PREWARM_PENDING 開頭）。
# 咁現有**所有**出單、補發、上板、合併閘（全部已經擋 `.analysis_pending`）自動擋住預熱報告，
# 唔使逐個入口補（Astra 2026-12-21 第七、八輪：`--skip-analysis`、開跑時間改動、合併入口）。
# 另寫獨立 `.prewarm_only`（`.analysis_pending` 可能俾其他失敗原因覆寫）：之後任何非預熱分析
# 見到就當未完成、強制重新抓頁（唔准用 19:00 頁快取）再評分，成功先剷。
PREWARM_PENDING = "Prewarm 19:00 analysis only"
PREWARM_ONLY = ".prewarm_only"


def is_prewarm_only(folder: Path) -> bool:
    return (Path(folder) / PREWARM_ONLY).exists()
REFLECTOR = AU_SKILL / "au_reflector" / "scripts" / "au_reflector_orchestrator.py"
SB_RESULTS_CSV = AU_SKILL / "sb_results_csv.py"
RESULTS_INGEST = (AU_SKILL / "au_wong_choi_auto" / "scripts"
                  / "au_results_ingest.py")
SPEED_SHADOW_MONITOR = (AU_SKILL / "au_wong_choi_auto" / "scripts"
                        / "au_speed_shadow_monitor.py")
SPEED_RECENCY_SHADOW = (AU_SKILL / "au_wong_choi_auto" / "scripts"
                        / "au_speed_recency_shadow.py")
L600_RECENCY_FORWARD = (AU_SKILL / "au_wong_choi_auto" / "scripts"
                        / "au_l600_recency_forward.py")
DRAW_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_draw_forward.py"
OVERSEAS_PROXY_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_overseas_proxy_forward.py"
HEAVY_H2_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_heavy_h2_forward.py"
DEBUT_NEUTRAL_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_debut_neutral_forward.py"
LPOS_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_lpos_forward.py"
AGE_UPNIL_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_age_upnil_forward.py"
PR1_SHADOW_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_pr1_shadow_forward.py"
FQ_FLOOR_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_fq_floor_forward.py"
SPEED_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_speed_forward.py"
S2_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_s2_forward.py"
H1_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_h1_forward.py"
HYP_FORWARD = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_hypothesis_forward.py"
TRAINER_RESIDUAL_TABLE = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_trainer_residual_table.py"
TRAINER_RESIDUAL_SHADOW = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_residual_shadow.py"
PEOPLE_PRIZE_TABLE = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_people_prize_table.py"
SPEED_REFERENCE_TABLE = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_speed_reference_table.py"
SB_FULLTIME_TABLE = AU_SKILL / "au_wong_choi_auto" / "scripts" / "au_sb_full_time_table.py"
CALIBRATION_BOARD = SHARED_RACING_SCRIPTS / "calibration_board.py"
POST_REVIEW = SHARED_RACING_SCRIPTS / "post_review.py"
GENERATE_STATIC = DASHBOARD_DIR / "generate_static.py"
DEPLOY_SH = DASHBOARD_DIR / "deploy.sh"

TIMEZONE = "Australia/Sydney"
LIVE_SNAPSHOT_URL = "https://wongchoi-dashboard.pages.dev/dashboard-data.json"
NEXT_EVENTS_URL = ("https://www.sportsbet.com.au/apigw/sportsbook-racing/Sportsbook/"
                   "Racing/NextEvents?racingFilters=HR_DOMESTIC&groupByFilters=true")
# Full day list. NextEvents only returns the next ~30 races, so on a busy day the
# night meetings never appear in it (2026-10-16: Cranbourne, Sunshine Coast and
# Launceston were dropped as "non-AU"). AllRacing lists every meeting of a date
# with its region; it is the AU-membership authority, NextEvents only adds going.
ALL_RACING_URL = ("https://www.sportsbet.com.au/apigw/sportsbook-racing/Sportsbook/"
                  "Racing/AllRacing/{day}")

MIN_FETCH_DELAY = 12.0
DEFAULT_FETCH_DELAY = 25.0

# Exit codes: 0 ok / 75 暫時性（值得再試）/ 1 硬失敗
EXIT_OK = 0
EXIT_TEMPORARY = 75
EXIT_FAILED = 1
LOCK_WAIT_SECONDS = 2700
# 12:00 午更同早更共用 6 小時 adapter 上限。三次各等 90 分鐘可覆蓋
# 10:00 早更至 16:00，並縮短輪詢以免早更重試搶先。唔會強解鎖。
MIDDAY_LOCK_WAIT_SECONDS = 5400
# 22:30 晚更撞到 19:00 evening-analyse 仲跑緊：有界等 90 分鐘，唔即刻放棄。
EVENING_LOCK_WAIT_SECONDS = 5400
EVENING_MODES = ("evening", "evening-analyse")


class _TerminatedBySignal(BaseException):
    """SIGTERM（例如重開機／launchd stop）中斷時，確保 runlog 記低 interrupted。"""

    def __init__(self, signum: int) -> None:
        super().__init__(f"terminated by signal {signum}")
        self.signum = signum


class TemporaryFailure(RuntimeError):
    """要再試嘅失敗（網絡、rate limit、build/deploy 暫時炸）。"""


# ── run log ─────────────────────────────────────────────────────────────────
class RunLog:
    """結構化 run log。每一步都即刻寫落 disk —— 中途炸都仲有記錄。"""

    def __init__(self, mode: str, review_day: date, path: Path,
                 notify: bool = True):
        self.path = path
        self.notify_enabled = notify
        self.started = time.time()
        # Process-local only. Never trust a receipt from another run or log.
        self._refresh_seals: dict[tuple[Path, int], dict] = {}
        self._refresh_attempts: set[tuple[Path, int]] = set()
        self._pending_refresh_seals: dict[tuple[Path, int], dict] = {}
        # Circuit breaker。一個場次成個抽唔到（穩定 403）之後，餘下嘅場次唔再
        # 出網 —— 個站已經明確講唔得，逐個場次照敲落去等於每場再敲三次門，
        # 而且會令封鎖延長。2026-08-05 實測：Canterbury 7 場全 403 之後，原本
        # 仲會去敲 Cranbourne / Doomben / Hobart / Murray Bridge 共 33 場。
        self.site_refusing = False
        self.outbound_gate_kind: str | None = None
        self.network_unavailable_reason: str | None = None
        self.data: dict = {
            "task_name": f"au-wong-choi-{mode}",
            "mode": mode,
            "timezone": TIMEZONE,
            "review_day": review_day.isoformat(),
            "started_at": stamp(),
            "completed_at": None,
            "status": "running",
            "duration_seconds": None,
            "steps": [],
            "meetings_processed": [],
            "races_archived": [],
            "races_added": [],
            "races_updated": [],
            "scratchings_detected": [],
            "track_changes_detected": [],
            "analysis_changes": [],
            "dashboard_validation": None,
            "cloudflare_deployment": None,
            "errors": [],
            "warnings": [],
            "retries": [],
        }
        self.flush()

    # -- helpers ----------------------------------------------------------
    def step(self, name: str, status: str, **detail) -> None:
        self.data["steps"].append({"step": name, "status": status,
                                   "at": stamp(), **detail})
        log(f"[{name}] {status}" + (f" {compact(detail)}" if detail else ""))
        self.flush()

    def meeting(self, name: str, status: str, **detail) -> None:
        self.data["meetings_processed"].append({"meeting": name, "status": status,
                                                "at": stamp(), **detail})
        log(f"   · {name}: {status}" + (f" {compact(detail)}" if detail else ""))
        self.flush()

    def warn(self, message: str) -> None:
        self.data["warnings"].append({"at": stamp(), "message": message})
        log(f"⚠️  {message}")
        self.flush()

    def error(self, step: str, message: str) -> None:
        self.data["errors"].append({"at": stamp(), "step": step, "message": message})
        log(f"❌ [{step}] {message}")
        self.flush()

    def trip_site_gate(self, where: str) -> None:
        if self.site_refusing:
            return
        self.site_refusing = True
        self.outbound_gate_kind = "site"
        self.network_unavailable_reason = None
        # ⚠️ 唔可以講死「非 200」。呢個閘接受任何 `stop_reason`，而 2026-08-08
        # 嗰次係我哋自己個 Chrome 死咗 —— 個站由頭到尾冇回過一個非 200，但條
        # 訊息叫我（同 Kelvin）去查 Sportsbet 嘅封鎖，查錯咗方向。理由照抄。
        self.warn(f"攞唔到頁，喺 {where} 停低 —— 今次 run 唔再出網攞頁，"
                  f"餘下嘅場次記做 pending，下一次排程再試")
        self.data["steps"].append({"step": "site-gate", "status": "tripped",
                                   "at": stamp(), "where": where})
        self.flush()

    def trip_network_gate(self, where: str) -> None:
        if self.site_refusing:
            return
        # `site_refusing` 暫時保留做「今輪唔再出網」兼容旗標；真正分類由 kind 決定。
        self.site_refusing = True
        self.outbound_gate_kind = "network"
        self.network_unavailable_reason = where
        self.warn(f"本機網絡喺 {where} 重試後仍未恢復 —— 今輪暫停出網，"
                  f"冷卻後會重新連線；唔會當成 sportsbetform 拒絕")
        self.data["steps"].append({"step": "network-gate", "status": "tripped",
                                   "at": stamp(), "where": where})
        self.flush()

    def trip_local_gate(self, where: str) -> None:
        if self.site_refusing:
            return
        # 同 network gate 一樣：今輪唔再出網，冷卻後全新 session 再試。
        self.site_refusing = True
        self.outbound_gate_kind = "local"
        self.network_unavailable_reason = None
        self.warn(f"本機開唔到 Chrome，喺 {where} 停低 —— 唔係 sportsbetform 拒絕；"
                  f"今輪暫停出網，冷卻後用全新 session 再試")
        self.data["steps"].append({"step": "local-gate", "status": "tripped",
                                   "at": stamp(), "where": where})
        self.flush()

    def retry(self, what: str, attempt: int, reason: str) -> None:
        self.data["retries"].append({"at": stamp(), "what": what,
                                     "attempt": attempt, "reason": reason})
        log(f"🔁 retry {what} ({attempt}): {reason}")
        self.flush()

    def finish(self, status: str) -> None:
        self.data["status"] = status
        self.data["completed_at"] = stamp()
        self.data["duration_seconds"] = round(time.time() - self.started, 1)
        self.flush()
        log(f"=== run {status} in {self.data['duration_seconds']}s "
            f"→ {self.path.name} ===")
        self.notify()

    def notify(self) -> None:
        """把結果推去手機。⚠️ `--no-notify` 之下唔出聲 —— 驗證 run 逐個推一條
        「partial」出去，係最快令人開始無視通知嘅做法，而下次真出事就會漏。⚠️ 通知失敗唔可以令 run 失敗 —— 嘢已經做完，
        通知只係報告。所以成段包住，最多喺 log 講一句。"""
        if not getattr(self, "notify_enabled", True):
            log("[notify] 跳過（--no-notify）")
            return
        try:
            sys.path.insert(0, str(HERE))
            import au_notify

            sent = au_notify.send(self.data)
            if sent:
                log(f"[notify] {'; '.join(sent)}")
            # ⚠️ 失敗嗰陣多送一條診斷。真正嘅成本唔係修，係「由發現到有足夠資料
            # 判斷」嗰段 —— 出事時 Kelvin 唔喺電腦前，收到「❌ failed」之後要自己
            # 開機、搵 log、抄過嚟問。呢條訊息就係要消滅嗰一步。
            if self.data.get("status") in ("failed", "partial"):
                import au_diagnose

                text = au_diagnose.diagnose(self.data, au_diagnose.runs())
                au_diagnose.BUNDLE.write_text(text, encoding="utf-8")
                au_notify.push("🔎 " + au_diagnose.phone_summary(text))
        except Exception as exc:  # noqa: BLE001
            log(f"[notify] 送唔出（{type(exc).__name__}: {exc}）—— run 結果不受影響")

    def flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self.path)


def stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def compact(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def log(message: str) -> None:
    # ⚠️ 目的地喺 call 嗰刻讀 env，唔係 import 嗰刻。2026-08-05 實測：跑 pytest
    # 嗰陣，測試嘅 `where="test 第 3 場"`、`$ /usr/bin/true` 全部寫入生產
    # log，插咗入一個 live 晚更 run 中間。run state JSON 有隔離（path 由 caller
    # 傳入），得呢個共用 log 冇 —— 而 log 就係明早唯一嘅診斷來源。
    log_dir = Path(os.environ.get("WC_AU_SCHED_LOG_DIR") or LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)
    line = f"[{stamp()}] {message}"
    print(line, flush=True)
    with (log_dir / "au_daily_schedule.log").open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


# ── 小工具 ──────────────────────────────────────────────────────────────────
def local_today() -> date:
    if ZoneInfo is not None:
        return datetime.now(ZoneInfo(TIMEZONE)).date()
    return datetime.now().date()


def fetch_delay() -> float:
    """節奏。低過硬下限就拉返上去 —— 個下限係實測出嚟嘅，唔係品味。"""
    try:
        wanted = float(os.environ.get("WC_AU_FETCH_DELAY", DEFAULT_FETCH_DELAY))
    except ValueError:
        wanted = DEFAULT_FETCH_DELAY
    return max(wanted, MIN_FETCH_DELAY)


def venue_from_slug(slug: str) -> str:
    return slug.replace("_", " ").title()


def drop_venue_collisions(planned: list[dict],
                          race_starts: dict[str, dict] | None = None
                          ) -> tuple[list[dict], list[str]]:
    """一個 API 馬場只可以有一張 card。回 (保留, 被剔走嘅 slug)。

    ⚠️ 2026-11-03：索引頁有 `sunshine_coast`（7 場）同 `sunshine_coast_poly`
    （5 場），API 淨係有 `Sunshine Coast`（7 場，冇 Poly）。前綴配對令兩個 slug
    都變咗「Sunshine Coast」，共用同一個資料夾 —— 嗰晚 poly 排第二所以被當
    「已分析」跳過；排第一就會將一張 Sportsbet 冇開嘅 5 場 card 寫入去。
    揀法：名字完全對得上嘅優先，再睇場數同 API 對唔對得上；仲係分唔開就全部剔走
    —— 配錯馬場比冇數據差。
    """
    groups: dict[str, list[dict]] = {}
    for plan in planned:
        groups.setdefault(plan["venue"], []).append(plan)
    keep_ids: set[int] = set()
    for venue, group in groups.items():
        if len(group) == 1:
            keep_ids.add(id(group[0]))
            continue
        pick = [p for p in group if _venue_key(p["slug"]) == _venue_key(venue)]
        if len(pick) != 1:
            n_api = len(((race_starts or {}).get(venue) or {}).get("races") or {})
            pick = [p for p in group if n_api and len(p["races"]) == n_api]
        if len(pick) == 1:
            keep_ids.add(id(pick[0]))
    kept = [p for p in planned if id(p) in keep_ids]
    dropped = [p["slug"] for p in planned if id(p) not in keep_ids]
    return kept, dropped


def match_venue(slug: str, api_venues: list[str]) -> str | None:
    """索引頁嘅 slug → API 個馬場名。配唔到回 None。

    ⚠️ 唔可以要求逐字相等。索引頁用縮寫（`murray_bdge`、`mount_isa`），API 出
    全名或者另一個縮寫（`Murray Bridge`、`Mt Isa`）。所以：先展開縮寫再試相等 →
    前綴 → 第一個 token 相等而且只得一個候選。三步都配唔到就當配唔到 ——
    **配錯馬場比冇數據差**，因為會拉錯一個馬場嘅場地狀況入去評分。
    """
    want = _venue_key(slug)
    exact = [v for v in api_venues if _venue_key(v) == want]
    if exact:
        return exact[0]
    # A surface-qualified card cannot use a turf card's ID in either direction.
    # Devonport's sole synthetic course is also listed under its bare name.
    surface_suffixes = ("poly", "polytrack", "synthetic")
    if want == "devonportsynthetic":
        return next((v for v in api_venues if _venue_key(v) == "devonport"), None)
    if want.endswith(surface_suffixes):
        return None
    api_venues = [v for v in api_venues if not _venue_key(v).endswith(surface_suffixes)
                  or (want == "devonport" and _venue_key(v) == "devonportsynthetic")]
    # A compound slug can name two places.  Check all of its components before
    # prefix/first-token fallbacks; otherwise `mindarie_halidon` with both
    # Mindarie and Halidon in the API would silently pick one.
    slug_parts = {
        _venue_key(part) for part in re.split(r"[^A-Za-z0-9]+", slug) if part
    }
    reverse_components = [
        v for v in api_venues
        if len(_venue_key(v)) >= 5 and _venue_key(v) in slug_parts
    ]
    if len(reverse_components) > 1:
        return None
    prefix = [v for v in api_venues
              if len(want) >= 6 and len(_venue_key(v)) >= 6
              and (_venue_key(v).startswith(want) or want.startswith(_venue_key(v)))]
    if len(prefix) == 1:
        return prefix[0]
    head = slug.split("_")[0].lower()
    if len(head) >= 5:
        token = [v for v in api_venues if v.split()[0].lower() == head]
        if len(token) == 1:
            return token[0]
    # 第四步：雙向逐個「部件」比。API 同索引頁任何一邊都可以係複合名：
    # `kensington` ↔ `Randwick-Kensington`，以及 `mindarie_halidon` ↔ `Halidon`。
    # 前三步全部靠成串比或者第一個 token 比，所以兩種方向都要明確處理。
    # ⚠️ 仍然要求**全個名單只得一個**候選 —— 配錯馬場比冇數據差（會拉錯一個
    # 馬場嘅場地狀況入去評分）。所以呢步只可以解決歧義嘅情況，唔可以靠猜。
    if len(want) >= 5:
        component = [
            v for v in api_venues
            if want in {
                _venue_key(part)
                for part in re.split(r"[^A-Za-z0-9]+", v)
                if part
            }
            or (len(_venue_key(v)) >= 5 and _venue_key(v) in slug_parts)
        ]
        if len(component) == 1:
            return component[0]
    return None


def normalise_going(raw: object) -> str:
    """`Soft (5)` / `soft5` / `Good 4` → `Soft 5`；認唔到就回空字串。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    m = re.match(r"([A-Za-z]+)\s*\(?\s*(\d+)?\s*\)?", text)
    if not m:
        return ""
    word = m.group(1).title()
    if word not in {"Good", "Soft", "Heavy", "Firm", "Synthetic", "Slow"}:
        return ""
    grade = int(m.group(2)) if m.group(2) else None
    valid_grades = {
        "Firm": {1, 2},
        "Good": {3, 4},
        "Soft": {5, 6, 7},
        "Heavy": {8, 9, 10},
    }
    # Invalid numbers are commonly the adjacent temperature after flattened
    # HTML (``Track: Good`` + ``25°C``).  Keep the proven surface family but do
    # not publish a fictitious grade.
    if grade is not None and grade not in valid_grades.get(word, set()):
        return word
    return f"{word} {grade}" if grade is not None else word


def run_cmd(cmd: list[str], *, cwd: Path | None = None, timeout: int = 3600,
            env: dict | None = None) -> tuple[int, str]:
    """跑一個命令，回 (returncode, output)。絕不 raise —— 由 caller 決定嚴重性。"""
    log(f"$ {' '.join(str(c) for c in cmd)}")
    merged = os.environ.copy()
    # ⚠️ 所有 subprocess 一律 cache-only。sportsbetform 只行真瀏覽器（見
    # `browser()`），所以任何一段 Python 出網都係「敲一道已經明講唔得嘅門」：
    # 攞唔到嘢，仲會延長封鎖。呢個 env 令 `SportsbetFormFetcher` cache miss
    # 直接回 None，冇任何腳本可以繞過。
    merged["WC_SB_CACHE_ONLY"] = "1"
    # 晚更把 people TTL 設 0，令 `sb_people_stats.refresh` 用啱啱重抽嘅個人頁
    # 更新 cache（cache-only 之下唔會出網，所以呢個純粹係「唔跳過已有 entry」）。
    merged.setdefault("WC_SB_PEOPLE_TTL_DAYS", os.environ.get(
        "WC_SB_PEOPLE_TTL_DAYS", "21"))
    # ⚠️ 一定要 export repo root。`sb_people_stats.cache_path()` 要
    # `from wongchoi_paths import AU_RACING`（AU_RACING 搬去本機之後就更加要），
    # 而 claw 係用 cwd=au_racing 跑，repo root 唔喺 sys.path。缺咗呢個
    # `write_meeting` 個 `except Exception` 會靜靜食咗 ModuleNotFoundError，
    # `_people_cache` 變空，1,064 個 `(LY:)` token 全部寫成 `-`（2026-08-05 實測）。
    existing = merged.get("PYTHONPATH", "")
    root = str(PROJECT_ROOT)
    if root not in existing.split(os.pathsep):
        merged["PYTHONPATH"] = f"{root}{os.pathsep}{existing}" if existing else root
    if env:
        merged.update(env)
    try:
        done = subprocess.run([str(c) for c in cmd], cwd=str(cwd or PROJECT_ROOT),
                              env=merged, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout,
                              check=False,
                              pass_fds=inherited_fds(),  # 持發佈鎖時 deploy.sh 要繼承同一個鎖 fd
                              # ⚠️ 一定要 errors="replace"。`text=True` 係嚴格
                              # UTF-8，而 `stderr=STDOUT` 把兩條 stream 合併 ——
                              # 兩個寫入者交錯就可以把一個多位元組字元切開，
                              # 於是出現孤立嘅 0xef。2026-08-13 實測：一個
                              # UnicodeDecodeError 殺死咗成個晚更 run，而嗰段
                              # 輸出只係 log 用。subprocess 輸出永遠唔應該有能力
                              # 令 run 死。亦要明寫 encoding —— launchd 底下
                              # locale 可能係 POSIX，`text=True` 會退去 ASCII。
                              encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return 124, f"TIMEOUT after {timeout}s"
    out = (done.stdout or "").strip()
    if out:
        for line in out.splitlines()[-40:]:
            log(f"   | {line}")
    return done.returncode, out


# ── Sportsbet ───────────────────────────────────────────────────────────────
def browser(runlog: RunLog):
    """Run-scoped sportsbetform 抓取 session。第一次用先開，run 尾收工。

    2026-11-17 起預設係 `sb_http_fetch.HybridFetcher`：curl_cffi 攞頁（唔開窗、唔使 GUI
    login），寫同一個 cache；HTTP 一被拒絕就轉返 headed 真 Chrome 做埋今次 run。
    實測同瀏覽器版逐項比較嘅結果喺 `sb_http_fetch.py` docstring。

    歷史：2026-08-05 實測 curl_cffi／headless 全部 403，只有 headed 真 Chrome 200
    （`sb_browser_fetch.py` 個表），所以當時只行瀏覽器。`WC_SB_FETCH=browser` 行返舊路。
    """
    if getattr(runlog, "browser_session", None) is None:
        from claw_sportsbet_form import BASE
        from sb_http_fetch import make_fetcher
        # 2026-11-17 起預設唔開 Chrome：curl_cffi 攞同一批 URL、寫同一個 cache，
        # 被拒絕先轉返真 Chrome（`sb_http_fetch.HybridFetcher`）。`WC_SB_FETCH=browser`
        # 行返舊路。origin_candidates 只係舊 caller 參數，兩個 fetcher 都唔用。
        runlog.browser_session = make_fetcher(
            delay=fetch_delay(),
            # 兩個候選：覆盤日索引頁，同今日索引頁。落唔到第一個唔應該令成個
            # run 報廢（起始頁係單點失敗位）。
            origin_candidates=[f"{BASE}/{runlog.data['review_day']}/",
                               f"{BASE}/{local_today().isoformat()}/"],
            log=lambda message: log(f"   {message}"))
    return runlog.browser_session


def close_browser(runlog: RunLog) -> None:
    session = getattr(runlog, "browser_session", None)
    if session is None:
        return
    runlog.step("browser", "closed", requests_made=session.requests_made,
                fetch_mode=type(session).__name__,
                http_fallback=getattr(session, "fallback_reason", None),
                odds_sidecars=getattr(getattr(session, "http", None), "odds_written", None),
                odds_missed=len(getattr(getattr(session, "http", None), "odds_missed", []) or []),
                odds_identity_missed=sorted(set(
                    getattr(getattr(session, "http", None), "identity_missed", []) or [])),
                stop_reason=session.stop_reason,
                network_reason=getattr(session, "network_reason", None),
                launch_reason=getattr(session, "launch_reason", None))
    session.close()
    runlog.browser_session = None


def fetch_page(runlog: RunLog, url: str, *, force: bool = False,
               where: str = "") -> str | None:
    """經真 Chrome 攞一版 sportsbetform。**拒絕**先 trip circuit breaker。

    ⚠️ 「攞唔到」同「個站拒絕」係兩件事。回 None 而冇 `stop_reason` = 單版失敗
    （多數係 timeout），caller 應該跳過呢一版繼續；有 `stop_reason` 先係個站真係
    唔畀入（非 200／攔截頁／連續 timeout），嗰陣先收手。
    """
    if runlog.site_refusing:
        return None
    deadline = vars(runlog).get("_midday_people_deadline")
    if deadline is not None and time.monotonic() >= deadline:
        raise TemporaryFailure("午班預抓時段完結")
    session = browser(runlog)
    html = session.get(url, force=force)
    if html is None and getattr(session, "network_reason", None):
        runlog.trip_network_gate(
            f"{where or url}（{session.network_reason}）"
        )
    elif html is None and getattr(session, "launch_reason", None):
        runlog.trip_local_gate(f"{where or url}（{session.launch_reason}）")
    elif html is None and session.stop_reason:
        runlog.trip_site_gate(f"{where or url}（{session.stop_reason}）")
    return html


def reset_outbound_gate(runlog: RunLog) -> None:
    """冷卻輪之間清走 run + browser 兩層 gate，確保下一輪真係會重試。"""
    runlog.site_refusing = False
    runlog.outbound_gate_kind = None
    runlog.network_unavailable_reason = None
    session = getattr(runlog, "browser_session", None)
    if session is not None and hasattr(session, "reset_gate"):
        session.reset_gate()


def outbound_gate_message(runlog: RunLog, site: str, network: str) -> str:
    """所有用戶可見錯誤都按 typed gate 講真實原因。"""
    kind = getattr(runlog, "outbound_gate_kind", None)
    if kind == "local":
        return LOCAL_GATE_MESSAGE
    return network if kind == "network" else site


LOCAL_GATE_MESSAGE = "本機開唔到 Chrome（多數係記憶體唔夠），唔係個站拒絕；冷卻後再試"


def api_next_events(runlog: RunLog) -> list[dict]:
    """sportsbet.com.au NextEvents → 未來嘅 AU 平地賽事。

    ⚠️ 呢個 API 淨係回最近大約 30 場，所以只可以靠佢知「下一個賽日係幾號、有邊
    幾個馬場、官方場地狀況係乜」，**唔可以**靠佢數一日總共幾場。

    ⚠️ **呢一個仍然行 curl_cffi，係故意嘅，唔係漏咗。** 兩個原因：
      1. 佢係 `sportsbet.com.au`（另一個 host），從來冇封過我哋 —— 被封嘅係
         `sportsbetform.com.au`。
      2. 由 sportsbetform 嗰版 page 去 fetch 呢個 API 係跨域，CORS 會擋住讀 body，
         所以「全部改行瀏覽器」對呢一個 endpoint 技術上做唔到。
    """
    from claw_sportsbet_form import SportsbetFormFetcher
    fetcher = SportsbetFormFetcher(delay=fetch_delay(), use_cache=False,
                                   verbose=False, cache_only=False)
    try:
        response = fetcher.session.get(NEXT_EVENTS_URL, timeout=30)
        payload = response.json() if response.status_code == 200 else None
    except Exception as exc:  # noqa: BLE001
        runlog.warn(f"NextEvents API 攞唔到（{type(exc).__name__}: {exc}）")
        return []
    if not payload:
        runlog.warn("NextEvents API 回空")
        return []
    found: list[dict] = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("id") and node.get("competitionName") and node.get("raceNumber"):
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(payload)
    return [e for e in found if e.get("country") == "Australia"]


# Sportsbet 嘅 event statusCode：'R' = 有賽果，'B' = 取消。2026-10-29 Gatton 七場
# 全部 'B'（場地取消），但 AllRacing 照列，健康檢查就當佢「未分析」、白白補跑一次；
# 10-23 Sunshine Coast Poly、10-24 Doomben 一樣。全場 'B' 先剔，部分取消（'BR'）照留。
ABANDONED_STATUS = "B"


def meeting_is_abandoned(meeting: dict) -> bool:
    """AllRacing meeting 入面每一場都係 'B'（取消）。冇 event 唔算。"""
    codes = [str(e.get("statusCode") or "") for e in meeting.get("events") or []]
    return bool(codes) and all(c == ABANDONED_STATUS for c in codes)


def au_abandoned_meetings(payload: dict) -> list[str]:
    """成個 meeting 取消咗嘅澳洲純種馬場次名。"""
    return sorted({str(m["name"]).strip() for m in _au_horse_meetings(payload)
                   if meeting_is_abandoned(m)})


def au_thoroughbred_meetings(payload: dict) -> list[str]:
    """AllRacing payload → Australian thoroughbred meeting names.

    Only the `horse` section counts (harness and greyhounds reuse venue names,
    e.g. Newcastle harness), and only `regionName == "Australia"`, so NZ and
    same-named overseas tracks (Perth UK, Newcastle UK) stay out.

    Whole-meeting abandonments (every event 'B') are left out too: there is
    nothing to analyse, and counting them made the healthcheck report them as
    unanalysed and spend its one recovery run on them.
    """
    return sorted({str(m["name"]).strip() for m in _au_horse_meetings(payload)
                   if not meeting_is_abandoned(m)})


def au_meeting_first_starts(payload: dict) -> dict[str, int]:
    """AllRacing payload → {venue: first race start (epoch)} for the same meetings
    `au_thoroughbred_meetings` returns."""
    starts: dict[str, int] = {}
    for meeting in _au_horse_meetings(payload):
        if meeting_is_abandoned(meeting):
            continue
        name = str(meeting["name"]).strip()
        for event in meeting.get("events") or []:
            try:
                when = int(event.get("startTime"))
            except (TypeError, ValueError):
                continue
            if name not in starts or when < starts[name]:
                starts[name] = when
    return starts


def au_race_start_times(payload: dict) -> dict[str, dict]:
    """AllRacing payload → {venue: {"races": {"1": epoch}, "abandoned": [3]}}
    for AU meetings. Feeds the dashboard's jump times and 即將開跑 timeline; it
    comes from the AllRacing call this run already makes, so it costs no extra
    request, and the morning run rewrites it, so a re-timed race is picked up."""
    return race_times_by_venue(_au_horse_meetings(payload))


def record_race_start_times(runlog: RunLog, folder: Path | None,
                            venue: str, starts: dict[str, dict]) -> bool:
    """Write one meeting's start times beside its analysis; never fails a run.

    A meeting whose timetable is new or changed is listed in
    `timetables_changed`: the dashboard only shows times once that meeting is
    merged again, and a meeting with no analysis change was never re-merged
    (2026-11-01: three AU meetings published with no times at all).
    """
    path = Path(folder) / RACE_START_TIMES_FILE if folder is not None else None
    try:
        before = path.read_text(encoding="utf-8") if path is not None and path.exists() else None
    except OSError:
        before = None
    ok = write_race_start_times(folder, venue, find_venue(starts, venue, key=_venue_key),
                                warn=runlog.warn)
    try:
        changed = ok and path.read_text(encoding="utf-8") != before
    except OSError:
        changed = False
    if changed:
        listed = runlog.data.setdefault("timetables_changed", [])
        if str(folder) not in listed:
            listed.append(str(folder))
    return ok


def step_race_start_times(runlog: RunLog, day: date) -> list[Path]:
    """Write today's timetable beside every live meeting folder, first thing.

    One AllRacing request, independent of analysis: the copy written inside
    step_analyse_next_day sits behind the sportsbetform index page (the host
    that blocks us) and never runs on the midday pass (--skip-analysis), so a
    blocked index page or a re-timed race used to leave the board with no
    times (2026-11-01: five AU meetings, zero timetables by 10:16).
    Returns the folders whose timetable is new or changed."""
    target = day.isoformat()
    try:
        folders = sorted(f for f in AU_RACING.iterdir()
                         if f.is_dir() and f.name.startswith(target))
    except OSError as exc:
        runlog.warn(f"開跑時間：讀唔到場次目錄（{type(exc).__name__}: {exc}）")
        return []
    if not folders:
        runlog.step("race-start-times", "no-meetings", race_day=target)
        return []
    race_starts: dict[str, dict] = {}
    api_day_meetings(runlog, target, race_starts=race_starts)
    before = set(runlog.data.get("timetables_changed") or [])
    timed, missing = [], []
    for folder in folders:
        # "2026-11-01 Gold Coast Poly Race 1-8" → "Gold Coast Poly": exact
        # match, so Gold Coast turf never takes the Poly card's times.
        name = re.sub(r"\s+Race\s+\d+(?:-\d+)?$", "", folder.name[len(target):]).strip(" _")
        venue = next((v for v in race_starts if _venue_key(v) == _venue_key(name)), None)
        if venue and record_race_start_times(runlog, folder, venue, race_starts):
            timed.append(folder.name)
        else:
            missing.append(folder.name)
    changed = [Path(f) for f in runlog.data.get("timetables_changed") or []
               if f not in before]
    runlog.step("race-start-times", "ok" if timed and not missing else
                ("partial" if timed else "none"), race_day=target,
                timed=len(timed), missing=missing, changed=len(changed))
    if missing:
        runlog.warn(f"開跑時間：{len(missing)} 個場次 AllRacing 配唔到 —— "
                    f"dashboard 唔會有時間：{missing}")
    return changed


def api_day_meetings(runlog: RunLog, day: str,
                     starts: dict[str, int] | None = None,
                     race_starts: dict[str, dict] | None = None, *,
                     observation: dict | None = None) -> list[str]:
    """AU thoroughbred meetings for one date from AllRacing. [] on failure (logged).

    `starts`, when given, is filled with {venue: first race start epoch};
    `race_starts` with every race's start (see au_race_start_times).
    Optional observation is cleared even on failure, so a stale day cannot be reused."""
    if observation is not None:
        observation.clear()
    day_starts = runlog.__dict__.setdefault("_day_starts", {})
    day_starts[day] = None
    from claw_sportsbet_form import SportsbetFormFetcher
    fetcher = SportsbetFormFetcher(delay=fetch_delay(), use_cache=False,
                                   verbose=False, cache_only=False)
    try:
        response = fetcher.session.get(ALL_RACING_URL.format(day=day), timeout=30)
        payload = response.json() if response.status_code == 200 else None
    except Exception as exc:  # noqa: BLE001
        runlog.warn(f"AllRacing API 攞唔到（{type(exc).__name__}: {exc}）")
        return []
    if not payload:
        runlog.warn(f"AllRacing API 回空（{day}）")
        return []
    abandoned = au_abandoned_meetings(payload)
    if abandoned:
        runlog.step("discover", "allracing-abandoned", day=day, venues=abandoned)
    if starts is not None:
        starts.update(au_meeting_first_starts(payload))
    if race_starts is not None:
        race_starts.update(au_race_start_times(payload))
    venues = au_thoroughbred_meetings(payload)
    meetings = [m for m in _au_horse_meetings(payload) if not meeting_is_abandoned(m)]
    observations = {}
    valid = bool(meetings)
    for meeting in meetings:
        events = meeting.get("events") or []
        if not events:
            valid = False
        for event in events:
            start = _parse_start_timestamp(event.get("startTime"))
            number = str(event.get("raceNumber") or "")
            if start is None or not re.fullmatch(r"[1-9]\d*", number):
                valid = False
                continue
            key = (_venue_key(meeting["name"]), int(number))
            # 重複出現嘅同一 event／時間只守一次。識別唔到就保留每個可能開跑時間。
            ident = str(event.get("id") or "")
            records = observations.setdefault(key, [])
            if not re.fullmatch(r"[1-9]\d*", ident) or (ident, start) not in records:
                records.append((ident, start))
    times = {key: tuple(start for _, start in records) for key, records in observations.items()}
    day_starts[day] = times if valid and times else None
    if observation is not None:
        observation.update(payload)
    return venues


EVENING_ABANDONED_DEADLINE = 60.0   # 秒；夜班抓取總時限，逾時就放棄，唔阻出單


class _DetachedLog:
    """畀背景抓取用：逾時之後個 thread 行完都唔會掂到真 runlog。"""

    def __init__(self) -> None:
        self.notes: list[str] = []

    def warn(self, message) -> None:
        self.notes.append(str(message))

    def step(self, *args, **kwargs) -> None:
        pass


def step_evening_abandoned(runlog: RunLog, review_day: date, *,
                           deadline: float = EVENING_ABANDONED_DEADLINE) -> None:
    """夜班核賽果之前：當日、賽果未齊嘅場次，記低 AllRacing 標 'B' 嘅中途取消。

    只寫 `Race_Abandoned_Evening.json`（原子寫入），絕對唔掂 Race_Start_Times.json。
    抓唔到／逾時／唔齊／events id 同原檔唔完全吻合 → 唔寫，只警告。
    讀取一方見 au_timetable_evidence.confirmed_abandoned。"""
    import threading  # noqa: PLC0415
    from au_timetable_evidence import EVENING_ABANDONED_FILE, meeting_id, read_object  # noqa: PLC0415
    day = review_day.isoformat()
    if review_day != local_today():   # 過去日子唔處理
        return
    pending = []
    for folder in sorted(f for f in AU_RACING.iterdir() if f.name.startswith(day)):
        try:   # 一個場次讀唔到（權限、壞編碼、檔案中途消失）唔影響其他場次
            identity = meeting_id(folder.name)
            if folder.is_symlink() or not folder.is_dir() or not identity or identity[0] != day:
                continue
            sheet = folder / "Race_Results_Reflector.md"
            text = sheet.read_text(encoding="utf-8-sig", errors="replace") if sheet.is_file() else ""
            done = {int(n) for n in re.findall(r"^##[ \t]+Race[ \t]+(\d+)\b", text.replace("\r", "\n"),
                                               re.M | re.I)}
            if not set(range(1, identity[2] + 1)) <= done:
                pending.append((folder, identity[1], identity[2]))
        except Exception as exc:  # noqa: BLE001
            runlog.warn(f"夜班取消記錄：{folder.name} 賽果讀唔到，略過（{type(exc).__name__}: {exc}）")
    if not pending:
        runlog.step("evening-abandoned", "none-pending", race_day=day)
        return
    payload: dict = {}
    detached = _DetachedLog()
    worker = threading.Thread(target=api_day_meetings, args=(detached, day),
                              kwargs={"observation": payload}, daemon=True)
    worker.start()
    worker.join(deadline)
    if worker.is_alive() or not payload:
        runlog.warn(f"夜班取消記錄：AllRacing {'逾時' if worker.is_alive() else '攞唔到'}（{day}），"
                    f"今晚唔記中途取消 {'；'.join(detached.notes[-1:])}")
        return
    fetched_at = datetime.now(ZoneInfo(TIMEZONE)).isoformat(timespec="microseconds")
    if fetched_at[:10] != day:
        runlog.warn(f"夜班取消記錄：抓取時已過咗 {day}，唔寫")
        return
    # 合併前先用 au_board_coverage.roster 核原始 meeting：場號唔可以重複、event ID 全日唯一、
    # 狀態碼要認得。同一場號有多過一個 event（B 喺前或喺後）→ 合併會後者覆蓋前者，
    # 令取消狀態同保留嘅 ID 唔係同一筆 event，所以成日唔寫。
    try:
        from au_board_coverage import roster  # noqa: PLC0415
        venues = roster(payload, day)
    except Exception as exc:  # noqa: BLE001 —— Incomplete 或者格式異常一律唔寫
        runlog.warn(f"夜班取消記錄：AllRacing 時間表核對唔過（{type(exc).__name__}: {exc}），今晚唔記中途取消")
        return
    written, skipped = [], []
    for folder, venue, count in pending:
        try:
            races = {str(n) for n in range(1, count + 1)}
            found = [v for k, v in venues.items() if _venue_key(k) == _venue_key(venue)]
            events = found[0].get("events") if len(found) == 1 else None
            abandoned = found[0].get("abandoned") if len(found) == 1 else None
            state, original = read_object(folder / RACE_START_TIMES_FILE)
            old = original.get("events") if state == "ok" else None
            if (not isinstance(events, dict) or set(events) != races
                    or not isinstance(old, dict) or set(old) != races
                    or any(not isinstance(old[k], dict) or type(old[k].get("id")) is not int
                           or type(events[k].get("id")) is not int or old[k]["id"] != events[k]["id"]
                           for k in races)
                    or not isinstance(abandoned, list) or len(set(abandoned)) != len(abandoned)
                    or any(str(n) not in races for n in abandoned)):
                skipped.append(folder.name)
                continue
            # 同晚重跑先變返照跑：要用空清單蓋走上一次嘅取消記錄，唔可以留住舊證據
            if not abandoned and not (folder / EVENING_ABANDONED_FILE).exists():
                continue
            body = {"source": "sportsbet-allracing", "venue": venue, "fetched_at": fetched_at,
                    "events": {k: {"id": events[k]["id"]} for k in sorted(races, key=int)},
                    "abandoned": sorted(abandoned)}
            atomic_write_text(folder / EVENING_ABANDONED_FILE,
                              json.dumps(body, ensure_ascii=False, indent=1))
            written.append(folder.name)
        except Exception as exc:  # noqa: BLE001 —— 一個場次出錯唔阻其他場次
            runlog.warn(f"夜班取消記錄：{folder.name} 寫唔到（{type(exc).__name__}: {exc}）")
    runlog.step("evening-abandoned", "done", race_day=day, written=written, skipped=skipped)
    if skipped:
        runlog.warn(f"夜班取消記錄：{len(skipped)} 個場次時間表唔齊或 events 同原檔對唔上，唔寫：{skipped}")


def events_by_day(events: list[dict]) -> dict[str, dict[str, dict]]:
    """→ {'YYYY-MM-DD': {venue: {going, status, races_seen}}}"""
    out: dict[str, dict[str, dict]] = {}
    tz = ZoneInfo(TIMEZONE) if ZoneInfo else None
    for event in events:
        raw = event.get("startTime")
        try:
            when = datetime.fromtimestamp(int(raw), tz)
        except (TypeError, ValueError, OSError):
            continue
        day = when.date().isoformat()
        venue = str(event.get("competitionName") or "").strip()
        if not venue:
            continue
        slot = out.setdefault(day, {}).setdefault(
            venue, {"going": "", "status_codes": set(), "races_seen": set()})
        going = normalise_going(event.get("trackStatus"))
        if going:
            slot["going"] = going
        slot["status_codes"].add(str(event.get("statusCode") or ""))
        slot["races_seen"].add(int(event.get("raceNumber") or 0))
    for day in out.values():
        for slot in day.values():
            slot["status_codes"] = sorted(slot["status_codes"])
            slot["races_seen"] = sorted(slot["races_seen"])
    return out


def fetch_date_index(runlog: RunLog, day: str, *, force: bool = False) -> dict:
    """`/{YYYY-MM-DD}/` → {slug: {date, meetingId, races}}。缺頁 = 暫時性失敗。"""
    from claw_sportsbet_form import BASE, parse_date_index
    html = fetch_page(runlog, f"{BASE}/{day}/", force=force, where=f"{day} 索引頁")
    if not html:
        raise TemporaryFailure(outbound_gate_message(
            runlog,
            f"攞唔到 {day} 嘅場次索引頁（真 Chrome 開唔到或者個站拒絕）——"
            " 呢個係暫時性，下一個排程會再試",
            f"攞唔到 {day} 嘅場次索引頁（本機網絡未恢復，唔係個站拒絕）——"
            " 冷卻後／下一個排程會再試",
        ))
    index = parse_date_index(html)
    # 索引頁淨係列當日，但 parse 出嚟嘅 date 係 YYYYMMDD，順手核對一次。
    wanted = day.replace("-", "")
    clean = {slug: meta for slug, meta in index.items() if meta.get("date") == wanted}
    if len(clean) != len(index):
        runlog.warn(f"{day} 索引頁有 {len(index) - len(clean)} 個非當日場次，已略過")
    return clean


# ── meeting 目錄 ────────────────────────────────────────────────────────────
def live_meeting_dirs() -> list[Path]:
    """AU_Racing 根目錄下嘅 live meeting folder（未歸檔嘅）。"""
    try:
        return sorted(p for p in AU_RACING.iterdir()
                      if p.is_dir() and re.match(r"^\d{4}-\d{2}-\d{2} ", p.name))
    except OSError as exc:
        raise TemporaryFailure(f"讀唔到 AU_Racing（{type(exc).__name__}: {exc}）") from exc


def archived_meeting_names() -> set[str]:
    try:
        return {p.name for p in ARCHIVE_ROOT.iterdir() if p.is_dir()}
    except OSError:
        return set()


def meeting_day(folder: Path) -> date | None:
    try:
        return date.fromisoformat(folder.name[:10])
    except ValueError:
        return None


def race_numbers(folder: Path) -> list[int]:
    """由 Racecard 檔名數場次 —— 抽取一定寫呢個，Logic 就未必。"""
    numbers = set()
    for path in folder.glob("* Race * Racecard.md"):
        m = re.search(r"Race (\d+) Racecard\.md$", path.name)
        if m:
            numbers.add(int(m.group(1)))
    if not numbers:
        for path in folder.glob("Race_*_Logic.json"):
            m = re.search(r"Race_(\d+)_Logic\.json$", path.name)
            if m:
                numbers.add(int(m.group(1)))
    return sorted(numbers)


def find_meeting_dir(day: str, venue: str) -> Path | None:
    """live 根目錄同 Archive 一齊搵，回最新 mtime 嗰個。"""
    # 精確比：子字串會令 Gold Coast 搵到 Gold Coast Poly 資料夾。
    wanted = _venue_key(venue)
    hits: list[Path] = []
    for root in (AU_RACING, ARCHIVE_ROOT):
        try:
            for folder in root.iterdir():
                if folder.is_dir() and folder.name.startswith(day) \
                        and _venue_key(venue_from_folder(folder.name)) == wanted:
                    hits.append(folder)
        except OSError:
            continue
    if not hits:
        return None
    return sorted(hits, key=lambda p: p.stat().st_mtime_ns, reverse=True)[0]


def meeting_key(day: str, venue: str, n_races: int) -> str:
    """歷史命名慣例：`2026-08-01 Rosehill Gardens Race 1-10`。"""
    return f"{day} {venue} Race 1-{n_races}"


# ── meetingId 對應表 ────────────────────────────────────────────────────────
def mapping_write_path() -> Path:
    """回傳 Sportsbet 場次對應表寫入路徑：寫去資料根 runtime cache，唔再改 repo 追蹤檔。"""
    if MEETING_IDS != _DEFAULT_MEETING_IDS:
        return MEETING_IDS
    return sb_archive_meeting_ids_cache_path()


def mapping_read_path() -> Path:
    """回傳 Sportsbet 場次對應表讀取路徑：先讀資料根 runtime cache，冇就退返 repo seed。"""
    if MEETING_IDS != _DEFAULT_MEETING_IDS:
        return MEETING_IDS
    return sb_archive_meeting_ids_read_path(MEETING_IDS)


def load_mapping() -> dict:
    """載入 Sportsbet 場次對應表：優先讀資料根 runtime cache，冇或損毀先退返 repo seed。"""
    candidates = (mapping_read_path(),)
    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size > 0:
                return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return {}


def save_mapping(mapping: dict) -> dict:
    """用 temp + rename 原子寫去資料根 runtime cache（唔再寫 repo 檔）。呢個檔係 `sb_results.py` 攞賽果嘅唯一索引，寫崩就冇覆盤。

    ⚠️ 保持原本嘅**單行 compact** 格式，方便檢查同對比。
    """
    existing = load_mapping()
    merged = collapse_postponed_sb_meetings({**existing, **mapping})
    if merged == existing:
        return merged
    existing = merged
    payload = json.dumps(existing, ensure_ascii=False, separators=(",", ":"))
    atomic_write_text(mapping_write_path(), payload, encoding="utf-8")
    return merged


def repair_postponed_mapping(meeting_id: str) -> dict:
    """抽價前清走舊改期重複（清理只喺 save_mapping 做；覆核／已配對路徑唔會行 ensure_mapping）。

    身份檢查見到持久表同一 meeting ID 有兩條就拒絕抽價，所以要喺 `race_page_plan` 之前清。
    """
    mapping = load_mapping()
    matches = [v for v in mapping.values() if isinstance(v, dict)
               and str(v.get("meetingId")) == str(meeting_id)]
    if len(matches) <= 1:
        return mapping
    try:
        return save_mapping({})
    except OSError as exc:
        raise TemporaryFailure(f"對應表改期清理寫入失敗：{exc}") from exc


def ensure_mapping(runlog: RunLog, key: str, day: str, slug: str,
                   meeting_id: str, races: list[str]) -> bool:
    """把場次寫入對應表。同名覆寫 = idempotent，唔會出重複 entry。"""
    mapping = load_mapping()
    entry = {"date": day, "slug": slug, "meetingId": str(meeting_id),
             "races": list(races)}
    mapping[key] = entry
    retained = key in save_mapping(mapping)
    runlog.step("mapping-update", "ok" if retained else "removed", meeting=key, races=len(races))
    return retained


def mapping_key_for(folder: Path) -> str | None:
    """meeting folder → 對應表 key。名一樣就直接用，否則靠日期+馬場配。"""
    mapping = load_mapping()
    day = folder.name[:10]
    venue = venue_from_folder(folder.name)
    if folder.name in mapping:
        meta = mapping[folder.name]
        return folder.name if meta.get("date") == day and match_venue(meta.get("slug", ""), [venue]) else None
    wanted = _venue_key(venue)
    matches = [key for key, meta in mapping.items()
               if key[:10] == day and meta.get("date") == day and wanted
               and _venue_key(venue_from_folder(key)) == wanted
               and match_venue(meta.get("slug", ""), [venue])]
    return matches[0] if len(matches) == 1 else None


# ── 賽果 ────────────────────────────────────────────────────────────────────
def refresh_result_pages(runlog: RunLog, key: str) -> dict:
    """賽後重抓賽事頁，令 cache 有賽果行。

    ⚠️ 一定要 bypass cache —— 賽前抓落嚟嘅同一條 URL 冇賽果行，靠 cache 讀
    永遠都係「未跑」。撞到穩定拒絕就即刻停低，唔會敲落去。
    """
    from claw_sportsbet_form import BASE
    mapping = load_mapping()
    meta = mapping.get(key)
    if not meta:
        return {"refreshed": 0, "failed": 0, "reason": "對應表冇呢個場次"}
    if runlog.site_refusing:
        return {"refreshed": 0, "failed": 0, "reason": outbound_gate_message(
            runlog,
            "個站今次 run 已經拒絕，唔敲門",
            "本機網絡今輪未恢復，冷卻後再試",
        )}
    refreshed = failed = 0
    for race_id in meta["races"]:
        # 逐場一版，`force=True` 覆蓋賽前嗰版。`fetch_page` 撞到拒絕會 trip gate。
        html = fetch_page(runlog, f"{BASE}/{meta['meetingId']}/{race_id}/",
                          force=True, where=f"{key} 賽果頁重抓（raceId={race_id}）")
        if html:
            refreshed += 1
            continue
        failed += 1
        break
    return {"refreshed": refreshed, "failed": failed}


def build_results_file(runlog: RunLog, folder: Path, key: str) -> dict:
    """跑 `sb_results.py`。⚠️ 一定要傳 `--meeting-dir`，唔傳會寫落 CWD。"""
    rc, out = run_cmd([sys.executable, SB_RESULTS, "--meeting", key,
                       "--meeting-dir", str(folder), "--date", folder.name[:10]], timeout=1800)
    dest = folder / "Race_Results_Reflector.md"
    if rc != 0 or not dest.exists():
        return {"ok": False, "detail": error_excerpt(out, rc),
                "empty_cache": rc == 1 and "cache 冇任何賽果" in out}
    from au_betting import verified_result_races
    return verified_result_races(folder, dest.read_text(encoding="utf-8"))


# ── 步驟 1：覆盤 + 歸檔 ─────────────────────────────────────────────────────
def dashboard_au_meetings(runlog: RunLog) -> list[dict] | None:
    """live snapshot 上嘅 AU 場次。None = 攞唔到（唔可以安全決定歸檔邊個）。"""
    dest = download_live_snapshot(runlog, WORK_DIR / "live-dashboard-data.json")
    if dest is None:
        return None
    try:
        payload = json.loads(dest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        runlog.warn(f"live snapshot 讀唔到：{exc}")
        return None
    return [{"date": str(m.get("date")), "venue": str(m.get("venue")),
             "key": f"{m.get('date')}|{m.get('venue')}"}
            for m in payload.get("meetings") or []
            if m.get("region") == "au"]


def corpus_meeting_keys() -> set[tuple[str, str]] | None:
    """歷史賽果嘅 (日期, 馬場)；空馬場保守地保護同日所有場次。

    ⚠️ 呢個 CSV 加上 `AU_Racing` **根目錄**嘅 meeting folder 就係 backtest 語料庫
    （`au_archive_calibrator.ARCHIVE_ROOT = AU_RACING`，而且用非遞歸 `iterdir()`）。
    所以「搬入 Archive/」= 由每個 backtest 消失。呢個 guard 就係唔畀自動化
    誤搬語料庫 —— 2026-08-04 實測過一次，33 個場次一鋪清袋。
    """
    import csv
    import signal as signal_module

    path = AU_RACING / "AU_Historical_Raw_Race_Results.csv"

    def _stall(*_):
        raise TimeoutError("Drive read stalled")

    previous = signal_module.signal(signal_module.SIGALRM, _stall)
    signal_module.alarm(90)
    try:
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
            keys = set()
            for row in csv.DictReader(handle):
                day, venue = corpus_meeting_key(row)
                if day:
                    keys.add((day, venue))
            return keys
    except (OSError, ValueError, TimeoutError):
        return None
    finally:
        signal_module.alarm(0)
        signal_module.signal(signal_module.SIGALRM, previous)


# 補漏覆盤只回溯幾多日。收得緊係刻意：`AU_Racing` 根目錄同時係 backtest 語料庫
# （93 個場次），一個「掃晒舊場次」嘅規則會靜靜咁把成個語料庫搬入 Archive/。
REVIEW_BACKFILL_DAYS = 3
# 每晚 Sportsbet 全場賽果只重建最近 N 日（2026-12-03）。以前固定由 2026-07-01 起，
# 場次越嚟越多（12 月 650 個），memo 指紋一變（爬蟲／解析 code 改咗）就要全部重 parse；
# 部 Mac 一忙，1,800 秒只做到 ~200 個，而且由最舊做起 —— 最新幾日嘅賽果反而永遠做唔到，
# 11-21 起十幾晚 partial。語料合併係 add-only，舊場次早已入咗；要重建更早就用 --ingest-from-date。
RESULTS_INGEST_WINDOW_DAYS = 45


def ingest_from_date(args, review_day: date) -> str:
    """明寫 `--ingest-from-date` 就用佢，否則 = 覆盤日前 RESULTS_INGEST_WINDOW_DAYS 日。"""
    if getattr(args, "ingest_from_date", None):
        return args.ingest_from_date
    return (review_day - timedelta(days=RESULTS_INGEST_WINDOW_DAYS)).isoformat()


def unreviewed_local_meetings(review_day: date) -> list[dict]:
    """本機分析好、已經跑完、但 dashboard 從來冇過嘅場次。

    ⚠️ 覆盤名單本來淨係問 dashboard，理由係「錯過一晚，場次仍然掛喺 dashboard，
    下一晚照樣執行」。呢個前提喺**發佈失敗**嗰刻就唔成立：場次從來冇上過
    dashboard，所以永遠唔會排入覆盤。2026-08-07 實測：九個 08-08 場次分析齊咗，
    deploy 撞到 Cloudflare 25 MiB 上限失敗，於是佢哋既冇發佈、亦冇收過賽果、
    亦冇歸檔 —— 三樣嘢一次過靜咗。

    四道收窄，缺一不可：跑完咗、近 REVIEW_BACKFILL_DAYS 日、我哋真係評過分、
    未有覆盤報告。之後照樣行語料庫 guard。
    """
    out: list[dict] = []
    for folder in live_meeting_dirs():
        try:
            day = datetime.strptime(folder.name[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if not (review_day - timedelta(days=REVIEW_BACKFILL_DAYS) <= day <= review_day):
            continue
        if not list(folder.glob("Race_*_Auto_Analysis.md")):
            continue
        if (folder / f"{folder.name}_Reflector_Report.md").exists():
            continue
        key = archive_dashboard_key(folder.name)
        out.append({"key": key, "date": key.split("|")[0],
                    "venue": key.split("|")[1]})
    return out


def step_review_archive(runlog: RunLog, review_day: date, *,
                        no_archive: bool = False) -> list[str]:
    """覆盤 + 歸檔 **dashboard 上** 已跑完嘅場次。

    ⚠️ 揀場次嘅準則係「而家喺 live dashboard 上」，唔係「日期 <= 今日」。
    `AU_Racing` 根目錄同時係 backtest 語料庫，「所有舊場次都歸檔」會靜靜咁
    刪走成個語料庫。dashboard 成員資格同時亦係天然嘅後帳清單 —— 錯過一晚，
    場次仍然掛喺 dashboard，下一晚照樣執行。

    唔會歸檔：冇賽果（腰斷／改期／未出成績）、賽果唔齊、語料庫已收錄。
    """
    runlog.step("review-archive", "start", review_day=review_day.isoformat())
    archived: list[str] = []

    on_dashboard = dashboard_au_meetings(runlog)
    if on_dashboard is None:
        raise TemporaryFailure("攞唔到 live dashboard snapshot —— "
                               "唔知邊個場次應該歸檔，今次唔動任何 folder")

    due = [m for m in on_dashboard
           if m["date"] and date.fromisoformat(m["date"]) <= review_day]
    seen = {m["key"] for m in due}
    missed = [m for m in unreviewed_local_meetings(review_day)
              if m["key"] not in seen]
    if missed:
        runlog.warn(f"本機有 {len(missed)} 個已分析場次跑完咗但 dashboard 從來冇過"
                    f"（大概發佈失敗）—— 一併覆盤：{[m['key'] for m in missed]}")
        due += missed
    runlog.step("review-archive", "dashboard-scan",
                au_on_dashboard=[m["key"] for m in on_dashboard],
                due=[m["key"] for m in due])
    if not due:
        runlog.step("review-archive", "nothing-to-do")
        return archived

    corpus_keys = corpus_meeting_keys()
    if corpus_keys is None:
        runlog.warn("讀唔到歷史賽果 CSV，語料庫 guard 今次唔可用（照行 dashboard 準則）")

    candidates: list[Path] = []
    for meeting in due:
        folder = find_meeting_dir(meeting["date"], meeting["venue"])
        if folder is None:
            runlog.meeting(meeting["key"], "no_local_folder",
                           detail="dashboard 有但本機冇 folder；dashboard build "
                                  "會照 Archive filter 處理")
            continue
        if folder.parent == ARCHIVE_ROOT:
            runlog.meeting(folder.name, "already_archived")
            archived.append(folder.name)
            continue
        if corpus_keys is not None and corpus_contains_meeting(
                corpus_keys, meeting["date"], meeting["venue"]):
            runlog.meeting(folder.name, "archive_blocked_corpus",
                           detail="歷史賽果 CSV 已收錄呢個日期及馬場 —— 搬走會由 "
                                  "backtest 語料庫消失，要人手決定")
            continue
        candidates.append(folder)

    for folder in candidates:
        try:
            outcome = review_one_meeting(runlog, folder, no_archive=no_archive,
                                         today=review_day)
        except TemporaryFailure as exc:
            # 一個場次暫時失敗唔應該停晒其他場次。
            runlog.meeting(folder.name, "temporary_failure", detail=str(exc))
            continue
        except Exception as exc:  # noqa: BLE001
            runlog.meeting(folder.name, "failed", detail=f"{type(exc).__name__}: {exc}")
            runlog.error("review-archive", f"{folder.name}: {exc}")
            continue
        if outcome.get("archived"):
            archived.append(folder.name)
            runlog.data["races_archived"].append(
                {"meeting": folder.name, "races": outcome.get("races", [])})
    runlog.step("review-archive", "done", archived=len(archived),
                candidates=len(candidates))
    return archived


def recent_archived_settlement_candidates(review_day: date) -> list[str]:
    """Return the bounded retry window for settlement evidence repair."""
    candidates = []
    if not ARCHIVE_ROOT.is_dir():
        return candidates
    for folder in ARCHIVE_ROOT.iterdir():
        if not folder.is_dir():
            continue
        try:
            event_day = datetime.strptime(folder.name[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        age = (review_day - event_day).days
        if 0 <= age <= REVIEW_BACKFILL_DAYS:
            candidates.append(folder.name)
    return sorted(candidates)


def step_settlement_evidence(runlog: RunLog, archived: list[str]) -> bool:
    """Link AU outcomes to decisions, including bounded retry/backfill debt."""
    try:
        review_day = date.fromisoformat(str(runlog.data["review_day"]))
    except (KeyError, TypeError, ValueError):
        review_day = date.today()
    backlog = recent_archived_settlement_candidates(review_day)
    meetings = list(dict.fromkeys([*archived, *backlog]))
    if not meetings:
        runlog.step("settlement-evidence", "no_changes")
        return True
    evidence_root = Path(
        os.environ.get(
            "WONGCHOI_CONTROL_STATE_ROOT",
            Path.home() / "WongChoiData" / "WongChoiControl",
        )
    ) / "evidence"
    written = []
    for name in meetings:
        folder = ARCHIVE_ROOT / name
        try:
            evidence = capture_settlement_evidence(
                folder, event_id=name,
                warm_root=Path(os.environ.get(
                    "WC_WARM_ARCHIVE_ROOT", "/Volumes/Kelvin Hardisk 1/WongChoi-Archive",
                )),
            )
            result = record_settlement_for_event(
                domain=Domain.AU,
                event_id=name,
                evidence_root=evidence_root,
                summary=evidence["summary"],
                artifacts=list(evidence["artifacts"]),
                settlement_state=SettlementState(evidence["settlement_state"]),
            )
        except Exception as exc:  # noqa: BLE001
            runlog.error(
                "settlement-evidence", f"{name}: {type(exc).__name__}: {exc}"
            )
            return False
        written.append({"meeting": name, **result})
    runlog.step("settlement-evidence", "ok", meetings=written,
                backfill_candidates=backlog)
    return True


# 賽果最多等幾日。實測 Sportsbet 係當晚就把賽果寫入馬匹往績（08-05 五個場次
# 22:24 已經齊），所以兩日係四倍緩衝。過咗就當「永遠唔會有」——取消／改期嘅場次
# 冇呢個上限會每晚白抽一次賽果頁、永遠 pending_results、永遠霸住 dashboard。
# ⚠️ 呢度故意唔靠索引頁「冇開跑時間」做取消偵測：實測嗰個訊號唔可靠（導覽同頁腳
# 項目一律 parse 成 0 場、`Murray Bridge` 同 `Mt Isa` 配對唔到、隔日索引頁根本冇
# 馬場行）。用一個會假陽性嘅訊號去決定移除場次，代價太大。
RESULTS_GIVE_UP_DAYS = 2


def results_overdue(folder: Path, today: date) -> int | None:
    """賽日過咗幾日（超過上限先回數字，否則 None）。"""
    try:
        day = datetime.strptime(folder.name[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    age = (today - day).days
    return age if age > RESULTS_GIVE_UP_DAYS else None


def date_has_results_elsewhere(day: str, exclude: Path) -> bool:
    """同一個賽日，另一個場次有冇收到賽果？

    ⚠️ 呢個就係「賽果傳播正唔正常」嘅證據。一個場次零賽果有兩個解釋 ——
    成個腰斷，或者賽果仲未傳到 —— 淨睇佢自己分唔到。但**同日另一個場次收到
    賽果**就排除咗第二個：傳播行緊。2026-08-09 Wagga 七場零賽果、零匹馬有當日
    出賽紀錄，而同日四個場次全部收齊並歸檔咗 —— 得一個解釋。
    """
    for base in (AU_RACING, ARCHIVE_ROOT):
        try:
            entries = list(base.glob(f"{day} *"))
        except OSError:
            continue
        for d in entries:
            if d == exclude or not d.is_dir():
                continue
            res = d / "Race_Results_Reflector.md"
            try:
                if res.exists() and res.stat().st_size > 200:
                    return True
            except OSError:
                continue
    return False


def archive_meeting(runlog: RunLog, folder: Path, races: list) -> dict:
    """搬入 Archive/。撞名唔覆蓋 —— 留返俾人手決定。"""
    destination = ARCHIVE_ROOT / folder.name
    if destination.exists():
        runlog.meeting(folder.name, "archive_conflict",
                       detail=f"Archive 已經有 {destination.name}")
        return {"races": races}
    ARCHIVE_ROOT.mkdir(parents=True, exist_ok=True)
    shutil.move(str(folder), str(destination))
    runlog.meeting(folder.name, "archived", races=races)
    return {"archived": True, "races": races}


def write_non_result_settlement(
    folder: Path,
    *,
    settlement_state: SettlementState,
    reason: str,
    expected_races: list[int],
    races_with_results: list[int],
) -> Path:
    """Persist why an archived meeting has no canonical reflector outputs."""
    if settlement_state not in {SettlementState.VOID, SettlementState.UNVERIFIED}:
        raise ValueError("non-result settlement must be void or unverified")
    marker = folder / SETTLEMENT_STATUS_NAME
    payload = {
        "schema_version": SETTLEMENT_STATUS_SCHEMA,
        "event_id": folder.name,
        "settlement_state": settlement_state.value,
        "reason": reason,
        "recorded_at": stamp(),
        "expected_races": sorted(int(race) for race in expected_races),
        "races_with_results": sorted(int(race) for race in races_with_results),
    }
    if marker.exists():
        existing = resolve_settlement_evidence(folder, event_id=folder.name)
        if existing["settlement_state"] != settlement_state.value:
            raise ValueError("existing AU settlement status conflicts with new state")
        return marker
    tmp = marker.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    tmp.replace(marker)
    return marker


def review_one_meeting(runlog: RunLog, folder: Path, *,
                       no_archive: bool = False,
                       today: date | None = None) -> dict:
    # Ingest (including manual runs) must wait for the archive move. Otherwise
    # this review's own partial results can trigger the historical corpus guard.
    (folder / AWAITING_ARCHIVE).touch(exist_ok=True)
    expected = race_numbers(folder)
    key = mapping_key_for(folder)
    if not key:
        # 對應表冇 = 從來未由索引頁解過 ID。試由當日索引補返。
        day = folder.name[:10]
        try:
            index = fetch_date_index(runlog, day)
        except TemporaryFailure as exc:
            index = {}
            reason = f"對應表冇 ID，索引頁又攞唔到：{exc}"
        else:
            reason = "索引頁搵唔到對應馬場"
        slug = index_slug_for(index, folder.name)
        if slug:
            key = folder.name
            ensure_mapping(runlog, key, day, slug, index[slug]["meetingId"],
                           index[slug]["races"])
            mapping = load_mapping()
            if key not in mapping:
                entry = {"date": day, "slug": slug, "meetingId": str(index[slug]["meetingId"]), "races": list(index[slug]["races"])}
                matches = [(candidate, meta) for candidate, meta in mapping.items()
                           if str(meta.get("meetingId")) == entry["meetingId"]]
                if len(matches) == 1 and key not in collapse_postponed_sb_meetings(
                        {key: entry, matches[0][0]: matches[0][1]}, quiet=True):
                    key = matches[0][0]
        if not key:
            overdue = results_overdue(folder, today or local_today())
            if overdue is not None and not (folder / f"{folder.name}_Reflector_Report.md").exists() and not (folder / "Race_Results_Reflector.md").exists():
                runlog.meeting(folder.name, "archived_unresolved", days_overdue=overdue, expected_races=len(expected))
                if no_archive:
                    return {"races": expected}
                write_non_result_settlement(folder, settlement_state=SettlementState.UNVERIFIED, reason="results_overdue_no_results", expected_races=expected, races_with_results=[])
                return archive_meeting(runlog, folder, expected)
            runlog.meeting(folder.name, "pending_results", reason=reason)
            return {}

    report = folder / f"{folder.name}_Reflector_Report.md"
    results = folder / "Race_Results_Reflector.md"

    if not report.exists():
        # ⚠️ 判斷「要唔要重抓賽果頁」一定要睇**覆蓋率**，唔可以睇「賽果檔存唔存在」。
        # 舊寫法係 `if not results.exists(): refresh`，於是一個半份賽果檔（例如
        # 晚更跑嗰陣最後一場仲未跑完）會令之後每次 run 都跳過重抓、由同一份舊
        # cache 重建同一份半份賽果 —— 嗰個場次永遠 partial_results、永遠唔會歸檔、
        # 永遠留喺 dashboard。
        built = build_results_file(runlog, folder, key) if results.exists() \
            else {"ok": False, "races_with_results": []}
        covered = built.get("races_with_results") or []
        refreshed_this_run = False
        if (len(covered) < len(expected) or set(covered).difference(expected)
                or built.get("incomplete_races")):
            refresh = refresh_result_pages(runlog, key)
            if expected and refresh.get("failed") == 0 and refresh.get("refreshed") == len(expected):
                refreshed_this_run = True
            runlog.step("results-refresh", "done", meeting=folder.name,
                        had_before=len(covered), expected=len(expected), **refresh)
            built = build_results_file(runlog, folder, key)
        as_of = today or local_today()
        overdue = results_overdue(folder, as_of)
        day_passed = date.fromisoformat(folder.name[:10]) < as_of
        if day_passed and built.get("empty_cache") and refreshed_this_run and \
                date_has_results_elsewhere(folder.name[:10], folder):
            # 新鮮重抽之後一場賽果都冇，而同日其他場次收到咗 —— 傳播正常，
            # 即係成個場次冇跑過。唔使等兩日上限，第二朝就有答案。
            runlog.warn(f"{folder.name}：新鮮重抽之後零賽果，而同日其他場次已經"
                        f"收到賽果 —— 當成個場次腰斷／棄賽，歸檔")
            runlog.meeting(folder.name, "meeting_abandoned",
                           expected_races=len(expected))
            if no_archive:
                return {"races": expected}
            write_non_result_settlement(
                folder,
                settlement_state=SettlementState.VOID,
                reason="meeting_abandoned",
                expected_races=expected,
                races_with_results=[],
            )
            return archive_meeting(runlog, folder, expected)
        if not built.get("ok"):
            if overdue is not None:
                # 等夠日子都冇賽果 —— 當係取消／改期。搬入 Archive/ 令佢離開
                # dashboard 同停止每晚重抽。Archive/ 唔係刪除，要覆盤可以搬返出嚟。
                runlog.warn(f"{folder.name}：賽日過咗 {overdue} 日仍然冇任何賽果，"
                            f"當係取消／改期 —— 歸檔（唔會有覆盤報告）")
                runlog.meeting(folder.name, "archived_unresolved",
                               days_overdue=overdue, expected_races=len(expected))
                if no_archive:
                    return {"races": expected}
                write_non_result_settlement(
                    folder,
                    settlement_state=SettlementState.UNVERIFIED,
                    reason="results_overdue_no_results",
                    expected_races=expected,
                    races_with_results=[],
                )
                return archive_meeting(runlog, folder, expected)
            runlog.meeting(folder.name, "pending_results",
                           reason=built.get("detail", "賽果生成失敗"),
                           expected_races=len(expected))
            return {}
        reported = set(built["races_with_results"])
        found = sorted(reported.intersection(expected))
        suspect = bool(built.get("incomplete_races") or reported.difference(expected))
        if (len(found) < len(expected) and refreshed_this_run and found
                and day_passed and not suspect):
            # ⚠️ 同一次新鮮抽取入面，部分場次有賽果、部分冇 —— 呢個組合本身就係
            # 證據：有賽果嗰幾場證明咗賽果傳播正常，所以冇賽果嗰幾場係真係冇跑
            # （腰斷／棄賽），唔係「未出」。2026-08-09 Ballarat Synthetic 實測：
            # 八版同一分鐘內抽返，R1–R4 嘅馬最近一戰係 08-09，R5–R8 係七月。
            #
            # 三道收窄缺一不可：頁面**今次真係重抽過**（唔係讀舊 cache）、同場
            # **至少有一場出到賽果**（否則只係傳播未到）、而且賽日已經過去。
            # 冇呢三道就會把「賽果遲咗少少」誤判成腰斷，靜靜咁少報幾場。
            runlog.warn(f"{folder.name}：新鮮重抽之後仍然得 {len(found)}/"
                        f"{len(expected)} 場有賽果，而同場其他場次抽到 —— "
                        f"當餘下嘅係腰斷／棄賽，照覆盤已跑嘅部分")
            runlog.meeting(folder.name, "partial_meeting_abandoned",
                           races_with_results=found,
                           not_run=sorted(set(expected) - set(found)))
        elif len(found) < len(expected) or suspect:
            # 唔齊唔歸檔。可能係腰斷／改期／賽果未出，全部要人手睇。
            if overdue is not None:
                runlog.warn(f"{folder.name}：賽日過咗 {overdue} 日，賽果仍然只有 "
                            f"{len(found)}/{len(expected)} 場 —— 歸檔，唔再等")
                runlog.meeting(folder.name, "archived_unresolved",
                               days_overdue=overdue, races_with_results=found,
                               missing=sorted(set(expected) - set(found)))
                if no_archive:
                    return {"races": expected}
                write_non_result_settlement(
                    folder,
                    settlement_state=SettlementState.UNVERIFIED,
                    reason="results_overdue_partial",
                    expected_races=expected,
                    races_with_results=found,
                )
                return archive_meeting(runlog, folder, expected)
            runlog.meeting(folder.name, "partial_results",
                           expected_races=expected, races_with_results=found,
                           missing=sorted(set(expected) - set(found)))
            return {}
        rc, out = run_cmd([sys.executable, REFLECTOR, str(folder),
                           "--skip-backtest"], timeout=3600)
        if rc != 0 or not report.exists():
            runlog.meeting(folder.name, "reflection_failed",
                           detail=error_excerpt(out, rc))
            return {}
        run_miss_autopsy(runlog, folder)
    else:
        runlog.step("reflection", "skipped-already-done", meeting=folder.name)

    if no_archive:
        runlog.meeting(folder.name, "reviewed_not_archived", races=expected)
        return {"races": expected}

    return archive_meeting(runlog, folder, expected)


MISS_AUTOPSY = (PROJECT_ROOT / ".agents" / "skills" / "shared_racing"
                / "scripts" / "miss_autopsy.py")


def run_miss_autopsy(runlog: RunLog, folder: Path) -> bool:
    """覆盤之後逐場失手做體檢（輸入有問題／擠迫／模型判錯）。

    只做診斷，**唔准**餵返落權重。失敗只記 warning —— 體檢壞咗唔可以阻住歸檔。
    """
    rc, out = run_cmd([sys.executable, str(MISS_AUTOPSY), "--platform", "au",
                       "--meeting", str(folder), "--write", "--append-report"],
                      timeout=600)
    if rc != 0:
        runlog.warn(f"{folder.name}：失手體檢失敗（唔影響覆盤）—— {error_excerpt(out, rc)}")
        runlog.step("miss-autopsy", "failed", meeting=folder.name)
        return False
    runlog.step("miss-autopsy", "done", meeting=folder.name)
    return True


def step_ingest_results(runlog: RunLog, *, from_date: str) -> bool:
    """Fold newly-reflected results into `AU_Historical_Raw_Race_Results.csv`.

    That CSV is the corpus every backtest, calibration and matrix re-fit joins
    against. It used to be fed by a Racenet driver; when Racenet was removed the
    replacement (`sb_results.py`) only wrote the per-meeting
    `Race_Results_Reflector.md`, and `sb_results_csv.py` — which does build a
    calibrator-shaped file — was wired only into the forward monitor's work
    directory. Nothing wrote the corpus, and nothing complained: the CSV silently
    stopped at 2026-07-08 and every harness quietly evaluated a five-week-old
    sample until it was noticed on 2026-08-16.

    Two sources, best first. `sb_results_csv.py` reads the Sportsbet cache and
    carries the WHOLE field (~9.9 runners/race); the reflector fallback is
    usually truncated at 4th or 6th but reaches meetings the cache id map does
    not. `au_results_ingest.py` merges both additively and idempotently, so
    re-running is safe and a failure here only delays ingestion — it never
    corrupts the corpus.
    """
    runlog.step("ingest-results", "start", from_date=from_date)
    try:
        WORK_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        runlog.warn(f"Results ingest 工作目錄建立唔到：{exc}")
        runlog.step("ingest-results", "failed", detail=str(exc))
        return False

    sb_csv = WORK_DIR / "results-ingest-sportsbet.csv"
    command = [sys.executable, str(RESULTS_INGEST), "--apply"]
    rc, out = run_cmd(
        [sys.executable, str(SB_RESULTS_CSV), "--out", str(sb_csv),
         "--from-date", from_date, "--mapping", str(mapping_read_path()),
         # 逐場次 memo：cache 同解析 code 冇變就唔再 parse（輸出逐 byte 一樣）。
         # 冇呢個，每晚重 parse ~5,100 場，~15 分鐘 CPU 換嚟「new rows: 0」。
         "--memo", str(WORK_DIR / "results-ingest-sportsbet.memo.json")],
        timeout=1800)
    full_field_ok = rc == 0 and sb_csv.exists() and sb_csv.stat().st_size > 0
    if full_field_ok:
        command += ["--sb-csv", str(sb_csv)]
    else:
        # Not fatal: the reflector path still covers these meetings, just with
        # fewer finishers per race.  It is still a DEGRADED run: callers must
        # propagate False so launchd/healthcheck cannot report a false green.
        detail = error_excerpt(out, rc)
        runlog.warn("Sportsbet 全場賽果重建失敗，只用 reflector 補"
                    f"（每場跑手會少啲）：{detail}")

    rc, out = run_cmd(command, timeout=1800)
    if rc != 0:
        detail = error_excerpt(out, rc)
        runlog.warn(f"賽果摺返語料庫失敗：{detail}")
        runlog.step("ingest-results", "failed", detail=detail)
        return False

    added = 0
    for line in (out or "").splitlines():
        match = re.search(r"new rows to add\s*:\s*(\d+)", line)
        if match:
            added = int(match.group(1))
    time_rc, time_out = run_cmd([sys.executable, str(RESULTS_INGEST.parent / "au_result_times.py"), "--apply"], timeout=900)
    time_fields = {}
    if time_rc != 0:
        runlog.warn(f"賽果時間補填失敗：{error_excerpt(time_out, time_rc)}")
    else:
        match = re.search(r"^times filled: (\d+)\s*$", time_out or "", re.M)
        if match:
            time_fields["times_filled"] = int(match.group(1))
    runlog.step("ingest-results", "ok" if full_field_ok else "partial",
                rows_added=added, full_field=full_field_ok, **time_fields,
                detail=None if full_field_ok else "reflector fallback only")
    return full_field_ok


def step_speed_recency_shadow(runlog: RunLog) -> bool:
    """EXP-20261009-05 第二盲測組：同 EXP-20260927-02 共用 terminal 同 2,000 場門檻。
    未夠數只記場數；揭盲之後記判決。研究用，失敗唔阻 live 分析。"""
    status_path = WORK_DIR / "au-speed-recency-shadow-status.json"
    rc, out = run_cmd([sys.executable, str(SPEED_RECENCY_SHADOW), "--data-root", str(AU_RACING),
                       "--output", str(status_path)], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        runlog.warn(f"速度第二盲測組更新失敗（唔影響 live 排名）：{detail}")
        runlog.step("speed-recency-shadow", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.step("speed-recency-shadow", "failed", detail=str(exc))
        return False
    evaluation = status.get("evaluation") or {}
    runlog.step("speed-recency-shadow", status.get("state", "unknown"),
                races=status.get("races_collected", 0),
                outcomes_visible=bool(status.get("outcomes_visible")),
                verdict=evaluation.get("verdict", ""))
    # 揭盲之後唔再 runlog.warn（2026-11-25）：判決已記喺上面個 step，夠數 Telegram 由
    # au_forward_tracker 推一次（winning_time_blind，已推），WinningTime 亦已喺
    # EXP-20261124-40 上線。以前晚晚 warn 一次，令 evening 由 11-14 起每晚 partial／
    # 退出碼 75，AU 30 日 SLO 跌到 ~60%。
    return True


def step_draw_forward(runlog: RunLog) -> bool:
    """EXP-20261102-08 forward 監察：大場次檔位分（實驗性上線）有檔位 vs 冇檔位。
    未夠數每晚寫累計描述（interim）；夠 1,000 場判一次並凍結，夠數由 forward tracker 推 Telegram。
    失敗唔阻 live 分析，永遠唔會自動改模型。"""
    status_path = WORK_DIR / "au-draw-forward-status.json"
    rc, out = run_cmd([sys.executable, str(DRAW_FORWARD), "--data-root", str(AU_RACING),
                       "--output", str(status_path)], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        runlog.warn(f"檔位 forward 更新失敗（唔影響 live 排名）：{detail}")
        runlog.step("draw-forward", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.step("draw-forward", "failed", detail=str(exc))
        return False
    interim = status.get("interim") or {}
    runlog.step("draw-forward", status.get("state", "unknown"), races=status.get("races_collected", 0),
                target=status.get("target_races"), keep=(status.get("evaluation") or {}).get("keep"),
                gold_with_draw=(interim.get("with_draw") or {}).get("gold"),
                gold_without_draw=(interim.get("without_draw") or {}).get("gold"))
    return True


def step_overseas_proxy_forward(runlog: RunLog) -> bool:
    """EXP-20261102-12 forward 監察：英愛法往績馬近績質素分由官方讓磅分推算（實驗性上線）有代理 vs 冇代理。
    只計有代理馬嘅場次；未夠數每晚寫累計描述（interim）；夠 100 場判一次並凍結，夠數由 forward tracker 推
    Telegram。失敗唔阻 live 分析，永遠唔會自動改模型。"""
    status_path = WORK_DIR / "au-overseas-proxy-forward-status.json"
    rc, out = run_cmd([sys.executable, str(OVERSEAS_PROXY_FORWARD), "--data-root", str(AU_RACING),
                       "--output", str(status_path)], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        runlog.warn(f"外地馬讓磅分代理 forward 更新失敗（唔影響 live 排名）：{detail}")
        runlog.step("overseas-proxy-forward", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.step("overseas-proxy-forward", "failed", detail=str(exc))
        return False
    interim = status.get("interim") or {}
    runlog.step("overseas-proxy-forward", status.get("state", "unknown"), races=status.get("races_collected", 0),
                target=status.get("target_races"), keep=(status.get("evaluation") or {}).get("keep"),
                rank_error_with=(interim.get("with_proxy") or {}).get("proxy_rank_error"),
                rank_error_without=(interim.get("without_proxy") or {}).get("proxy_rank_error"))
    return True


def step_heavy_h2_forward(runlog: RunLog) -> bool:
    """EXP-20261105-06 forward：今場大爛地，近績質素分用返 C2 之前嘅舊公式（H2）vs live C2。
    只計 C2 上線後嘅大爛地場次；未夠數每晚寫累計描述（interim）；夠 200 場判一次並凍結，夠數由 forward tracker 推
    Telegram。失敗唔阻 live 分析，永遠唔會自動改模型。"""
    status_path = WORK_DIR / "au-heavy-h2-forward-status.json"
    rc, out = run_cmd([sys.executable, str(HEAVY_H2_FORWARD), "--data-root", str(AU_RACING),
                       "--output", str(status_path)], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        runlog.warn(f"大爛地 H2 forward 更新失敗（唔影響 live 排名）：{detail}")
        runlog.step("heavy-h2-forward", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.step("heavy-h2-forward", "failed", detail=str(exc))
        return False
    interim = status.get("interim") or {}
    runlog.step("heavy-h2-forward", status.get("state", "unknown"), races=status.get("races_collected", 0),
                target=status.get("target_races"), adopt_h2=(status.get("evaluation") or {}).get("adopt_h2"),
                top2_changed=interim.get("top2_changed"))
    return True


def step_sb_betfair_forward(runlog: RunLog) -> bool:
    """EXP-20261121-31 紙上 forward：頭兩選 Sportsbet 位賠明顯高過 Betfair（≥1.10 倍）係咪訊號。
    每晚凍結新一批頭兩選（賽日第一個早更價）同結算；未夠數只報數量（盲測）；高價組夠 1,000 注判一次並凍結，
    夠數由 forward tracker 推 Telegram。只係研究，唔會落注、唔郁排名。"""
    rc, out = run_cmd([sys.executable, str(HERE / "au_sb_betfair_forward.py"), "--work-dir", str(WORK_DIR)],
                      timeout=900)
    if rc != 0:
        detail = error_excerpt(out, rc)
        runlog.warn(f"Sportsbet 對 Betfair forward 更新失敗（唔影響 live）：{detail}")
        runlog.step("sb-betfair-forward", "failed", detail=detail)
        return False
    runlog.step("sb-betfair-forward", "ok", detail=(out or "").strip().splitlines()[-1:])
    return True


def step_debut_neutral_forward(runlog: RunLog) -> bool:
    """EXP-20261105-09 forward 監察：初出馬冇證據穩定性分 52.4 → 60（實驗性上線）上線版 vs 舊值。
    只計有初出路徑馬嘅場次；未夠數每晚寫累計描述（interim）；夠 700 場判一次並凍結，夠數由 forward tracker 推
    Telegram。失敗唔阻 live 分析，永遠唔會自動改模型。"""
    status_path = WORK_DIR / "au-debut-neutral-forward-status.json"
    rc, out = run_cmd([sys.executable, str(DEBUT_NEUTRAL_FORWARD), "--data-root", str(AU_RACING),
                       "--output", str(status_path)], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        runlog.warn(f"初出馬 D1 forward 更新失敗（唔影響 live 排名）：{detail}")
        runlog.step("debut-neutral-forward", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.step("debut-neutral-forward", "failed", detail=str(exc))
        return False
    interim = status.get("interim") or {}
    runlog.step("debut-neutral-forward", status.get("state", "unknown"), races=status.get("races_collected", 0),
                target=status.get("target_races"), keep=(status.get("evaluation") or {}).get("keep"),
                horses_moved=interim.get("horses_ability_moved"))
    return True


def step_pr1_shadow_forward(runlog: RunLog) -> bool:
    """EXP-20261122-05 PR1（輸距＋負磅表現評分）shadow：live + 0.148 ×（PR1 − 場均），唔郁排名。
    11-23 起夠 1,000 場判一次（Good 同頭二選有中 CI 下界都 > 0 = PASS）並凍結；未夠數只報數量。"""
    status_path = WORK_DIR / "au-pr1-shadow-forward-status.json"
    rc, out = run_cmd([sys.executable, str(PR1_SHADOW_FORWARD), "--data-root", str(AU_RACING),
                       "--output", str(status_path)], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        runlog.warn(f"PR1 shadow forward 更新失敗（唔影響 live）：{detail}")
        runlog.step("pr1-shadow-forward", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.step("pr1-shadow-forward", "failed", detail=str(exc))
        return False
    runlog.step("pr1-shadow-forward", status.get("state", "unknown"), races=status.get("races_collected", 0),
                target=status.get("target_races"))
    return True


def step_speed_forward(runlog: RunLog) -> bool:
    """EXP-20261124-42 WinningTime 速度分（2026-11-24 實驗性上線）退回監察：上線版 vs 冇速度分。
    11-25 起夠 1,000 場用 log-loss 尺 v2 判一次並凍結；失敗唔阻 live，永遠唔會自動改模型。"""
    try:
        status_path = WORK_DIR / "au-speed-forward-status.json"
        rc, out = run_cmd([sys.executable, str(SPEED_FORWARD), "--data-root", str(AU_RACING),
                           "--output", str(status_path)], timeout=1800)
        if rc != 0 or not status_path.exists():
            detail = error_excerpt(out, rc)
            runlog.warn(f"速度分 forward 更新失敗（唔影響 live）：{detail}")
            runlog.step("speed-forward", "failed", detail=detail)
            return False
        status = json.loads(status_path.read_text(encoding="utf-8"))
        runlog.step("speed-forward", status.get("state", "unknown"), races=status.get("races_collected", 0),
                    target=status.get("target_races"))
        # Kelvin 2026-12-22：1,000 場判 REJECT（CI 跨零）但未觸發撤回，決定繼續上住、延到 2,000 場再判。
        # 1,000 場判決保持凍結；2,000 場用同一把尺同撤回準則另寫一個狀態檔。
        ext_path = WORK_DIR / "au-speed-forward-2000-status.json"
        rc, out = run_cmd([sys.executable, str(SPEED_FORWARD), "--data-root", str(AU_RACING),
                           "--output", str(ext_path), "--target-races", "2000"], timeout=1800)
        if rc != 0 or not ext_path.exists():
            detail = error_excerpt(out, rc)
            runlog.warn(f"速度分 2,000 場 forward 更新失敗（唔影響 live）：{detail}")
            runlog.step("speed-forward-2000", "failed", detail=detail)
            return False
        ext = json.loads(ext_path.read_text(encoding="utf-8"))
        runlog.step("speed-forward-2000", ext.get("state", "unknown"), races=ext.get("races_collected", 0),
                    target=ext.get("target_races"))
        return True
    except Exception as exc:  # noqa: BLE001 — forward 監察點都唔可以截停晚更
        runlog.step("speed-forward", "failed", detail=f"{type(exc).__name__}: {exc}")
        return False


def step_s2_forward(runlog: RunLog) -> bool:
    """EXP-20261127-03 S2（2026-11-27 上線）退回監察：上線版 vs 冇 S2。
    11-28 起夠 1,000 場用 log-loss 尺 v2 判一次並凍結；失敗唔阻 live，永遠唔會自動改模型。"""
    try:
        status_path = WORK_DIR / "au-s2-forward-status.json"
        rc, out = run_cmd([sys.executable, str(S2_FORWARD), "--data-root", str(AU_RACING),
                           "--output", str(status_path)], timeout=1800)
        if rc != 0 or not status_path.exists():
            detail = error_excerpt(out, rc)
            runlog.warn(f"S2 forward 更新失敗（唔影響 live）：{detail}")
            runlog.step("s2-forward", "failed", detail=detail)
            return False
        status = json.loads(status_path.read_text(encoding="utf-8"))
        runlog.step("s2-forward", status.get("state", "unknown"), races=status.get("races_collected", 0),
                    target=status.get("target_races"))
        return True
    except Exception as exc:  # noqa: BLE001 — forward 監察點都唔可以截停晚更
        runlog.step("s2-forward", "failed", detail=f"{type(exc).__name__}: {exc}")
        return False


def step_h1_forward(runlog: RunLog) -> bool:
    """EXP-20261125-11 預先登記 forward（shadow）：H1 試閘＋備戰分加重，w 凍結（frozen.json sha256）。
    每晚 `status`（盲：只報數量）；第一次同時夠 30 賽日＋1,000 場就 `evaluate` 一次（m3 追市場軌）並凍結。
    唔郁排名、永遠唔會自動改模型。失敗只 log＋runlog.step，唔 runlog.warn（warning 會令 evening 變 partial，
    同 step_calibration_shadow 一樣）。"""
    status_path = WORK_DIR / "au-h1-forward-status.json"
    try:
        status = json.loads(status_path.read_text(encoding="utf-8")) if status_path.exists() else {}
        if status.get("evaluation"):
            runlog.step("h1-forward", "evaluated", races=status.get("races_collected", 0),
                        verdict=(status.get("evaluation") or {}).get("verdict"))
            return True
        for command in ("status", "evaluate"):
            rc, out = run_cmd([sys.executable, str(H1_FORWARD), command, "--data-root", str(AU_RACING),
                               "--output", str(status_path)], timeout=3600)
            if rc != 0 or not status_path.exists():
                detail = error_excerpt(out, rc)
                log(f"⚠️  H1 試閘＋備戰 forward {command} 失敗（唔影響 live）：{detail}")
                runlog.step("h1-forward", "failed", detail=detail, command=command)
                return False
            status = json.loads(status_path.read_text(encoding="utf-8"))
            if not status.get("ready"):
                break
        runlog.step("h1-forward", status.get("state", "unknown"), races=status.get("races_collected", 0),
                    days=status.get("race_days", 0), target=status.get("target_races"))
        return True
    except Exception as exc:  # noqa: BLE001 — forward 監察點都唔可以截停晚更
        log(f"⚠️  H1 試閘＋備戰 forward 失敗（唔影響 live）：{type(exc).__name__}: {exc}")
        runlog.step("h1-forward", "failed", detail=f"{type(exc).__name__}: {exc}")
        return False


def _hyp_listing(out: str) -> dict | None:
    """`au_hypothesis_forward.py list` 嘅 JSON 行（靜態＋自學登記 arm）。搵唔到 = None。"""
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                doc = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(doc, dict) and isinstance(doc.get("arms"), list) \
                    and all(isinstance(x, str) and x for x in doc["arms"]):
                return doc
    return None


HYP_REGISTRY_ALERT_STATE = "au-hyp-registry-alert.json"


def _hyp_registry_alert(runlog: RunLog, listing: dict) -> None:
    """自學登記鏈斷（registry_error）或者有 arm 被隔離：推 primary，同一個問題只推一次（送達先記帳）。
    靜態 arm 照跑，唔影響 live。"""
    problems = []
    if listing.get("registry_error"):
        problems.append(f"登記鏈讀唔到，自學 arm 全部暫停：{listing['registry_error']}")
    for item in listing.get("rejected") or []:
        problems.append(f"自學 arm {item.get('arm_id')} 被隔離：{item.get('reason')}")
    path = WORK_DIR / HYP_REGISTRY_ALERT_STATE
    try:
        sent = set(json.loads(path.read_text(encoding="utf-8")).get("sent") or [])
    except (OSError, json.JSONDecodeError, AttributeError):
        sent = set()
    new = [x for x in problems if x not in sent]
    if not new:
        return
    # 全部一次過送（Telegram 會自己分段）；送達先記帳，冇一項會因為截斷而漏報（Sol r1）
    if alert_now(runlog, "🧪 AU 自學 forward（shadow，唔影響 live）\n" + "\n".join(new)) is True:
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"sent": sorted(sent | set(new))}, ensure_ascii=False, indent=1), encoding="utf-8")


def step_hyp_forward(runlog: RunLog) -> bool:
    """通用假設 forward（`au_hypothesis_forward.ARMS`：H2 EXP-20261126-01、H3 EXP-20261126-02 …）。
    逐個 arm `nightly --arm`（各自 timeout，一個卡住唔拖死其他）：status（盲），夠數就 evaluate 一次並凍結。
    唔郁排名、永遠唔自動改模型。失敗只 log＋runlog.step，唔 runlog.warn（同 step_h1_forward）。"""
    try:
        rc, out = run_cmd([sys.executable, str(HYP_FORWARD), "list", "--work-dir", str(WORK_DIR)], timeout=120)
        listing = _hyp_listing(out) if rc == 0 else None
        arms = listing["arms"] if listing else []
        if listing:
            _hyp_registry_alert(runlog, listing)
        if not arms:
            detail = error_excerpt(out, rc)
            log(f"⚠️  假設 forward 列唔到 arm（唔影響 live）：{detail}")
            runlog.step("hyp-forward", "failed", detail=detail)
            return False
        ok = True
        for arm in arms:
            rc, out = run_cmd([sys.executable, str(HYP_FORWARD), "nightly", "--arm", arm, "--data-root", str(AU_RACING),
                               "--work-dir", str(WORK_DIR)], timeout=3600)
            if rc != 0:
                ok = False
                detail = error_excerpt(out, rc)
                log(f"⚠️  假設 forward {arm} 失敗（唔影響 live）：{detail}")
                runlog.step("hyp-forward", "failed", arm=arm, detail=detail)
            else:
                runlog.step("hyp-forward", "ok", arm=arm, detail=(out or "").strip()[-200:])
        return ok
    except Exception as exc:  # noqa: BLE001 — forward 監察點都唔可以截停晚更
        log(f"⚠️  假設 forward 失敗（唔影響 live）：{type(exc).__name__}: {exc}")
        runlog.step("hyp-forward", "failed", detail=f"{type(exc).__name__}: {exc}")
        return False


def step_fq_floor_forward(runlog: RunLog) -> bool:
    """EXP-20261124-20 近績質素分 SD 下限（F1，2026-11-24 上線）退回監察：上線版 vs 冇下限。
    11-25 起夠 1,000 場用 log-loss 尺 v2 判一次並凍結；未夠數只報數量。失敗唔阻 live，永遠唔會自動改模型。"""
    try:
        return _step_fq_floor_forward(runlog)
    except Exception as exc:  # noqa: BLE001 — forward 監察點都唔可以截停晚更
        runlog.step("fq-floor-forward", "failed", detail=f"{type(exc).__name__}: {exc}")
        return False


def _step_fq_floor_forward(runlog: RunLog) -> bool:
    status_path = WORK_DIR / "au-fq-floor-forward-status.json"
    rc, out = run_cmd([sys.executable, str(FQ_FLOOR_FORWARD), "--data-root", str(AU_RACING),
                       "--output", str(status_path)], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        runlog.warn(f"近績 SD 下限 forward 更新失敗（唔影響 live）：{detail}")
        runlog.step("fq-floor-forward", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.step("fq-floor-forward", "failed", detail=str(exc))
        return False
    runlog.step("fq-floor-forward", status.get("state", "unknown"), races=status.get("races_collected", 0),
                target=status.get("target_races"))
    return True


def step_age_upnil_forward(runlog: RunLog) -> bool:
    """EXP-20261121-37 forward shadow：老馬（8 歲以上 −3.46）同休後第二仗 0 上名（−1.93），幅度凍結。
    2026-11-22 起新賽事先扣；夠 1,000 場用 log-loss 尺逐個 arm 判一次並凍結（Holm 2），夠數由 forward tracker 推 Telegram。
    未夠數只報數量（盲測）。失敗唔阻 live 分析，永遠唔會自動改模型。"""
    status_path = WORK_DIR / "au-age-upnil-forward-status.json"
    rc, out = run_cmd([sys.executable, str(AGE_UPNIL_FORWARD), "--data-root", str(AU_RACING),
                       "--output", str(status_path)], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        runlog.warn(f"老馬／休後第二仗 forward 更新失敗（唔影響 live 排名）：{detail}")
        runlog.step("age-upnil-forward", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.step("age-upnil-forward", "failed", detail=str(exc))
        return False
    runlog.step("age-upnil-forward", status.get("state", "unknown"), races=status.get("races_collected", 0),
                target=status.get("target_races"))
def step_trainer_residual_table(runlog: RunLog) -> bool:
    """練馬師剩餘表現表（EXP-20261122-02，實驗性上線 2026-11-22）：賽果摺入之後、分析下一日之前重建。
    失敗就沿用舊表（引擎照讀；表只會少咗最近一日），唔阻 live 分析。"""
    # WinningTime 速度分參考表（EXP-20261124-40，練馬師表之前、獨立於佢；失敗沿用舊表，引擎冇表 = 速度分 0）
    rc_s, out_s = run_cmd([sys.executable, str(SPEED_REFERENCE_TABLE), "--data-root", str(AU_RACING)], timeout=1200)
    if rc_s != 0:
        runlog.warn(f"速度參考表重建失敗（沿用舊表）：{error_excerpt(out_s, rc_s)}")
        runlog.step("speed-reference-table", "failed", detail=error_excerpt(out_s, rc_s))
    else:
        runlog.step("speed-reference-table", "ok", detail=(out_s or "").strip().splitlines()[-1:])
    # S2 Sportsbet 全程速度事件表（EXP-20261127-02，同一個時間點、獨立；失敗沿用舊表，冇表 = 唔混合）
    rc_e, out_e = run_cmd([sys.executable, str(SB_FULLTIME_TABLE), "--data-root", str(AU_RACING)], timeout=600)
    if rc_e != 0:
        runlog.warn(f"S2 全程速度事件表重建失敗（沿用舊表）：{error_excerpt(out_e, rc_e)}")
        runlog.step("sb-fulltime-table", "failed", detail=error_excerpt(out_e, rc_e))
    else:
        runlog.step("sb-fulltime-table", "ok", detail=(out_e or "").strip().splitlines()[-1:])
    rc, out = run_cmd([sys.executable, str(TRAINER_RESIDUAL_TABLE), "--data-root", str(AU_RACING)], timeout=1800)
    if rc != 0:
        detail = error_excerpt(out, rc)
        runlog.warn(f"練馬師剩餘表現表重建失敗（沿用舊表）：{detail}")
        runlog.step("trainer-residual-table", "failed", detail=detail)
        return False
    runlog.step("trainer-residual-table", "ok", detail=(out or "").strip().splitlines()[-1:])
    # 騎練總獎金表（EXP-20261122-03，同一個時間點；失敗沿用舊表）
    rc, out = run_cmd([sys.executable, str(PEOPLE_PRIZE_TABLE), "--data-root", str(AU_RACING)], timeout=900)
    if rc != 0:
        runlog.warn(f"騎練總獎金表重建失敗（沿用舊表）：{error_excerpt(out, rc)}")
        runlog.step("people-prize-table", "failed")
        return False
    runlog.step("people-prize-table", "ok", detail=(out or "").strip().splitlines()[-1:])
    return True


def step_calibration_shadow(runlog: RunLog) -> bool:
    """校準機率 shadow（EXP-20261125-07）：賽果摺入之後重 fit `AU_Prob_Calibration.json` 同重建
    `<WongChoiControl>/calibration_board.json`。純 JSON、未上 dashboard、唔郁排名；失敗只 warn。"""
    rc, out = run_cmd([sys.executable, str(CALIBRATION_BOARD), "--refit", "au"], timeout=1200)
    if rc != 0:
        detail = error_excerpt(out, rc)
        # 只記 step + log，唔 runlog.warn：warning 會令 evening 變 partial（exit 75 重試），shadow 唔值得（a00ed9c6 同一教訓）
        log(f"⚠️  校準機率 shadow 更新失敗（唔影響 live 分析）：{detail}")
        runlog.step("calibration-shadow", "failed", detail=detail)
        return False
    runlog.step("calibration-shadow", "ok", detail=(out or "").strip().splitlines()[-1:])


def step_exotic_shadow(runlog: RunLog, today: date) -> None:
    """Update today's shadow after the Sportsbet early quote cutoff, without blocking live."""
    try:
        now = datetime.now(ZoneInfo('Australia/Sydney'))
        if now.date() != today or (now.hour, now.minute) < (10, 30):
            runlog.step('exotic-shadow', 'skipped', detail='before 10:30 Sydney')
            return
        rc, out = run_cmd([sys.executable, str(Path(__file__).with_name('au_exotic_shadow.py'))], timeout=120)
        if rc:
            detail = error_excerpt(out, rc)
            # Keep the failure and retry semantics. A projected acquisition window
            # is diagnostic only, never proof the exchange has or lacks a price.
            context = None
            try:
                scripts = str(PROJECT_ROOT / '.agents' / 'scripts')
                if scripts not in sys.path:
                    sys.path.insert(0, scripts)
                from fixed_quote_health import failure_context
                meetings = sorted(AU_RACING.glob(f'{today.isoformat()} * Race *-*'))
                context = failure_context(meetings, day=today.isoformat(), now=datetime.now(ZoneInfo(TIMEZONE)))
            except Exception:  # an unreadable timetable cannot obscure the original error
                pass
            message = (f"。按現時時間表估算，{context['expected']} 場中 {context['unconfirmed']} 場未確認封存，"
                       f"冇合資格早價而未到收價時段 {context['no_quote_ahead']} 場，"
                       f"時段內仍冇價 {context['no_quote_in_window']} 場，"
                       f"開賽後仍欠封存 {context['missing_after_start']} 場，時間未明 {context['unknown_time']} 場。"
                       if context else "。未能核對各場收價時段。")
            log(f'⚠️ AU exotic shadow 失敗（唔影響主流程）：{detail}{message}')
            runlog.step('exotic-shadow', 'failed', detail=detail, coverage_estimate=context)
        else:
            try:
                # Worker prints its JSON status as the final line.
                lines = out.strip().splitlines()
                status = json.loads(lines[-1] if lines else '')['status']
                if status not in {'sealed', 'skipped_busy', 'skipped_throttled',
                                  'skipped_before_cutoff', 'skipped_no_seal'}:
                    raise ValueError(f'unexpected status: {status}')
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                runlog.step('exotic-shadow', 'failed', detail=f'invalid worker output: {exc}')
                return
            runlog.step('exotic-shadow', status)
    except Exception as exc:  # noqa: BLE001 - optional shadow
        log(f'⚠️ AU exotic shadow 失敗（唔影響主流程）：{type(exc).__name__}: {exc}')
        runlog.step('exotic-shadow', 'failed', detail=str(exc))


def step_refund_pick(runlog: RunLog) -> None:
    """退款優惠精選（EXP-20261222-23）預覽／封存；紙上，失敗唔影響主流程。"""
    try:
        import au_refund_pick
        report = au_refund_pick.run_all(AU_RACING)
        runlog.step("refund-pick", "failed" if report["errors"] else "ok", detail=report)
    except Exception as exc:  # noqa: BLE001
        runlog.step("refund-pick", "failed", detail=f"{type(exc).__name__}: {exc}")


def _refund_changed(live: Path) -> bool:
    """10:30 封存／結算後，排名冇變都要發：live 嗰份同場次資料夾而家嘅內容比。"""
    try:
        published = json.loads(live.read_text(encoding="utf-8")).get("au_refund")
        if not published:
            return False      # 未上線或者讀唔到：等下一次正常出版
        from Horse_Racing_Dashboard.backend.services.au_refund_export import build
        from wongchoi_paths import control_state_root
        plain = lambda doc: (doc.get("board"), [{k: v for k, v in m.items() if k != "tier"} for m in doc.get("meetings") or []])
        fresh = json.loads(json.dumps(build(AU_RACING, control_state_root() / "au_refund_pick_status.json")))
        return plain(published) != plain(fresh)
    except Exception as exc:  # noqa: BLE001 - 紙上顯示唔可以令出版失敗
        log(f"⚠️ 退款優惠精選比較失敗：{type(exc).__name__}: {exc}")
        return False


def step_refund_pick_settlement(runlog: RunLog, review_day: date) -> None:
    try:
        import au_refund_pick
        from wongchoi_paths import control_state_root
        status = au_refund_pick.update(AU_RACING, ARCHIVE_ROOT, WORK_DIR, review_day,
                                       public=control_state_root() / "au_refund_pick_status.json")
        runlog.step("refund-pick-settlement", "ok", bets=status["bets"])
    except Exception as exc:  # noqa: BLE001
        runlog.step("refund-pick-settlement", "failed", detail=f"{type(exc).__name__}: {exc}")


def step_benter_stage2(runlog: RunLog, review_day: date) -> None:
    """Optional shadow reconstruction; failure cannot fail the daily run."""
    try:
        scripts = AU_SKILL / 'au_wong_choi_auto' / 'scripts'
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import au_benter_stage2 as stage2
        history_cache: dict = {}   # 補跑幾日共用，歷史場次只讀一次（K303）
        for day in stage2.retry_days(AU_RACING, review_day):
            try:
                result = stage2.run_day(day, history_cache=history_cache)
                if result['status'] == 'offline':
                    runlog.warn(f"Benter shadow {day}: 資料離線，稍後重試")
                runlog.step('benter-stage2', result['status'], detail=result)
            except Exception as exc:  # noqa: BLE001
                runlog.warn(f'Benter shadow {day} 失敗：{type(exc).__name__}: {exc}')
                runlog.step('benter-stage2', 'warn', detail={'day': str(day), 'error': str(exc)})
    except Exception as exc:  # noqa: BLE001
        runlog.warn(f'Benter shadow 失敗（唔影響每日 run）：{type(exc).__name__}: {exc}')
        runlog.step('benter-stage2', 'warn', detail=str(exc))


def step_post_review(runlog: RunLog, review_day: date) -> bool:
    """自動覆盤（自學循環 L1，Kelvin 2026-11-26）：`post_review.py` 出 `<WongChoiControl>/reviews/au/<日>.json/.md`
    （對市場、失手分類、逐場低估／高估、跨日核實、核數），並發 content 摘要。只描述、唔改模型。
    失敗只 log＋runlog.step，唔 runlog.warn（warning 會令 evening 變 partial）。"""
    rc, out = run_cmd([sys.executable, str(POST_REVIEW), "--platform", "au", "--date", review_day.isoformat(),
                       "--telegram"], timeout=2400)   # 12-22：晚更負載下 900 秒連續 4 晚逾時（單獨跑 240 秒）
    if rc != 0:
        detail = error_excerpt(out, rc)
        log(f"⚠️  自動覆盤失敗（唔影響 live）：{detail}")
        runlog.step("post-review", "failed", detail=detail)
        return False
    runlog.step("post-review", "ok", detail=(out or "").strip().splitlines()[-1:])
    return True


def step_lagged_trip(runlog: RunLog, review_day: date) -> bool:
    """延遲覆盤只記錄診斷，失敗唔影響每日 run。"""
    script = POST_REVIEW.parents[2] / "shared_wong_choi" / "au_lagged_trip.py"
    try:
        rc, out = run_cmd([sys.executable, str(script), "daily", "--date",
                           (review_day - timedelta(days=21)).isoformat()], timeout=120)
        if rc:
            runlog.step("lagged-trip", "failed", detail=error_excerpt(out, rc))
            return False
        skipped = '"status": "skipped"' in (out or "")
        runlog.step("lagged-trip", "skipped" if skipped else "ok", detail=(out or "").strip()[-300:])
        return True
    except Exception as exc:  # noqa: BLE001
        runlog.step("lagged-trip", "failed", detail=str(exc))
        return False


def step_trainer_residual_shadow(runlog: RunLog) -> bool:
    """EXP-20261125-08：練馬師剩餘表現表新版 vs 上一版 shadow（只比改寫咗舊歷史嘅版本），預先登記規則判到
    明顯差就自動將版本指針指返上一版並鎖定，推 primary Telegram。失敗唔阻 live 分析（引擎照讀現有指針）。"""
    status_path = WORK_DIR / "au-trainer-residual-shadow-status.json"
    rc, out = run_cmd([sys.executable, str(TRAINER_RESIDUAL_SHADOW), "--data-root", str(AU_RACING),
                       "--output", str(status_path), "--apply"], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        # 只記 step + log，唔 runlog.warn：warning 會令 evening 變 partial（a00ed9c6 同一教訓）
        log(f"⚠️  練馬師剩餘表現表 shadow 比較失敗（唔影響 live）：{detail}")
        runlog.step("trainer-residual-shadow", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.step("trainer-residual-shadow", "failed", detail=str(exc))
        return False
    rollback = status.get("rollback_now")
    if rollback:
        try:
            import au_notify
            text = status.get("telegram") or f"練馬師剩餘表現表回退：{rollback}"
            if not rollback.get("applied"):
                text = "⚠️ 判咗要回退但係郁唔到指針：" + str(rollback.get("error")) + "\n" + text
            au_notify.push(text)   # primary：系統／運維訊息
        except Exception as exc:  # noqa: BLE001
            runlog.warn(f"練馬師剩餘表現表回退通知發唔到：{type(exc).__name__}: {exc}")
    runlog.step("trainer-residual-shadow", status.get("state", "unknown"), pending=status.get("pending"),
                rollback=bool(rollback))
    return True


def step_lpos_forward(runlog: RunLog) -> bool:
    """EXP-20261116-20 forward：末段扣位置（Lpos，手機逐駒分段）β 0.10 固定，live vs live＋Lpos。只追蹤，唔郁排名。
    手機分段由 04:30 `mobile-sectionals` job 抓；呢度唔上網。未夠 2,500 場只記場數同覆蓋率（唔睇賽果），
    夠數判一次並凍結，由 forward tracker 推 Telegram。失敗唔阻 live 分析，永遠唔會自動改模型。"""
    status_path = WORK_DIR / "au-lpos-forward-status.json"
    rc, out = run_cmd([sys.executable, str(LPOS_FORWARD), "--data-root", str(AU_RACING),
                       "--output", str(status_path)], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        runlog.warn(f"Lpos forward 更新失敗（唔影響 live 排名）：{detail}")
        runlog.step("lpos-forward", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.step("lpos-forward", "failed", detail=str(exc))
        return False
    runlog.step("lpos-forward", status.get("state", "unknown"), races=status.get("races_collected", 0),
                target=status.get("target_races"), lpos_share=(status.get("coverage") or {}).get("lpos_share"),
                win=(status.get("evaluation") or {}).get("win"))
    return True


def step_l600_recency_forward(runlog: RunLog) -> bool:
    """EXP-20261101-30 forward 確認：L600 近期加權上線版 vs 每仗一樣重（反事實）。
    夠 600 場先判一次並凍結；之前只記場數。研究用，失敗唔阻 live 分析，永遠唔會自動改模型。"""
    status_path = WORK_DIR / "au-l600-recency-forward-status.json"
    rc, out = run_cmd([sys.executable, str(L600_RECENCY_FORWARD), "--data-root", str(AU_RACING),
                       "--output", str(status_path)], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        runlog.warn(f"L600 近期加權 forward 更新失敗（唔影響 live 排名）：{detail}")
        runlog.step("l600-recency-forward", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.step("l600-recency-forward", "failed", detail=str(exc))
        return False
    evaluation = status.get("evaluation") or {}
    runlog.step("l600-recency-forward", status.get("state", "unknown"),
                races=status.get("races_collected", 0), target=status.get("target_races"),
                keep=evaluation.get("keep"))
    if evaluation and not status.get("notified"):
        verdict = "保留" if evaluation.get("keep") else "Gold／Good 有一項點估計負 → 提請 Kelvin 決定係咪還原"
        runlog.warn(f"L600 近期加權 forward（EXP-20261101-30）{status.get('target_races')} 場已判：{verdict}；"
                    "live 唔會自動改。")
        status["notified"] = True
        status_path.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    return True


def step_forward_tracker(runlog: RunLog) -> bool:
    """所有 AU forward 測試（`au_forward_tracker.FORWARD_TESTS`）：記進度，第一次夠數即刻 Telegram。
    研究用，失敗唔阻 live 分析，永遠唔會改模型。"""
    try:
        sys.path.insert(0, str(HERE))
        import au_forward_tracker

        report = au_forward_tracker.check(work_dir=WORK_DIR, push=lambda text: alert_now(runlog, text))
    except Exception as exc:  # noqa: BLE001
        runlog.warn(f"forward 追蹤表更新失敗（唔影響 live）：{type(exc).__name__}: {exc}")
        runlog.step("forward-tracker", "failed", detail=str(exc))
        return False
    runlog.step("forward-tracker", "ok", summary=au_forward_tracker.summary_line(report))
    return True


def _tabicl_record_skips(day, folders, reason):
    import au_tabicl_paper as paper
    import codex_delegate
    root = codex_delegate.control_root() / "au_tabicl_paper"
    sealed = {paper._canonical_missed_id(s.get("race_id", "")) for s in paper._load_seals(root)}
    missed = []
    for folder in folders:
        folder = Path(folder)
        race_nos = set(paper._meeting_logic_races(folder))
        if not race_nos:
            try:
                timetable = json.loads((folder / "Race_Start_Times.json").read_text(encoding="utf-8"))
                race_nos.update(str(n) for n in (timetable.get("races") or {}))
            except (OSError, ValueError, TypeError):
                pass
        if race_nos:
            for race in sorted(race_nos):
                rid = f"{day}|{folder.name}|{race}"
                if paper._canonical_missed_id(rid) not in sealed:
                    missed.append({"race_id": rid, "reason": reason})
        else:
            rid = f"{day}|{folder.name}|*"
            if paper._canonical_missed_id(rid) not in sealed:
                missed.append({"race_id": rid, "reason": reason, "level": "meeting"})
    paper._record_missed(root, day, missed)


def step_au_tabicl_paper_health(runlog: RunLog) -> dict | None:
    """morning / evening 開頭檢查最近一次 AU TabICL 紙上 forward 狀態。"""
    try:
        import au_tabicl_paper as paper
        import codex_delegate

        root = codex_delegate.control_root() / "au_tabicl_paper"
        res = paper.check_recent_run(root)
        if res.get("warn") and res.get("message"):
            runlog.warn(str(res["message"]))
            try:
                alert_now(runlog, str(res["message"]))
            except Exception:  # notification must not interrupt scheduling
                pass
            runlog.step("au-tabicl-paper-health", "warning",
                        reasons=res.get("reasons"), recovered=res.get("recovered"),
                        stop_verified=res.get("stop_verified"))
        return res
    except Exception as exc:  # noqa: BLE001 — 紙上 forward 健康檢查永遠唔影響正式排程
        runlog.warn(f"AU TabICL 狀態檢查例外（唔影響正式結果）：{type(exc).__name__}: {exc}")
        return None


def step_au_tabicl_paper(runlog: RunLog, analysed: list[Path], *, total_timeout: int = 2400) -> bool:
    """EXP-20261222-43 AU TabICL 賽前封存紙上 forward（detached supervisor，即刻返回）。
    任何失敗只記 warning，永遠唔影響正式結果或 exit code；子程序唔會繼承 AU 鎖。"""
    if not analysed:
        return True
    try:
        import au_tabicl_paper as paper
        import codex_delegate

        paper_root = codex_delegate.control_root() / "au_tabicl_paper"
        if (paper_root / "verdict.json").exists():
            paper._cancel_pending_jobs(paper_root)
            runlog.step("au-tabicl-paper", "skipped", reason="verdict_frozen")
            return True

        failed_keys = _failed_meeting_keys(runlog)
        by_day: dict[str, list[Path]] = {}
        for folder in analysed:
            p = Path(folder)
            if _meeting_identity(p.name) in failed_keys:
                day = p.name[:10]
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    _tabicl_record_skips(day, [p], "analysis_failed")
                continue
            day = p.name[:10]
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                by_day.setdefault(day, []).append(p)
        if not by_day:
            return True

        script = HERE / "au_tabicl_paper.py"
        log_dir = paper_root / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["PATH"] = f"{Path.home() / '.local/bin'}:/opt/homebrew/bin:/usr/local/bin:{env.get('PATH', '/usr/bin:/bin')}"

        launched = []
        ok = True
        for day, folders in sorted(by_day.items()):
            cmd = [
                sys.executable, str(script), "supervise",
                "--day", day,
                "--root", str(paper_root),
                "--total-timeout", str(max(1, int(total_timeout))),
            ]
            for folder in sorted(folders, key=lambda x: x.name):
                cmd.extend(["--meeting", str(folder)])
            log_path = log_dir / f"supervise-{day}.log"
            try:
                with log_path.open("a", encoding="utf-8") as log_f:
                    proc = subprocess.Popen(
                        cmd,
                        cwd=PROJECT_ROOT,
                        stdin=subprocess.DEVNULL,
                        stdout=log_f,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                        close_fds=True,
                        env=env,
                    )
                launched.append({"date": day, "pid": proc.pid, "log": str(log_path)})
            except Exception as exc:  # noqa: BLE001
                ok = False
                _tabicl_record_skips(day, folders, "supervisor_launch_failed")
                runlog.warn(f"AU TabICL 紙上 forward {day} 啟動 supervisor 失敗（唔影響正式結果）：{type(exc).__name__}: {exc}")
                launched.append({"date": day, "error": f"{type(exc).__name__}: {exc}"})
        runlog.step("au-tabicl-paper", "started" if ok else "warning", days=len(by_day), detail=launched)
        return ok
    except Exception as exc:  # noqa: BLE001 — 紙上 forward 永遠唔影響正式結果
        runlog.warn(f"AU TabICL 紙上 forward 例外（唔影響正式結果）：{type(exc).__name__}: {exc}")
        runlog.step("au-tabicl-paper", "warning", detail=f"{type(exc).__name__}: {exc}")
        return False


def step_speed_shadow(runlog: RunLog) -> bool:
    """Advance the blind EXP-20260927-02 terminal without changing live ranks.

    The monitor seals all outcome metrics until the locked sample reaches 2,000
    races.  A failure is visible in the run log but cannot block race analysis
    or dashboard publication because this is research-only shadow evidence.
    """
    status_path = WORK_DIR / "au-speed-shadow-status.json"
    runlog.step("speed-shadow", "start", status_path=str(status_path))
    rc, out = run_cmd([
        sys.executable,
        str(SPEED_SHADOW_MONITOR),
        "--data-root",
        str(AU_RACING),
        "--output",
        str(status_path),
    ], timeout=1800)
    if rc != 0 or not status_path.exists():
        detail = error_excerpt(out, rc)
        runlog.warn(f"速度 shadow 更新失敗（唔影響 live 排名）：{detail}")
        runlog.step("speed-shadow", "failed", detail=detail)
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        runlog.warn(f"速度 shadow 狀態讀唔到（唔影響 live 排名）：{exc}")
        runlog.step("speed-shadow", "failed", detail=str(exc))
        return False
    runlog.step(
        "speed-shadow",
        status.get("state", "unknown"),
        races=status.get("races_collected", 0),
        target=(status.get("config") or {}).get("target_races", 2000),
        race_days=status.get("race_days", 0),
        runner_coverage_pct=status.get("runner_coverage_pct", 0.0),
        outcomes_visible=bool(status.get("outcomes_visible")),
    )
    if status.get("outcomes_visible"):
        decision = status.get("stage4_decision") or {}
        proposal = decision.get("release_proposal") or {}
        gate_path = WORK_DIR / "AU_Speed_Candidate_Gate.json"
        gate_core = {
            "schema_version": 1,
            "experiment_id": (status.get("config") or {}).get("experiment_id"),
            "status": proposal.get("status", "rejected"),
            "verdict": decision.get("verdict", "REJECT"),
            "reason": decision.get("reason", "missing_stage4_decision"),
            "sample_sha256": status.get("sample_sha256"),
            "config_sha256": (status.get("config") or {}).get("config_sha256"),
            "proposal_sha256": proposal.get("proposal_sha256"),
            "candidate": proposal.get("candidate"),
            "stage4_evidence": {
                "development": decision.get("development_evidence"),
                "terminal_primary": decision.get("terminal_primary"),
                "guardrails": decision.get("guardrails"),
            },
            "production_changed": False,
            "approval_required": True,
            "approval_command": "/approve SHA",
            "automatic_merge": False,
            "automatic_activation": False,
        }
        encoded = json.dumps(gate_core, sort_keys=True, separators=(",", ":"))
        gate_core["gate_sha256"] = hashlib.sha256(encoded.encode()).hexdigest()
        previous = None
        if gate_path.exists():
            try:
                previous = json.loads(gate_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                runlog.warn(f"速度候選 gate 舊檔讀唔到：{exc}")
                runlog.step("speed-stage4-gate", "failed", detail=str(exc))
                return False
        if previous and previous.get("gate_sha256") != gate_core["gate_sha256"]:
            detail = "existing immutable speed gate does not match locked proposal"
            runlog.warn(f"速度候選 gate 衝突：{detail}")
            runlog.step("speed-stage4-gate", "failed", detail=detail)
            return False
        created = previous is None
        if created:
            gate_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = gate_path.with_name(f".{gate_path.name}.tmp")
            temporary.write_text(
                json.dumps(gate_core, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, gate_path)
        gate_status = str(gate_core["status"])
        runlog.step(
            "speed-stage4-gate",
            "created" if created else "existing",
            verdict=gate_core["verdict"],
            candidate_status=gate_status,
            sample_sha256=str(gate_core["sample_sha256"] or "")[:12],
            proposal_sha256=str(gate_core["proposal_sha256"] or "")[:12],
            gate_path=str(gate_path),
        )
        if created and gate_status == "passed":
            runlog.warn(
                "速度 shadow Stage 4 已通過；immutable model candidate gate 已建立。"
                "系統可自動準備候選 release，但 live activation 必須 /approve SHA。"
            )
        elif created:
            runlog.warn(
                f"速度 shadow Stage 4 未通過（{gate_core['reason']}）；保持 live model。"
            )
    return True




def classify_unclaimed(target: str, first_start: int | None,
                       now: datetime | None = None) -> str:
    """API 有、索引頁冇嘅澳洲場次：仲等得到定係已經開跑。

    `awaiting_source`（可重試）= 場次未開跑，sportsbetform 之後可能會列出，
    之後每個排程都會再試。`source_never_listed`（要人睇）= 已經開跑／賽日已過
    仲未有 —— 唔會再有賽前分析，唔可以靜靜當完成。
    """
    tz = ZoneInfo(TIMEZONE) if ZoneInfo else None
    now = now or datetime.now(tz)
    if first_start is not None:
        return ("awaiting_source" if now.timestamp() < first_start
                else "source_never_listed")
    return ("awaiting_source" if date.fromisoformat(target) >= now.date()
            else "source_never_listed")


# ── 步驟 2：分析下一個賽日 ─────────────────────────────────────────────────
AU_VENUE_TIERS = DASHBOARD_DIR / "backend" / "services" / "au_venue_tiers.json"
TIER_ORDER = {"metro": 0, "provincial": 1, "country": 2}
_TIER_TABLE: dict[str, str] | None = None


def venue_tier(venue: str) -> str:
    """都會／省級／鄉鎮，同 dashboard 用同一份表（au_venue_tiers.json）。

    Key 係引擎嘅 `_track_geometry_key`（連 alias，例如 Randwick-Kensington →
    kensington）。表讀唔到就全部當鄉鎮 —— 次序變返原本咁，唔會令分析失敗。
    """
    global _TIER_TABLE
    if _TIER_TABLE is None:
        table: dict[str, str] = {}
        try:
            raw = json.loads(AU_VENUE_TIERS.read_text(encoding="utf-8"))
            for tier, field in (("provincial", "provincial"), ("metro", "metropolitan")):
                for keys in (raw.get(field) or {}).values():
                    table.update(dict.fromkeys(keys, tier))
        except (OSError, ValueError) as exc:
            log(f"⚠️ 讀唔到場地分級（{type(exc).__name__}: {exc}）—— 分析次序唔分級")
        _TIER_TABLE = table
    slug = re.sub(r"[^a-z0-9]+", "-", str(venue or "").lower()).strip("-")
    try:
        scripts = str(AU_SKILL / "au_wong_choi_auto" / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        from au_racing_engine.engine_core import TRACK_GEOMETRY_ALIASES
        slug = TRACK_GEOMETRY_ALIASES.get(slug, slug)
    except Exception:  # noqa: BLE001 - alias table is a nicety, not a requirement
        pass
    return _TIER_TABLE.get(slug, "country")


def tier_label(venue: str) -> str:
    return {"metro": "都會", "provincial": "省級"}.get(venue_tier(venue), "鄉鎮")


def priority_order(planned: list[dict], first_starts: dict[str, int]) -> list[dict]:
    """都會先、省級次、鄉鎮最後；同級就早開跑嗰個先。

    Kelvin 主要睇都會場（2026-11-01）。冷卻窗大約只夠抽一個場次，所以排頭位
    = 最大機會今晚做得成；以前按 slug 字母排，星期六 Randwick 可以排喺七個
    鄉鎮場後面。重試輪次仍然用 `rotate_for_fairness`，一個卡死嘅場次唔會餓死後面。
    """
    def key(plan: dict) -> tuple:
        return (TIER_ORDER.get(venue_tier(plan["venue"]), 2),
                first_starts.get(plan["venue"]) or float("inf"), plan["venue"])
    return sorted(planned, key=key)


ALERT_TITLE = "🏇 AU 分析"


def alert_now(runlog: RunLog, text: str) -> bool:
    """場次做唔成就**即刻**推，唔等成個 run 完先喺總結度講。

    2026-11-01 Kelvin：「唔好淨係 skip 咗，等晒全部完先話我知」—— 晚更可以
    冷卻六輪、行十幾個鐘，總結到嘅時候已經冇得補救。⚠️ 推送失敗唔可以令
    run 失敗；`--no-notify` 之下唔出聲（同 `RunLog.notify` 一樣）。
    """
    data = getattr(runlog, "data", None)
    if isinstance(data, dict):
        data.setdefault("alerts", []).append({"at": stamp(), "text": text})
    log(f"🚨 {text}")
    if hasattr(runlog, "flush"):
        runlog.flush()
    if not getattr(runlog, "notify_enabled", True):
        return False
    try:
        sys.path.insert(0, str(HERE))
        import au_notify

        sent = au_notify.push(f"{ALERT_TITLE}\n\n{text}")
        log(f"[alert] {'; '.join(sent) or '冇推送渠道'}")
        telegram = [s for s in sent if s.startswith("telegram(")]
        return bool(telegram) and all(s.endswith(": ok") for s in telegram)
    except Exception as exc:  # noqa: BLE001
        log(f"[alert] 送唔出（{type(exc).__name__}: {exc}）—— run 結果不受影響")
        return False


def _discover_target_day_plan(
    runlog: RunLog,
    review_day: date,
    *,
    target_day: str | None = None,
    force_index: bool = False,
    people_only: bool = False,
) -> dict:
    """發現下一個賽日（或指定賽日）嘅所有澳洲場次，並同索引頁配對。"""
    step = "midday-people-discover" if people_only else "discover"
    events = api_next_events(runlog)
    by_day = events_by_day(events)
    if target_day:
        target = target_day
    else:
        future = sorted(d for d in by_day if date.fromisoformat(d) > review_day)
        if future:
            target = future[0]
        else:
            target = (review_day + timedelta(days=1)).isoformat()
            runlog.warn(f"NextEvents 冇下一個賽日資料，退回 {target}")

    api_venues = dict(by_day.get(target, {}))
    # NextEvents is truncated (~30 races): add every AU meeting AllRacing lists for
    # the day, without going (racecard going is used until NextEvents reaches it).
    first_starts: dict[str, int] = {}
    race_starts: dict[str, dict] = {}
    day_list = api_day_meetings(runlog, target, starts=first_starts,
                                race_starts=race_starts)
    added = [name for name in day_list
             if not any(_venue_key(name) == _venue_key(v) for v in api_venues)]
    for name in added:
        api_venues[name] = {"going": "", "status_codes": [], "races_seen": []}
    if added:
        runlog.step(step, "allracing-added", race_day=target, meetings=added,
                    reason="NextEvents 只有最近約 30 場；AllRacing 補返當日其餘澳洲場次")
    index = fetch_date_index(runlog, target, force=force_index)
    if not index:
        raise TemporaryFailure(f"{target} 索引頁冇任何場次")

    runlog.step(step, "ok", race_day=target, index_meetings=len(index),
                api_venues=sorted(api_venues))

    # 索引頁係 meetingId / raceId 嘅權威，API 係「係唔係澳洲賽事 + 官方場地狀況」
    # 嘅權威。⚠️ 索引頁**唔止澳洲** —— 2026-08-05 嗰版 12 個場次裡面 6 個係英國／
    # 愛爾蘭／南非／加拿大（lingfield、pontefract、roscommon、kenilworth、
    # brighton、assiniboia_downs）。所以 API 配對係硬性要求，唔係警告：配唔到
    # 就唔分析，並且喺 log 列出被剔走嘅場次。
    if not api_venues:
        raise TemporaryFailure(
            f"{target} 攞唔到 API 澳洲場次名單 —— 唔可以由索引頁分辨澳洲同海外，"
            f"今次唔分析（索引頁有 {len(index)} 個場次）")

    planned: list[dict] = []
    excluded: list[str] = []
    for slug, meta in sorted(index.items()):
        match = match_venue(slug, sorted(api_venues))
        if not match:
            excluded.append(slug)
            continue
        planned.append({"slug": slug, "venue": match,
                        "meetingId": meta["meetingId"], "races": meta["races"],
                        "going": normalise_going(api_venues[match].get("going"))})
    planned, collided = drop_venue_collisions(planned, race_starts)
    if collided:
        runlog.step(step, "duplicate-venue-dropped", meetings=collided,
                    reason="兩個索引頁 slug 配到同一個 API 馬場；留低名同場數對得上嗰個")
    if excluded:
        runlog.step(step, "non-au-excluded", meetings=excluded,
                    reason="API 澳洲名單冇呢啲馬場")
    # ⚠️ 逆向檢查。上面條 loop 由**索引頁**行落嚟，所以一個配唔到嘅 slug 只會
    # 靜靜跌入 `excluded`，而個 reason 寫住「API 澳洲名單冇呢啲馬場」——
    # 完全誤導：API 明明有，只係個名配唔到。2026-09-09 索引頁出 `kensington`、
    # API 出 `Randwick-Kensington`，於是悉尼市區一個賽日就咁冇咗，而個 run
    # 報 `ok` / `pending: 0`。2026-08-06 `mount_isa` vs `Mt Isa` 係同一件事。
    # 由 API 嗰邊反查先捉得到：API 話今日有，我哋一個都冇認領 = 靜靜跌咗。
    unclaimed = sorted(set(api_venues) - {p["venue"] for p in planned})
    if unclaimed and people_only:
        runlog.step(step, "unmatched", race_day=target, venues=unclaimed)
    elif unclaimed:
        runlog.warn(f"API 話今日有呢啲澳洲場次，但索引頁一個 slug 都配唔到 —— "
                    f"佢哋唔會有分析：{unclaimed}"
                    f"（索引頁剩低配唔到嘅 slug：{excluded}）")
        runlog.step(step, "unclaimed-au-venues", venues=unclaimed,
                    unmatched_slugs=excluded)
        # ⚠️ 以前淨係 warn：run 照報 ok / complete，場次靜靜消失（2026-10-26
        # Newcastle：Sportsbet API 有，sportsbetform 索引頁成頁冇，dashboard 得 2/3）。
        # 記成 meeting 狀態，令 finish_run 出 partial、運行摘要推送、下個排程重試。
        for venue in unclaimed:
            status = classify_unclaimed(target, first_starts.get(venue))
            runlog.meeting(
                f"{target} {venue}", status,
                detail="Sportsbet API 有呢個場次，但 sportsbetform 索引頁冇列出 —— "
                       "未有任何分析" + ("；之後每個排程會再試" if status == "awaiting_source"
                                          else "；場次已開跑，唔會再有賽前分析"))
        alert_now(runlog, f"❌ {target}：{len(unclaimed)} 個場次冇分析（sportsbetform 索引頁冇列出）\n"
                          + "\n".join(f"· {v}（{tier_label(v)}）" for v in unclaimed)
                          + "\n之後每個排程會再試；場次開跑咗就唔會再有賽前分析")
    if not planned:
        raise TemporaryFailure(f"{target} 索引頁一個澳洲場次都配唔到")
    return {
        "target": target,
        "by_day": by_day,
        "planned": planned,
        "unclaimed": unclaimed,
        "first_starts": first_starts,
        "race_starts": race_starts,
    }


def step_analyse_next_day(runlog: RunLog, review_day: date, *,
                          max_meetings: int = 0, rounds: int = 1,
                          round_gap: int = 900,
                          target_day: str | None = None,
                          on_complete=None,
                          force_reanalyse: bool = False,
                          quarantine_unplanned: bool = False,
                          only_venues: set[str] | None = None,
                          discovered: dict | None = None,
                          force_index: bool = False) -> list[Path]:
    """發現 → 抽取 → 分析一個賽日嘅所有場次。回新分析好嘅目錄。

    `target_day` 唔畀就揀下一個可用賽日（晚更）。畀嘅話就做嗰日 —— 早更用嚟
    **補完當日賽日**。⚠️ 冇呢條路嘅話，一晚俾個站拒絕就等於嗰個賽日永久流失：
    晚更聽日嘅目標係再下一日，早更又淨係覆核已發佈嘅場次。2026-08-08 實測：
    六個 08-09 場次抽到一個，其餘五個 pending，冇任何後續步驟會再碰佢哋。
    """
    runlog.step("analyse-next-day", "start")
    if discovered is None:
        discovered = _discover_target_day_plan(
            runlog, review_day, target_day=target_day, force_index=force_index
        )
    target = discovered["target"]
    full_planned = list(discovered["planned"])
    if (force_reanalyse or quarantine_unplanned) and only_venues is None:
        _quarantine_unplanned_meetings(runlog, target, full_planned)
    planned = list(full_planned)
    first_starts = discovered["first_starts"]
    race_starts = discovered["race_starts"]
    if only_venues is not None:
        allowed = {_venue_key(v) for v in only_venues}
        planned = [p for p in planned if _venue_key(p["venue"]) in allowed]
    planned = priority_order(planned, first_starts)
    runlog.step("analyse-next-day", "order", race_day=target,
                meetings=[f"{p['venue']}（{tier_label(p['venue'])}）" for p in planned])
    if max_meetings and len(planned) > max_meetings:
        dropped = [p["venue"] for p in planned[max_meetings:]]
        runlog.warn(f"--max-meetings={max_meetings}：略過 {len(dropped)} 個場次 "
                    f"{dropped}（唔係靜靜咁截，記低喺 log）")
        planned = planned[:max_meetings]

    # Timetable for every meeting already on disk, including ones this run
    # skips as already analysed: the morning pass is how a re-timed race lands.
    timed = [p["venue"] for p in planned
             if record_race_start_times(runlog, find_meeting_dir(target, p["venue"]),
                                        p["venue"], race_starts)]
    runlog.step("race-start-times", "ok" if timed else "none", race_day=target,
                meetings=len(timed), planned=len(planned))

    # 實測（2026-08-05）：一個冷卻窗大約夠抽**一個**場次，之後個站又拒絕。所以
    # 「gate 一 trip 就放棄餘下場次」對一個 22:00 通宵 job 嚟講太早收工 ——
    # 由 22:00 到早更 10:00 有十二個鐘，等一陣再續係免費嘅。每一輪之間 gate 會
    # reset，已經抽好嘅場次全部 cache 命中，所以續跑唔會重打。
    analysed: list[Path] = []
    remaining = list(planned)
    dry_rounds = 0
    gap = round_gap
    # 做唔成嘅場次即刻推，每輪最多一條：新延誤、補返各一次，放棄喺最後一次。
    delayed: dict[str, str] = {}
    for round_no in range(1, max(1, rounds) + 1):
        if not remaining:
            break
        newly_delayed: list[str] = []
        recovered: list[str] = []
        if round_no > 1:
            runlog.step("analyse-next-day", "cooldown", round_no=round_no,
                        sleep_seconds=gap, dry_rounds=dry_rounds,
                        waiting_for=[p["venue"] for p in remaining])
            time.sleep(gap)
            reset_outbound_gate(runlog)
        still: list[dict] = []
        progress = False
        for plan in remaining:
            try:
                with _timed(runlog, f"{target} {plan['venue']}", "total", emit=True):
                    folder, complete, gained = analyse_one_meeting(
                        runlog, target, {**plan, "_race_starts": race_starts},
                        force_reanalyse=force_reanalyse)
            except TemporaryFailure as exc:
                runlog.meeting(f"{target} {plan['venue']}", "pending_extraction",
                               detail=str(exc), round_no=round_no)
                if force_reanalyse:
                    _mark_existing_pending_on_failure(
                        target, plan["venue"],
                        f"Force re-analysis failed (TemporaryFailure): {str(exc)[:200]}",
                    )
                still.append(plan)
                if plan["venue"] not in delayed:
                    delayed[plan["venue"]] = str(exc)
                    newly_delayed.append(plan["venue"])
                continue
            except Exception as exc:  # noqa: BLE001
                runlog.meeting(f"{target} {plan['venue']}", "failed",
                               detail=f"{type(exc).__name__}: {exc}")
                if force_reanalyse:
                    _mark_existing_pending_on_failure(
                        target, plan["venue"],
                        f"Force re-analysis failed ({type(exc).__name__}): {str(exc)[:200]}",
                    )
                runlog.error("analyse-next-day", f"{plan['venue']}: {exc}")
                delayed.pop(plan["venue"], None)
                alert_now(runlog, f"❌ {target} {plan['venue']}（{tier_label(plan['venue'])}）"
                                  f"分析失敗，今次唔會再試：\n{type(exc).__name__}: "
                                  f"{str(exc)[:300]}")
                continue
            if folder is not None:
                expected_map, _ = _race_id_map(plan)
                expected = set(expected_map)
                scored = {int(m.group(1)) for p in folder.glob("Race_*_Auto_Analysis.md")
                          if (m := re.fullmatch(r"Race_(\d+)_Auto_Analysis\.md", p.name))}
                eligible = (complete and len(expected_map) == len(plan["races"])
                            and expected and expected == set(race_numbers(folder)) == scored)
                if not hasattr(runlog, "_first_card_expected"):
                    runlog._first_card_expected = {}
                runlog._first_card_expected.pop(folder, None)
                if eligible:
                    runlog._first_card_expected[folder] = expected
            progress = progress or gained
            record_race_start_times(runlog, folder, plan["venue"], race_starts)
            if folder is not None and folder not in analysed:
                analysed.append(folder)
            if complete and folder is not None:
                step_model_blend(runlog, folder)  # 封存／發佈之前
            if complete and folder is not None and on_complete is not None:
                # Publication errors must not reclassify a successful analysis.
                try:
                    on_complete(folder)
                except Exception as exc:  # noqa: BLE001
                    reject_publication(runlog, folder, f"queue: {type(exc).__name__}: {exc}")
            if not complete:
                # 半份抽取 —— 留喺清單，下一輪補齊剩低嘅場次。
                still.append(plan)
                if plan["venue"] not in delayed:
                    delayed[plan["venue"]] = "只抽到部分場次"
                    newly_delayed.append(plan["venue"])
            elif plan["venue"] in delayed:
                recovered.append(plan["venue"])
                delayed.pop(plan["venue"])
        # ⚠️ 「進展」要係**真嘅多咗場次**，唔係「冇拋 exception」。三個版本嘅坑：
        #   1. `not analysed`      —— 第一輪抽到一個之後就永遠唔 fire。
        #   2. len(still)==len(remaining) —— 半份場次留喺清單，個數一樣但有進展。
        #   3. 「冇 exception 就算進展」  —— 一個零增長嘅半份場次會令 dry_rounds
        #      永遠歸零，白等足六輪。所以要問 `gained`。
        if not progress:
            dry_rounds += 1
            # 退避：冷卻明顯長過 10 分鐘（實測），所以每次乾等就等長啲。
            gap = min(int(gap * 1.6), 3600)
        else:
            dry_rounds = 0
            gap = round_gap
        last_round = round_no >= max(1, rounds) or dry_rounds >= 3
        if newly_delayed and not last_round:
            alert_now(runlog, f"⏳ {target}：{len(newly_delayed)} 個場次暫時做唔到，"
                              f"約 {max(1, gap // 60)} 分鐘後再試\n"
                              + "\n".join(f"· {v}（{tier_label(v)}）：{delayed[v][:160]}"
                                           for v in newly_delayed))
        if recovered:
            alert_now(runlog, f"✅ {target}：補返 " + "、".join(recovered))
        remaining = still
        remaining = rotate_for_fairness(remaining)
        if dry_rounds >= 3:
            runlog.warn(f"連續 {dry_rounds} 輪零進展 —— 當係真封鎖唔係冷卻，"
                        f"停止今晚嘅抽取，餘下交下一次排程")
            break
    if remaining:
        runlog.step("analyse-next-day", "still-pending",
                    meetings=[p["venue"] for p in remaining],
                    detail="下一次排程會續，已抽嘅場次全部 cache 命中唔會重打")
        alert_now(runlog, f"❌ {target}：{len(remaining)} 個場次今次做唔完，交下一次排程\n"
                          + "\n".join(f"· {p['venue']}（{tier_label(p['venue'])}）："
                                       f"{delayed.get(p['venue'], '未完成')[:160]}"
                                       for p in remaining))
    runlog.step("analyse-next-day", "done", race_day=target,
                planned=len(planned), analysed=len(analysed),
                pending=len(remaining))
    return analysed


def rotate_for_fairness(pending: list) -> list:
    """輪替下一輪嘅次序：上一輪排頭位嗰個擺去最後。

    ⚠️ 冷卻窗大約只夠抽**一個**場次（2026-08-05 實測），所以「邊個排頭位」實際
    上就係「邊個今晚抽得成」。2026-09-01 晚更實測後果：Murray Bridge 第 7 場每
    一輪都喺 90 秒 timeout 停低，四輪冷卻嘅第一個請求全部餵咗俾佢，Sandown 同
    Warwick Farm 由頭到尾**一個請求都冇出過**，兩個馬場整晚 pending。次序唔變
    嘅重試 = 一個卡住嘅場次可以永遠餓死排喺佢後面嘅所有場次。
    """
    if len(pending) > 1:
        return list(pending[1:]) + list(pending[:1])
    return list(pending)


def _cached_page_exists(path) -> bool:
    if path.exists():
        return True
    if not isinstance(path, (str, os.PathLike)):
        return False
    from wongchoi_paths import cold_file
    return cold_file(path, "sportsbetform").exists()


@contextlib.contextmanager
def _timed(runlog, label: str, key: str, *, emit: bool = False):
    """逐場次逐步計秒，寫入 run 記錄 `meeting_timings`；`emit` 就 log 一行。計時出錯一律吞，唔影響 run。"""
    start = time.monotonic()
    try:
        yield
    finally:
        try:
            table = runlog.data.setdefault("meeting_timings", {}).setdefault(label, {})
            table[key] = round(table.get(key, 0) + time.monotonic() - start, 1)
            if emit:
                log(f"[timing] {label} " + " ".join(f"{k}={v}s" for k, v in table.items()))
                runlog.flush()
        except Exception:  # noqa: BLE001
            pass


def warm_race_pages(runlog: RunLog, meeting_id: str, race_ids: list[str],
                    label: str, *, force: bool = False) -> list[str]:
    """**逐場**攞賽事頁落 cache。撞到拒絕即刻停，回已經有 cache 嘅 raceId。

    ⚠️ 點解唔直接交 `claw_sportsbet_form.py` 成個馬場：佢內部個 loop 撞到一場
    403 之後會「跳過，繼續下一場」，於是一個已經明講唔得嘅站會俾我哋逐場再敲
    三次門（2026-08-05 實測 Canterbury 7 場 × 3 次）。喺呢度逐場暖 cache，第一場
    穩定拒絕就收手；之後 claw 全程 cache 命中（`WC_SB_CACHE_ONLY=1` 之下佢連想出
    網都唔可以），一個請求都唔會出。
    """
    from claw_sportsbet_form import BASE
    from sb_browser_fetch import cache_path
    ready: list[str] = []
    force = force or runlog.data.get("mode") == "evening"
    refreshed = vars(runlog).setdefault("_race_pages_refreshed", {})

    def page_version(path):
        try:
            st = path.stat()
            return st.st_ino, st.st_mtime_ns, st.st_ctime_ns
        except FileNotFoundError:
            return None

    for index, race_id in enumerate(race_ids, 1):
        url = f"{BASE}/{meeting_id}/{race_id}/"
        path = cache_path(url)
        if not force and _cached_page_exists(path):
            ready.append(race_id)
            continue
        if force and path in refreshed and page_version(path) == refreshed[path]:
            ready.append(race_id)
            continue
        if runlog.site_refusing:
            break
        if fetch_page(runlog, url, force=force, where=f"{label} 第 {index} 場（raceId={race_id}）"):
            if force and (version := page_version(path)) is not None:
                refreshed[path] = version
            ready.append(race_id)
            continue
        if runlog.site_refusing:
            break
        # 個站冇拒絕（冇非 200、冇攔截頁），淨係呢一版 hang 咗 —— 跳過佢繼續
        # 下一場。⚠️ 舊 code 喺度 `break`，而上游一版 timeout 又會 trip circuit
        # breaker，兩樣加埋令 2026-09-01 一版 hang 收咗成個 run 嘅工。連續三版
        # timeout `sb_browser_fetch` 自己會跳掣，所以呢度唔會無限敲門。
        runlog.warn(f"{label} 第 {index} 場（raceId={race_id}）攞唔到 —— "
                    f"個站冇拒絕，跳過呢一場繼續，餘下等下一輪／下一次排程補")
    return ready


def warm_speedmap_pages(runlog: RunLog, meeting_id: str, race_ids: list[str],
                        label: str) -> int:
    """把官方 Speedmap 版落 cache（`?view=Speedmap`）。回攞到幾多場。

    Speedmap = Sportsbet 自己嘅「預測起步位序」，同我哋由往績砌嘅步速圖係兩個
    獨立來源。`claw_sportsbet_form` 跑 `WC_SB_CACHE_ONLY=1`，只會由 cache 讀佢，
    所以唔喺呢度暖 cache 就永遠係 `SpeedPos: -`（2026-09-02 實測：語料庫
    11,356 行 `SpeedPos:`，**0 行有值**）。

    ⚠️ 呢一步係**純粹加碼**：一場多一個請求。任何一場失敗都唔可以影響抽取 ——
    賽事頁先係主線，Speedmap 冇咗只係少一個對照。所以：個站一拒絕即刻收手、
    單版失敗就跳過、全程唔會 raise。`WC_AU_SPEEDMAP=0` 可以熄咗佢。
    """
    if os.environ.get("WC_AU_SPEEDMAP", "1") == "0":
        return 0
    from claw_sportsbet_form import BASE
    from sb_browser_fetch import cache_path
    from wongchoi_paths import cold_file
    got = 0
    for index, race_id in enumerate(race_ids, 1):
        url = f"{BASE}/{meeting_id}/{race_id}/?view=Speedmap"
        if cold_file(cache_path(url), "sportsbetform").exists():
            got += 1
            continue
        if runlog.site_refusing:
            break
        if fetch_page(runlog, url, where=f"{label} 第 {index} 場 Speedmap"):
            got += 1
        elif runlog.site_refusing:
            break
    runlog.step("speedmap-warm", "ok" if got else "none",
                meeting=label, cached=got, races=len(race_ids))
    return got


def warm_people_pages(runlog: RunLog, race_ids: list[str], meeting_id: str,
                      label: str, limit: int | None = None,
                      force: bool = False, *, lookup_plan: dict | None = None) -> dict:
    """由已 cache 嘅賽事頁抽騎師／練馬師 ID，逐個把個人頁落 cache。

    ⚠️ 冇呢一步，`write_meeting` 之後嗰個 `sb_people_stats.refresh` 讀唔到個人頁，
    `(LY: N:w-p-s)` 全部變 `-`，而個 token 就係騎練往績入口 —— 覆蓋率由
    99%/95% 跌到 63%/51%（見 `sb_people_stats.refresh` docstring）。以前呢步靠
    curl_cffi 出網，靜靜咁 403 失敗；而家一律行真瀏覽器。
    """
    from claw_sportsbet_form import BASE
    from sb_browser_fetch import cache_path
    from wongchoi_paths import cold_file
    if limit is None:
        try:
            limit = int(os.environ.get("WC_AU_PEOPLE_PER_MEETING", "40"))
        except ValueError:
            limit = 40
    try:
        fresh_hours = float(os.environ.get("WC_AU_PEOPLE_FRESH_HOURS", "12"))
    except ValueError:
        fresh_hours = 12.0

    # One jockey/trainer can appear at several venues.  `force=True` used to
    # refetch the same page once PER MEETING in the same run, wasting 25 seconds
    # each time and crowding never-seen rural people out of the 40-page cap.
    refreshed_this_run = getattr(runlog, "_people_refreshed", set())
    runlog._people_refreshed = refreshed_this_run
    missing_cache: list[str] = []
    refresh_due: list[tuple[float, str]] = []
    reused = 0
    seen_here: set[str] = set()
    unusable_races = []
    for race_id in race_ids:
        page = cold_file(cache_path(f"{BASE}/{meeting_id}/{race_id}/"), "sportsbetform")
        if not page.exists():
            unusable_races.append(race_id)
            continue
        html = page.read_text(encoding="utf-8", errors="replace")
        links = re.findall(r'href="/(Jockey|Trainer)/(\d+)/"', html)
        if lookup_plan is not None:
            from claw_sportsbet_form import PAGE_TITLE_RACE
            title = PAGE_TITLE_RACE.search(html)
            if not links or not title or _venue_key(title[1]) not in {
                    _venue_key(lookup_plan["venue"]), _venue_key(lookup_plan["slug"])}:
                unusable_races.append(race_id)
                continue
        for kind, pid in links:
            url = f"{BASE}/{kind}/{pid}/"
            # `force`（晚更）連已 cache 嘅都重抽 —— 「去年官方」係滾動 12 個月
            # 紀錄，賽季中段會變，21 日 TTL 之下最多滯後 3 個星期。
            if url in seen_here:
                continue
            seen_here.add(url)
            if url in refreshed_this_run:
                if lookup_plan is not None:
                    reused += 1
                continue
            person_page = cold_file(cache_path(url), "sportsbetform")
            if not person_page.exists():
                missing_cache.append(url)
            elif force:
                fetched_at = person_page.stat().st_mtime
                if 0 <= time.time() - fetched_at < fresh_hours * 3600:
                    reused += 1
                else:
                    refresh_due.append((fetched_at, url))

    # 19:00 預熱同 22:30 出單行同一批場次（fec45029）。12 個鐘內抓過嘅頁唔再抓；呢個場次
    # 已經預熱過（新鮮頁夠一晚名額一半）嘅話，出單嗰轉只補欠缺頁 —— 2026-12-22 兩轉各抓 142 分鐘，
    # 令 22:30 嗰轉行咗 5 個 9 發佈都趕唔切。名額先畀最耐冇更新嘅人，唔再次次都係頁頭嗰 40 個。
    daytime = lookup_plan is not None
    mode = runlog.data.get("mode")
    quota = min(limit, reused + len(refresh_due))
    # Noon can complete the 19:00 quota. Keep the oldest-first sweep at
    # partially warmed venues and always include never-seen people at night.
    covered = ((mode == "evening" and reused * 2 >= quota)
               or ((daytime or mode == "evening-analyse") and reused >= limit))
    prewarmed = len(refresh_due) if reused and covered else 0
    due = [] if prewarmed else [url for _, url in sorted(refresh_due)]

    # Correctness beats freshness: on the overnight path, never-seen pages are
    # allowed through even when they exceed the refresh cap.  Previously Roma
    # finished at 42.9% J/T coverage because cached metropolitan people occupied
    # the first 40 slots while missing rural people were deferred forever after
    # the meeting was archived.  Morning (`force=False`) keeps its tight cap.
    if force:
        slots = max(0, limit - reused) if daytime else limit
        missing = missing_cache[:slots] if daytime else missing_cache
        refresh_slots = max(0, slots - len(missing))
        todo = missing + due[:refresh_slots]
        dropped = missing_cache[len(missing):] + due[refresh_slots:]
    else:
        wanted = missing_cache + due
        todo = wanted[:limit]
        dropped = wanted[limit:]

    lookup = {"unusable_races": unusable_races} if daytime else {}
    wanted_count = len(missing_cache) + len(due)
    if not wanted_count:
        if reused:
            runlog.step("warm-people", "ok", meeting=label, needed=0, fetched=0,
                        reused=reused, prewarmed_skipped=prewarmed)
        return {"needed": 0, "fetched": 0, **lookup}
    if dropped:
        runlog.warn(f"{label}: 個人頁今次只補 {len(todo)}/{wanted_count}，"
                    f"餘下 {len(dropped)} 個下次補"
                    "（未 cache 頁已優先）")
    fetched = 0
    for url in todo:
        if runlog.site_refusing:
            break
        if fetch_page(runlog, url, force=force, where=f"{label} 個人頁"):
            fetched += 1
            refreshed_this_run.add(url)
        else:
            break
    runlog.step("warm-people", "ok" if fetched == len(todo) else "partial",
                meeting=label, needed=wanted_count, fetched=fetched,
                missing_cache=len(missing_cache), refresh_due=len(due), reused=reused, prewarmed_skipped=prewarmed,
                deferred=len(dropped))
    return {"needed": wanted_count, "fetched": fetched,
            "missing_cache": len(missing_cache), "deferred": len(dropped), **lookup}


def prefetch_midday_people(runlog: RunLog, today: date, max_meetings: int = 0) -> None:
    """Use spare time after the noon card, under its existing lock and fetch pacing."""
    from sb_browser_fetch import people_lookup_dir

    now = datetime.now(ZoneInfo(TIMEZONE))
    end = now.replace(hour=13, minute=45, second=0, microsecond=0)
    if today != now.date() or now.hour < 12 or now >= end or runlog.site_refusing:
        runlog.step("midday-people", "skipped", detail="outside noon window or outbound gate closed")
        return
    runlog._midday_people_deadline = time.monotonic() + (end - now).total_seconds()
    before = len(getattr(runlog, "_people_refreshed", ()))
    status, detail = "ok", ""
    try:
        with tempfile.TemporaryDirectory(prefix="au-people-lookup-") as tmp:
            token = people_lookup_dir.set(Path(tmp))
            try:
                discovery = _discover_target_day_plan(runlog, today, people_only=True)
                target = discovery["target"]
                if discovery["unclaimed"]:
                    status, detail = "partial", "unmatched venues in date index"
                plans = priority_order(discovery["planned"], discovery["first_starts"])
                for plan in plans[:max_meetings or None]:
                    label = f"{target} {plan['venue']}"
                    ready = warm_race_pages(runlog, plan["meetingId"], plan["races"], label)
                    people = warm_people_pages(runlog, ready, plan["meetingId"], label,
                                               force=True, lookup_plan=plan)
                    if runlog.site_refusing:
                        status, detail = "partial", "outbound gate closed"
                        break
                    if (not ready or len(ready) != len(plan["races"]) or people["unusable_races"]
                            or people["fetched"] < people["needed"] - people.get("deferred", 0)):
                        status, detail = "partial", f"{label}: incomplete race or person pages"
            finally:
                people_lookup_dir.reset(token)
    except Exception as exc:  # Optional cache work cannot invalidate today's completed card.
        status, detail = "deferred", f"{type(exc).__name__}: {exc}"
    finally:
        del runlog._midday_people_deadline
    runlog.step("midday-people", status, detail=detail,
                fetched=len(getattr(runlog, "_people_refreshed", ())) - before)


def _claw_updated_races(output: str):
    """Parse the child process result; absent or malformed results fail closed."""
    match = re.search(r"^AU_UPDATED_RACES=(\[[^\n]*\])$", output, re.MULTILINE)
    if not match:
        return None
    try:
        races = json.loads(match.group(1))
        if not isinstance(races, list) or any(type(n) is not int or n <= 0 for n in races):
            return None
        return set(races)
    except (ValueError, TypeError):
        return None


def _has_unupdated_races(folder: Path, updated: set) -> bool:
    # The orchestrator also consumes existing Formguides and Logic files.
    for path in folder.iterdir():
        match = (re.search(r"\bRace (\d+) (?:Racecard|Formguide|Facts)\.md$", path.name)
                 or re.match(r"Race_(\d+)_", path.name))
        if match and int(match.group(1)) not in updated:
            return True
    return False


def _any_official_rating(folder: Path) -> bool:
    """場次入面有冇任何一份 Racecard 已經有官方讓磅分。"""
    return any(re.search(r"Rating:\s*\d", path.read_text(encoding="utf-8", errors="replace"))
               for path in Path(folder).glob("*Racecard.md"))


def _only_maiden_races(folder: Path, races, conditions=None) -> bool:
    """Only suppress the warning when RA's official conditions identify every race."""
    conditions = conditions or {}
    return bool(races) and all(
        ((conditions.get(int(race), {}).get("is_maiden_set_weights") is True
          and conditions.get(int(race), {}).get("is_maiden_handicap") is False)
         or (conditions.get(int(race), {}).get("is_maiden_set_weights") is False
             and conditions.get(int(race), {}).get("is_maiden_handicap") is True))
        and conditions.get(int(race), {}).get("all_runners_unrated") is True
        for race in races
    )


def apply_ra_ratings(runlog: RunLog, folder: Path, day: str, venue: str, allowed_races=None) -> dict:
    """由 Racing Australia 補官方讓磅分入 Racecard，跟住落 Facts/Logic 就有值。

    ⚠️ 一定要喺 claw 之後、`au_orchestrator` 之前跑 —— claw 寫 Racecard（Sportsbet
    個 rating 欄實測 1,321 匹 **0%** 有值，所以全部寫 `Rating: -`），orchestrator
    再由 Racecard 砌 Facts/Logic。喺中間補返個數字，成條下游自動接上。

    ⚠️ RA 行 curl_cffi（實測 200），**唔經** `BrowserFetcher`，亦唔用 Sportsbet
    個 cache —— 兩個來源完全分離，所以 RA 唔會食 Sportsbet 嘅 rate budget，
    而 `WC_SB_CACHE_ONLY=1` 亦唔會擋住佢。

    失敗一律非致命：補唔到就照用 fallback（實測 fallback AUC 0.587 vs 官方 0.591）。
    """
    try:
        sys.path.insert(0, str(AU_SKILL))
        import ra_fields
        result = ra_fields.apply_to_meeting(
            folder, day, venue, ra_fields.Fetcher(delay=6.0, verbose=False),
            allowed_races=allowed_races)
    except Exception as exc:  # noqa: BLE001
        runlog.warn(f"{folder.name}: RA 讓磅分補唔到（{type(exc).__name__}: {exc}）"
                    f"—— 照用 fallback")
        return {"ok": False}
    if not result.get("ok"):
        runlog.warn(f"{folder.name}: RA 冇呢個場次（{result.get('reason')}）—— 照用 fallback")
        return result
    # A meeting that comes back with ZERO ratings is almost never "every horse is
    # unrated" — it is the lookup having failed. 2026-08-16: the RA state calendar
    # was being served from a permanently-cached copy, so seven of eight states
    # froze on an 11-day-old window and 26 of 75 meetings scored zero. Nothing
    # complained, because a per-meeting failure looks exactly like a maiden card.
    # Filled-vs-unrated is all-or-nothing when it breaks, so 0 is the alarm.
    # 2026-11-02 (824a8104) keeps ratings across Racecard rebuilds, so a re-run of an
    # already-filled meeting returns filled=0 with already_had>0 — that is healthy, not
    # a failed lookup. Only "no horse has a rating at all" is the alarm (11-02..12-08
    # it fired on every morning re-run, 10-20 false alarms a day).
    # 朝早只重抓一兩場（allowed_races）而嗰場係處女馬賽時，0 個評分係正常；同場次其他
    # 場已經有官方評分 = 查冊冇壞（2026-12-22 Orange R1 誤報四次）。
    # 逐場暫存之後資料夾得嗰一場，睇唔到其他場 → 直接睇嗰場係咪處女馬賽（12-24 朝早誤報六次）。
    if (not result.get("filled") and not result.get("already_had")
            and result.get("no_official_rating")
            and not (allowed_races is not None
                     and (_any_official_rating(folder) or _only_maiden_races(folder, allowed_races, result.get("race_conditions"))))):
        runlog.warn(f"{folder.name}: RA 配到場次但**一個讓磅分都補唔到**"
                    f"（{result['no_official_rating']} 匹全部冇）—— 通常係查冊壞咗，"
                    f"唔係全場真係未評分，請查 RA 州曆同馬名比對")
        runlog.step("ra-ratings", "zero-filled", meeting=folder.name,
                    no_official=result["no_official_rating"],
                    ra_venue=result["ra_venue"])
        return result
    runlog.step("ra-ratings", "ok", meeting=folder.name,
                filled=result["filled"],
                already_had=result.get("already_had", 0),
                no_official=result["no_official_rating"],
                ra_venue=result["ra_venue"])
    return result


def meeting_is_complete(have: list, scored: list, expected: int) -> bool:
    """一個場次「做完」= 抽到嘅場數同評到嘅場數都到齊索引話有嘅數。

    ⚠️ **唔可以**用「`Meeting_Summary.md` 存在」做完成標記。2026-08-05 實測：
    Hobart 抽到第 1 場就俾個站拒絕，`Meeting_Summary.md` 已經寫落去，於是下一次
    run 當佢做完，餘下 8 場永遠冇人補。
    """
    return expected > 0 and len(have) >= expected and len(scored) >= expected


def analyse_one_meeting(runlog: RunLog, day: str, plan: dict, *, force_reanalyse: bool = False) -> tuple:
    """抽取 + 評分一個場次。**可以續**：半份抽取下一次會補齊。

    ⚠️ 「已經做完」唔可以只睇 `Meeting_Summary.md` 存在。2026-08-05 實測：Hobart
    第一版之後就俾個站拒絕，於是個 folder 只有 1 場但 `Meeting_Summary.md` 已經寫
    咗，下一次 run 見到就當「已完成」跳過 —— 餘下 8 場永遠冇人補。所以完成嘅定義
    係 **抽到嘅場數 >= 索引話有嘅場數**，唔夠就照續抽（已有嘅版全部 cache 命中）。
    """
    venue, races = plan["venue"], plan["races"]
    expected = len(races)
    existing = find_meeting_dir(day, venue)

    if existing is not None and existing.parent == ARCHIVE_ROOT:
        runlog.meeting(existing.name, "skipped_already_archived")
        return None, True, False

    have = race_numbers(existing) if existing is not None else []
    scored = sorted(int(re.search(r"Race_(\d+)_", p.name).group(1))
                    for p in existing.glob("Race_*_Auto_Analysis.md")) \
        if existing is not None else []
    prewarm = runlog.data.get("mode") == "evening-analyse"
    stale_prewarm = existing is not None and not prewarm and is_prewarm_only(existing)
    complete = (existing is not None
                and (not (existing / ANALYSIS_PENDING).exists()
                     or (prewarm and is_prewarm_only(existing)))
                and not stale_prewarm
                and meeting_is_complete(have, scored, expected))

    if complete and not force_reanalyse:
        runlog.meeting(existing.name, "skipped_already_analysed", races=len(scored))
        return existing, True, False
    if (runlog.site_refusing and existing is not None and (existing / ANALYSIS_PENDING).exists()
            and (existing / ANALYSIS_PENDING).read_text(encoding="utf-8").startswith("Awaiting extraction checks")):
        # A retry with a complete set of cached cards must not jump over the
        # current timetable/RA checks if extraction previously stopped here.
        raise TemporaryFailure("上輪抽取未完成時間表及 RA 核對，等候完整重試")
    refresh_pages = stale_prewarm or runlog.data.get("mode") == "morning"
    if (runlog.site_refusing and len(have) >= expected and runlog.data.get("mode") != "evening"
            and not refresh_pages):
        # 頁都齊，只係未評分 —— 評分係純本機，唔使出網，照做。
        folder = existing
    elif runlog.site_refusing:
        raise TemporaryFailure(outbound_gate_message(
            runlog,
            "個站今次 run 已經明確拒絕，唔再敲門",
            "本機網絡今輪未恢復，冷卻後再試",
        ))
    else:
        folder = existing if existing is not None \
            else AU_RACING / meeting_key(day, venue, expected)
        repair_postponed_mapping(plan["meetingId"])
        with _timed(runlog, f"{day} {venue}", "race_pages"), race_page_plan(day, plan):
            ready = warm_race_pages(runlog, plan["meetingId"], races, f"{day} {venue}",
                                    **({"force": True} if refresh_pages else {}))
        if not ready:
            raise TemporaryFailure(outbound_gate_message(
                runlog,
                "一場賽事頁都攞唔到（個站拒絕）",
                "一場賽事頁都攞唔到（本機網絡未恢復，唔係個站拒絕）",
            ))
        if len(ready) < expected:
            runlog.warn(f"{day} {venue}: 攞到 {len(ready)}/{expected} 場就停手，"
                        f"照分析攞到嗰啲，餘下等下一輪／下一次排程補")
        # 個人頁一定要喺 claw 之前落 cache —— claw 跑 `WC_SB_CACHE_ONLY=1`，
        # 唔會（亦唔可以）自己出網補。
        # ⚠️ 晚更 `force=True`：每個場次都重抽騎練統計（Kelvin 2026-08-05 決定）。
        # 晚更有十二個鐘，一個場次 90–100 個人物 × 25 秒 ≈ 40 分鐘，做得到；
        # 早更（10:00 → 最早一場 11:44）唔得，所以早更路徑唔會 force。
        with _timed(runlog, f"{day} {venue}", "people"):
            warm_people_pages(runlog, ready, plan["meetingId"], f"{day} {venue}",
                              force=True)
        # Speedmap 一定要喺 claw 之前落 cache（同個人頁一樣的理由）。
        # 失敗唔會 raise —— 佢係對照資料，唔係主線。
        try:
            with _timed(runlog, f"{day} {venue}", "speedmap"):
                warm_speedmap_pages(runlog, plan["meetingId"], ready, f"{day} {venue}")
        except Exception as exc:  # noqa: BLE001 — Speedmap 失敗唔可以炸咗抽取
            runlog.warn(f"{day} {venue}: Speedmap 暖 cache 略過（"
                        f"{type(exc).__name__}: {exc}）")
        with _timed(runlog, f"{day} {venue}", "claw"):
            rc, out = run_cmd([sys.executable, CLAW,
                               "--meeting-url", f"https://www.sportsbetform.com.au/"
                                                f"{plan['meetingId']}/{ready[0]}/",
                               "--races", ",".join(ready),
                               "--out-dir", str(folder),
                               "--date", day, "--venue", venue,
                               "--delay", str(fetch_delay())],
                              cwd=AU_SKILL, timeout=7200)
        if existing is None and folder.is_dir():
            (folder / AWAITING_ARCHIVE).touch(exist_ok=True)
        if rc != 0 or not (folder / "Meeting_Summary.md").exists():
            raise TemporaryFailure(
                f"抽取未完成（rc={rc}）：{error_excerpt(out, rc)}")
        (folder / ANALYSIS_PENDING).write_text(
            "Awaiting extraction checks and scoring before publication.\n", encoding="utf-8")
        updated = _claw_updated_races(out)
        if updated is None:
            raise TemporaryFailure("抽取結果缺少已更新場次清單，停止後續寫檔")
        # The extractor creates new meeting folders. Persist this run's official
        # timetable only after it succeeds, and before RA checks race start times.
        # Never let an unavailable/currently unwritable timetable fall back to
        # stale on-disk times for this extraction.
        # This is only input for RA. Do not queue an unscored folder via
        # timetables_changed if extraction or scoring subsequently fails.
        if "_race_starts" in plan and not write_race_start_times(
                folder, venue, find_venue(plan["_race_starts"], venue, key=_venue_key),
                warn=runlog.warn):
            raise TemporaryFailure("當次官方開跑時間未能寫入；暫停 RA 並等待重試")
        with _timed(runlog, f"{day} {venue}", "ra"):
            apply_ra_ratings(runlog, folder, day, venue, allowed_races=updated)
        if _has_unupdated_races(folder, updated):
            raise TemporaryFailure("部分場次受保護；停止全場後續重建，避免改寫受保護場次")

    ensure_mapping(runlog, folder.name, day, plan["slug"], plan["meetingId"], races)

    got = race_numbers(folder)
    if not got:
        raise TemporaryFailure("抽取完但一場 Racecard 都冇")
    partial = len(got) < expected
    if partial:
        runlog.warn(f"{folder.name}: 索引話 {expected} 場，而家有 {len(got)} 場 "
                    f"{got} —— 照評分，未齊嘅下一輪補")

    # `--race-workers 1`：逐場處理，唔並行。並行只係省本機時間，但會令 log 交織
    # 難讀，而且一場出事嘅時候唔清楚係邊場。
    cmd = [sys.executable, AU_ORCH, str(folder), "--auto", "--skip-cloudflare-deploy",
           "--race-workers", "1"]
    if plan["going"]:
        cmd += ["--going", plan["going"]]
    else:
        runlog.warn(f"{folder.name}: 冇官方場地狀況，用 Logic 內嘅值評分")
    pending = folder / ANALYSIS_PENDING
    if prewarm:
        # 一開始評分就落標記，任何中斷都唔會留低「冇標記嘅預熱報告」。
        (folder / PREWARM_ONLY).write_text(f"{PREWARM_PENDING}\n", encoding="utf-8")
    pending.write_text("AU analysis has not completed validation. Retry before publishing.\n",
                       encoding="utf-8")
    with _timed(runlog, f"{day} {venue}", "scoring"):
        rc, out = run_cmd(cmd, timeout=10800)
    scored = sorted(int(re.search(r"Race_(\d+)_", p.name).group(1))
                    for p in folder.glob("Race_*_Auto_Analysis.md"))
    if rc != 0:
        raise TemporaryFailure(
            f"分析失敗（rc={rc}）：{error_excerpt(out, rc)}")
    if not set(got).issubset(scored):
        raise TemporaryFailure(f"分析輸出未齊：已抽取 {got}，已評分 {scored}")
    if prewarm:
        # 預熱：唔剷 pending，直接覆寫做預熱內容 —— 冇任何一刻場次「冇 pending 又有報告」
        # （Astra 2026-12-21 第十輪：剷咗再寫之間中斷可以出單）。
        pending.write_text(
            f"{PREWARM_PENDING}: 唔准出單／補發／上板，等 22:30 或之後非預熱 run 重新抓頁評分。\n",
            encoding="utf-8")
    else:
        pending.unlink()
    complete = len(scored) >= expected and not partial
    # ⚠️ 呢個先係真正「分析時」嘅賠率 —— 一定要喺呢刻影，因為之後任何重建都會
    # 覆寫 Formguide。
    #
    # ⚠️ 回傳值一定要睇。以前呢度係光呼叫唔理結果，於是「今晚攞唔到賠率」變成
    # 一個完全無聲嘅失敗：2026-08-30 七個場次入面，Casterton（23:50）同
    # Strathalbyn（01:10）嘅 Sportsbet 頁返嚟冇賠率，odds_history 連一個
    # `analysis` 快照都冇，run 照報 status=ok / errors=[]。要到第二朝 09:46
    # 先有第一個價 —— 即係嗰兩個場次淨係得當朝價，而當朝價實測貴 8.7pp。
    # 攞唔到賠率唔算致命（評分本身唔讀賠率），但一定要嘈，唔可以靜。
    # ⚠️ 19:00 evening-analyse 只係預熱：**唔准**寫賠率快照（Sportsbet 或 Betfair）。
    # 出單／ROI／Benter 一律取「最早快照」= 分析時價；19:00 一寫，22:30 出單就會用 3 個半鐘
    # 前嘅舊價（Astra 2026-12-21 第四、五輪 FIX）。22:30 evening 完整重做先寫 `analysis`。
    if prewarm:
        runlog.step("odds-snapshot", "skipped_prewarm", meeting=folder.name,
                    label="analysis", scored=len(scored))
        odds_races = None
    else:
        (folder / PREWARM_ONLY).unlink(missing_ok=True)
        odds_races = record_odds_snapshot(folder, "analysis")
        record_betfair_prices(runlog, folder, "analysis")
    if odds_races is None:
        pass
    elif odds_races == 0:
        runlog.step("odds-snapshot", "missing", meeting=folder.name,
                    label="analysis", races=0, scored=len(scored))
        runlog.warn(f"{folder.name}: 分析時一場賠率都影唔到（Sportsbet 頁冇賠率）"
                    f"—— 呢個場次冇賽前價，只會剩返當朝價")
    elif odds_races < len(scored):
        runlog.step("odds-snapshot", "partial", meeting=folder.name,
                    label="analysis", races=odds_races, scored=len(scored))
        runlog.warn(f"{folder.name}: 分析時只影到 {odds_races}/{len(scored)} 場賠率"
                    f"—— 差嗰幾場冇賽前價")
    else:
        runlog.step("odds-snapshot", "ok", meeting=folder.name,
                    label="analysis", races=odds_races)
    runlog.meeting(folder.name, "analysed" if complete else "analysed_partial",
                   races=scored, expected=expected, going=plan["going"] or None)
    runlog.data["races_added"].append({"meeting": folder.name, "races": scored,
                                       "expected_races": expected,
                                       "complete": complete,
                                       "going": plan["going"] or None})
    return folder, complete, (len(got) > len(have) or (force_reanalyse and complete))


AU_REPLAY_SOURCE_PATTERNS = (
    "* Race * Racecard.md",
    "* Race * Formguide.md",
    "* Race * Facts.md",
)
AU_EVIDENCE_PATTERNS = (
    *AU_REPLAY_SOURCE_PATTERNS,
    "Race_*_Logic.json",
    "Race_*_Auto_Analysis.md",
    "Race_*_Auto_Scoring.csv",
    "Race_*_Blend_Receipt.json",     # 混合排名收據（D11）：冇收據時 glob 唔中，manifest 逐位元組不變
    "Meeting_Auto_Scoring.csv",
    "Data_Health.json",
    "odds_history.json",
)


def _sealed_race_start_times(folder: Path, captured_at: datetime, raw: bytes | None = None) -> bytes:
    """Capture the timetable bytes and convert each known race to UTC."""
    path = folder / RACE_START_TIMES_FILE
    try:
        raw = raw if raw is not None else path.read_bytes()
        data = json.loads(raw)
        races = data["races"]
        if not isinstance(races, dict):
            raise ValueError("races must be an object")
        meeting_day = date.fromisoformat(folder.name[:10])
        folder_count = re.fullmatch(r"\d{4}-\d{2}-\d{2} (.+) Race 1-([1-9]\d*)", folder.name)
        if not folder_count or _venue_key(data.get("venue", "")) != _venue_key(folder_count.group(1)):
            raise ValueError("timetable venue mismatch")
        state = venue_state_exact(folder_count.group(1))
        if state not in STATE_TIMEZONES:
            return (json.dumps({"status": "unavailable", "reason": "unknown_venue"}, sort_keys=True, indent=2) + "\n").encode("utf-8")
        zone = STATE_TIMEZONES[state]
        local_tz = ZoneInfo(zone)
        tz_basis = {"timezone": zone, "state": state,
                    "source": "venue_state_exact"}
        count = int(folder_count.group(2))
        if count > 12:
            raise ValueError("invalid race count")
        if any(not re.fullmatch(r"[1-9]\d*", str(k)) or int(k) > count for k in list(races) + data.get("abandoned", [])):
            raise ValueError("invalid race number")
        known = {m.group(1) for p in folder.glob("Race_*_*")
                 if (m := re.fullmatch(r"Race_(\d+)_(?:Auto_Scoring\.csv|Logic\.json)", p.name))}
        if folder_count:
            known.update(str(n) for n in range(1, int(folder_count.group(2)) + 1))
        known.update(str(k) for k in races)
        known.update(str(k) for k in data.get("abandoned", []))
        converted = {}
        abandoned = {str(n) for n in data.get("abandoned", [])}
        for race, value in races.items():
            try:
                if str(race) in abandoned:
                    continue
                if isinstance(value, bool):
                    raise ValueError("invalid timestamp")
                if isinstance(value, (int, float)):
                    start = datetime.fromtimestamp(value, timezone.utc)
                elif isinstance(value, str):
                    start = datetime.fromisoformat(value.replace("Z", "+00:00"))
                    if start.tzinfo is None or start.utcoffset() is None:
                        start = start.replace(tzinfo=local_tz)
                else:
                    raise ValueError("invalid timestamp")
                if start.astimezone(local_tz).date() != meeting_day:
                    continue
                converted[str(race)] = start.astimezone(timezone.utc).isoformat()
            except (ValueError, TypeError, OverflowError, OSError):
                continue
        result = {"decision_at": captured_at.astimezone(timezone.utc).isoformat(),
                  "source": {"name": path.name, "sha256": hashlib.sha256(raw).hexdigest()},
                  "tz_basis": tz_basis,
                  "races": converted, "missing": sorted(known - converted.keys() - abandoned)}
    except Exception as exc:  # timetable failure must never block a prediction snapshot
        result = {"status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}
    return (json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _au_race_replay_patterns(race_no: int) -> tuple[str, ...]:
    return (
        f"* Race {race_no} Racecard.md",
        f"* Race {race_no} Formguide.md",
        f"* Race {race_no} Facts.md",
    )


def _au_race_evidence_patterns(race_no: int) -> tuple[str, ...]:
    return (
        *_au_race_replay_patterns(race_no),
        f"Race_{race_no}_Logic.json",
        f"Race_{race_no}_Auto_Analysis.md",
        f"Race_{race_no}_Auto_Scoring.csv",
        f"Race_{race_no}_Blend_Receipt.json",
        "odds_history.json",
    )


def _seal_one_race_evidence(runlog: RunLog, folder: Path, race_no: int,
                            evidence_root: Path) -> dict | None:
    """Seal a single refreshed race into its own immutable snapshot without touching prior snapshots."""
    recommendations = blend_receipt.scoring_recommendations(folder, race=race_no)
    captured_at = (
        datetime.now(ZoneInfo(TIMEZONE))
        if ZoneInfo is not None
        else datetime.now().astimezone()
    )
    projection = build_feature_projection(folder, captured_at=captured_at, races={race_no})
    try:
        timetable_raw = bounded_regular_read(folder / RACE_START_TIMES_FILE)
    except (OSError, ValueError):
        timetable_raw = None
    scope_bytes = (json.dumps({"scope": "per_race", "race": race_no}, sort_keys=True) + "\n").encode("utf-8")
    replay_patterns = _au_race_replay_patterns(race_no)
    if not _race_is_future(folder, race_no):
        return None

    class SealRejected(Exception):
        pass

    def validate_seal(completed_at: datetime) -> None:
        try:
            captured_start = _parse_start_timestamp(json.loads(timetable_raw or b"{}")["races"][str(race_no)])
        except (ValueError, TypeError, KeyError):
            captured_start = None
        if (captured_start is None or captured_at >= captured_start or completed_at >= captured_start
                or _race_start_status(folder, race_no, now=completed_at) != "future"):
            raise SealRejected(f"{folder.name} R{race_no}: 封印完成時已開跑或開跑時間無法核實")

    try:
        snapshot = create_immutable_snapshot(
            folder,
            domain="au",
            event_id=folder.name,
            patterns=_au_race_evidence_patterns(race_no),
            recommendations=recommendations,
            additional_files={
                PROJECTION_NAME: projection,
                "Race_Snapshot_Scope.json": scope_bytes,
                "Race_Start_Times.sealed.json": _sealed_race_start_times(folder, captured_at, timetable_raw or b""),
                **({RACE_START_TIMES_FILE: timetable_raw} if timetable_raw else {}),
            },
            seal_at_completion=True,
            preserve_decision_time=True,
            at=captured_at,
            validate_seal=validate_seal,
            capture_file_metadata=True,
            metadata_source_names=sorted({
                path.name for pattern in replay_patterns
                for path in folder.glob(pattern) if path.is_file() and path.stat().st_size > 0
            }),
        )
    except SealRejected as exc:
        runlog.warn(str(exc))
        return None
    # Pin the completion clock before registration. A side-effecting append
    # must not need another disk read to remember this receipt.
    raw_manifest = bounded_regular_read(snapshot / "manifest.json")
    manifest_sha = hashlib.sha256(raw_manifest).hexdigest()
    completed = json.loads(raw_manifest)["sealed_completed_at"]
    receipt = {
        "meeting": folder.name, "race": race_no, "snapshot": str(snapshot),
        "manifest_sha256": manifest_sha, "sealed_completed_at": completed,
    }
    runlog._pending_refresh_seals[(folder, race_no)] = receipt
    return _register_refresh_seal(runlog, folder, race_no, evidence_root, receipt, recommendations)


def _register_refresh_seal(runlog, folder, race_no, evidence_root, receipt, recommendations):
    """A retry pins the original manifest so even a partial append is idempotent."""
    snapshot = Path(receipt["snapshot"])
    record = record_prediction_decision_if_configured(
        domain=Domain.AU,
        event_id=folder.name,
        snapshot=snapshot,
        evidence_root=evidence_root,
        decision_state=DecisionState.RECOMMEND,
        recommendations=recommendations,
    )
    registered = {**receipt, "status": record.get("status"), "prediction_id": record.get("prediction_id")}
    runlog._pending_refresh_seals.pop((folder, race_no), None)
    try:
        _shadow_receipt(runlog, folder, snapshot, recommendations, record)
    except Exception as exc:  # noqa: BLE001
        _shadow_error(runlog, f"{folder.name} R{race_no}: {type(exc).__name__}: {exc}")
    return registered


def _checked_refresh_manifest(receipt):
    snapshot, digest = Path(receipt["snapshot"]), receipt["manifest_sha256"]
    raw = bounded_regular_read(snapshot / "manifest.json")
    if snapshot.is_symlink() or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("早更封印清單有變動")
    manifest = json.loads(raw)
    for item in manifest["files"]:
        name = item["name"]
        if (Path(name).name != name or not name or
                hashlib.sha256(bounded_regular_read(snapshot / name)).hexdigest() != item["sha256"]):
            raise ValueError("早更封印內容有變動")
    return manifest


def _unchanged_refresh_seal(runlog: RunLog, folder: Path, race: int) -> bool:
    """Reuse only an intact receipt we just registered, for exactly these live inputs."""
    receipt = getattr(runlog, "_refresh_seals", {}).get((folder, race))
    if not receipt:
        return False
    snapshot = Path(receipt["snapshot"])
    manifest = _checked_refresh_manifest(receipt)
    hashes = {item["name"]: item["sha256"] for item in manifest["files"]}
    patterns = (*_au_race_evidence_patterns(race), RACE_START_TIMES_FILE)
    files = {p.name: p for pattern in patterns for p in folder.glob(pattern)
             if p.is_file() and p.stat().st_size > 0}
    captured = {name for name in hashes if any(Path(name).match(pattern) for pattern in patterns)}
    if files.keys() != captured or RACE_START_TIMES_FILE not in files:
        return False
    if any(hashlib.sha256(bounded_regular_read(path)).hexdigest() != hashes[name]
           for name, path in files.items() if name not in ("odds_history.json", RACE_START_TIMES_FILE)):
        return False
    recommendations = blend_receipt.scoring_recommendations(folder, race=race)
    if recommendations != manifest["recommendations"]:
        return False
    at = datetime.fromisoformat(manifest["created_at"].replace("Z", "+00:00"))
    table = json.loads(_sealed_race_start_times(folder, at, bounded_regular_read(files[RACE_START_TIMES_FILE])))
    old_table = json.loads(bounded_regular_read(snapshot / "Race_Start_Times.sealed.json"))
    if (table.get("tz_basis") != old_table.get("tz_basis") or
            table.get("races", {}).get(str(race)) != old_table.get("races", {}).get(str(race))):
        return False
    # A timetable without a recognised venue can only be reused byte for byte.
    if not table.get("races", {}).get(str(race)) and (
            bounded_regular_read(files[RACE_START_TIMES_FILE]) != bounded_regular_read(snapshot / RACE_START_TIMES_FILE)):
        return False
    # Reconstruct the decision at its original cutoff. A later tick in the
    # meeting-wide history is not a new recommendation for this runner field.
    new_projection = json.loads(build_feature_projection(folder, captured_at=at, races={race}))
    old_projection = json.loads(bounded_regular_read(snapshot / PROJECTION_NAME))
    for projection in (new_projection, old_projection):
        projection["market"].pop("sha256", None)
    return new_projection == old_projection


def _check_refresh_cutoffs(runlog: RunLog) -> bool:
    """The final meeting list omits races that started while other venues ran."""
    ok = True
    receipts = getattr(runlog, "_refresh_seals", {})
    for folder, number in getattr(runlog, "_refresh_attempts", set()) | receipts.keys():
        try:
            receipt = receipts.get((folder, number))
            if not receipt or (folder, number) in runlog._pending_refresh_seals:
                if _race_start_status(folder, number) == "abandoned":
                    continue
                raise ValueError("未完成賽前留證")
            completed = _parse_start_timestamp(receipt["sealed_completed_at"])
            status = _race_start_status(folder, number, now=completed) if completed else "unknown"
            if status == "abandoned":
                _checked_refresh_manifest(receipt)
                continue
            if status != "future":
                raise ValueError("開跑時間改動，無法確認早更封印有效")
            if not _unchanged_refresh_seal(runlog, folder, number):
                raise ValueError("現有賽前資料同封印唔一致")
        except Exception as exc:  # Never let a failed check enable a publication.
            runlog.error("prediction-evidence", f"{folder.name} R{number} {type(exc).__name__}: {exc}")
            ok = False
    return ok


def _sealed_official(folder: Path, race: int) -> str | None:
    """最新一個涵蓋呢場嘅封存快照，正式排名用緊邊份收據（sha256）；純引擎 = None。"""
    root = prediction_snapshot_dir(folder)
    if not any(not is_snapshot_staging_dir(p.parent) for p in root.glob(f"*/{blend_receipt.receipt_name(race)}")):
        return None
    from sealed_snapshot import sort_snapshot_candidates
    candidates = []
    for manifest_path in root.glob("*/manifest.json"):
        if manifest_path.parent.name.startswith("."):
            continue
        try:
            created = datetime.fromisoformat(json.loads(bounded_regular_read(manifest_path))["created_at"])
            if created.utcoffset() is None:
                continue
            candidates.append((created, manifest_path))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    for _created, manifest_path in sort_snapshot_candidates(candidates):
        snapshot = manifest_path.parent
        if is_snapshot_staging_dir(snapshot):
            continue
        try:
            names = {item["name"] for item in json.loads(bounded_regular_read(manifest_path))["files"]}
            if "Race_Snapshot_Scope.json" in names:
                if json.loads(bounded_regular_read(snapshot / "Race_Snapshot_Scope.json")).get("race") != race:
                    continue
            elif f"Race_{race}_Logic.json" not in names:
                continue
        except (OSError, ValueError, KeyError, TypeError):
            continue
        got = blend_receipt.official(snapshot, race, meeting=folder.name)
        return got.receipt_sha256 if got else None
    return None


def _unsealed_blend_receipts(folders) -> dict[Path, list[int]]:
    """{場次資料夾: [場次]}：未開跑場次，而家嘅正式排名（收據＋純 Logic 一齊計）同最新快照講嘅唔同。
    收據新寫未封、撤回咗、或者重評後舊收據失效但快照仲係舊混合排名，三種都要補封。冇用過混合 = 唔讀快照內容。"""
    out: dict[Path, list[int]] = {}
    for folder in map(Path, folders):
        for race in race_numbers(folder):
            if not _race_is_future(folder, race):
                continue
            got = blend_receipt.official(folder, race, meeting=folder.name)
            if _sealed_official(folder, race) != (got.receipt_sha256 if got else None):
                out.setdefault(folder, []).append(race)
    return out


def _ensure_blend_receipts_sealed(runlog: RunLog, folders) -> bool:
    """發佈閘（`step_dashboard` 最後合併名單，晚更、早更、中途發佈、補發都經呢度；由磁碟推導）：
    頁面會出嘅混合排名一定要有同一份賽前封存；漏咗就即場補封，補唔到先唔發佈。"""
    try:
        # 晚更逐批發佈用嘅係凍結副本（有自己份正式快照，冇快照資料夾）：只核對，唔准喺副本補封，副本遲啲會清走
        frozen = getattr(runlog, "_publication_evidence", {})
        for folder in [f for f in folders if f in frozen]:
            picked = [[got.receipt_sha256 if got else None for got in
                       (blend_receipt.official(place, race, meeting=folder.name) for race in race_numbers(folder))]
                      for place in (folder, frozen[folder])]
            if picked[0] != picked[1]:
                runlog.error("prediction-evidence", f"{folder.name}: 發佈副本同正式快照嘅混合排名唔同，唔發佈")
                return False
        missing = _unsealed_blend_receipts([f for f in folders if f not in frozen])
        if not missing:
            return True
        evidence_root = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT",
                                            Path.home() / "WongChoiData" / "WongChoiControl")) / "evidence"
        for folder, races in missing.items():
            for race in races:
                if _seal_one_race_evidence(runlog, folder, race, evidence_root) is None:
                    raise ValueError(f"{folder.name} R{race} 補封期間已開跑")
        runlog.step("model-blend-seal", "ok", races={f.name: r for f, r in missing.items()})
        missing = _unsealed_blend_receipts(missing)
    except Exception as exc:  # noqa: BLE001 — 核對唔到就唔發佈
        runlog.error("prediction-evidence", f"混合收據封存核對失敗：{type(exc).__name__}: {exc}")
        return False
    for folder, races in missing.items():
        runlog.error("prediction-evidence", f"{folder.name} R{races}: 混合收據未封存，唔發佈")
    return not missing


def _has_meeting_seal(folder: Path) -> bool:
    """呢個場次封過全場快照未（逐場快照帶 `Race_Snapshot_Scope.json`，唔計）。"""
    return any(not is_snapshot_staging_dir(manifest.parent)
               and not (manifest.parent / "Race_Snapshot_Scope.json").exists()
               for manifest in prediction_snapshot_dir(folder).glob("*/manifest.json"))


def _first_card_complete(runlog: RunLog, folder: Path) -> bool:
    expected = getattr(runlog, "_first_card_expected", {}).get(folder)
    return bool(expected) and expected == set(race_numbers(folder))


class FirstCardTimingError(ValueError):
    pass


def step_prediction_evidence(runlog: RunLog, meeting_dirs: list[Path], *, early: bool = False,
                             only_races: list[int] | None = None) -> bool:
    """Freeze and register every meeting before its recommendations may publish."""
    if not meeting_dirs:
        runlog.step("prediction-evidence", "no_changes")
        return True
    evidence_root = Path(
        os.environ.get(
            "WONGCHOI_CONTROL_STATE_ROOT",
            Path.home() / "WongChoiData" / "WongChoiControl",
        )
    ) / "evidence"
    per_race_map = runlog.data.get("per_race_refreshed") or {}
    written = []
    for folder in meeting_dirs:
        per_race = only_races if only_races is not None else per_race_map.get(folder.name)
        if only_races is not None or (per_race and folder not in getattr(runlog, "_first_cards", ())):
            for race_no in sorted({int(r) for r in per_race}):
                if not _race_is_future(folder, race_no):
                    if only_races is not None:
                        runlog.error("prediction-evidence", f"{folder.name} R{race_no}: 補混合未能喺開跑前封存")
                        return False
                    continue
                try:
                    key = (folder, race_no)
                    if early or only_races is not None:
                        runlog._refresh_attempts.add(key)
                    pending = runlog._pending_refresh_seals.get(key)
                    if pending:
                        manifest = _checked_refresh_manifest(pending)
                        if not _race_is_future(folder, race_no):
                            raise ValueError("已過重試登記時間")
                        runlog._refresh_seals[key] = _register_refresh_seal(
                            runlog, folder, race_no, evidence_root, pending, manifest["recommendations"])
                    if (not early or pending) and _unchanged_refresh_seal(runlog, folder, race_no):
                        written.append({**runlog._refresh_seals[(folder, race_no)], "reused": True})
                        continue
                    record = _seal_one_race_evidence(runlog, folder, race_no, evidence_root)
                    if record is None and only_races is not None:
                        raise ValueError("補混合未能喺開跑前封存")
                    if record is not None:
                        written.append(record)
                        if key in runlog._refresh_attempts:
                            runlog._refresh_seals[key] = dict(record)
                except Exception as exc:  # noqa: BLE001
                    if early:
                        runlog.warn(f"{folder.name} R{race_no} 即時封印失敗，發佈前再核對（{type(exc).__name__}）")
                        continue
                    runlog.error(
                        "prediction-evidence",
                        f"{folder.name} R{race_no}: {type(exc).__name__}: {exc}",
                    )
                    return False
            continue
        try:
            try:
                recommendations = blend_receipt.scoring_recommendations(folder)
            except ScoringCSVMismatch as exc:
                if folder not in getattr(runlog, "_first_cards", ()):
                    raise
                runlog.warn(f"{folder.name} 全場評分資料不一致，改逐場封印：{exc}")
                runlog._first_cards.discard(folder)
                if not step_prediction_evidence(runlog, [folder], early=early):
                    return False
                continue
            captured_at = (
                datetime.now(ZoneInfo(TIMEZONE))
                if ZoneInfo is not None
                else datetime.now().astimezone()
            )
            projection = build_feature_projection(folder, captured_at=captured_at)
            try:
                timetable_raw = bounded_regular_read(folder / RACE_START_TIMES_FILE)
            except (OSError, ValueError):
                timetable_raw = None
            sealed_times = _sealed_race_start_times(folder, captured_at, timetable_raw or b"")
            captured_starts = json.loads(sealed_times).get("races", {})

            first_card = folder in getattr(runlog, "_first_cards", ())

            def validate_meeting_seal(completed_at: datetime) -> None:
                # A race that was still ahead at capture must remain ahead until
                # the immutable snapshot is complete, including timetable changes.
                if first_card:
                    for race in per_race:
                        start = _parse_start_timestamp(captured_starts.get(str(race)))
                        if (not start or captured_at >= start or completed_at >= start
                                or _race_start_status(folder, int(race), now=captured_at) != "future"
                                or _race_start_status(folder, int(race), now=completed_at) != "future"):
                            raise FirstCardTimingError(f"{folder.name} R{race}: 全場封印時間不合資格")
                    return
                for race, raw_start in captured_starts.items():
                    start = _parse_start_timestamp(raw_start)
                    if start and captured_at < start and (
                        completed_at >= start or
                        _race_start_status(folder, int(race), now=completed_at) != "future"
                    ):
                        raise ValueError(f"{folder.name} R{race}: 封印期間開跑或時間無法核實")

            if first_card:
                validate_meeting_seal(captured_at)
            snapshot = create_immutable_snapshot(
                folder,
                domain="au",
                event_id=folder.name,
                patterns=AU_EVIDENCE_PATTERNS,
                recommendations=recommendations,
                additional_files={PROJECTION_NAME: projection,
                                  "Race_Start_Times.sealed.json": sealed_times,
                                  **({RACE_START_TIMES_FILE: timetable_raw} if timetable_raw else {})},
                seal_at_completion=True,
                preserve_decision_time=True,
                at=captured_at,
                validate_seal=validate_meeting_seal,
                capture_file_metadata=True,
                metadata_source_names=sorted({path.name for pattern in AU_REPLAY_SOURCE_PATTERNS
                    for path in folder.glob(pattern) if path.is_file() and path.stat().st_size > 0}),
            )
            record = record_prediction_decision_if_configured(
                domain=Domain.AU,
                event_id=folder.name,
                snapshot=snapshot,
                evidence_root=evidence_root,
                decision_state=DecisionState.RECOMMEND,
                recommendations=recommendations,
            )
        except FirstCardTimingError:
            runlog._first_cards.discard(folder)
            if not step_prediction_evidence(runlog, [folder], early=early):
                return False
            continue
        except Exception as exc:  # noqa: BLE001
            runlog.error(
                "prediction-evidence",
                f"{folder.name}: {type(exc).__name__}: {exc}",
            )
            return False
        written.append({"meeting": folder.name, "snapshot": str(snapshot),
                        "status": record.get("status"), "prediction_id": record.get("prediction_id")})
        try:
            _shadow_receipt(runlog, folder, snapshot, recommendations, record)
        except Exception as exc:  # noqa: BLE001
            _shadow_error(runlog, f"{folder.name}: {type(exc).__name__}: {exc}")
    runlog.step("prediction-evidence", "ok", meetings=written)
    return True


# ── 步驟 3（morning）：場地 / 退出馬 / 人馬變動 ─────────────────────────────
MATERIAL_FIELDS = ("going", "scratchings", "jockeys", "barriers", "field_size")


def step_refresh_active(runlog: RunLog, today: date, *, max_meetings: int = 0,
                        rounds: int = 1, round_gap: int = 420, early_publish=None) -> list[Path]:
    """重新確認 live dashboard 上每個場次嘅最新資料，有實質變動先重新評分。"""
    runlog.step("refresh-active", "start")
    # 同 review 一樣，準則係「而家掛喺 dashboard」而唔係 folder 日期 ——
    # 咁樣就唔會摸到 `AU_Racing` 根目錄嗰批 backtest 語料庫場次。
    on_dashboard = dashboard_au_meetings(runlog)
    if on_dashboard is None:
        raise TemporaryFailure("攞唔到 live dashboard snapshot —— 唔知要覆核邊個場次")
    folders: list[Path] = []
    for meeting in on_dashboard:
        if not meeting["date"] or date.fromisoformat(meeting["date"]) < today:
            # 已跑完嘅場次冇「最新退出馬」可言，交畀 evening job 覆盤／歸檔。
            continue
        folder = find_meeting_dir(meeting["date"], meeting["venue"])
        if folder is None or folder.parent == ARCHIVE_ROOT:
            runlog.meeting(meeting["key"], "refresh_skipped",
                           reason="本機冇 live folder")
            continue
        folders.append(folder)
    if max_meetings and len(folders) > max_meetings:
        dropped = [f.name for f in folders[max_meetings:]]
        runlog.warn(f"--max-meetings={max_meetings}：今次唔覆核 {dropped}"
                    f"（唔係靜靜咁截，記低喺 log）")
        folders = folders[:max_meetings]
    runlog.step("refresh-active", "dashboard-scan",
                au_on_dashboard=[m["key"] for m in on_dashboard],
                to_check=[f.name for f in folders])
    if not folders:
        runlog.step("refresh-active", "nothing-to-do")
        return []

    starts = []
    if early_publish is not None:
        try:
            today_folders = [f for f in AU_RACING.iterdir()
                             if f.is_dir() and f.name.startswith(today.isoformat())]
        except OSError as exc:
            runlog.warn(f"中途發佈讀唔到場次目錄：{exc}")
            today_folders = []
        for folder in today_folders:
            try:
                table = json.loads((folder / RACE_START_TIMES_FILE).read_text(encoding="utf-8"))
                if not isinstance(table, dict) or not isinstance(table.get("races"), dict):
                    continue
                abandoned = {str(n) for n in table.get("abandoned", [])}
                for number, raw in table["races"].items():
                    start = _parse_start_timestamp(raw)
                    if str(number) not in abandoned and start and _race_start_status(folder, int(number)) == "future":
                        starts.append((start, folder))
            except (OSError, ValueError, TypeError, KeyError):
                continue
    earliest = min(starts, key=lambda item: item[0])[1] if starts else None
    earliest_done = False
    early_attempted = False

    events = api_next_events(runlog)
    api = events_by_day(events)
    updated: list[Path] = []
    early_ready: list[Path] = []
    remaining = list(folders)
    dry_rounds = 0
    gap = round_gap
    for round_no in range(1, max(1, rounds) + 1):
        if not remaining:
            break
        if round_no > 1:
            # ⚠️ 早更嘅窗口比晚更窄好多（10:00 開工，最早一場大約 11:44 開跑），
            # 所以 plist 傳細啲嘅 --rounds / --round-gap。
            runlog.step("refresh-active", "cooldown", round_no=round_no,
                        sleep_seconds=gap,
                        waiting_for=[f.name for f in remaining])
            time.sleep(gap)
            reset_outbound_gate(runlog)
        still: list[Path] = []
        progressed = False
        for folder in remaining:
            previous_races = set(runlog.data.get("per_race_refreshed", {}).get(folder.name, ()))
            meeting_log_start = len(runlog.data["meetings_processed"])
            try:
                changed = refresh_one_meeting(runlog, folder, api)
            except TemporaryFailure as exc:
                runlog.meeting(folder.name, "refresh_deferred", detail=str(exc),
                               round_no=round_no)
                still.append(folder)
                continue
            except Exception as exc:  # noqa: BLE001
                runlog.meeting(folder.name, "failed",
                               detail=f"{type(exc).__name__}: {exc}")
                runlog.error("refresh-active", f"{folder.name}: {exc}")
                continue
            entries = [entry for entry in runlog.data["meetings_processed"][meeting_log_start:]
                       if entry["meeting"] == folder.name]
            statuses = [entry["status"] for entry in entries]
            if changed:
                if set(runlog.data.get("per_race_refreshed", {}).get(folder.name, ())) - previous_races:
                    progressed = True
                repeat = folder in updated
                if not repeat:
                    updated.append(folder)
                # Seal each completed rescore before waiting for other venues, retries
                # or exotic prices. Publication still goes through the final check.
                if runlog.data.get("per_race_refreshed", {}).get(folder.name):
                    try:
                        if repeat:
                            for entry in entries:
                                if entry["status"] == "rescored":
                                    step_prediction_evidence(runlog, [folder], early=True, only_races=entry["races"])
                        else:
                            step_prediction_evidence(runlog, [folder], early=True)
                    except Exception as exc:  # Final publication gate remains mandatory.
                        runlog.warn(f"{folder.name} 即時留證未完成，發佈前再核對（{type(exc).__name__}）")
            if statuses and statuses[-1] == "refresh_deferred":
                still.append(folder)
            complete = (bool(statuses) and statuses[-1] in ("rescored", "unchanged")
                        and getattr(runlog, "_refresh_status", {}).get(folder, "not_needed") != "incomplete")
            if folder in updated and complete and folder not in early_ready:
                early_ready.append(folder)
            if folder == earliest and complete:
                earliest_done = True
            if earliest_done and early_ready and not early_attempted:
                early_attempted = True
                try:
                    early_publish(list(early_ready))
                except Exception as exc:  # Early publication must never stop the normal run.
                    runlog.warn(f"中途發佈失敗：{type(exc).__name__}: {exc}")
        if len(still) == len(remaining) and not progressed:
            dry_rounds += 1
            gap = min(int(gap * 1.6), 1800)
        else:
            dry_rounds = 0
            gap = round_gap
        remaining = still
        remaining = rotate_for_fairness(remaining)
        if dry_rounds >= 2:
            runlog.warn(f"連續 {dry_rounds} 輪覆核唔到 —— 停止覆核，"
                        f"現有分析保持不變（唔會用半份資料去改分）")
            break
    if remaining:
        runlog.step("refresh-active", "still-pending",
                    meetings=[f.name for f in remaining],
                    detail="呢啲場次今次覆核唔到，分析保持原狀")
    runlog.step("refresh-active", "done", checked=len(folders),
                updated=len(updated), pending=len(remaining))
    return updated


def _racecard_original_draws(folder: Path, race_number: int, horses: dict) -> dict | None:
    """Recover original draws only from one complete, identity-matched racecard."""
    cards = list(folder.glob(f"* Race {race_number} Racecard.md"))
    if len(cards) != 1:
        return None
    try:
        body = cards[0].read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    draws = {}
    names = {}
    for match in re.finditer(r"^(\d+)\.\s+(.+?)\s+\((\d+)\)\s*$", body, re.M):
        number, name, draw = match.groups()
        number = str(int(number))
        if number in draws or int(draw) <= 0:
            return None
        draws[number] = str(int(draw))
        names[number] = normalise(name)
    if set(draws) != set(map(str, horses)) or len(set(draws.values())) != len(draws):
        return None
    if any(not isinstance(value, dict) or names[str(number)] != normalise(value.get("horse_name", ""))
           for number, value in horses.items()):
        return None
    return draws


def stored_race_state(folder: Path) -> dict[int, dict]:
    """由 Logic.json 讀返分析當時用嘅資料。"""
    state: dict[int, dict] = {}
    for path in sorted(folder.glob("Race_*_Logic.json")):
        m = re.search(r"Race_(\d+)_Logic\.json$", path.name)
        if not m:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        horses = data.get("horses") or {}
        raw_draws = _racecard_original_draws(folder, int(m.group(1)), horses)
        state[int(m.group(1))] = {
            "going": normalise_going((data.get("race_analysis") or {}).get("going")),
            "jockeys": {str(k): str((v or {}).get("jockey") or "").strip()
                        for k, v in horses.items() if isinstance(v, dict)},
            "barriers": raw_draws if raw_draws is not None else {
                str(k): str((v or {}).get("barrier") or "").strip()
                for k, v in horses.items() if isinstance(v, dict)},
            "barrier_basis": "original_draw" if raw_draws is not None else "logic_unverified_draw",
            "field": sorted(str(k) for k in horses),
        }
    return state


# ⚠️ 索引頁 slug 同場次夾名唔一定對得上，所以配對一定要用 `match_venue`，
# 唔可以用「slug 係唔係場次名嘅子串」。2026-08-12 實測：索引頁係
# `devonport_synthetic` 而場次夾係 `Devonport`，子串比對永遠唔中，於是重新推導
# 報「索引頁亦搵唔到對應馬場」。`match_venue` 已經處理呢類（Mt Isa / Murray Bdge
# 都係同一族），六個真 slug 全部配得中而且唔會亂配。
def index_slug_for(index: dict, folder_name: str) -> str | None:
    venue = venue_from_folder(folder_name)
    # 完全同 key 先揀（Sol 12-03：Poly 資料夾唔可以被排先嘅草地 slug 搶走）
    matches = ([slug for slug in index if normalise(slug) == normalise(venue)]
               or [slug for slug in index if _venue_key(slug) == _venue_key(venue)]
               or [slug for slug in index if match_venue(slug, [venue])])
    return matches[0] if len(matches) == 1 else None


def live_race_state(runlog: RunLog, folder: Path) -> tuple[dict[int, dict], str]:
    """重抓賽事頁 → 每場最新 going / 退出馬 / 騎師 / 檔位 / 馬匹數。"""
    from claw_sportsbet_form import BASE, parse_race, parse_runner_blocks
    key = mapping_key_for(folder)
    if not key:
        # ⚠️ 攞唔到就由當日索引頁重新推導 —— 覆盤路徑一直有做呢步，覆核冇，於是
        # 對應表一有缺失就直接放棄。2026-08-12 實測：五個場次因為對應表俾自動更新
        # 抹走，覆核全部報 `refresh_deferred`，退出馬同場地變化一個都冇覆核到。
        # 對應表係由索引頁推導出嚟嘅，所以缺失係補得返嘅，唔應該當成死路。
        day = folder.name[:10]
        try:
            index = fetch_date_index(runlog, day)
        except TemporaryFailure as exc:
            raise TemporaryFailure(
                f"對應表冇呢個場次，而索引頁又攞唔到（{exc}）") from exc
        slug = index_slug_for(index, folder.name)
        if slug:
            meta_i = index[slug]
            retained = ensure_mapping(runlog, folder.name, day, slug,
                                      meta_i["meetingId"], meta_i["races"])
            key = folder.name
            runlog.step("mapping-rederived", "ok" if retained else "removed", meeting=folder.name,
                        slug=slug)
        else:
            raise TemporaryFailure(
                f"對應表冇呢個場次，索引頁亦搵唔到對應馬場"
                f"（索引有：{sorted(index)[:8]}）")
    if runlog.site_refusing:
        raise TemporaryFailure(outbound_gate_message(
            runlog,
            "個站今次 run 已經拒絕，唔再敲門攞最新頁面",
            "本機網絡今輪未恢復，冷卻後再攞最新頁面",
        ))
    mapping = load_mapping()
    meta = mapping.get(key)
    if meta is not None:
        meta = repair_postponed_mapping(meta.get("meetingId")).get(key)
    if meta is None:
        raise TemporaryFailure(f"對應表已移除舊場次：{key}")
    state: dict[int, dict] = {}
    going_seen = ""
    for race_id in meta["races"]:
        # 逐場一版，`force=True` 因為要最新退出馬／場地，唔可以讀舊 cache。
        # 撞到拒絕即停 —— 半份最新資料唔可以用嚟判斷「有冇變」。
        venue = venue_from_folder(folder.name)
        with race_page_plan(meta["date"], {**meta, "venue": venue}):
            html = fetch_page(runlog, f"{BASE}/{meta['meetingId']}/{race_id}/",
                              force=True,
                              where=f"{key} 覆核重抓（raceId={race_id}）")
        if not html:
            raise TemporaryFailure(f"重抓賽事頁失敗（race_id={race_id}），停止重抓")
        parsed = parse_race(html)
        rno = (parsed["meta"] or {}).get("race_number")
        if rno is None:
            continue
        if int(rno) in state:
            raise TemporaryFailure(f"重抓賽事頁場次重複（R{rno}）")
        blocks = {b["name"].lower(): b for b in parse_runner_blocks(html)}
        overview = parsed["overview"]
        going = normalise_going((parsed["meta"] or {}).get("track_condition"))
        going_seen = going or going_seen
        state[int(rno)] = {
            "going": going,
            "scratched": sorted(str(n) for n, v in overview.items()
                                if v.get("scratched")),
            "jockeys": {str(n): str(v.get("jockey") or "").strip()
                        for n, v in overview.items() if not v.get("scratched")},
            "barriers": {str(n): str(blocks.get((v.get("name") or "").lower(), {})
                                     .get("barrier") or "").strip()
                         for n, v in overview.items() if not v.get("scratched")},
            "field": sorted(str(n) for n, v in overview.items()
                            if not v.get("scratched")),
        }
    return state, going_seen


def diff_race_state(stored: dict[int, dict], live: dict[int, dict]) -> dict:
    """→ {race_no: {field: (was, now)}}。只睇會影響排名嘅欄位。"""
    changes: dict[int, dict] = {}
    for rno, now in sorted(live.items()):
        was = stored.get(rno)
        if was is None:
            continue
        delta: dict = {}
        if now["going"] and now["going"] != was["going"]:
            delta["going"] = [was["going"], now["going"]]
        gone = sorted(set(was["field"]) - set(now["field"]))
        added = sorted(set(now["field"]) - set(was["field"]))
        if gone:
            delta["scratchings"] = gone
        if added:
            # 後備馬入替 —— 同退出馬一樣要重新評分。
            delta["emergencies_in"] = added
        jockey_swaps = {n: [was["jockeys"].get(n, ""), now["jockeys"][n]]
                        for n in now["jockeys"]
                        if n in was["jockeys"]
                        and normalise(was["jockeys"].get(n, "")) != normalise(now["jockeys"][n])
                        and now["jockeys"][n]}
        if jockey_swaps:
            delta["jockeys"] = jockey_swaps
        barrier_swaps = {n: [was["barriers"].get(n, ""), now["barriers"][n]]
                         for n in now["barriers"]
                         if n in was["barriers"] and now["barriers"][n]
                         and was["barriers"].get(n, "") != now["barriers"][n]}
        if barrier_swaps:
            delta["barriers"] = barrier_swaps
        if len(now["field"]) != len(was["field"]):
            delta["field_size"] = [len(was["field"]), len(now["field"])]
        if delta:
            changes[rno] = delta
    return changes


#: 會改變**出賽名單／每匹馬資料**嘅變動 —— 呢啲唔可以只重算分數。
FIELD_LEVEL_CHANGES = ("scratchings", "emergencies_in", "barriers", "jockeys",
                       "field_size")


def official_going_for(api: dict, folder_name: str) -> str:
    """API 官方地況。精確比 —— 子字串會令 Gold Coast Poly 攞 Gold Coast 地況（2026-10-24）。"""
    want = _venue_key(venue_from_folder(folder_name))
    for venue, slot in (api.get(folder_name[:10]) or {}).items():
        if _venue_key(venue) == want:
            return normalise_going(slot.get("going"))
    return ""


RE_RANK_ROW = re.compile(
    r"^\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([^|]+?)\s*\|", re.M)


def top_picks_snapshot(folder: Path, depth: int = 3) -> dict[int, list[tuple]]:
    """{場號: [(排名, 馬號, 馬名), …]}，由已生成嘅分析檔讀。

    ⚠️ 呢個係**我哋published咗嘅排名**，所以重評分前後各影一次就答得到
    「排名有冇郁」。之前冇人記低呢樣：run log 有退出馬、有場地變化，但唔知
    重評分之後頭幾揀究竟變咗未 —— 而嗰個先係 Kelvin 真正想知嘅嘢。
    """
    out: dict[int, list[tuple]] = {}
    for f in folder.glob("Race_*_Auto_Analysis.md"):
        m = re.search(r"Race_(\d+)_", f.name)
        if not m:
            continue
        body = f.read_text(errors="replace")
        i = body.find("全場綜合戰力排名")
        if i < 0:
            continue
        rows = RE_RANK_ROW.findall(body[i:i + 4000])[:depth]
        out[int(m.group(1))] = [(int(r), int(n), nm.strip()) for r, n, nm in rows]
    # 混合排名試上線：有效收據嘅場次，正式排名由收據計（Analysis.md 永遠係純引擎）
    for race in list(out) if blend_receipt.has_receipts(folder) else ():
        picks = blend_receipt.official_picks(folder, race, depth)
        if picks is not None:
            out[race] = picks
    return out


def diff_top_picks(before: dict, after: dict) -> list[dict]:
    """邊幾場嘅頭幾揀真係郁咗。只報有變嗰啲。"""
    moved = []
    for rno in sorted(set(before) | set(after)):
        b = [(n, nm) for _r, n, nm in before.get(rno, [])]
        a = [(n, nm) for _r, n, nm in after.get(rno, [])]
        if b and a and b != a:
            moved.append({"race": rno,
                          "before": [f"{n} {nm}" for n, nm in b],
                          "after": [f"{n} {nm}" for n, nm in a]})
    return moved


def _race_id_map(meta: dict) -> tuple[dict[int, str], bool]:
    """Map race_number -> Sportsbet raceId from cached race pages; never guess order when cache exists."""
    races = [str(r) for r in (meta.get("races") or []) if str(r).strip()]
    mid = str(meta.get("meetingId") or "").strip()
    if not races or not mid:
        return {}, False
    mapping: dict[int, str] = {}
    any_cache = False
    try:
        from claw_sportsbet_form import BASE, SportsbetFormFetcher, cached_page_race_number
        fetch = SportsbetFormFetcher(delay=0.0, verbose=False)
        for rid in races:
            cache = fetch._cache_path(f"{BASE}/{mid}/{rid}/")
            if not cache.exists():
                continue
            any_cache = True
            rno = cached_page_race_number(cache)
            if rno:
                mapping[int(rno)] = rid
    except Exception:  # noqa: BLE001
        pass
    if any_cache:
        return mapping, True
    return {i: rid for i, rid in enumerate(races, 1)}, False


def _race_input_files(folder: Path, race_no: int) -> dict[str, list[Path]]:
    """Locate Racecard, Formguide, and Facts files for one race number."""
    out: dict[str, list[Path]] = {"Racecard": [], "Formguide": [], "Facts": []}
    for path in sorted(folder.iterdir()):
        if not path.is_file() or path.is_symlink():
            continue
        if re.search(rf"\bRace {race_no} Racecard\.md$", path.name):
            out["Racecard"].append(path)
        elif re.search(rf"\bRace {race_no} Formguide\.md$", path.name):
            out["Formguide"].append(path)
        elif (re.search(rf"\bRace {race_no} Facts\.md$", path.name)
              or re.fullmatch(rf"(?:.* )?Race_{race_no}_Facts\.md", path.name)):
            out["Facts"].append(path)
    return out


def _seed_staging_dir(folder: Path, stage: Path, race_no: int, *, include_logic: bool) -> None:
    """Copy read-only context and target race inputs into an isolated staging directory."""
    for shared_name in (RACE_START_TIMES_FILE, ".ra_meeting.json", "ra_meeting.json", "odds_history.json", "Meeting_Summary.md"):
        src = folder / shared_name
        if src.is_file() and not src.is_symlink():
            shutil.copy2(src, stage / shared_name)
    inputs = _race_input_files(folder, race_no)
    kinds = ("Racecard", "Formguide", "Facts") if include_logic else ("Racecard", "Formguide")
    for kind in kinds:
        for src in inputs[kind]:
            shutil.copy2(src, stage / src.name)
    if include_logic:
        logic_src = folder / f"Race_{race_no}_Logic.json"
        if logic_src.is_file() and not logic_src.is_symlink():
            shutil.copy2(logic_src, stage / logic_src.name)


def _collect_staged_race_files(stage: Path, race_no: int, *, require_inputs: bool = True) -> dict[str, Path] | None:
    """Validate staged per-race outputs before atomic replacement into the live meeting dir."""
    staged: dict[str, Path] = {}
    if require_inputs:
        inputs = _race_input_files(stage, race_no)
        for kind in ("Racecard", "Formguide", "Facts"):
            if len(inputs[kind]) != 1 or inputs[kind][0].stat().st_size <= 0:
                return None
            staged[inputs[kind][0].name] = inputs[kind][0]
    for name in (f"Race_{race_no}_Logic.json",
                 f"Race_{race_no}_Auto_Analysis.md",
                 f"Race_{race_no}_Auto_Scoring.csv"):
        path = stage / name
        if not path.is_file() or path.is_symlink() or path.stat().st_size <= 0:
            return None
        staged[name] = path
    try:
        logic = json.loads((stage / f"Race_{race_no}_Logic.json").read_text(encoding="utf-8"))
        if not isinstance(logic, dict) or not isinstance(logic.get("horses"), dict) or not logic["horses"]:
            return None
        meta_race = (logic.get("race_analysis") or {}).get("race_number")
        if meta_race not in (None, "") and int(str(meta_race)) != race_no:
            return None
        with (stage / f"Race_{race_no}_Auto_Scoring.csv").open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        if not rows:
            return None
        for row in rows:
            raw_rno = row.get("race_number")
            if raw_rno not in (None, "") and int(float(raw_rno)) != race_no:
                return None
    except (OSError, ValueError, TypeError, csv.Error, UnicodeError):
        return None
    return staged


def _recover_race_journal(journal: Path) -> None:
    """Restore every pre-transaction file; keep journal and backups on any error."""
    data = json.loads(journal.read_text(encoding="utf-8"))
    folder = journal.parent
    backup = folder / data["backup"]
    for item in data["files"]:
        dst = folder / item["name"]
        if item["existed"]:
            # Copy, don't consume the backup: recovery itself may be interrupted.
            tmp = folder / (".restore-" + item["name"])
            shutil.copy2(backup / item["name"], tmp)
            os.replace(tmp, dst)
        else:
            dst.unlink(missing_ok=True)
    journal.unlink()
    shutil.rmtree(backup)


def _recover_meeting_journals(folder: Path) -> None:
    for journal in sorted(folder.glob(".race-transaction-*.json")):
        _recover_race_journal(journal)


def _commit_race_files(folder: Path, race_no: int, staged_files: dict[str, Path],
                       backup_dir: Path) -> str:
    """Journal backups before replacement, and recover after interruption."""
    _recover_meeting_journals(folder)
    if not _race_is_future(folder, race_no):
        return "unknown_start" if _race_start_status(folder, race_no) == "unknown" else "crossed_start"
    backup = Path(tempfile.mkdtemp(prefix=f".race-backup-{race_no}-", dir=folder))
    journal = folder / f".race-transaction-{race_no}.json"
    entries = []
    try:
        for name in sorted(staged_files):
            dst = folder / name
            existed = dst.exists()
            if existed:
                shutil.copy2(dst, backup / name)
            entries.append({"name": name, "existed": existed})
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder,
                                         prefix=".race-journal-", delete=False) as handle:
            json.dump({"backup": backup.name, "files": entries}, handle)
            handle.flush()
            os.fsync(handle.fileno())
            journal_tmp = Path(handle.name)
        os.replace(journal_tmp, journal)
    except BaseException:
        if not journal.exists():
            shutil.rmtree(backup, ignore_errors=True)
        raise
    try:
        for name in sorted(staged_files):
            if not _race_is_future(folder, race_no):
                outcome = "unknown_start" if _race_start_status(folder, race_no) == "unknown" else "crossed_start"
                _recover_race_journal(journal)
                return outcome
            os.replace(staged_files[name], folder / name)
    except Exception:
        _recover_race_journal(journal)
        raise
    journal.unlink()
    try:
        shutil.rmtree(backup)
    except OSError as exc:
        try:
            log(f"⚠️  已更新但未能清理備份 {backup}: {exc}")
        except OSError:
            pass  # The replacement is already committed, even if logging also fails.
    return "committed"


def _merge_meeting_scoring_csv(folder: Path, *, updated_races: set[int] | None = None) -> Path | None:
    """Re-merge Meeting_Auto_Scoring.csv from per-race CSVs (preserving old rows for untouched races)."""
    updated_set = {int(r) for r in (updated_races or ())}
    existing_rows_by_race: dict[int, list[dict]] = {}
    meeting_csv = folder / "Meeting_Auto_Scoring.csv"
    if meeting_csv.is_file() and not meeting_csv.is_symlink():
        try:
            with meeting_csv.open(encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    try:
                        rno = int(float(row.get("race_number") or 0))
                    except (TypeError, ValueError):
                        continue
                    if rno > 0:
                        existing_rows_by_race.setdefault(rno, []).append(dict(row))
        except (OSError, csv.Error, UnicodeError):
            existing_rows_by_race = {}

    per_race_rows: dict[int, list[dict]] = {}
    for path in sorted(folder.glob("Race_*_Auto_Scoring.csv")):
        match = re.fullmatch(r"Race_(\d+)_Auto_Scoring\.csv", path.name)
        if not match or not path.is_file() or path.is_symlink():
            continue
        rno = int(match.group(1))
        try:
            with path.open(encoding="utf-8-sig", newline="") as handle:
                rows = [dict(row) for row in csv.DictReader(handle)]
        except (OSError, csv.Error, UnicodeError) as exc:
            if rno in updated_set:
                raise TemporaryFailure(f"R{rno} scoring CSV unreadable: {exc}") from exc
            continue
        if rows:
            per_race_rows[rno] = rows
        elif rno in updated_set:
            raise TemporaryFailure(f"R{rno} scoring CSV empty")

    missing_updated = updated_set - set(per_race_rows)
    if missing_updated:
        raise TemporaryFailure(f"Missing updated scoring CSV: {sorted(missing_updated)}")
    all_races = sorted(set(per_race_rows) | (set(existing_rows_by_race) - updated_set))
    merged: list[dict] = []
    for rno in all_races:
        if rno in updated_set:
            merged.extend(per_race_rows.get(rno) or [])
        elif rno in existing_rows_by_race:
            merged.extend(existing_rows_by_race[rno])
        else:
            merged.extend(per_race_rows.get(rno) or [])

    if not merged:
        return None
    fields = list(merged[0].keys())
    for row in merged[1:]:
        fields.extend(key for key in row if key not in fields)
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    writer.writerows(merged)
    payload = output.getvalue()
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="",
            dir=folder, prefix=".Meeting_Auto_Scoring.csv.", suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
            temp_path = Path(handle.name)
        os.replace(temp_path, meeting_csv)
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink(missing_ok=True)
    return meeting_csv


def rebuild_meeting_from_cache(runlog: RunLog, folder: Path, key: str,
                               going: str, *,
                               target_races: list[int] | set[int] | None = None,
                               report: dict | None = None) -> bool:
    """由**已重抓嘅** cache 頁逐場喺隔離暫存目錄重建未開跑場次，驗證後原子替換。

    ⚠️ 點解唔可以只跑 `au_auto_orchestrator`（純重評分）：佢由現有
    `Race_N_Logic.json` 重算，而 Logic 係由通宵寫嘅 Racecard 砌出嚟 —— 一隻通宵
    之後才退出嘅馬仍然喺 Logic 裡面，於是照樣入榜。2026-08-05 實測：Canterbury
    7 場偵測到 24 隻退出馬，全部照樣排名，R2 #6 Blenheim Girl 仲排第二。
    退出馬要靠 `write_meeting` 寫 `status:Scratched`，落一層 pipeline 才會剔走。

    全程 cache-only（`run_cmd` 強制 `WC_SB_CACHE_ONLY=1`），零網絡請求 ——
    頁面係覆核嗰下已經 force-refresh 過嘅。已開跑或開跑時間不明嘅場次一個 byte
    都唔會改；未開跑場次驗證失敗會回滾，原檔不動。
    """
    summary = {"updated": [], "skipped_started": [], "crossed_start": [],
               "unknown": [], "failed": []}
    if report is not None:
        report.clear()
        report.update(summary)
    meta = load_mapping().get(key)
    if not meta or not meta.get("races"):
        runlog.warn(f"{folder.name}: 對應表冇，重建唔到（只可以重評分）")
        if target_races:
            summary["failed"] = sorted({int(r) for r in target_races})
            if report is not None:
                report.update(summary)
        return False
    venue = venue_from_folder(folder.name)
    # 順手補少量個人頁。⚠️ 早更窗口窄（10:00 開工、最早一場約 11:44），所以呢度
    # 用一個**細**限額（`WC_AU_PEOPLE_PER_REBUILD`，預設 10）而唔係晚更嗰個 40 ——
    # 補齊係晚更嘅工作，佢有十二個鐘。鄉郊場（Belmont / Hobart / Murray Bridge）
    # 嘅 `(LY:)` 靠幾晚累積收斂，唔會一次填滿。
    try:
        per_rebuild = int(os.environ.get("WC_AU_PEOPLE_PER_REBUILD", "10"))
    except ValueError:
        per_rebuild = 10
    if per_rebuild > 0:
        warm_people_pages(runlog, meta["races"], meta["meetingId"], folder.name,
                          limit=per_rebuild)

    if target_races is None:
        races_to_check = sorted(set(race_numbers(folder)) | set(stored_race_state(folder)))
        if not races_to_check:
            races_to_check = list(range(1, len(meta["races"]) + 1))
    else:
        races_to_check = sorted({int(r) for r in target_races})
    if not races_to_check:
        return False

    future_races: list[int] = []
    for rno in races_to_check:
        status = _race_start_status(folder, rno)
        if status in {"started", "abandoned"}:
            summary["skipped_started"].append(rno)
        elif status == "future" and _race_is_future(folder, rno):
            future_races.append(rno)
        elif status == "future":
            summary["skipped_started"].append(rno)
        else:
            summary["unknown"].append(rno)

    if summary["unknown"]:
        runlog.warn(f"{folder.name}: R{summary['unknown']} 開跑時間不明，拒絕覆寫（保持原檔）")

    id_map, _verified_cache = _race_id_map(meta)
    for rno in future_races:
        race_id = id_map.get(rno)
        if not race_id:
            runlog.warn(f"{folder.name} R{rno}: 搵唔到對應 raceId，保留原檔")
            summary["failed"].append(rno)
            continue
        staging_parent = Path(tempfile.mkdtemp(prefix=f".{folder.name}.r{rno}-", dir=folder.parent))
        stage = staging_parent / folder.name
        stage.mkdir()
        try:
            _seed_staging_dir(folder, stage, rno, include_logic=False)
            rc, out = run_cmd([sys.executable, CLAW,
                               "--meeting-url", f"https://www.sportsbetform.com.au/"
                                                f"{meta['meetingId']}/{race_id}/",
                               "--races", race_id,
                               "--out-dir", str(stage),
                               "--date", meta["date"], "--venue", venue,
                               "--delay", str(fetch_delay())],
                              cwd=AU_SKILL, timeout=3600)
            if rc != 0:
                if not _race_is_future(folder, rno) and _race_start_status(folder, rno) in {"started", "abandoned"}:
                    summary["crossed_start"].append(rno)
                else:
                    runlog.warn(f"{folder.name} R{rno}: 重寫 Racecard 失敗（rc={rc}）："
                                f"{error_excerpt(out, rc)}")
                    summary["failed"].append(rno)
                continue
            updated = _claw_updated_races(out)
            if updated is None or rno not in updated:
                if not _race_is_future(folder, rno) and _race_start_status(folder, rno) in {"started", "abandoned"}:
                    summary["crossed_start"].append(rno)
                else:
                    runlog.warn(f"{folder.name} R{rno}: 抽取未更新 R{rno}（AU_UPDATED_RACES={updated}），停止替換")
                    summary["failed"].append(rno)
                continue
            allowed = {rno}
            apply_ra_ratings(runlog, stage, meta["date"], venue, allowed_races=allowed)
            if rno not in allowed:
                if not _race_is_future(folder, rno) and _race_start_status(folder, rno) in {"started", "abandoned"}:
                    summary["crossed_start"].append(rno)
                else:
                    runlog.warn(f"{folder.name} R{rno}: RA 補分時場次受保護，停止替換")
                    summary["failed"].append(rno)
                continue
            cmd = [sys.executable, AU_ORCH, str(stage), "--auto",
                   "--skip-cloudflare-deploy", "--race-workers", "1"]
            if going:
                cmd += ["--going", going]
            rc, out = run_cmd(cmd, timeout=10800, env={"WC_AU_REFRESH_GUARD": "1"})
            if rc != 0:
                if not _race_is_future(folder, rno) and _race_start_status(folder, rno) in {"started", "abandoned"}:
                    summary["crossed_start"].append(rno)
                else:
                    runlog.warn(f"{folder.name} R{rno}: 重建分析 rc={rc}："
                                f"{error_excerpt(out, rc)}")
                    summary["failed"].append(rno)
                continue
            staged_files = _collect_staged_race_files(stage, rno, require_inputs=True)
            if staged_files is None:
                runlog.warn(f"{folder.name} R{rno}: 暫存重建輸出驗證唔通過，保留原檔")
                summary["failed"].append(rno)
                continue
            outcome = _commit_race_files(folder, rno, staged_files, staging_parent / "backup")
            if outcome == "committed":
                summary["updated"].append(rno)
            elif outcome == "crossed_start":
                summary["crossed_start"].append(rno)
            else:
                summary["unknown"].append(rno)
        except Exception as exc:  # noqa: BLE001
            runlog.warn(f"{folder.name} R{rno}: 原子替換失敗（備份可能保留，請檢查）（{type(exc).__name__}: {exc}）")
            summary["failed"].append(rno)
        finally:
            shutil.rmtree(staging_parent, ignore_errors=True)

    if summary["updated"]:
        _merge_meeting_scoring_csv(folder, updated_races=set(summary["updated"]))
    if report is not None:
        report.update(summary)
    return not summary["failed"] and not summary["unknown"]


def _rescore_races_isolated(runlog: RunLog, folder: Path, races: list[int],
                            going: str, *, auto_orch: Path = AU_AUTO_ORCH) -> dict:
    """Isolate going-only / Lpos-only rescoring per unstarted race with atomic replace + rollback."""
    summary = {"updated": [], "skipped_started": [], "crossed_start": [],
               "unknown": [], "failed": []}
    future_races: list[int] = []
    for rno in sorted({int(r) for r in races}):
        status = _race_start_status(folder, rno)
        if status in {"started", "abandoned"}:
            summary["skipped_started"].append(rno)
        elif status == "future" and _race_is_future(folder, rno):
            future_races.append(rno)
        elif status == "future":
            summary["skipped_started"].append(rno)
        else:
            summary["unknown"].append(rno)

    if summary["unknown"]:
        runlog.warn(f"{folder.name}: R{summary['unknown']} 開跑時間不明，拒絕重評分（保持原檔）")

    for rno in future_races:
        staging_parent = Path(tempfile.mkdtemp(prefix=f".{folder.name}.rescore-r{rno}-", dir=folder.parent))
        stage = staging_parent / folder.name
        stage.mkdir()
        try:
            _seed_staging_dir(folder, stage, rno, include_logic=True)
            logic_stage = stage / f"Race_{rno}_Logic.json"
            if not logic_stage.is_file():
                runlog.warn(f"{folder.name} R{rno}: 缺少 Logic.json，無法重評分")
                summary["failed"].append(rno)
                continue
            cmd = [sys.executable, auto_orch, str(logic_stage)]
            if going:
                cmd += ["--going", going]
            rc, out = run_cmd(cmd, timeout=7200, env={"WC_AU_REFRESH_GUARD": "1"})
            if rc != 0:
                if not _race_is_future(folder, rno) and _race_start_status(folder, rno) in {"started", "abandoned"}:
                    summary["crossed_start"].append(rno)
                else:
                    runlog.warn(f"{folder.name} R{rno}: 重新評分失敗（rc={rc}）：{error_excerpt(out, rc)}")
                    summary["failed"].append(rno)
                continue
            staged_files = _collect_staged_race_files(stage, rno, require_inputs=False)
            if staged_files is None:
                runlog.warn(f"{folder.name} R{rno}: 暫存重評分輸出驗證唔通過，保留原檔")
                summary["failed"].append(rno)
                continue
            outcome = _commit_race_files(folder, rno, staged_files, staging_parent / "backup")
            if outcome == "committed":
                summary["updated"].append(rno)
            elif outcome == "crossed_start":
                summary["crossed_start"].append(rno)
            else:
                summary["unknown"].append(rno)
        except Exception as exc:  # noqa: BLE001
            runlog.warn(f"{folder.name} R{rno}: 重評分原子替換失敗（備份可能保留，請檢查）（{type(exc).__name__}: {exc}）")
            summary["failed"].append(rno)
        finally:
            shutil.rmtree(staging_parent, ignore_errors=True)

    return summary


# ── 新模型混合（D11，試上線；K187 收據式設計）──────────────────────────────────
# 引擎檔永遠純引擎；每場只寫一份 `Race_N_Blend_Receipt.json`（一次 os.replace）。正式排名由
# `blend_receipt.official()` 計；收據過期／壞咗 = 照原有模型。冇重評、冇暫存、冇回滾。
MODEL_BLEND_LIVE_ENV = blend_receipt.LIVE_ENV   # 排程總開關，預設關；改返 0 只會唔再寫新收據，已寫嘅仍然生效（撤回用 --withdraw）
BLEND_MEETING_SECONDS = 600     # 一個場次最多用幾耐（攞預測）
BLEND_CLOUD_SECONDS = 390       # 入面攞預測要留足咁多；唔夠就唔開單，費事中途殺機白燒點數
BLEND_TOTAL_SECONDS = {"evening": 2400}   # 成個 run 加埋；大賽日夠鐘就其餘場次照現有模型，唔拖遲出單
BLEND_TOTAL_DEFAULT = 1200      # 早更
BLEND_MAX_CLOUD_FAILS = 2       # 雲端連續失敗咁多次，今次 run 唔再試


def _blend_runner_count(folder: Path, race_no: int) -> int:
    return len(json.loads((folder / f"Race_{race_no}_Logic.json").read_text(encoding="utf-8"))["horses"])


def _blend_open(folder: Path, race_no: int) -> bool:
    """仲有足夠時間改寫兼重新封存先准混合；時間不明、已開跑、就嚟開跑一律唔掂。"""
    from au_model_blend_live import LEAD_MINUTES
    return _race_start_status(folder, race_no, now=datetime.now(timezone.utc) + timedelta(minutes=LEAD_MINUTES)) == "future"


def _settle_ranking_moves(runlog: RunLog) -> None:
    """同一個早更可以寫兩次收據（重評後、補場後）：排名前後對比用最尾嗰個正式排名計，摘要先唔會講錯。"""
    before = runlog.__dict__.get("_picks_before", {})
    by_name = {folder.name: folder for folder in before}
    for change in reversed(runlog.data["analysis_changes"]):      # 同一場次重評兩次：全程對比只掛喺最尾嗰條
        if change.get("meeting") in {folder.name for folder in before}:
            folder = by_name.pop(change["meeting"], None)
            change["ranking_moved"] = diff_top_picks(before[folder], top_picks_snapshot(folder)) if folder else []
    added = {row.get("meeting") for row in runlog.data["races_added"] if isinstance(row, dict)}
    for name, folder in by_name.items():
        moved = diff_top_picks(before[folder], top_picks_snapshot(folder))
        if moved and name not in added:
            runlog.data["analysis_changes"].append({"meeting": name, "going_applied": None, "reason": "model blend",
                                                    "ranking_moved": moved, "changes": {}})


def step_model_blend(runlog: RunLog, folder: Path, races: list[int] | None = None, *, delivered=None) -> list[int]:
    """攞新模型預測，逐場寫混合收據；回傳磁碟上有有效收據嘅場次（由磁碟重新推導）。永遠唔拋例外。

    一定要喺封存／發佈之前叫。總開關關住或者 evening-analyse：第一行就 return，冇任何 IO、冇 runlog。
    唔重評、唔改引擎檔；每場只有一次原子替換，所以冇暫存、冇回滾。
    """
    if os.environ.get(MODEL_BLEND_LIVE_ENV) != "1" or runlog.data.get("mode") == "evening-analyse":
        return []
    book = runlog.data.setdefault("model_blend", {"seconds": 0.0, "cloud_fails": 0, "meetings": {}})
    started = time.monotonic()
    wanted: list[int] = []
    todo, reasons = [], {}
    try:
        import au_tabicl_paper as paper
        want = sorted(races if races is not None else stored_race_state(folder))
        # 未開跑、磁碟上未有有效收據；少過四匹嘅場次新模型本身唔計，唔算「冇用到」
        for r in want:
            status = _race_start_status(folder, r)
            if (status not in {"started", "abandoned"} and blend_receipt.official(folder, r) is None
                    and _blend_runner_count(folder, r) >= paper.MIN_LOADED_RUNNERS):
                wanted.append(r)
                if status == "unknown":
                    reasons[r] = "unknown_start"
                elif not _blend_open(folder, r):
                    reasons[r] = "too_close"
                else:
                    todo.append(r)
        if not wanted:
            return []
        if runlog.data.get("mode") == "morning":
            runlog.__dict__.setdefault("_picks_before", {}).setdefault(folder, top_picks_snapshot(folder))
        waiting = [r for r in stored_race_state(folder)
                   if _race_start_status(folder, r) not in {"started", "abandoned"}]
        result = (_blend_meeting(runlog, folder, todo, book, waiting, delivered=delivered)
                  if todo else ("unknown_start" if "unknown_start" in reasons.values() else "too_close"))
    except Exception as exc:  # noqa: BLE001 — 混合壞咗照出現有模型
        result = "error"
        runlog.warn(f"{folder.name}: 新模型混合出錯，照現有模型（{type(exc).__name__}: {exc}）")
    used = []
    for race_no in wanted:              # 回報由磁碟推導，同實況一致
        try:
            if blend_receipt.official(folder, race_no) is not None:
                used.append(race_no)
        except Exception:  # noqa: BLE001
            pass
    book["seconds"] = round(book["seconds"] + time.monotonic() - started, 1)
    fallback = {}
    for race in wanted:
        if race not in used:
            reason = reasons.get(race, "receipt" if result.startswith("written_") else result)
            fallback.setdefault(reason, []).append(race)
    row = {"result": result, "used": used, "wanted": wanted, "fallback": fallback}
    book["meetings"][folder.name] = row
    runlog.step("model-blend", "ok" if result != "error" and wanted == used else "partial", meeting=folder.name,
                **row, total_seconds=book["seconds"])
    return used


def _blend_fetch(runlog: RunLog, folder: Path, todo: list[int], book: dict) -> str:
    """叫雲端更新呢幾場嘅預測；"" = 得，其他 = 唔用混合嘅原因（舊預測檔都唔准再用）。"""
    import au_tabicl_paper as paper
    from au_model_blend_live import LOCAL_EXIT, UNVERIFIED_EXIT

    live = [sys.executable, str(HERE / "au_model_blend_live.py"), str(folder)]
    rc, out = paper._run_group([*live, *(x for r in todo for x in ("--race", str(r)))], timeout=BLEND_CLOUD_SECONDS)
    if rc == 0:
        book["cloud_fails"] = 0
        return ""
    runlog.warn(f"{folder.name}: 新模型預測更新失敗（rc={rc}）：{out.strip()[-300:]}")
    if rc == LOCAL_EXIT:
        return "not_ready"
    if rc == 124 or rc < 0:      # 外層或系統殺咗：即刻核實雲端機已停
        try:
            rc, out = paper._run_group([*live, "--recover"], timeout=120)
        except OSError as exc:
            rc, out = UNVERIFIED_EXIT, str(exc)
        rc = UNVERIFIED_EXIT if rc else 124
    if rc == UNVERIFIED_EXIT:
        book["cloud_unverified"] = True
        runlog.warn(f"{folder.name}: 未能核實雲端機已停：{out.strip()[-300:]}")
        alert_now(runlog, f"🚨 澳洲混合排名：{folder.name} 攞預測之後，未能核實雲端機已經停。可能仲燒緊點數，要人手睇 Colab。\n"
                          "今次 run 唔會再開雲端，排名照原有模型出。")
        return "cloud_unverified"
    book["cloud_fails"] += 1
    return "no_prediction"


def _blend_meeting(runlog: RunLog, folder: Path, todo: list[int], book: dict, waiting: list[int], *, delivered=None) -> str:
    """`waiting` = 同一批未開跑、等緊封存嘅全部場次：時間預算要照最早嗰場計，唔可以為後場拖過前場開跑。
    攞預測，然後逐場 `blend_receipt.build` ＋ 原子寫收據。每場幾毫秒，唔使重評。"""
    delivered = delivered or {}
    venue = _venue_key(venue_from_folder(folder.name))
    today = local_today()
    reserve = 3 * BLEND_CLOUD_SECONDS
    times = None
    if meeting_day(folder) == today:
        day = today.isoformat()
        starts = runlog.__dict__.setdefault("_day_starts", {})
        if day not in starts:
            starts[day] = None
            try:
                api_day_meetings(runlog, day)
            except Exception as exc:  # noqa: BLE001 — 時間表不明，照純引擎出單
                runlog.warn(f"{day}: 全日時間表讀唔到（{type(exc).__name__}: {exc}）")
        times = starts.get(day)
        if not times:
            return "unknown_start"
        now = datetime.now(timezone.utc)
        near = [(start, key) for key, jumps in times.items() for start in jumps
                if 0 <= (start - now).total_seconds() <= reserve
                and (len(jumps) != 1 or delivered.get(key) != start)]
        if near:
            _, key = min(near)
            return "own_start_near" if key[0] == venue else "other_start_near"
    if book.get("cloud_unverified"):
        return "cloud_unverified"
    if book["cloud_fails"] >= BLEND_MAX_CLOUD_FAILS:
        return "cloud_down"
    now = datetime.now(timezone.utc)
    local = json.loads(_sealed_race_start_times(folder, now))
    if local.get("missing"):
        return "unknown_start"
    for race in set(waiting) | set(todo):
        key = (venue, race)
        start = _parse_start_timestamp(local.get("races", {}).get(str(race)))
        if start is None or (times is not None and times.get(key) != (start,)):
            return "unknown_start"
        if race not in todo and delivered.get(key) == start:
            continue
        if (start - now).total_seconds() <= reserve:
            return "own_start_near"
    mode = runlog.data.get("mode")
    remaining = BLEND_TOTAL_SECONDS.get(mode, BLEND_TOTAL_DEFAULT) - book["seconds"]
    if min(BLEND_MEETING_SECONDS, remaining) < BLEND_CLOUD_SECONDS:
        return "budget"
    problem = _blend_fetch(runlog, folder, todo, book)
    if problem:
        return problem
    prediction = json.loads((folder / blend_receipt.PREDICTION_FILE).read_text(encoding="utf-8"))
    starts_now = json.loads(_sealed_race_start_times(folder, datetime.now(timezone.utc))).get("races", {})
    written = 0
    for race_no in todo:
        try:
            logic = json.loads((folder / f"Race_{race_no}_Logic.json").read_text(encoding="utf-8"))
            receipt = blend_receipt.build(logic, prediction, race_no, datetime.now(timezone.utc), meeting=folder.name)
            if not (local["races"].get(str(race_no)) == receipt["start_utc"] == starts_now.get(str(race_no))):
                raise ValueError("開跑時間同新預測唔一致")
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
            runlog.warn(f"{folder.name} R{race_no}: 唔寫混合收據，照原有模型（{exc}）")
            continue
        if not _race_is_future(folder, race_no):      # 臨寫之前再確認一次未開跑
            continue
        try:
            blend_receipt.write_atomic(folder, receipt)
            written += 1
        except OSError as exc:
            runlog.warn(f"{folder.name} R{race_no}: 混合收據寫唔到，照原有模型（{type(exc).__name__}: {exc}）")
    return f"written_{written}_of_{len(todo)}"


def _delivered_blend_races(runlog: RunLog, folders: list[Path], ordered: set[str]) -> tuple[dict, dict]:
    """回傳已交付嘅開跑時間，以及公開版本同本機時間一致、可以再更新嘅場次。"""
    # 只用今班驗證過嘅公開版本。覆核齊、原單已交付嘅場先可以讓路；
    # 改過卡嘅場仲要有今班嘅封存。未發佈、時間不明／改期或者部分覆核繼續擋。
    payload = json.loads((WORK_DIR / "verify-live.json").read_text(encoding="utf-8"))
    if payload_digest(payload) != runlog.data["cloudflare_deployment"]["verified"]["live_payload_sha256"]:
        raise ValueError("公開版本同今班收據唔一致")
    today = local_today().isoformat()
    entries = payload["races"]
    started = _parse_start_timestamp(runlog.data["started_at"])
    sealed = {(row["meeting"], row.get("race")) for step in runlog.data["steps"]
              if step["step"] == "prediction-evidence" and step["status"] == "ok"
              for row in step.get("meetings", ()) if row.get("prediction_id")}
    status = getattr(runlog, "_refresh_status", {})
    failed = _failed_meeting_keys(runlog)
    delivered, eligible = {}, {}
    for folder in set(folders) | status.keys():
        if (folder.name not in ordered or folder.name[:10] != today
                or _meeting_identity(folder.name) in failed or status.get(folder) == "incomplete"):
            continue
        entry = entries.get(archive_dashboard_key(folder.name), {})
        public = {}
        for listing in entry.get("races_by_analyst", {}).values():
            if not isinstance(listing, list):
                raise ValueError(f"{folder.name} 公開賽卡格式有誤")
            for row in listing:
                number = str(row.get("race_number")) if isinstance(row, dict) else ""
                if number.isdecimal():
                    start = None if row.get("abandoned") else _parse_start_timestamp(row.get("start_time"))
                    public[number] = start if public.get(number, start) == start else None
        local = json.loads(_sealed_race_start_times(folder, datetime.now(timezone.utc)))
        updated = runlog.data["per_race_refreshed"].get(folder.name, ())
        venue = _venue_key(venue_from_folder(folder.name))
        for number, value in local.get("races", {}).items():
            race, start, board_start = int(number), _parse_start_timestamp(value), public.get(number)
            if not start or not board_start:
                continue
            has_seal = (folder.name, race) in sealed or (folder.name, None) in sealed
            if not has_seal and (race in updated or status.get(folder) != "complete"):
                continue
            if board_start == start:
                delivered[venue, race] = start
                eligible.setdefault(folder, set()).add(race)
            elif (started and board_start <= started and race not in updated
                  and (folder, race) not in runlog._refresh_attempts):
                # The public card was already locked before this run (_retain_published_au_races).
                # A completed, unchanged race can yield its slot, but can never be a blend target.
                delivered[venue, race] = start
    return delivered, eligible


def _supplement_delivered_blends(runlog: RunLog, folders: list[Path]) -> bool:
    """原單已經過交付閘。只補今班因出單優先而延後嘅場，沿用同一個雲端預算。"""
    pending = {}
    for (meeting, race), reason in blend_outcomes(runlog.data["steps"]).items():
        if reason in {"own_start_near", "other_start_near"}:
            pending.setdefault(meeting, []).append(race)
    if not pending:
        return True
    ordered = set()
    for step in runlog.data["steps"]:
        if step["step"] in {"betting-seal", "betting-push", "run-summary"} and step["status"] in {"failed", "no-outlet"}:
            runlog.step("model-blend-supplement", "skipped", detail="原單未全部封存或送出")
            return True
        if step["step"] == "betting-push" and step["status"] == "ok" and step.get("mode") == "update":
            ordered.update(step.get("meetings", ()))
    if not ordered:
        runlog.step("model-blend-supplement", "skipped", detail="今班未有已送出嘅正式注單")
        return True
    try:
        delivered, eligible = _delivered_blend_races(runlog, folders, ordered)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        runlog.step("model-blend-supplement", "skipped", detail=f"核實唔到已交付場次：{exc}")
        return True

    changed = []
    for folder in folders:
        races = sorted(eligible.get(folder, set()).intersection(pending.get(folder.name, ())))
        if not races:
            continue
        used = step_model_blend(runlog, folder, races, delivered=delivered)
        if used:
            # 每個場地即封，先做下一個雲端請求。沿用逐場留證同原有 cutoff 核對。
            if not step_prediction_evidence(runlog, [folder], only_races=used):
                return False
            for race in used:
                delivered.pop((_venue_key(venue_from_folder(folder.name)), race), None)
            changed.append(folder)
    if not changed:
        return True
    _settle_ranking_moves(runlog)
    if not _check_refresh_cutoffs(runlog):
        return False
    ok = step_dashboard(runlog, changed, [], skip_deploy=False, recover_unpublished=False, isolate_failures=True)
    share, ok = _card_delivery(runlog, changed, dashboard_ok=ok, evidence_ok=True, skip_deploy=False)
    if share:
        step_mirror_reports(runlog, changed)
    return ok


# 飛起幾多算警號。實測 430 匹頭兩選：基準入位率 54%，飛起 >25% 嗰 91 匹只有
# 32%（-23pp）。門檻再高訊號更強但樣本更細（>50% 得 40 匹 / 28%），25% 係平衡點。
DRIFT_WARN = 0.25


def market_drift(runlog: RunLog, folder: Path, key: str) -> list[dict]:
    """頭兩選之中，市場由分析時到而家飛起得好緊要嘅。

    ⚠️ 賠率**永遠唔入評分** —— 呢個純粹係開跑前嘅警號，同 `au_reflect_notify`
    嗰個事後統計係同一個訊號嘅賽前版本。呢個係整套嘢最直接有用嘅一樣：一隻到
    早上已經飛起 25% 嘅揀馬，歷史上入位率 32%，係正常 54% 嘅一半。

    ⚠️ 一定要喺**重建覆寫 Formguide 之前**叫。分析時嘅賠率只存喺 Formguide 度，
    一重建就被新頁面沖走，之後再比就永遠零差異。
    """
    from claw_sportsbet_form import BASE, SportsbetFormFetcher, cached_page_odds, cached_page_race_number

    ids = load_mapping()
    meta = ids.get(key) or {}
    if not meta.get("races"):
        return []
    picks = top_picks_snapshot(folder, depth=2)
    fetch = SportsbetFormFetcher(delay=0.0, verbose=False)
    out: list[dict] = []
    for rid in meta["races"]:
        cache = fetch._cache_path(f"{BASE}/{meta['meetingId']}/{rid}/")
        if not cache.exists():
            continue
        # ⚠️ 場次由頁面讀 —— raceId 喺對應表嘅位置唔等於場次（2026-11-21 Ascot／Cranbourne／
        # Kembla Grange 清單亂序，R1 攞咗 R2 嘅賠率，落注單同市場移動警號全部錯）。
        i = cached_page_race_number(cache)
        chosen = picks.get(i) if i else None
        if not chosen:
            continue
        was = market_odds_from_formguide(folder, i)
        try:
            now = cached_page_odds(cache)
        except Exception:  # noqa: BLE001
            continue
        for rank, num, name in chosen:
            old = was.get(num)
            new = (now.get(num) or {}).get("Sportsbet-FixedWin")
            if not old or not new:
                continue
            try:
                move = (float(new) - float(old)) / max(float(old), 0.01)
            except (TypeError, ValueError):
                continue
            if move > DRIFT_WARN:
                out.append({"meeting": folder.name, "race": i, "rank": rank,
                            "horse": name, "was": float(old), "now": float(new),
                            "move": round(move, 3)})
    if out:
        runlog.data.setdefault("market_drift", []).extend(out)
        runlog.step("market-drift", "flagged", meeting=folder.name,
                    count=len(out))
    return out


RE_FG_WIN = re.compile(r"WinOdds:\s*([\d.]+|-)")


ODDS_HISTORY = "odds_history.json"


def record_odds_from_cache(runlog: RunLog, folder: Path, key: str,
                          label: str) -> int:
    """由**啱啱抽返嘅 cache 頁**影賠率，唔經 Formguide。

    ⚠️ 早更嗰刻 Formguide 仲未重寫（只有偵測到實質變動才會重建），所以讀 Formguide
    會攞到前一晚嘅舊價。要影當刻嘅市場價，一定要讀新抽嘅頁面。而且要**無論有冇
    重建都影** —— Kelvin 想開始用賠率，所以每次覆核都要留一個時間點，唔可以只喺
    「啱好有退出馬」嘅日子才有。
    """
    from claw_sportsbet_form import BASE, SportsbetFormFetcher, cached_page_odds, cached_page_race_number

    # Advisory only: never alter capture, status, retry or scoring if telemetry fails.
    coverage = None
    try:
        from au_price_coverage import create
        coverage = create()
    except Exception:
        pass

    def diagnostic(method, *args):
        if coverage is not None:
            try:
                getattr(coverage, method)(*args)
            except Exception:
                pass

    def diagnostic_page(race, live, field):
        if coverage is None:
            return
        try:
            from odds_quality import starter_count
            active_count = starter_count(folder, race)
            coverage.page(race, live, field, active_count)
        except Exception:
            pass

    meta = (load_mapping().get(key) or {})
    if not meta.get("races"):
        diagnostic('event', 'mapping_missing')
        diagnostic('emit', runlog, label)
        return 0
    fetch = SportsbetFormFetcher(delay=0.0, verbose=False)
    path = folder / ODDS_HISTORY
    try:
        hist = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        hist = {}
    added = 0
    snapshot_pages = []
    for rid in meta["races"]:
        cache = fetch._cache_path(f"{BASE}/{meta['meetingId']}/{rid}/")
        if not cache.exists():
            diagnostic('event', 'cache_missing')
            continue
        # ⚠️ 場次由頁面讀，唔好用 raceId 嘅位置（見 market_drift）。讀唔到場次就唔影 ——
        # 寧願少一個時間點，都唔好將一場嘅賠率寫落另一場。
        i = cached_page_race_number(cache)
        if not i:
            diagnostic('event', 'race_number_missing')
            continue
        try:
            live = cached_page_odds(cache)
        except Exception:  # noqa: BLE001
            diagnostic('event', 'parse_error')
            continue
        prices = {}
        for num, mk in live.items():
            w = mk.get("Sportsbet-FixedWin")
            pl = mk.get("Sportsbet-FixedPlace")
            if w:
                prices[str(num)] = [str(w), str(pl) if pl else "-"]
        if prices:
            from odds_quality import field_numbers, outside_field  # noqa: PLC0415
            field = field_numbers(folder, i)
            diagnostic_page(i, live, field)
            wrong = outside_field(prices, field)
            if wrong:
                # 唔寫：入錯場嘅價會直接去到落注單（2026-11-21 Cranbourne）。
                runlog.warn(f"{folder.name} R{i}：早更賠率{wrong}，疑似入錯場，冇寫入")
                continue
            try:
                # A stale API sidecar must not inherit a newer HTML timestamp.
                from claw_sportsbet_form import (parse_odds_html, _odds_sidecar, cached_page_data,
                                                cached_quote_epoch, SIDECAR_STALE_SLACK_SECONDS)
                page_time = cache.stat().st_mtime
                if not parse_odds_html(cache.read_text(encoding="utf-8", errors="replace")):
                    side = _odds_sidecar(cache)
                    side_time = cached_quote_epoch(cache, side)
                    if side_time < page_time - SIDECAR_STALE_SLACK_SECONDS:
                        stamp_label = f"{datetime.fromtimestamp(side_time).isoformat(timespec='seconds')}|{label}"
                        hist.setdefault(str(i), {})[stamp_label] = prices
                        added += 1
                        continue
                    page_time = side_time
                stamp_label = f"{datetime.fromtimestamp(page_time).isoformat(timespec='seconds')}|{label}"
                hist.setdefault(str(i), {})[stamp_label] = prices
                added += 1
                _, status = cached_page_data(cache)
                page_meta = {"odds": live}
                if status is not None:
                    page_meta["sb_status"] = status
                snapshot_pages.append((page_time, i, {"meta": page_meta}, None))
            except Exception as exc:  # snapshot is advisory
                runlog.warn(f"{folder.name} R{i}：賠率快照時間無效：{exc}")
        elif coverage is not None:
            # Racecard lookup here is diagnostics-only; any failure is ignored.
            try:
                from odds_quality import field_numbers
                diagnostic_page(i, live, field_numbers(folder, i))
            except Exception:
                pass
    if added:
        path.write_text(json.dumps(hist, ensure_ascii=False, indent=1),
                        encoding="utf-8")
        runlog.step("odds-snapshot", "ok", meeting=folder.name, races=added,
                    label=label)
        if snapshot_pages:
            try:
                from claw_sportsbet_form import _write_odds_snapshot
                latest = max(row[0] for row in snapshot_pages)
                selected = [row for row in snapshot_pages if latest - row[0] <= 1800]
                oldest = min(row[0] for row in selected)
                match = re.match(r"^(\d{4}-\d{2}-\d{2}) (.+?) Race ", folder.name)
                if not match:
                    raise ValueError("invalid meeting folder name")
                timestamp = lambda t: datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")
                _write_odds_snapshot([(i, page, blocks) for _, i, page, blocks in selected],
                                     folder, match.group(1), match.group(2),
                                     captured_at=timestamp(latest), oldest_page_at=timestamp(oldest))
            except Exception as exc:  # snapshot is advisory
                runlog.warn(f"{folder.name}：寫早更 Odds.json 失敗：{exc}")
    diagnostic('emit', runlog, label)
    return added


BETFAIR_ODDS_HISTORY = "betfair_odds_history.json"


def record_betfair_prices(runlog: RunLog, folder: Path, label: str) -> int:
    """Betfair 交易所最佳買入價 → `betfair_odds_history.json`（追加式，按馬名）。→ 影到幾多匹。

    Kelvin 2026-11-17：ROI 同 dashboard 主要照用 Sportsbet；Betfair 只喺落注格底用細灰字顯示、
    唔可以改。所以呢個檔**唔入評分、唔入 ROI、唔預填輸入格**，同 `odds_history.json` 分開。
    任何失敗（冇 credentials、Betfair 出錯、對唔到場地）只記一步，唔 warn、唔影響 run。
    """
    m = re.match(r"^(\d{4}-\d{2}-\d{2}) (.+?) Race ", folder.name)
    if not m:
        return 0
    try:
        sys.path.insert(0, str(AU_SKILL / "au_betfair"))
        import au_betfair_prices as bfp
        if not bfp.load_env_file():
            runlog.step("betfair-prices", "skipped", meeting=folder.name, detail="冇 Betfair credentials")
            return 0
        prices = bfp.venue_prices(date.fromisoformat(m.group(1)), m.group(2))
    except Exception as exc:  # noqa: BLE001 — Betfair 只係顯示用，唔可以拖垮 run
        runlog.step("betfair-prices", "skipped", meeting=folder.name, label=label,
                    detail=f"{type(exc).__name__}: {str(exc)[:120]}")
        return 0
    if not prices:
        runlog.step("betfair-prices", "empty", meeting=folder.name, label=label)
        return 0
    path = folder / BETFAIR_ODDS_HISTORY
    try:
        hist = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(hist, dict):
            hist = {}
    except (OSError, ValueError):
        hist = {}
    stamp = f"{datetime.now().isoformat(timespec='seconds')}|{label}"
    hist[stamp] = {name: [p.get("win"), p.get("place")] for name, p in sorted(prices.items())}
    path.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    runlog.step("betfair-prices", "ok", meeting=folder.name, label=label, horses=len(prices))
    return len(prices)


def record_odds_snapshot(folder: Path, label: str) -> int:
    """把每場嘅贏／位賠追加入 `odds_history.json`，**永不覆寫**。

    ⚠️ 冇呢個檔嘅話，賠率只存喺 Formguide，而 Formguide 每次重建都會被新頁面
    覆寫。2026-08-12 實測：三個場次嘅 Formguide 分別喺 19:09、19:13、20:53 寫
    （賽後），所以覆盤標「分析時賠率」其實係「最後一次重建時」。晚更之後早更
    一偵測到退出馬就會重寫，即係大部分日子嗰個「賽前賠率」其實係當朝 10:00
    嘅價，唔係前一晚。

    追加式：`{場號: {時間標籤: {馬號: [贏, 位]}}}`。時間標籤帶 ISO 時間同來源，
    所以之後可以明確講「呢個係 22:04 晚更嗰刻嘅價」。
    """
    from claw_sportsbet_form import QUOTE_TIME_HEADER
    path = folder / ODDS_HISTORY
    try:
        hist = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        hist = {}
    added = 0
    for fg in folder.glob("*Formguide.md"):
        m = re.search(r"Race (\d+) Formguide", fg.name)
        if not m:
            continue
        rno = m.group(1)
        body = fg.read_text(errors="replace")
        starts = [(s.start(), int(s.group(1)))
                  for s in re.finditer(r"^\[(\d+)\]\s", body, re.M)]
        prices = {}
        for i, (pos, num) in enumerate(starts):
            end = starts[i + 1][0] if i + 1 < len(starts) else len(body)
            om = re.search(r"WinOdds:\s*([\d.]+|-)\s+PlcOdds:\s*([\d.]+|-)",
                           body[pos:end])
            if om and om.group(1) != "-":
                prices[str(num)] = [om.group(1), om.group(2)]
        if not prices:
            continue
        source = re.search(rf"^{re.escape(QUOTE_TIME_HEADER)}(.+)$", body, re.M)
        captured = datetime.fromtimestamp(float(source[1]) if source else fg.stat().st_mtime)
        stamp_label = f"{captured.isoformat(timespec='seconds')}|{label}"
        hist.setdefault(rno, {}).setdefault(stamp_label, prices)
        added += 1
    if added:
        path.write_text(json.dumps(hist, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    return added


def earliest_odds(folder: Path, race_no: int) -> tuple[str, dict] | None:
    """最早一次捕捉嘅賠率 —— 即係真正「分析時」嗰個，同佢嘅時間。"""
    try:
        hist = json.loads((folder / ODDS_HISTORY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    snaps = hist.get(str(race_no)) or {}
    if not snaps:
        return None
    when = sorted(snaps)[0]
    return when, snaps[when]


def missing_race_day_odds(folder: Path, day: str | None) -> list[int]:
    """Races that have no odds snapshot timestamped on their own race day (`day=None` = 任何日子)."""
    from odds_quality import has_snapshot, starter_count

    expected = race_numbers(folder)
    try:
        hist = json.loads((folder / ODDS_HISTORY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        hist = {}
    if not isinstance(hist, dict):
        hist = {}
    return [race for race in expected
            if not has_snapshot(hist.get(str(race)), day=day,
                                field_size=starter_count(folder, race))
            and not odds_unobtainable(folder, race)]


def odds_not_open_for_meeting(runlog: RunLog, meeting: str) -> bool:
    """Only exempt an exact dated venue already classified by dashboard validation."""
    key = archive_dashboard_key(meeting)
    day, _, venue = key.partition("|")
    for item in (runlog.data.get("dashboard_validation") or {}).get("odds_not_open") or []:
        other_day, sep, other_venue = str(item).partition("|")
        if sep and day == other_day and normalise(venue) == normalise(other_venue):
            return True
    return False


def refresh_fill_today_odds(runlog: RunLog, folders: list[Path], today: date) -> bool:
    """Refresh completed overnight meetings skipped by the fill-today analyser.

    The morning run first refreshes meetings already on the live dashboard and
    only then discovers today's meetings. A meeting completed overnight but not
    yet published is therefore skipped as complete during discovery without
    receiving a race-day odds snapshot. Refresh only those stale folders.
    """
    runlog.data["fill_today_odds_non_odds_failure"] = False
    day = today.isoformat()
    stale = [(folder, missing_race_day_odds(folder, day)) for folder in folders]
    stale = [(folder, races) for folder, races in stale
             if races and not odds_not_open_for_meeting(runlog, folder.name)]
    if not stale:
        return True
    status = runlog.__dict__.setdefault("_refresh_status", {})
    for folder, _ in stale:
        status[folder] = "incomplete"
    runlog.step(
        "fill-today-odds",
        "start",
        meetings=[{"meeting": folder.name, "missing_races": races}
                  for folder, races in stale],
    )
    api = events_by_day(api_next_events(runlog))
    if not api.get(day):
        runlog.data["fill_today_odds_non_odds_failure"] = True
        runlog.step("fill-today-odds", "failed", detail="NextEvents API 冇今日資料")
        return False
    ok = True
    non_odds_failure = False
    for folder, _races in stale:
        try:
            refresh_one_meeting(runlog, folder, api)
            remaining = missing_race_day_odds(folder, day)
            if remaining:
                ok = False
                # 「missing」= 全場都冇當日價；有部分場次影到 = partial（未開盤豁免只認 missing；Sol 12-03）
                whole = len(remaining) >= len(race_numbers(folder))
                runlog.step("odds-snapshot", "missing" if whole else "partial",
                            meeting=folder.name, label="fill-today", missing_races=remaining)
                runlog.warn(f"{folder.name}: 覆核後仍冇有效當日 win/place odds R{remaining}")
        except TemporaryFailure as exc:
            ok = False
            non_odds_failure = True
            runlog.meeting(folder.name, "refresh_deferred", detail=str(exc))
        except Exception as exc:  # noqa: BLE001
            ok = False
            non_odds_failure = True
            runlog.error("fill-today-odds", f"{folder.name}: {type(exc).__name__}: {exc}")
    runlog.step("fill-today-odds", "ok" if ok else "partial")
    runlog.data["fill_today_odds_non_odds_failure"] = non_odds_failure
    return ok


def market_odds_from_formguide(folder: Path, race_no: int) -> dict[int, str]:
    """{馬號: 分析時嘅贏賠}，由 Formguide 讀（即係我哋落分嗰刻嘅市場價）。"""
    fg = next(iter(folder.glob(f"*Race {race_no} Formguide.md")), None)
    if not fg:
        return {}
    body = fg.read_text(errors="replace")
    starts = [(m.start(), int(m.group(1)))
              for m in re.finditer(r"^\[(\d+)\]\s", body, re.M)]
    out = {}
    for i, (pos, num) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(body)
        m = RE_FG_WIN.search(body, pos, end)
        if m and m.group(1) != "-":
            out[num] = m.group(1)
    return out


def _parse_start_timestamp(value) -> datetime | None:
    """Parse finite positive epoch seconds or tz-aware ISO string into UTC datetime."""
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            if not math.isfinite(value) or value <= 0:
                return None
            return datetime.fromtimestamp(value, timezone.utc)
        if isinstance(value, str):
            jump = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if jump.tzinfo is None or jump.utcoffset() is None:
                return None
            return jump.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    return None


def _race_start_status(folder: Path, race: int, *, now: datetime | None = None) -> str:
    """Classify a race as 'future', 'started', 'abandoned', or 'unknown' (fail closed)."""
    try:
        timetable = json.loads((folder / RACE_START_TIMES_FILE).read_text(encoding="utf-8"))
        if not isinstance(timetable, dict):
            return "unknown"
        abandoned = timetable.get("abandoned") or []
        if isinstance(abandoned, list) and any(str(x) == str(race) for x in abandoned):
            return "abandoned"
        starts = timetable.get("races")
        if not isinstance(starts, dict) or str(race) not in starts:
            return "unknown"
        jump = _parse_start_timestamp(starts[str(race)])
        if jump is None:
            return "unknown"
        clock = now if now is not None else datetime.now(timezone.utc)
        return "future" if jump > clock else "started"
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return "unknown"


ODDS_JUMP_GRACE = timedelta(minutes=10)      # 表定時間之後 10 分鐘先當開咗跑：延遲開跑嗰陣仲會有價


def odds_unobtainable(folder: Path, race: int) -> bool:
    """賽前價已經冇可能再攞到（取消，或者過咗表定時間 10 分鐘）；冇時間表 = 唔知 = False（照舊要求有價）。

    重做成個 run 都補唔返，所以唔可以令 run 變「部分完成」（2026-12-23 連做三次，每次成個鐘）。
    """
    return _race_start_status(folder, race, now=datetime.now(timezone.utc) - ODDS_JUMP_GRACE) in {"started", "abandoned"}


def dashboard_odds_unobtainable(key: str, race) -> bool:
    """同上，用 dashboard 嘅場次鍵（`YYYY-MM-DD|馬場`）；搵唔到場次資料夾 = 照舊要求有價。"""
    day, _, venue = str(key).partition("|")
    folder = find_meeting_dir(day, venue) if day and normalise(venue) else None
    return folder is not None and odds_unobtainable(folder, race)


def _odds_stamps(folder: Path) -> dict[str, set]:
    try:
        history = json.loads((folder / ODDS_HISTORY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(race): set(stamps) for race, stamps in history.items() if isinstance(stamps, dict)} \
        if isinstance(history, dict) else {}


def unpriced_open_races(folder: Path, races, before: dict[str, set]) -> list[int]:
    """今次冇寫入新賠率快照（對住影之前嘅 `before`）、而又仲有可能攞到價嘅場次。"""
    after = _odds_stamps(folder)
    return sorted(int(race) for race in races
                  if not after.get(str(race), set()) - before.get(str(race), set())
                  and not odds_unobtainable(folder, int(race)))


def _race_is_future(folder: Path, race: int) -> bool:
    """Fail closed when the current timetable cannot prove this race is future."""
    return _race_start_status(folder, race) == "future"


def confirm_unchanged_going(folder: Path, going: str, races: set[int] | None = None) -> list[int]:
    """早更核實咗場地冇變 → 照樣喺 Logic 寫 `going_refresh` audit，唔重評分。

    2026-11-01 Albany：早更重抓七場全部 Soft 5、同晚更一樣，行咗「unchanged」
    路徑；而 audit 只喺重評分（`au_auto_orchestrator --going`）先寫，於是體檢
    報「going_refresh audit 缺 R1-7」。其餘場次係因為有退出馬先順手寫到。
    場地同存檔一樣 = 評分唔會變，所以只補 audit，schema 同 `apply_going_refresh` 一致。
    """
    from datetime import timezone
    applied_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    confirmed: list[int] = []
    for path in sorted(folder.glob("Race_*_Logic.json")):
        m = re.search(r"Race_(\d+)_Logic\.json$", path.name)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        race = data.get("race_analysis")
        if not m or not isinstance(race, dict) or (races is not None and int(m.group(1)) not in races) or not _race_is_future(folder, int(m.group(1))):
            continue
        previous = str(race.get("going") or "").strip()
        # 只核實「一樣」嘅場次；唔同嘅一定要經重評分路徑，唔可以喺度靜靜改。
        venue = venue_from_folder(folder.name)
        previous_normalised = normalise_going(previous)
        going_normalised = normalise_going(going)
        if not previous_normalised or not going_normalised or normalise_synthetic_going(venue, previous_normalised) != normalise_synthetic_going(venue, going_normalised):
            continue
        race["going_refresh"] = {
            "previous": previous, "applied": previous,
            "changed": False, "family_changed": False,
            "applied_at": applied_at, "rescored": False,
        }
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        if not _race_is_future(folder, int(m.group(1))):
            tmp.unlink(missing_ok=True)
            continue
        os.replace(tmp, path)
        confirmed.append(int(m.group(1)))
    return confirmed


def meeting_safe_to_rescore(folder: Path) -> bool:
    """Whole-meeting rebuilds must not rewrite a race after its jump."""
    from datetime import datetime, timezone
    try:
        timetable = json.loads((folder / "Race_Start_Times.json").read_text(encoding="utf-8"))
        paths = list(folder.glob("Race_*_Logic.json"))
        if not paths:
            return False
        for path in paths:
            match = re.fullmatch(r"Race_(\d+)_Logic\.json", path.name)
            if not match:
                return False
            start = timetable["races"][match.group(1)]
            if not isinstance(start, (str, int, float)) or isinstance(start, bool):
                return False
            jump = (datetime.fromtimestamp(start, timezone.utc) if isinstance(start, (int, float))
                    else datetime.fromisoformat(start.replace("Z", "+00:00")))
            if jump.tzinfo is None or jump.utcoffset() is None or jump <= datetime.now(timezone.utc):
                return False
        return True
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return False


def lpos_races_needing_rescore(folder: Path) -> list[int]:
    """Return unstarted races whose matching pre-race Lpos page is newer than their Logic."""
    import au_mobile_sectionals as mobile
    from au_lpos_common import venue_key

    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) (.+) Race 1-\d+", folder.name)
    if not match:
        return []
    day, venue = match.groups()
    now = datetime.now(timezone.utc)
    races: set[int] = set()
    try:
        timetable = json.loads((folder / RACE_START_TIMES_FILE).read_text(encoding="utf-8"))
        if not isinstance(timetable, dict) or venue_key(timetable.get("venue", "")) != venue_key(venue):
            return []
        starts = timetable.get("races")
        if not isinstance(starts, dict):
            return []
        for page in mobile.load_prerace(day, before=now, root=AU_RACING):
            race = str(page.get("race") or "")
            if not race.isdigit() or venue_key(page.get("venue", "")) != venue_key(venue):
                continue
            jump = _parse_start_timestamp(starts.get(race))
            if jump is None or jump <= now:
                continue
            logic = folder / f"Race_{race}_Logic.json"
            captured = datetime.fromisoformat(page["fetched_at"])
            if logic.exists() and captured.timestamp() > logic.stat().st_mtime:
                races.add(int(race))
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return []
    return sorted(races)


def has_new_lpos_snapshot(folder: Path) -> bool:
    """Only rescore an unstarted race when its matching page is newer than its Logic."""
    return bool(lpos_races_needing_rescore(folder))


def refresh_one_meeting(runlog: RunLog, folder: Path, api: dict) -> bool:
    status = runlog.__dict__.setdefault("_refresh_status", {})
    status[folder] = "incomplete"
    stored = stored_race_state(folder)
    if not stored:
        runlog.meeting(folder.name, "refresh_skipped", reason="冇 Logic.json 可以比對")
        return False
    uncertain_draws = [rno for rno, state in stored.items()
                       if state.get("barrier_basis") == "logic_unverified_draw"]
    if uncertain_draws:
        runlog.warn(f"{folder.name}: R{uncertain_draws} 原抽檔位來源缺失／不匹配，"
                    "暫用 Logic 比較，未能認證原抽與密集檔位一致")
    live, page_going = live_race_state(runlog, folder)
    if not live:
        raise TemporaryFailure("重抓到嘅頁面一場都 parse 唔到")
    expected = set(race_numbers(folder)) | set(stored) | set(live)
    missing = sorted(rno for rno in expected if (rno not in stored or rno not in live)
                     and _race_start_status(folder, rno) not in ("started", "abandoned"))

    if missing:
        runlog.warn(f"{folder.name}: 覆核資料未齊，中途發佈不包括此場（R{missing}）")
    updated_races: list[int] = []

    def finish_refresh(changed, failed=(), unknown=()):
        if missing or failed or unknown:
            detail = "；".join(f"{reason} R{numbers}" for reason, numbers in (
                ("覆核資料未齊", missing), ("未開跑場次更新失敗", failed), ("開跑時間不明受保護", unknown)
            ) if numbers)
            runlog.meeting(folder.name, "refresh_deferred", detail=detail, missing_races=missing or None,
                           failed_races=failed or None, unknown_races=unknown or None,
                           updated_races=updated_races or None)
        else:
            status[folder] = "complete"
        return changed

    going = official_going_for(api, folder.name) or page_going
    venue = venue_from_folder(folder.name)
    # 缺值仍然表示未知，唔可以由場地名憑空補成 Synthetic。
    for states in (stored, live):
        for state in states.values():
            if state.get("going"):
                state["going"] = normalise_synthetic_going(venue, state["going"])
    if going:
        going = normalise_synthetic_going(venue, going)

    # ⚠️ 喺任何重建之前做 —— 分析時嘅賠率只存喺 Formguide，一重建就沖走。
    _key = mapping_key_for(folder) or ""
    market_drift(runlog, folder, _key)
    # 每次覆核都影一個賠率時間點，唔理有冇實質變動。
    stamps_before = _odds_stamps(folder)
    odds_races = record_odds_from_cache(runlog, folder, _key, "morning-refresh")
    record_betfair_prices(runlog, folder, "morning-refresh")
    # 已開跑／取消嘅場次唔會再有賽前價：唔可以當未齊，否則每次都白白重做成個鐘（2026-12-23）
    unpriced = unpriced_open_races(folder, stored, stamps_before) if odds_races < len(stored) else []
    if unpriced:
        runlog.step("odds-snapshot", "missing" if odds_races == 0 else "partial",
                    meeting=folder.name, label="morning-refresh",
                    races=odds_races, expected=odds_races + len(unpriced), missing_races=unpriced)
        runlog.warn(f"{folder.name}: 早更仲有未開跑嘅場次冇賠率 R{unpriced}")

    changes = diff_race_state(stored, live)
    for rno, delta in changes.items():
        if "scratchings" in delta or "emergencies_in" in delta:
            runlog.data["scratchings_detected"].append(
                {"meeting": folder.name, "race": rno,
                 "scratched": delta.get("scratchings", []),
                 "emergencies_in": delta.get("emergencies_in", [])})
        if "going" in delta:
            runlog.data["track_changes_detected"].append(
                {"meeting": folder.name, "race": rno, "change": delta["going"]})

    stored_going = {s["going"] for s in stored.values() if s["going"]}
    going_moved = bool(going) and going not in stored_going
    if going_moved:
        runlog.data["track_changes_detected"].append(
            {"meeting": folder.name, "race": "meeting",
             "change": [sorted(stored_going), going]})

    # Once one race has the new official going, the meeting-wide comparison
    # no longer detects it. Carry only unfinished work from the same refresh.
    pending = vars(runlog).setdefault("_pending_going", {})
    prior_going, prior_races = pending.get(folder, ("", ()))
    if prior_going and not going:
        missing = sorted(set(missing) | {
            rno for rno in prior_races if rno in stored and stored[rno].get("going") != prior_going
            and _race_start_status(folder, rno) not in ("started", "abandoned")})
    going_races = {
        rno for rno, state in stored.items()
        if ((going_moved or (rno in prior_races and going == prior_going)) and state.get("going") != going)
        or "going" in (changes.get(rno) or {})
    }
    lpos_races = lpos_races_needing_rescore(folder)
    if not changes and not going_moved and not going_races and not lpos_races:
        if odds_races:
            # Display only. Never trigger another prediction seal or betting notification.
            runlog.data.setdefault("display_odds", {})[str(folder)] = sorted(set(stored).intersection(live))
        confirmed = []
        if going:
            confirmed = (confirm_unchanged_going(folder, going, set(stored).intersection(live))
                         if missing else confirm_unchanged_going(folder, going))
        runlog.meeting(folder.name, "unchanged", races=len(stored),
                       going_confirmed=going or None, audited=confirmed,
                       refresh_complete=not missing)
        return finish_refresh(False)

    # ⚠️ 兩條唔同嘅路，逐場按變動層級喺隔離暫存目錄重建未開跑場次：
    #   出賽名單／每匹馬資料變（退出馬、後備入替、換檔、換騎師）→ 由 cache 頁
    #     重寫 Racecard 再落 Facts/Logic/評分（`rebuild_meeting_from_cache`）。
    #   只係場地狀況／Lpos 變 → 逐場跑 `AU_AUTO_ORCH` 純重評分。
    # 已開跑／時間不明場次一個 byte 都唔會改；純已開跑跳過 = 正常，未開跑失敗／時間不明 = partial。
    picks_before = top_picks_snapshot(folder)
    # 成個早更第一次郁之前嘅正式排名（已發佈嗰個）；一定要喺重評同寫收據之前記
    runlog.__dict__.setdefault("_picks_before", {}).setdefault(folder, picks_before)

    field_changed = sorted({field for delta in changes.values()
                            for field in delta if field in FIELD_LEVEL_CHANGES})
    field_races = sorted(
        rno for rno, delta in changes.items()
        if any(field in FIELD_LEVEL_CHANGES for field in delta)
    )
    rescore_races = sorted((going_races | set(lpos_races)) - set(field_races))

    if going:
        unchanged_races = set(stored).intersection(live) - set(field_races) - set(rescore_races)
        confirm_unchanged_going(folder, going, unchanged_races)

    skipped_started: list[int] = []
    crossed_start: list[int] = []
    unknown_races: list[int] = []
    failed_races: list[int] = []
    field_rebuilt = False

    if field_races:
        runlog.step("rebuild", "field-level-change", meeting=folder.name,
                    fields=field_changed, races=field_races,
                    detail="逐場隔離重建 Racecard → Facts → Logic → 評分（cache-only）")
        field_report: dict[str, list[int]] = {}
        ok_field = rebuild_meeting_from_cache(
            runlog, folder, mapping_key_for(folder) or "", going,
            target_races=field_races, report=field_report,
        )
        if not field_report:
            if ok_field:
                updated_races.extend(field_races)
                field_rebuilt = True
            else:
                failed_races.extend(field_races)
        else:
            updated_races.extend(field_report.get("updated", []))
            field_rebuilt = bool(field_report.get("updated"))
            skipped_started.extend(field_report.get("skipped_started", []))
            crossed_start.extend(field_report.get("crossed_start", []))
            unknown_races.extend(field_report.get("unknown", []))
            failed_races.extend(field_report.get("failed", []))

    if rescore_races:
        rescore_report = _rescore_races_isolated(
            runlog, folder, rescore_races, going, auto_orch=AU_AUTO_ORCH,
        )
        updated_races.extend(rescore_report["updated"])
        skipped_started.extend(rescore_report["skipped_started"])
        crossed_start.extend(rescore_report["crossed_start"])
        unknown_races.extend(rescore_report["unknown"])
        failed_races.extend(rescore_report["failed"])

    updated_races = sorted(set(updated_races))
    skipped_started = sorted(set(skipped_started))
    crossed_start = sorted(set(crossed_start))
    unknown_races = sorted(set(unknown_races))
    failed_races = sorted(set(failed_races))

    if going:
        pending[folder] = (going, going_races.intersection(failed_races + unknown_races))

    if not updated_races:
        if failed_races or unknown_races:
            if field_races:
                raise TemporaryFailure("重建出賽名單失敗")
            raise TemporaryFailure(
                f"重新評分失敗（failed={failed_races}, unknown={unknown_races}）")
        runlog.meeting(folder.name, "refresh_skipped_started",
                       skipped_started=skipped_started or None,
                       crossed_start=crossed_start or None)
        return finish_refresh(False)

    _merge_meeting_scoring_csv(folder, updated_races=set(updated_races))
    per_race = runlog.data.setdefault("per_race_refreshed", {})
    per_race[folder.name] = sorted(set(per_race.get(folder.name, ())) | set(updated_races))

    if field_rebuilt and rescore_races:
        reason = f"field-level change: {', '.join(field_changed)} + rescore"
    elif field_rebuilt:
        reason = f"field-level change: {', '.join(field_changed)}"
    else:
        reason = "new Lpos snapshot" if lpos_races and not going_moved else "going change only"

    runlog.meeting(folder.name, "rescored", races=updated_races,
                   going=going or None, rebuilt=bool(field_rebuilt),
                   skipped_started=skipped_started or None,
                   crossed_start=crossed_start or None)
    runlog.data["races_updated"].append(
        {"meeting": folder.name, "races": updated_races, "going": going or None,
         "rebuilt_field": bool(field_rebuilt)})
    # 重評令純 Logic 變咗，舊收據 digest 自然唔再啱（即時照原有模型）；呢度寫新收據，之後先比較名次，
    # 再由呼叫者做單次早封（`step_refresh_active`）。總開關關住 = 第一行 return。
    step_model_blend(runlog, folder, updated_races)
    moved = diff_top_picks(picks_before, top_picks_snapshot(folder))
    if moved:
        runlog.step("rescore", "ranking-moved", meeting=folder.name,
                    races=[m["race"] for m in moved])
    runlog.data["analysis_changes"].append(
        {"meeting": folder.name, "going_applied": going or None,
         "reason": reason, "ranking_moved": moved,
         "changes": {str(k): v for k, v in changes.items()}})
    return finish_refresh(True, failed_races, unknown_races)


# ── 步驟 4：dashboard 驗證 + 發佈 ──────────────────────────────────────────
_ERROR_HINTS = (
    "error:", "fatal", "traceback", "exception", "❌", "usage:",
    "no such file", "permission denied", "timed out", "refused",
)


def error_excerpt(out: str, rc: int, *, limit: int = 220) -> str:
    """由一個 subprocess 嘅混合輸出入面，抽最講得出事嘅一行。

    ⚠️ 唔可以用 `out.splitlines()[-1]`。stderr 係無緩衝、stdout 唔係 tty 時
    係整塊緩衝 —— 所以一個即刻死嘅 argparse 錯會**排喺 stdout 尾之前**，
    而「最後一行」拎到嘅係之後先 flush 出嚟嗰段無關痛癢嘅正常輸出。

    2026-09-06 實測：AU 晚更死喺
    `generate_static.py: error: --au-meeting-dir requires --base-snapshot`，
    但通知報出嚟嘅係 `Scanning for meetings...`，於是診斷判成
    「對唔上任何已知模式 —— 呢個係新嘅，要人睇」。成個排程有 12 處用緊
    同一個寫法，即係**每一個失敗都報緊噪音**。
    """
    lines = [line.strip() for line in (out or "").splitlines() if line.strip()]
    if not lines:
        return f"rc={rc}"
    for line in reversed(lines):
        low = line.lower()
        if any(hint in low for hint in _ERROR_HINTS):
            return line[:limit]
    return lines[-1][:limit]


def download_live_snapshot(runlog: RunLog, dest: Path) -> Path | None:
    """攞而家 live 嗰份 snapshot。**一定要繞開 CDN cache。**

    ⚠️ 唔繞嘅話會攞到舊副本，而呢個檔係下一份發佈嘅**底**。2026-08-09 實測：
    deploy 完成之後即刻讀，連續兩次都攞到上一版（`verify_live` 報 stale=True，
    第三次先追上）。`verify_live` 有重試頂得住，但呢個 function 冇 —— 攞到咩就
    當咩，然後成份新 snapshot 就砌喺一個過時嘅底上面，可以靜靜咁整跌上一個 run
    啱啱發佈嘅場次。加 cache-buster + no-cache header，兩者都要：query string 令
    edge 當佢係新 key，header 令中間任何 proxy 唔好回舊嘢。
    """
    # The shared fetcher validates the projection and writes it atomically.
    from Horse_Racing_Dashboard.scripts.fetch_live_snapshot import fetch_snapshot
    for attempt in range(1, 4):
        try:
            url = f"{LIVE_SNAPSHOT_URL}?cb={int(time.time() * 1000)}"
            fetch_snapshot(url, dest, timeout=60)
            return dest
        except Exception as exc:  # noqa: BLE001
            runlog.retry("live-snapshot", attempt, f"{type(exc).__name__}: {exc}")
            time.sleep(5 * attempt)

    # ⚠️ 呢句以前寫住「build 會由 deploy.sh 自己下載」—— **假嘅**。`build_snapshot`
    # 跟住就會用 `--au-meeting-dir` 而冇 `--base-snapshot` 去 call
    # `generate_static.py`，argparse 即刻拒絕（rc=2），根本行唔到 deploy.sh 嗰步。
    # 2026-09-06 晚更就係咁死（三次 live-snapshot timeout 之後）。
    runlog.warn("攞唔到 live snapshot —— 冇 base 就唔可以做增量合併")
    return None


def race_numbers_in_snapshot(entry: object) -> list[str]:
    """snapshot 一個場次入面嘅場次號。

    ⚠️ `races[key]` 係 `{"meeting": …, "races_by_analyst": {analyst: [race, …]}}`，
    **唔係**一個 list。之前當佢係 list 去 `len()`，每個場次都會數到 2（就係
    嗰兩個 key），一個 10 場嘅馬場睇落同一個空馬場一樣。
    """
    if not isinstance(entry, dict):
        return []
    numbers: set[str] = set()
    for races in (entry.get("races_by_analyst") or {}).values():
        if not isinstance(races, list):
            continue
        for race in races:
            if isinstance(race, dict):
                numbers.add(str(race.get("race_number")))
    return sorted(numbers, key=lambda x: (len(x), x))


def race_content_fingerprint(entry: object) -> list:
    """一個場次嘅**內容**指紋：逐場嘅排名、揀馬、評級、場地。

    ⚠️ 只比「場次同場號」係唔夠嘅。2026-08-05 早更實測：Belmont 場地由 Soft 6
    變 Soft 5、R1 #10 同 R5 #5 退出，重評分改咗排名 —— 但場次同場號一個都冇變，
    於是 `deploy-skipped-no-change` 把早更嘅成果扣咗喺本機，發佈唔上去。
    早更成個存在意義就係推新排名上去，所以指紋一定要食到排名。
    """
    if not isinstance(entry, dict):
        return []
    out = []
    for analyst, races in sorted((entry.get("races_by_analyst") or {}).items()):
        if not isinstance(races, list):
            continue
        for race in races:
            if not isinstance(race, dict):
                continue
            picks = [(p.get("rank"), p.get("horse_number"), p.get("grade"))
                     for p in (race.get("top_picks") or [])
                     if isinstance(p, dict)]
            # 賠率**覆蓋**（幾多匹有價），唔係價錢本身：2026-11-17 早上一個 run 用咗冇位置價嘅
            # 賠率重建 dashboard，之後修好咗都冇再發佈（指紋淨係睇排名），全日 0 匹有賠率。
            # 食覆蓋數唔食價錢 → 有／冇價變咗先發佈，價錢郁唔會令每個 run 都發佈。
            horses = [h for h in (race.get("horses") or []) if isinstance(h, dict)]
            # 獨贏同位置分開數：≤4 匹場冇位置盤，補到獨贏都要令指紋變（2026-11-30）
            sb_priced = [sum(bool(h.get("market_win_odds")) for h in horses),
                         sum(bool(h.get("market_place_odds")) for h in horses)]
            bf_priced = sum(bool(h.get("betfair_win_odds") or h.get("betfair_place_odds"))
                            for h in horses)
            lpos_tags = sorted((str(h.get("horse_number")), t.get("label"), t.get("why"))
                               for h in horses
                               for group in ((h.get("analysis_summary") or {}).get("tags") or {}).values()
                               if isinstance(group, list)
                               for t in group if isinstance(t, dict)
                               and str(t.get("label") or "").startswith("末段扣位 Lpos"))
            blend = race.get("model_blend") or {}
            out.append([analyst, str(race.get("race_number")), blend.get("receipt_sha256"),
                        str(race.get("going") or ""),
                        str(race.get("confidence") or ""),
                        race.get("horses_count"), picks, sb_priced, bf_priced, lpos_tags,
                        race.get("start_time"), bool(race.get("abandoned")), race.get("ticket_preview")])
    return out


def snapshot_signature(payload: dict) -> dict:
    """用嚟判斷「有冇實質變」——`generated_at` 每次都變，唔可以用嚟比。"""
    races = payload.get("races") or {}
    return {
        "meetings": sorted(f"{m['date']}|{m['venue']}"
                           for m in payload.get("meetings") or []),
        # A revised off time must not be discarded merely because the
        # analysed field stayed the same. The two public clocks are distinct.
        "first_starts": {f"{m['date']}|{m['venue']}": m.get("first_start")
                         for m in payload.get("meetings") or []},
        "card_starts": {key: value["meeting"].get("first_start")
                        for key, value in races.items()
                        if isinstance(value, dict) and isinstance(value.get("meeting"), dict)
                        and value["meeting"].get("first_start") is not None},
        "races": {key: race_numbers_in_snapshot(value)
                  for key, value in sorted(races.items())},
        "content": {key: race_content_fingerprint(value)
                    for key, value in sorted(races.items())},
        "consensus": sorted((payload.get("consensus") or {}).keys()),
    }


def unpublished_local_meetings(payload: dict, already: list[Path],
                              today: date) -> list[Path]:
    """本機已經分析好、但即將發佈嗰份 snapshot 冇嘅場次（今日或之後）。

    ⚠️ 兩個 mode 嘅合併名單都係由「dashboard 上有乜」推導，所以一次發佈失敗
    **永遠冇人再試**：場次分析齊咗、就喺本機、但之後每個 run 都報「冇嘢做」。
    2026-08-07 實測：deploy 撞到 Cloudflare 25 MiB 上限連續失敗三次，九個已分析
    嘅場次消失兩日，期間 08-08 早更講 `refresh-active/nothing-to-do`。
    所以「要發佈乜」唔可以問 dashboard —— 要問本機有乜分析好而 dashboard 未有。
    """
    published = {f"{m.get('date')}|{m.get('venue')}"
                 for m in (payload.get("meetings") or [])}
    have = {f.name for f in already}
    out: list[Path] = []
    for folder in live_meeting_dirs():
        if folder.name in have:
            continue
        if (folder / ANALYSIS_PENDING).exists():
            continue  # Failed/interrupted validation is not unpublished success.
        try:
            day = datetime.strptime(folder.name[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if day < today:
            continue  # 過去嘅場次交俾覆盤／歸檔，唔喺呢度硬塞返上去
        if archive_dashboard_key(folder.name) in published:
            continue  # 已經發佈過，要更新係早更覆核嘅責任
        if not list(folder.glob("Race_*_Auto_Analysis.md")):
            continue  # 淨係抽咗頁未評分 —— 唔算分析好
        out.append(folder)
    return out


def reject_publication(runlog: RunLog, folder: Path, reason: str) -> None:
    runlog.data.setdefault("publication_rejected", {})[folder.name] = reason
    runlog.error("publication-quarantine", f"{folder.name}: {reason}")
    alert_now(runlog, f"❌ {folder.name} 分析做好但上唔到 dashboard：{reason[:300]}")


def build_snapshot(runlog: RunLog, meeting_dirs: list[Path],
                   drop_keys: list[str] | None = None, *,
                   recover_unpublished: bool = True,
                   isolate_failures: bool = False,
                   retain_intermediates: bool = True) -> tuple[Path, list[str], list[Path]]:
    """由 live snapshot 剪走已歸檔場次，再串連合併每個場次 → 最終 JSON。

    ⚠️ 剪走一定要喺合併之前做，而且要真做。2026-08-05／08-06 兩個 run 都係
    喺呢一步之後撞牆：歸檔搬走咗 folder，但合併路徑只會**加**場次，於是發佈前
    驗證見到已歸檔場次仲喺 snapshot，正確咁拒絕發佈 —— Cloudflare 連續兩晚
    停喺舊版本，而 4 個新分析好嘅場次一直發佈唔上去。
    """
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    base = download_live_snapshot(runlog, WORK_DIR / "live-dashboard-data.json")
    current = base
    # ⚠️ 唔可以只信「今次 run 歸檔咗乜」。早更傳嘅係空名單，所以晚更歸檔完但發佈
    # 失敗之後，早更會把已歸檔場次原封不動再發佈一次，而佢自己嘅驗證仲會話冇問題
    # （expect_absent 係空）。真憑據係**本機 folder 而家喺 Archive/ 邊**，所以由
    # 即將發佈嗰份 snapshot 直接推導 —— 邊個 mode 發佈都一樣會自我修復。
    drops = list(drop_keys or [])
    if current is not None:
        try:
            payload = json.loads(current.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        for item in payload.get("meetings") or []:
            if (item.get("region") or "").upper() != "AU":
                continue  # HKJC 場次冇 AU folder，唔好當佢已歸檔
            key = f"{item.get('date')}|{item.get('venue')}"
            if key in drops:
                continue
            folder = find_meeting_dir(item.get("date"), item.get("venue"))
            if folder is not None and folder.parent == ARCHIVE_ROOT:
                drops.append(key)
                runlog.warn(f"{key} 已經歸檔但仲喺 dashboard —— 由發佈前 snapshot "
                            f"推導出嚟，今次剪走")
        # 反方向：本機分析好但 snapshot 冇嘅場次要補上去。上一晚發佈失敗嘅話，
        # 冇呢步就永遠冇人再發佈嗰批分析。
        missed = (unpublished_local_meetings(payload, meeting_dirs, date.today())
                  if recover_unpublished else [])
        if missed:
            runlog.warn(f"本機有 {len(missed)} 個已分析場次未發佈（大概上一次發佈"
                        f"失敗）—— 今次補發：{[f.name for f in missed]}")
            meeting_dirs = list(meeting_dirs) + missed
    drop_keys = drops
    # Check every structure modified by drop_au_meetings, including orphaned
    # race/consensus entries. Keep drop_keys intact for the final absent gate.
    needs_prune = bool(drop_keys)
    if needs_prune and current is not None:
        from Horse_Racing_Dashboard.generate_static import load_snapshot
        snapshot = load_snapshot(current)
        present = {f"{m.get('date')}|{m.get('venue')}" for m in snapshot.get('meetings', [])}
        present.update(snapshot.get('races', {}))
        consensus = snapshot.get('consensus', {})
        needs_prune = any(k in present or any(c == k or c.startswith(k + '|')
                                               for c in consensus) for k in drop_keys)
    if needs_prune and current is not None:
        pruned = WORK_DIR / "pruned.json"
        cmd = [sys.executable, GENERATE_STATIC,
               "--base-snapshot", str(current),
               "--output-json", str(pruned),
               "--json-only"]
        for key in drop_keys:
            cmd += ["--drop-meeting", key]
        rc, out = run_cmd(cmd, cwd=DASHBOARD_DIR, timeout=3600)
        if rc != 0 or not pruned.exists():
            raise TemporaryFailure(
                f"剪走已歸檔場次失敗（rc={rc}）："
                f"{error_excerpt(out, rc)}")
        current = pruned
        runlog.step("dashboard-prune", "ok", dropped=drop_keys)
    # ⚠️ 合併之前要重新確認每個 folder 仲喺度。2026-08-10 實測：早更喺覆盤之前
    # 計好合併名單，覆盤跟住把兩個腰斷場次歸檔，於是名單指向已經搬走嘅路徑 ——
    # `generate_static` 照食，出咗兩個「零場次」嘅空殼加返落 snapshot，驗證即刻
    # 攔住咗發佈。合併一個已歸檔嘅場次無論點都係錯，所以喺呢度硬性擋。
    live_dirs = []
    for folder in meeting_dirs:
        if not folder.exists():
            runlog.warn(f"{folder.name} 喺合併之前已經唔喺度（多數係啱啱歸檔咗）"
                        f"—— 唔合併")
            continue
        if folder.parent == ARCHIVE_ROOT:
            runlog.warn(f"{folder.name} 已經歸檔 —— 唔合併（剪走先啱）")
            continue
        if (folder / ANALYSIS_PENDING).exists():
            if isolate_failures:
                reject_publication(runlog, folder, "分析未通過，重試成功之前唔合併")
                continue
            raise TemporaryFailure(f"{folder.name}: 分析未通過，重試成功之前唔合併")
        if isolate_failures and check_data_contract(runlog, [folder]):
            reject_publication(runlog, folder, "欄位級資料合約未通過")
            continue
        live_dirs.append(folder)
    meeting_dirs = live_dirs

    # ⚠️ 冇 base snapshot 就**唔准**照 build。`generate_static.py` 冇 base 嘅時候
    # 會由零掃出一份新 snapshot —— 而嗰份只會有今晚呢幾個場次，即係一發佈就
    # 掃走板上其餘所有嘢（包括 HKJC）。2026-09-06 嗰次 argparse 拒絕咗個唔合法
    # 嘅命令，意外咁擋住咗一次破壞性發佈。
    #
    # 所以呢度快速失敗，而且要講真原因 —— 唔好等 argparse 報一句同成因無關嘅嘢。
    # 係 `TemporaryFailure`：live snapshot 下載超時係暫時性，下次 run 會再試。
    base_error = ""
    if current is None:
        retries = [entry for entry in runlog.data.get("retries", []) if entry.get("what") == "live-snapshot"]
        if retries and retries[-1].get("reason"):
            base_error = f"（{retries[-1]['reason']}）"
    if current is None and meeting_dirs:
        raise TemporaryFailure(
            "攞唔到 live snapshot，冇 base 可以合併 —— 由零 build 會掃走板上"
            f"其餘所有場次，所以唔做。今次想合併：{[f.name for f in meeting_dirs]}{base_error}")

    merged_dirs = []
    if len(meeting_dirs) > 1:
        out_json = WORK_DIR / "merge-batch.json"
        # A failed attempt must not be mistaken for an output from this run.
        out_json.unlink(missing_ok=True)
        cmd = [sys.executable, GENERATE_STATIC,
               "--base-snapshot", str(current),
               "--output-json", str(out_json),
               "--json-only"]
        for folder in meeting_dirs:
            cmd += ["--au-meeting-dir", str(folder)]
        marker = getattr(sys.modules[__name__], "_progressive_drain_marker", None)
        batch_timeout = 3600.0
        if marker is not None:
            drain_seconds = float(os.environ.get("WC_AU_PUBLICATION_DRAIN_SECONDS", "3600"))
            # If drain has not started, the full drain window is the worst case:
            # it could start immediately after this check.
            try:
                elapsed = max(0.0, time.time() - marker.stat().st_mtime)
            except FileNotFoundError:
                elapsed = 0.0
            reserve = min(300.0, drain_seconds / 2)
            batch_timeout = min(batch_timeout, drain_seconds - elapsed - reserve)
        if batch_timeout > 0:
            rc, out = run_cmd(cmd, cwd=DASHBOARD_DIR, timeout=batch_timeout)
        else:
            rc, out = 124, "drain 時間不足，跳過批次合併"
        if rc == 0 and out_json.exists():
            if not retain_intermediates and current.parent == WORK_DIR:
                if current.name.startswith(("merge-", "pruned")):
                    current.unlink(missing_ok=True)
                    current.with_suffix(".html").unlink(missing_ok=True)
            current = out_json
            merged_dirs = list(meeting_dirs)
            for folder in merged_dirs:
                runlog.step("dashboard-merge", "ok", meeting=folder.name,
                            snapshot=out_json.name)
            meeting_dirs = []
        else:
            out_json.unlink(missing_ok=True)
            out_json.with_suffix(".html").unlink(missing_ok=True)
            if marker is not None:
                try:
                    elapsed = max(0.0, time.time() - marker.stat().st_mtime)
                except FileNotFoundError:
                    elapsed = 0.0
                if batch_timeout <= 0 or rc == 124 or drain_seconds - elapsed <= reserve:
                    raise TemporaryFailure("drain 時間不足，批次未合併；場次留待下次發佈")
            runlog.warn(f"批次合併失敗（rc={rc}），改逐場重試：{error_excerpt(out, rc)}")
    for i, folder in enumerate(meeting_dirs, 1):
        out_json = WORK_DIR / f"merge-{i:02d}.json"
        cmd = [sys.executable, GENERATE_STATIC,
               "--au-meeting-dir", str(folder),
               "--base-snapshot", str(current),
               "--output-json", str(out_json),
               "--json-only"]
        rc, out = run_cmd(cmd, cwd=DASHBOARD_DIR, timeout=3600)
        if rc != 0 or not out_json.exists():
            reason = f"合併失敗（rc={rc}）：{error_excerpt(out, rc)}"
            if isolate_failures:
                reject_publication(runlog, folder, reason)
                if not retain_intermediates:
                    out_json.unlink(missing_ok=True)
                    out_json.with_suffix(".html").unlink(missing_ok=True)
                continue
            raise TemporaryFailure(f"合併 {folder.name} 失敗（rc={rc}）：{error_excerpt(out, rc)}")
        if not retain_intermediates and current.parent == WORK_DIR:
            # The next merge has consumed this intermediate. Keep at most one
            # generated pair instead of O(meetings) full dashboard copies.
            if current.name.startswith(("merge-", "pruned")):
                current.unlink(missing_ok=True)
                current.with_suffix(".html").unlink(missing_ok=True)
        current = out_json
        merged_dirs.append(folder)
        runlog.step("dashboard-merge", "ok", meeting=folder.name,
                    snapshot=out_json.name)
    if current is None:
        raise TemporaryFailure(f"冇 base snapshot 又冇場次可以合併{base_error}")
    # Return the exact set that was merged.  Callers must gate this list rather
    # than the originally requested list: this function deliberately discovers
    # analysed-but-unpublished meetings as a recovery path.
    return current, drop_keys, merged_dirs


# Cloudflare Pages 硬性拒收超過 25 MiB 嘅單一檔案。喺 24 就收手，留一格緩衝。
MAX_SNAPSHOT_MIB = 24.0
MAX_UPLOAD_SNAPSHOT_MIB = 25.0


def repack_snapshot(snapshot: Path) -> Path:
    """Refresh legacy transport encoding without dropping meetings or content."""
    from Horse_Racing_Dashboard.generate_static import load_snapshot, pack_for_transport

    payload = load_snapshot(snapshot)
    body = json.dumps(pack_for_transport(payload), ensure_ascii=False,
                      separators=(",", ":"), default=str).encode("utf-8")
    if len(body) >= snapshot.stat().st_size:
        return snapshot
    out = WORK_DIR / f"repacked-{snapshot.stem}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(body)
    return out


def shrink_to_fit(runlog: RunLog, snapshot: Path, today: date) -> Path:
    """太大就讓路：剪走已經跑完嘅 AU 場次，保住當日賽事一定發佈得出。

    ⚠️ 呢個係唯一一個「今晚嘅補救路徑救唔到」嘅失敗。2026-08-07 九個星期六場次
    令 snapshot 去到 32.5 MiB，deploy 連續三次被拒 —— 而體積唔會自己縮，所以佢
    每晚都會用同一個方式失敗。瘦身之後 19.1 MiB，即係大約 11–12 個場次會再撞牆。

    讓路次序係刻意嘅：已經跑完嘅場次等緊覆盤，佢哋喺 dashboard 上嘅價值最低，
    而且本機正本一直都喺度；當日／將來嘅賽事係人真係要睇嗰啲，一匹都唔剪。
    HKJC 場次唔屬於 AU 流程，亦唔剪。剪晒都仲超標就大聲報錯 —— 冇聲咁截係更差。
    """
    size = snapshot.stat().st_size / 1048576
    if size <= MAX_SNAPSHOT_MIB:
        return snapshot
    original_size = size
    snapshot = repack_snapshot(snapshot)
    size = snapshot.stat().st_size / 1048576
    if size < original_size:
        runlog.step("dashboard-repack", "ok", before_mib=round(original_size, 2),
                    after_mib=round(size, 2))
    if size <= MAX_SNAPSHOT_MIB:
        return snapshot
    try:
        payload = json.loads(snapshot.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return snapshot
    past = [f"{m.get('date')}|{m.get('venue')}" for m in payload.get("meetings") or []
            if (m.get("region") or "").upper() == "AU"
            and (m.get("date") or "9999-12-31") < today.isoformat()]
    if not past:
        message = (f"snapshot {size:.1f} MiB 超過 {MAX_SNAPSHOT_MIB} MiB 警戒線，但冇"
                   "已跑完嘅場次可以讓路 —— 全部都係當日或將來賽事，唔會剪")
        if size >= MAX_UPLOAD_SNAPSHOT_MIB:
            runlog.error("dashboard", message)
        else:
            runlog.warn(message)
        return snapshot
    runlog.warn(f"snapshot {size:.1f} MiB 超過 {MAX_SNAPSHOT_MIB} MiB —— 剪走 "
                f"{len(past)} 個已跑完場次讓路（本機正本冇動）：{past}")
    out = WORK_DIR / "shrunk.json"
    cmd = [sys.executable, GENERATE_STATIC,
           "--base-snapshot", str(snapshot), "--output-json", str(out),
           "--json-only"]
    for key in past:
        cmd += ["--drop-meeting", key]
    rc, _ = run_cmd(cmd, cwd=DASHBOARD_DIR, timeout=3600)
    if rc != 0 or not out.exists():
        runlog.error("dashboard", "縮細 snapshot 失敗 —— 照用原本嗰份")
        return snapshot
    after = out.stat().st_size / 1048576
    runlog.step("dashboard-shrink", "ok", before_mib=round(size, 1),
                after_mib=round(after, 1), dropped=past)
    if after > MAX_SNAPSHOT_MIB:
        message = (f"剪走所有已跑完場次之後仲有 {after:.1f} MiB —— "
                   "仍然超過警戒線，要縮細每匹馬嘅 payload")
        if after >= MAX_UPLOAD_SNAPSHOT_MIB:
            runlog.error("dashboard", message)
        else:
            runlog.warn(message)
    return out


DATA_CONTRACT = (PROJECT_ROOT / ".agents" / "skills" / "shared_racing"
                 / "scripts" / "data_contract.py")


def check_data_contract(runlog: RunLog, meeting_dirs: list[Path]) -> list[str]:
    """每個要發佈嘅場次跑一次欄位級合約，回「死欄位」問題清單。

    ⚠️ 呢個閘存在嘅原因：2026-08-22 十個場次全部 `pace_figure_score` 中性 60、
    場內 SD 0.00 —— 排名 **12.2% 權重完全死**，而抽取報「成功」、`WinningTime`
    54 個齊全、九個 test suite 全綠、日誌零錯。冇任何現有檢查睇得到。
    真兇係 claw 一句被吞嘅 ImportError。實測影響：71% 場次 top-4 會唔同。

    ⚠️ 只有**死欄位**會攔（幾乎每匹馬都中性，而基準話呢個欄位平時有值）。
    細場次資料稀疏（例如 5 場鄉道卡嘅試閘分）只出警告 —— 一個會攔住正常
    日子嘅閘，最後一定會被人關掉。分級喺 `data_contract.py`。
    """
    blocking: list[str] = []
    if not DATA_CONTRACT.exists():
        runlog.warn("data_contract.py 唔見咗 —— 今次冇跑欄位級合約")
        return blocking
    for folder in meeting_dirs:
        if not list(folder.glob("Race_*_Logic.json")):
            continue
        rc, out = run_cmd([sys.executable, str(DATA_CONTRACT), "--platform", "au",
                           "--meeting", str(folder), "--gate"], timeout=300)
        dead = [ln.strip() for ln in (out or "").splitlines() if "dead-field" in ln]
        if rc != 0:
            for line in dead or [f"exit={rc}"]:
                blocking.append(f"{folder.name}: {line}")
        elif dead:
            # gate said pass but a dead line slipped through — surface it anyway
            runlog.warn(f"{folder.name}: 合約有 dead-field 但閘放行，請人手睇：{dead[0]}")
    runlog.step("data-contract", "ok" if not blocking else "failed",
                meetings=len(meeting_dirs), blocking=len(blocking))
    for problem in blocking:
        runlog.error("data-contract", problem)
    return blocking


def validate_snapshot(runlog: RunLog, snapshot: Path,
                      expect_absent: list[str]) -> dict:
    """發佈前驗證。任何一項 fail → 唔發佈。"""
    problems: list[str] = []
    try:
        payload = json.loads(snapshot.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        result = {"ok": False, "problems": [f"snapshot 讀唔到／唔係 JSON：{exc}"]}
        runlog.data["dashboard_validation"] = result
        return result

    meetings = payload.get("meetings") or []
    races = payload.get("races") or {}
    keys = [f"{m.get('date')}|{m.get('venue')}" for m in meetings]

    duplicates = sorted({k for k in keys if keys.count(k) > 1})
    if duplicates:
        problems.append(f"重複場次：{duplicates}")

    for key in keys:
        entry = races.get(key)
        if not entry:
            problems.append(f"{key} 冇任何場次資料")
            continue
        numbers = race_numbers_in_snapshot(entry)
        if not numbers:
            problems.append(f"{key} 一場都冇（races_by_analyst 空)")
            continue
        for analyst, listing in ((entry.get("races_by_analyst") or {}).items()):
            if not isinstance(listing, list):
                continue
            seen = [str((r or {}).get("race_number")) for r in listing
                    if isinstance(r, dict)]
            duplicated = sorted({n for n in seen if seen.count(n) > 1})
            if duplicated:
                problems.append(f"{key} / {analyst} 有重複場次號：{duplicated}")

    orphans = sorted(set(races) - set(keys))
    if orphans:
        problems.append(f"races 有場次但 meetings 冇：{orphans}")

    archived_still_live = sorted(set(expect_absent) & set(keys))
    if archived_still_live:
        problems.append(f"已歸檔但仲喺 dashboard：{archived_still_live}")

    if not meetings:
        problems.append("snapshot 冇任何場次")

    from odds_quality import split_unopened_markets
    abandoned_venues: list[str] = []
    seen_abandoned: set[str] = set()
    # 場名身份配唔到（I353）：fetcher 仲開住就讀佢，已關就讀 close_browser 記低嗰份
    identity_missed = set(getattr(getattr(getattr(runlog, "browser_session", None), "http", None),
                                  "identity_missed", None) or [])
    browser_open = getattr(getattr(runlog, "browser_session", None), "http", None) is not None
    for step_entry in runlog.data.get("steps") or []:
        if step_entry.get("step") == "browser" and not browser_open:
            identity_missed = set(step_entry.get("odds_identity_missed") or [])
        if (step_entry.get("step") == "discover"
                and step_entry.get("status") == "allracing-abandoned"):
            day_text = str(step_entry.get("day") or "").strip()
            for venue in step_entry.get("venues") or []:
                name = str(venue).strip()
                norm = (day_text, normalise(name))
                if norm[1] and norm not in seen_abandoned:
                    seen_abandoned.add(norm)
                    abandoned_venues.append(f"{day_text}|{name}" if day_text else name)
    odds_issues, odds_not_open = split_unopened_markets(
        payload, abandoned=abandoned_venues, started=dashboard_odds_unobtainable,
        identity_missed=sorted(identity_missed))
    snapshot_au = {
        (str(m.get("date") or ""), normalise(m.get("venue") or ""))
        for m in meetings
        if str(m.get("region") or "").upper() == "AU"
    }
    for item in abandoned_venues:
        day_text, _, name = item.rpartition("|")
        if any(normalise(name) == v and (not day_text or day_text == d) for d, v in snapshot_au):
            runlog.warn(f"{item}: 已取消（AllRacing），唔驗賠率")
    for issue in odds_issues:
        runlog.warn(issue)
    for key in odds_not_open:   # 未開盤唔係 run 失敗；照記低，下一次 run 會再睇
        runlog.warn(f"{key}: Sportsbet 未開盤（全部場次冇價，其他場次正常）")
    # Keep independent model analysis available; prices have separate readiness.
    result = {"ok": not problems, "problems": problems,
              "quality_issues": odds_issues,
              "odds_not_open": odds_not_open,
              "meetings": keys,
              "race_counts": {k: len(race_numbers_in_snapshot(races.get(k)))
                              for k in keys},
              "snapshot": str(snapshot)}
    runlog.data["dashboard_validation"] = result
    runlog.step("dashboard-validate", "ok" if not problems else "failed",
                meetings=len(keys), problems=len(problems))
    for problem in problems:
        runlog.error("dashboard-validate", problem)
    return result


def deploy_dashboard(runlog: RunLog, snapshot: Path, archived: list[str] | None = None) -> dict:
    """發佈。retry 3 次（build / wrangler 都會有暫時性失敗）。"""
    last = ""
    attempts = 1 if getattr(runlog, "_early_publication", False) is True else 3
    for attempt in range(1, attempts + 1):
        rc, out = run_cmd(["/bin/bash", str(DEPLOY_SH)], cwd=DASHBOARD_DIR,
                          timeout=3600,
                          env={"WC_DASHBOARD_BASE_SNAPSHOT": str(snapshot),
                               "WC_DASHBOARD_ARCHIVED_AU": json.dumps(archived or [])})
        if getattr(runlog, "_early_publication", False) is True:
            for line in (out or "").splitlines():
                try:
                    timing = json.loads(line)
                    if isinstance(timing, dict) and timing.get("stage") in {"snapshot_generation", "wrangler"}:
                        runlog.step("early-deploy-timing", str(timing.get("status")),
                                    stage=timing["stage"], elapsed_s=timing.get("elapsed_s"))
                except (ValueError, TypeError):
                    pass
        active = re.search(r"Active meetings only:\s*(\d+)", out or "")
        url = re.search(r"(https://[0-9a-f]+\.wongchoi-dashboard\.pages\.dev)", out or "")
        commit = re.search(r"Commit Hash:\s*(\S+)", out or "")
        if rc == 0:
            receipt_lines = [line for line in (out or "").splitlines()
                             if line.startswith("WC_DASHBOARD_JSON_SHA256_V1:")]
            receipt_match = (re.fullmatch(r"WC_DASHBOARD_JSON_SHA256_V1: ([0-9a-f]{64})", receipt_lines[0])
                             if len(receipt_lines) == 1 else None)
            return {"ok": True, "attempts": attempt,
                    "shadow_payload_sha256": receipt_match.group(1) if receipt_match else None,
                    "active_meetings": int(active.group(1)) if active else None,
                    "deployment_url": url.group(1) if url else None,
                    "production_url": "https://wongchoi-dashboard.pages.dev",
                    "commit": commit.group(1) if commit else None,
                    "completed_at": stamp()}
        errors = [line.strip() for line in (out or "").splitlines() if "[ERROR]" in line or "Cloudflare 未登入" in line]
        last = "\n".join(errors)[-2000:] if errors else error_excerpt(out, rc)
        if rc == 77:
            return {"ok": False, "attempts": attempt, "detail": last, "error_class": "auth"}
        runlog.retry("deploy", attempt, last)
        if attempt < attempts:
            time.sleep(20 * attempt)
    return {"ok": False, "attempts": attempts, "detail": last}


def verify_live(runlog: RunLog, expect_present: list[str],
                expect_absent: list[str], tries: int = 6,
                min_generated_at: str | None = None) -> dict:
    """核實 production alias。

    ⚠️ 兩個方向都要防：
      1. alias 落後 deploy（edge cache，實測大約一分鐘，而且**唔同 edge 唔同步**
         —— 同一分鐘內連續兩次讀可以一次新一次舊）。所以要 poll，一次舊唔算失敗。
      2. 讀到舊 snapshot 但「睇落對」。單靠場次名單比對係會出假綠燈嘅 ——
         舊 snapshot 一樣可以含住我哋期望嘅場次。所以仲要求 `generated_at`
         **新過今次 run 開始時間**。
    """
    deployment = runlog.data.get("cloudflare_deployment") or {}
    receipt = deployment.get("shadow_payload_sha256") if isinstance(deployment, dict) else None
    finished = deployment.get("completed_at") if isinstance(deployment, dict) else None
    floor = min_generated_at if min_generated_at is not None else runlog.data.get("started_at")

    last: dict = {}
    for attempt in range(1, tries + 1):
        dest = WORK_DIR / "verify-live.json"
        if download_live_snapshot(runlog, dest) is None:
            last = {"ok": False, "attempt": attempt, "detail": "public snapshot unavailable"}
            if attempt < tries:
                time.sleep(15)
            continue
        payload = json.loads(dest.read_text(encoding="utf-8"))
        keys = [f"{m.get('date')}|{m.get('venue')}" for m in payload.get("meetings") or []]
        generated = (payload.get("meta") or {}).get("generated_at")
        missing = sorted(set(expect_present) - set(keys))
        lingering = sorted(set(expect_absent) & set(keys))
        stale = not _generation_in_run(floor, finished, generated)
        last = {"attempt": attempt, "generated_at": generated,
                "meetings": keys, "missing": missing, "still_present": lingering,
                "stale": stale, "ok": not missing and not lingering and not stale}
        if last["ok"]:
            try:
                digest = payload_digest(payload)
            except (TypeError, ValueError, OverflowError):
                digest = None
            last["live_payload_sha256"] = digest
            # Require the same payload on the last attempt too. A matching
            # set of venue names alone is not evidence of convergence.
            if not (isinstance(receipt, str) and re.fullmatch(r"[0-9a-f]{64}", receipt)
                    and digest == receipt):
                last.update(ok=False, payload_mismatch=True)
                runlog.retry("verify-live", attempt, "public file does not match the uploaded receipt")
                if attempt < tries:
                    time.sleep(20)
                continue
            runlog.step("verify-live", "ok", **{k: last[k] for k in
                                                ("generated_at", "meetings")})
            return last
        runlog.retry("verify-live", attempt,
                     f"missing={missing} still_present={lingering} stale={stale}")
        if attempt < tries:
            time.sleep(20)
    runlog.step("verify-live", "failed", **last)
    return last or {"ok": False, "detail": "冇讀到 live snapshot"}


def _fill_published_odds(runlog, snapshot, merged):
    """Fill gaps on existing cards without reloading scores or creating decisions."""
    candidates = runlog.data.get("display_odds") or {}
    if not isinstance(candidates, dict) or not candidates:
        return snapshot, merged
    from types import SimpleNamespace
    from Horse_Racing_Dashboard.backend.services.au_market_odds import enrich_au_market_odds
    from odds_quality import NO_PLACE_MAX_RUNNERS

    # The packed format lifts *only* long analysis fields out of each horse.
    # Keeping that blob byte-for-byte prevents a price-only patch from editing
    # analysis or losing the link to its horse. Covered by a real pack/load test.
    data = json.loads(snapshot.read_text(encoding="utf-8"))
    touched = []
    for raw, numbers in candidates.items():
        folder = Path(raw)
        if folder in merged or not folder.is_dir() or (folder / ANALYSIS_PENDING).exists():
            continue
        key = archive_dashboard_key(folder.name)
        card = data.get("races", {}).get(key, {})
        meta = card.get("meeting", {})
        if meta.get("region") != "au" or key != f"{meta.get('date')}|{meta.get('venue')}":
            continue
        meeting = SimpleNamespace(region=SimpleNamespace(value="au"), date=meta["date"],
                                  folder_paths={"Kelvin": folder})
        for row in card.get("races_by_analyst", {}).get("Kelvin", []):
            n = row.get("race_number")
            start = row.get("start_time")
            if (n not in numbers or row.get("abandoned") or type(start) not in (float, int)
                    or not math.isfinite(start) or start <= time.time() or not _race_is_future(folder, n)):
                continue
            horses = row.get("horses") or []
            need_place = len(horses) > NO_PLACE_MAX_RUNNERS
            def missing(h):
                return not h.get("market_win_odds") or (need_place and not h.get("market_place_odds"))
            if not any(map(missing, horses)):
                continue
            try:
                logic = json.loads((folder / f"Race_{n}_Logic.json").read_text(encoding="utf-8"))
                names = {str(i): normalise(h["horse_name"]) for i, h in logic["horses"].items()}
                shown = {str(h["horse_number"]): normalise(h["horse_name"]) for h in horses}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
            if len(shown) != len(horses) or not all(shown.values()) or names != shown:
                continue
            race = SimpleNamespace(race_number=n, horses=[
                SimpleNamespace(horse_number=h["horse_number"]) for h in horses])
            enrich_au_market_odds(meeting, {"Kelvin": [race]})
            consensus = data.get("consensus", {}).get(f"{key}|{n}", {})
            copies = (consensus.get("consensus", {}).get("consensus_horses") or []) + (
                consensus.get("betting_suggestions") or [])
            for h, quote in zip(horses, race.horses):
                win = getattr(quote, "market_win_odds", None)
                place = getattr(quote, "market_place_odds", None)
                at = getattr(quote, "market_odds_captured_at", None)
                if not missing(h) or not win or (need_place and not place) or not at:
                    continue
                fresh = _parse_start_timestamp(at)
                if not fresh or fresh.timestamp() >= start or fresh.timestamp() > time.time():
                    continue
                prices = dict(market_win_odds=win, market_place_odds=place)
                if h.get("market_odds_captured_at"):
                    old = _parse_start_timestamp(h["market_odds_captured_at"])
                    if not old or fresh <= old:
                        continue
                elif any(h.get(k) and h[k] != v for k, v in prices.items()):
                    # One timestamp describes a pair. Don't overwrite an undated
                    # leg, or attach the new timestamp to two different quotes.
                    continue
                h.update(prices, market_odds_captured_at=at)
                for copy in copies:
                    if (copy.get("horse_number") == h["horse_number"]
                            and copy.get("horse_name") == h.get("horse_name")):
                        copy.update(prices)
                if folder not in touched:
                    touched.append(folder)
    if not touched:
        return snapshot, merged
    dest = WORK_DIR / "odds-fill.json"
    dest.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    runlog.step("dashboard-odds-fill", "ok", meetings=[f.name for f in touched])
    return dest, [*merged, *touched]


@serialized_publication
def step_dashboard(runlog: RunLog, meeting_dirs: list[Path],
                   archived_names: list[str], *, skip_deploy: bool = False,
                   recover_unpublished: bool = True,
                   isolate_failures: bool = False,
                   retain_intermediates: bool = True) -> bool:
    """合併 → 驗證 → 發佈 → 核實。回 True = 一切正常（含「冇變唔使發」）。"""
    runlog.step("dashboard", "start", merge=len(meeting_dirs),
                archived=len(archived_names))
    expect_absent = [archive_dashboard_key(name) for name in archived_names]
    if getattr(runlog, "_early_publication", False) is not True:
        step_refund_pick(runlog)

    # `build_snapshot` 會主動補入本機已分析但未發佈嘅場次，所以 gate 一定要食佢
    # 最終實際合併嘅名單。以前 skip-refresh 傳入 []，gate 就檢查 0 個場次並通過，
    # builder 隨後先補入 10 個未發佈場次，變成真正嘅 gate bypass。
    snapshot, expect_absent, merged_meeting_dirs = build_snapshot(
        runlog, meeting_dirs, expect_absent,
        recover_unpublished=recover_unpublished, isolate_failures=isolate_failures,
        retain_intermediates=retain_intermediates)
    if getattr(runlog, "_early_publication", False) is True:
        if not merged_meeting_dirs:
            runlog.error("early-publication", "冇候選場次成功合併，唔發佈")
            return False
        runlog.data["early_merged_meetings"] = [folder.name for folder in merged_meeting_dirs]
    # 欄位級合約仍然喺任何驗證／deploy 之前 —— 建好本機暫存 snapshot 唔會改 live。
    # A price-only display change must pass the same contract but never advance model versions.
    analysis_dirs = merged_meeting_dirs
    snapshot, merged_meeting_dirs = _fill_published_odds(runlog, snapshot, analysis_dirs)
    contract_problems = check_data_contract(runlog, merged_meeting_dirs)
    merged_meeting_dirs = analysis_dirs  # Only analysis merges can advance the shadow index.
    if contract_problems:
        runlog.error("dashboard", f"數據合約有 {len(contract_problems)} 個死欄位 —— 唔發佈")
        return False

    snapshot = shrink_to_fit(runlog, snapshot, date.today())
    if snapshot.stat().st_size >= MAX_UPLOAD_SNAPSHOT_MIB * 1048576:
        runlog.error("dashboard", "snapshot 達到 25 MiB 單檔上限 —— 唔發佈")
        return False
    validation = validate_snapshot(runlog, snapshot, expect_absent)
    if not validation["ok"]:
        runlog.error("dashboard", "驗證唔過 —— 唔發佈")
        return False

    if skip_deploy:
        runlog.step("dashboard", "deploy-skipped-by-flag")
        return True
    if not _ensure_blend_receipts_sealed(runlog, analysis_dirs):
        return False

    # ⚠️ 今次真係改過嘢（新分析／重評分／歸檔）就一定要發佈，唔好行 no-change
    # 捷徑。指紋已經食排名，但「我哋知自己改過」係更硬嘅證據。
    # ⚠️ 要用 expect_absent（已含自動推導出嚟嘅剪走），唔係 archived_names。
    # 一個「只需要剪走」嘅早更 run，archived_names 係空，會走 no-change 捷徑，
    # 於是永遠修復唔到一份髒 snapshot。
    changed_this_run = bool(runlog.data["races_added"] or runlog.data["races_updated"]
                            or archived_names or expect_absent)
    # Idempotency：build 出嚟同 live 一模一樣就唔發佈，免得每晚都出一個新版本。
    live = WORK_DIR / "live-dashboard-data.json"
    if live.exists() and not changed_this_run and not _refund_changed(live):
        try:
            same = snapshot_signature(json.loads(snapshot.read_text(encoding="utf-8"))) \
                == snapshot_signature(json.loads(live.read_text(encoding="utf-8")))
        except ValueError:
            same = False
        if same:
            runlog.data["cloudflare_deployment"] = {
                "ok": True, "skipped": "no-change",
                "production_url": "https://wongchoi-dashboard.pages.dev"}
            runlog.step("dashboard", "deploy-skipped-no-change")
            return True

    result = deploy_dashboard(runlog, snapshot, expect_absent)
    runlog.data["cloudflare_deployment"] = result
    if not result["ok"]:
        runlog.error("dashboard", f"發佈失敗：{result.get('detail')}")
        return False

    payload = json.loads(snapshot.read_text(encoding="utf-8"))
    expect_present = [f"{m['date']}|{m['venue']}" for m in payload.get("meetings") or []]
    verify_started = time.monotonic()
    verified = verify_live(runlog, expect_present, expect_absent,
                           min_generated_at=runlog.data["started_at"])
    if getattr(runlog, "_early_publication", False) is True:
        runlog.step("early-verify-timing", "done", elapsed_s=round(time.monotonic() - verify_started, 3))
    if SHADOW_ONLY and verified.get("ok"):
        try:
            if _shadow_live_matches_deployment(result.get("shadow_payload_sha256")):
                _shadow_publish(runlog, merged_meeting_dirs, payload)
            else:
                _shadow_error(runlog, "publish: live payload does not match deployment")
        except Exception as exc:  # noqa: BLE001
            _shadow_error(runlog, f"publish: {type(exc).__name__}: {exc}")
    runlog.data["cloudflare_deployment"]["verified"] = verified
    runlog.flush()
    return bool(verified.get("ok"))


# 連續幾多個檔寫唔入就收手。環境唔畀寫嘅話，試 248 次同試 8 次結果一樣。
MIRROR_FAIL_STREAK = 8


def mirror_fallback_path(dst: Path) -> Path:
    return dst.with_name(f"{dst.stem}.latest{dst.suffix}")


def mirror_stat(path: Path) -> os.stat_result | None:
    """鏡像目標嘅 stat；「唔准 stat」同「唔存在」一律當「唔知，照 copy」。

    ⚠️ **唔可以用 `Path.exists()`。** pathlib 只吞 ENOENT / ENOTDIR / EBADF /
    ELOOP，**EPERM 會照拋出嚟**。而 launchd 底下 CloudStorage 拒絕嘅正正就係
    stat —— 唔係寫。2026-08-12 至 08-21 每一個 run 都喺「比較新舊」嗰步就爆
    EPERM，當成 copy 失敗，連寫都未試過；所以下面個 `.latest` fallback 由頭到尾
    係死 code（34 個 run log 冇一個有 `fallbacks`）。

    證據唔止「講得通」：份 log 嘅錯誤訊息只帶**一個**路徑。`os.replace` 失敗會印
    `'tmp' -> 'dst'` 兩個路徑，`shutil.copy2` 失敗會印 tmp 檔個名 —— 只有單路徑
    嘅 EPERM 就一定係 stat。
    """
    try:
        return path.stat()
    except OSError:
        return None


def _strip_macl(path: Path) -> bool:
    """除咗 `com.apple.macl`。除到（或者本來就冇）回 True。

    `com.apple.macl` 係 macOS 逐檔嘅 TCC 綁定 —— 記住邊個 app 獲授權掂呢個檔。
    2026-09-05 實測：AU_Racing 鏡像目錄 54 個檔**得 1 個**有呢個 xattr，
    而佢就係唯一一個 mirror replace 失敗（EPERM）嘅檔；同一次 run 其餘 765 個
    檔全部 copy 得。相關性好強，但機制未證實 —— 喺互動 shell（有 Full Disk
    Access）度，即使加返個 macl 都 replace 得，所以真正出事嘅組合似係
    macl + Drive FileProvider + launchd 冇對應授權，而嗰個 context 複製唔到。

    因為未證實，呢度只係喺 EPERM **之後**試多一次，唔會無端端剝 xattr。
    `os.removexattr` 喺 macOS 嘅 Python 唔存在，所以要行 `/usr/bin/xattr`。
    """
    try:
        result = subprocess.run(
            ["/usr/bin/xattr", "-d", "com.apple.macl", str(path)],
            capture_output=True, encoding="utf-8", errors="replace", timeout=20,
        )
    except (subprocess.SubprocessError, OSError):
        return False
    # 本來就冇嗰個 xattr 都當成功 —— 我哋要嘅係「而家冇」。
    return result.returncode == 0 or "No such xattr" in (result.stderr or "")


def _replace_with_retries(tmp: Path, dst: Path) -> bool:
    """`os.replace(tmp, dst)`，EPERM 就除咗 `com.apple.macl` 再試一次。

    成功回 True；仲係唔得就回 False，畀 caller 行原本嘅 `.latest` fallback。

    ⚠️ **唔准 unlink `dst` 再試。** 睇落好吸引（換個新 inode），但如果 unlink
    成功而之後 replace 仍然失敗，就變成「舊鏡像冇咗、新嘅又寫唔入」—— 比
    留住一份過期 copy 更差。`test_unreplaceable_placeholder_uses_deterministic_latest_sibling`
    就係釘住呢一點：replace 被拒時 `dst` 要原封不動。
    """
    try:
        os.replace(tmp, dst)
        return True
    except PermissionError:
        pass
    if not _strip_macl(dst):
        return False
    try:
        os.replace(tmp, dst)
        return True
    except PermissionError:
        return False


def atomic_copy2(src: Path, dst: Path) -> Path:
    """Copy through a sibling temp file so FileProvider placeholders are replaced.

    Google Drive can expose an existing file as a read-only/dataless placeholder:
    opening that inode for overwrite fails, while creating and renaming a sibling
    file is allowed.  A sibling also keeps `os.replace` atomic on the same volume.

    `_replace_with_retries` 之後仲係唔得，就落 `.latest` fallback；連 `.latest`
    本身都寫唔到就大聲失敗，唔好砌一條冇人讀嘅 `.latest.latest` 鏈。
    """
    tmp = dst.with_name(f".{dst.name}.wongchoi-tmp-{os.getpid()}")
    try:
        shutil.copy2(src, tmp)
        if _replace_with_retries(tmp, dst):
            return dst
        # A stale Google Drive FileProvider inode can deny overwrite, rename AND
        # unlink even though siblings are writable.  Keep the current mirror
        # under a deterministic `.latest` name; consumers resolve the freshest of
        # canonical/latest via wongchoi_paths.
        if dst.stem.endswith(".latest"):
            raise PermissionError(
                errno.EPERM,
                f"mirror replace 唔到（已試過除 com.apple.macl 同 unlink）：{dst}",
            )
        fallback = mirror_fallback_path(dst)
        fallback_tmp = fallback.with_name(
            f".{fallback.name}.wongchoi-tmp-{os.getpid()}")
        try:
            shutil.copy2(src, fallback_tmp)
            if not _replace_with_retries(fallback_tmp, fallback):
                raise PermissionError(
                    errno.EPERM, f"mirror fallback 都寫唔到：{fallback}")
            return fallback
        finally:
            try:
                fallback_tmp.unlink()
            except FileNotFoundError:
                pass
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def step_mirror_reports(runlog: RunLog, meeting_dirs: list[Path]) -> None:
    """把今次動過嘅場次夾鏡像返 Google Drive（`WONGCHOI_AU_MIRROR_ROOT`）。

    AU_RACING 由 2026-08-05 起住本機硬碟，Drive 唔再係 source of truth。冇呢一步
    Drive 就會靜靜咁停留喺搬走嗰日，而 Kelvin 同 Windows 機都仲會去嗰邊睇。

    launchd 底下 CloudStorage 嘅權限係一半一半，但**唔好假設邊半得**：舊註釋寫住
    「`stat()` 同寫入 OK、`iterdir()` 唔 OK」，2026-08-21 查證係反過嚟 —— 拒絕嘅
    係 stat。所以每個 stat 都要當「可能問唔到」處理（睇 `mirror_stat`），唔可以
    當「問唔到 = 冇呢個檔」，更加唔可以當「問唔到 = copy 失敗」。

    ⚠️ 仍然係 best-effort：探測用「真試寫一次」，唔可以用 `.is_dir()`（stat 會
    成功，騙人）。寫唔入就 warn 一句照過 —— 分析同發佈已經做完，唔可以因為鏡像
    失敗而拖垮成個 run。
    """
    if AU_RACING_MIRROR is None:
        runlog.step("mirror", "not-configured")
        return

    probe = AU_RACING_MIRROR / ".au_mirror_write_probe"
    try:
        # `mkdir(exist_ok=True)` 唔算探測結果：pathlib 見到 EEXIST 之後會叫
        # `is_dir()`，即係一個 stat —— 而 stat 正正就係 launchd 底下會俾拒絕嘅
        # 嗰樣。用佢做判斷就會把「stat 唔到」誤報成「寫唔入」。真憑實據只有下面
        # 嗰個真實寫入。
        with contextlib.suppress(OSError):
            AU_RACING_MIRROR.mkdir(parents=True, exist_ok=True)
        probe.write_text(stamp(), encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        runlog.warn(f"鏡像寫唔入 {AU_RACING_MIRROR}（{type(exc).__name__}: {exc}）"
                    f"—— Drive 邊會停留喺舊版本。分析同發佈唔受影響。")
        runlog.step("mirror", "skipped-unwritable", reason=type(exc).__name__)
        return

    # ⚠️ 寫探測喺**根目錄**成功唔代表寫得入**子目錄**。2026-08-09 launchd 實測：
    # 探測過關，跟住 248 個檔全部失敗，而同一段 code 由 Terminal 跑就 242 個全部
    # 成功 —— 即係 launchd 嘅 CloudStorage 權限比探測到嘅窄。舊寫法 `except
    # OSError: failed += 1` 把真原因吞咗，所以份 log 淨係識講「248 個失敗」，
    # 睇極都唔知點解。而家：記低第一個真錯誤，而且連續失敗到一定數量就收手 ——
    # 環境唔畀寫嘅話，試 248 次同試 8 次結果一樣，但後者唔會嘈足一版。
    copied = failed = 0
    fallbacks: list[str] = []
    first_error: str | None = None
    streak = 0
    for src in [AU_RACING / n for n in MIRRORED_ROOT_FILES] + list(meeting_dirs):
        if streak >= MIRROR_FAIL_STREAK:
            break
        for item in ([src] if src.is_file() else sorted(src.rglob("*"))):
            if streak >= MIRROR_FAIL_STREAK:
                break
            if not item.is_file() or item.name == ".DS_Store":
                continue
            canonical_dst = AU_RACING_MIRROR / item.relative_to(AU_RACING)
            fallback_dst = mirror_fallback_path(canonical_dst)
            # Once a FileProvider placeholder has forced the fallback, compare
            # and update that path on later runs instead of retrying the known-
            # unwritable inode forever.
            fallback_st = mirror_stat(fallback_dst)
            use_fallback = fallback_st is not None
            dst = fallback_dst if use_fallback else canonical_dst
            try:
                st = item.stat()
            except OSError as exc:
                # 本機正本讀唔到 —— 唔係鏡像問題，但一樣要見得到。
                failed += 1
                streak += 1
                if first_error is None:
                    first_error = f"source {type(exc).__name__}: {exc}"
                continue
            dst_st = fallback_st if use_fallback else mirror_stat(dst)
            if (dst_st is not None and dst_st.st_size == st.st_size
                    and int(dst_st.st_mtime) >= int(st.st_mtime)):
                continue
            try:
                # 目錄可能已經存在但唔准 stat／唔准 mkdir。mkdir 失敗唔算數 ——
                # 照試 copy，真係唔得都會喺下面報，而錯誤會指住個檔，唔會指住個
                # 目錄（睇錯路徑就係之前追唔到真兇嘅原因）。
                with contextlib.suppress(OSError):
                    dst.parent.mkdir(parents=True, exist_ok=True)
                actual_dst = atomic_copy2(item, dst)
                if actual_dst != canonical_dst:
                    fallbacks.append(str(actual_dst.relative_to(AU_RACING_MIRROR)))
                copied += 1
                streak = 0
            except OSError as exc:
                failed += 1
                streak += 1
                if first_error is None:
                    first_error = f"{type(exc).__name__}: {exc}"

    gave_up = streak >= MIRROR_FAIL_STREAK
    runlog.step("mirror", "ok" if not failed else "partial",
                copied=copied, failed=failed, gave_up=gave_up or None,
                first_error=first_error, fallbacks=fallbacks or None,
                root=str(AU_RACING_MIRROR))
    if failed:
        runlog.warn(
            f"鏡像寫唔入（{failed} 個檔"
            + (f"，連續失敗 {MIRROR_FAIL_STREAK} 次所以收手" if gave_up else "")
            + f"）：{first_error} —— Drive 邊會停留喺舊版本，"
            f"本機正本同 Cloudflare 發佈唔受影響")


def archive_dashboard_key(folder_name: str) -> str:
    """`2026-08-01 Rosehill Gardens Race 1-10` → `2026-08-01|Rosehill Gardens`."""
    day = folder_name[:10]
    venue = re.sub(r"\s+Race\s+[\d\-]+$", "", folder_name[11:]).strip()
    return f"{day}|{venue}"


# ── mode 編排 ───────────────────────────────────────────────────────────────
#: 重試會解決嘅狀態 → run 報 partial（exit 75），下一次排程接住做。
RETRYABLE_STATUSES = {"pending_extraction", "refresh_deferred", "temporary_failure",
                      "reflection_failed", "analysed_partial", "awaiting_source"}
#: 要人手睇嘅狀態 → run 唔算失敗，但要喺 log 打出嚟，唔可以靜靜過。
ATTENTION_STATUSES = {"pending_results", "partial_results", "archive_blocked_corpus",
                      "archive_conflict", "no_local_folder", "failed",
                      "source_never_listed"}


def finish_run(runlog: RunLog, dashboard_ok: bool, hard_temporary: bool, *, on_success=None) -> int:
    """由實際結果推 run 狀態，唔好一律報 ok。

    ⚠️ 一個「乜都覆核唔到」嘅早更 run 之前會報 `ok`，因為冇 exception 傳出嚟。
    咁樣睇 `last exit code` 就永遠見唔到問題。
    """
    seen = {m.get("status") for m in runlog.data["meetings_processed"]}
    retryable = sorted(seen & RETRYABLE_STATUSES)
    attention = sorted(seen & ATTENTION_STATUSES)
    if attention:
        runlog.step("outcome", "needs-attention", statuses=attention)
    if not dashboard_ok:
        close_browser(runlog)
        runlog.finish("failed")
        return EXIT_FAILED
    latest_odds = {}
    ever_priced = set()   # 今次 run 任何一步影到過價（partial／ok）嘅場地
    for step in runlog.data.get("steps", []):
        if step.get("step") == "odds-snapshot":
            latest_odds[step.get("meeting")] = step.get("status")
            if step.get("status") in {"partial", "ok"}:
                ever_priced.add(step.get("meeting"))
    missing_odds = sorted(str(name) for name, status in latest_odds.items()
                          if status in {"missing", "partial"}
                          # 未開盤豁免只限今次 run 由頭到尾一場價都影唔到；曾經有部分價 = 已開盤，
                          # 照報（Sol 12-03 r1／r2：後一步嘅 missing 唔可以蓋過前一步嘅 partial）
                          and not (status == "missing" and name not in ever_priced
                                   and odds_not_open_for_meeting(runlog, str(name))))
    display_issues = (runlog.data.get("dashboard_validation") or {}).get("quality_issues") or []
    if missing_odds or display_issues:
        runlog.step("outcome", "odds-degraded", meetings=missing_odds,
                    display_issues=display_issues)
    if (hard_temporary or retryable or missing_odds or display_issues
            or runlog.data.get("publication_rejected")):
        # 明寫 partial 嘅全部原因（self-repair／job_freshness 只豁免「淨係 odds」嘅 run；2026-11-30 Sol 覆核）
        reasons = [name for name, on in (
            ("hard_temporary", hard_temporary), ("retryable", bool(retryable)),
            ("odds_missing", bool(missing_odds)), ("display_issues", bool(display_issues)),
            ("publication_rejected", bool(runlog.data.get("publication_rejected")))) if on]
        runlog.step("outcome", "partial", retryable=retryable or None,
                    reasons=reasons, detail="下一次排程會接住做")
        close_browser(runlog)
        runlog.finish("partial")
        return EXIT_TEMPORARY
    if on_success is not None:
        try:  # 主工作已經做完：收尾附加工作出錯只可以警告，唔可以將成功嘅 run 變失敗
            on_success()
        except Exception as exc:  # noqa: BLE001
            runlog.warn(f"完成後附加工作失敗，唔影響今班結果（{type(exc).__name__}: {exc}）")
    close_browser(runlog)
    runlog.finish("ok")
    return EXIT_OK


def _push_status(sent: list[str]) -> str:
    if (os.environ.get("WC_TELEGRAM_DISABLE", "").strip().lower() in {"1", "true", "yes"}
            and sent == ["telegram: skipped (disabled)"]):
        return "skipped"
    if any(not result.endswith(": ok") for result in sent if result != "telegram: skipped (disabled)"):
        return "failed"
    return "ok" if sent else "no-outlet"


def push_reflection(runlog: RunLog) -> None:
    """今次 run 有覆盤過嘅賽日，推一段逐個馬場嘅表現去手機。

    ⚠️ 只喺**今次真係歸檔過嘢**先推。唔係嘅話每晚都會重推同一份舊摘要，跟住你
    就會開始無視啲通知 —— 而下一次真出事嗰陣就係嗰個習慣害死你。

    賽日由歸檔到嘅 folder 名推導，唔用 `review_day`：補漏覆盤可以一次過執返幾日
    前嘅場次，嗰陣 review_day 唔等於嗰批場次嘅賽日。

    ⚠️ 呢度一定要讀 `runlog.data["races_archived"]`，**唔可以**用
    `step_review_archive` 個回傳值。嗰個 list 係服務 dashboard 嘅：佢要包埋
    `already_archived`（早就喺 `Archive/` 但仲掛喺板上嘅場次），先計得出
    `expect_absent` 去剪走佢哋。用同一個 list 嚟決定推唔推通知，上面條「只喺今次
    真係歸檔過嘢先推」嘅規矩就直接失效。

    2026-09-07 22:07 起發佈斷咗成兩日，dashboard 凍結喺 09-07。09-07 三個場次
    早就歸檔咗，但因為佢哋仲掛喺凍結咗嘅板上，每個 run（22:00、02:30、09:15、
    10:00…）都會再撞到佢哋、classify 做 `already_archived`、再推一次同一份
    09-07 覆盤 —— run log 入面 `races_archived: []` 而回傳 list 有 3 個，正正就係
    呢個分歧。而真正未覆盤嘅 09-08 反而係靠 `unreviewed_local_meetings` 執返嚟，
    一次都冇重推。
    """
    if not getattr(runlog, "notify_enabled", True):
        return
    archived = [str(entry.get("meeting") or "")
                for entry in runlog.data.get("races_archived") or []]
    days = sorted({name[:10] for name in archived if re.match(r"^\d{4}-\d{2}-\d{2}", name)})
    if not days:
        return
    try:
        sys.path.insert(0, str(HERE))
        import au_notify
        import au_reflect_notify
    except Exception as exc:  # noqa: BLE001
        log(f"[reflect-push] import 失敗（{type(exc).__name__}: {exc}）")
        return
    for day in days:
        try:
            text = au_reflect_notify.build(day)
            if not text:
                continue
            # 覆盤係內容 —— 額外收件人收得到。
            sent = au_notify.push(text, audience="content")
            runlog.step("reflect-push", _push_status(sent), day=day,
                        detail="; ".join(sent) or None)
            push_betting(runlog, day, "settle")
        except Exception as exc:  # noqa: BLE001
            # 推送失敗唔可以令 run 失敗 —— 覆盤已經做完，呢個只係報告。
            runlog.step("reflect-push", "failed", day=day,
                        detail=f"{type(exc).__name__}: {exc}")


def _seal_morning_day(day: str, args) -> bool:
    """只准真正賽日嘅正式早更封存。"""
    return (not args.skip_deploy and (not getattr(args, "today", None)
            or getattr(args, "scheduled_date", False) is True) and day == local_today().isoformat())


def push_betting(runlog: RunLog, day: str, mode: str, *, seal: bool = False,
                 reuse_only: bool = False) -> None:
    """落注相關嘅三條訊息。`mode` = list / update / settle。

    `seal=True` 只由早更正式出單傳入（AU-2）：逐場次第一次出單就封存注單，同日再出照封存版；
    `--no-notify`／預覽唔會行到呢度，所以唔會封。封存出錯會 warn，該場唔出單。
    `update` 冇 `seal` = 唔係當日正式早更，唔發（I398）。

    ⚠️ 實測 7 日 487 注：贏注 ≥2 ROI −23.3%、位注 ≥1.5 −12.1%，最好嗰個變體
    （位注 ≥1.5 剔走飛起 >25%）都係 −8.3%。差距係抽水。所以每條訊息都會帶住
    「實測 ROI 為負」呢句 —— 唔可以出一張落注單而唔講量到嘅結果。
    """
    if not getattr(runlog, "notify_enabled", True):
        return
    try:
        sys.path.insert(0, str(HERE))
        import au_betting
        import au_notify

        if mode == "settle":
            push_roi_board(runlog, day)
            return
        excluded = (
            _failed_meeting_names(runlog) | set(runlog.data.get("unplanned_excluded_meetings") or ())
            if mode in ("list", "update") else set()
        )
        problems: list[str] = []
        included: list[str] = []
        if mode == "update" and not seal:
            # I398：非當日正式早更（--today 重播、--skip-deploy…）冇封存，唔准當正式注單發出去
            runlog.step("betting-push", "skipped", mode=mode, day=day,
                        detail="唔係當日正式早更，冇封存，唔發注單")
            return
        if mode == "list" and excluded:
            text = au_betting.bet_list(day, "first", exclude_meetings=excluded)
        elif mode == "update":
            if excluded:
                runlog.warn(f"AU 注單未包括覆核失敗場次：{', '.join(sorted(excluded))}")
            text = au_betting.bet_list(day, "last", seal=True, problems=problems, included_meetings=included,
                                       **({"exclude_meetings": excluded} if excluded else {}),
                                       **({"reuse_only": True} if reuse_only else {}))
        else:
            text = {"list": lambda d: au_betting.bet_list(d, "first")}[mode](day)
        for problem in problems:
            runlog.warn(f"AU 注單封存：{problem}")
        if problems and mode == "update":
            runlog.step("betting-seal", "failed", day=day, problems=problems)
        if not text:
            return
        # 落注單同觀察名單係內容 —— heison 一齊收。
        sent = au_notify.push(text, audience="content")
        runlog.step("betting-push", _push_status(sent), mode=mode, day=day, detail="; ".join(sent) or None,
                    **({"meetings": included} if mode == "update" else {}))
    except Exception as exc:  # noqa: BLE001
        runlog.step("betting-push", "failed", mode=mode,
                    detail=f"{type(exc).__name__}: {exc}")


def push_roi_board(runlog: RunLog, day: str) -> None:
    """結算 → 寫入統一 ROI ledger → 發統一 ROI 板（Kelvin + Heison）。

    2026-11-05 Kelvin：所有旺財嘅 ROI 用同一個格式（注數、中、ROI、ROI%，
    最近一日 + 累計），任何一個結算完都發成塊板。舊嘅「📊 落注結算」逐馬場明細
    唔再推，`au_betting.py settle <日期>` 仲印得到。
    """
    try:
        import au_betting
        import wongchoi_roi

        entry = au_betting.record_roi(day)
        pending = entry.get("pending") or {}
        if pending:   # 未結算嗰注冇寫入 ROI（唔當 0），要見到
            items = [f"{d} {m[11:]} {f'R{r} ' if r else ''}{h}：{w}"
                     for d, rows in sorted(pending.items()) for m, r, h, w in rows]
            runlog.warn(f"AU ROI：{len(pending)} 日 {len(items)} 項未結算問題，未完成部分未寫入 ROI，下次再試："
                        + "；".join(items[:6]) + ("…" if len(items) > 6 else ""))
        latest = entry.get("latest") or {}
        if not latest.get("bets") or (day in pending and not entry.get("target_written", False)):
            runlog.step("roi-board", "skipped", day=day,
                        detail="當日有注未結算" if day in pending else "當日冇已結算注")
            return
        result = wongchoi_roi.publish("au")
        runlog.step("roi-board", "ok" if result.get("ok") else "failed", day=day,
                    detail=str(result.get("status")))
    except Exception as exc:  # noqa: BLE001 —— 報告唔可以令 run 失敗
        runlog.step("roi-board", "failed", day=day,
                    detail=f"{type(exc).__name__}: {exc}")


def push_run_summary(runlog: RunLog, mode: str) -> None:
    if not getattr(runlog, "notify_enabled", True):
        return
    """推一條人真係想睇嘅摘要。⚠️ 冇嘢好講就唔發 —— 「一切照舊」係雜訊，
    而雜訊嘅代價係下次真出事嗰條會俾人一齊略過。發佈嘅結果要喺呢個時候先讀得到，
    所以叫喺 step_dashboard 之後。"""
    try:
        sys.path.insert(0, str(HERE))
        import au_notify
        import au_run_summary

        text = (au_run_summary.morning if mode == "morning"
                else au_run_summary.evening_content)(runlog.data)
        if not text:
            return
        # ⚠️ 兩條都係**賽事內容**（退出馬、場地、排名、新分析上咗線冇），所以額外
        # 收件人收得到。運維訊息（診斷、體檢、自動補救）維持 primary —— 嗰啲有
        # 檔案路徑、commit、log 節錄，畀第三者係雜訊亦唔應該外傳。
        sent = au_notify.push(text, audience="content")
        runlog.step("run-summary", _push_status(sent), mode=mode,
                    detail="; ".join(sent) or None)
    except Exception as exc:  # noqa: BLE001
        runlog.step("run-summary", "failed", detail=f"{type(exc).__name__}: {exc}")


def step_exotic_settlement(runlog: RunLog, review_day: date) -> None:
    """Optional paper settlement cannot stop other evening steps."""
    try:
        import au_exotic_settlement
        status = au_exotic_settlement.update(AU_RACING, ARCHIVE_ROOT, WORK_DIR, review_day)
        runlog.step("exotic-settlement", "ok", bets=status['races_collected'])
    except Exception as exc:  # noqa: BLE001
        runlog.step("exotic-settlement", "failed", detail=f"{type(exc).__name__}: {exc}")


def _can_share_refreshed_card(runlog, *, dashboard_ok, evidence_ok, skip_deploy) -> bool:
    """Do not distribute unverified pre-race picks. Settlement is independent.

    The generator uses Sydney wall time without an offset on this deployment.
    A missing or ambiguous timestamp is insufficient for messaging even if
    the deployment returned zero. Never consult research shadow records.
    """
    if (dashboard_ok is not True or evidence_ok is not True or skip_deploy
            or runlog.data.get('publication_rejected')):
        return False
    deployment = runlog.data.get('cloudflare_deployment')
    if not isinstance(deployment, dict) or deployment.get('ok') is not True or deployment.get('skipped'):
        return False
    verified = deployment.get('verified')
    if (not isinstance(verified, dict) or verified.get('ok') is not True
            or verified.get('missing') or verified.get('still_present') or verified.get('stale')):
        return False
    # This is the canonical full JSON hash emitted by deploy.sh, not a research
    # verdict. Equal timestamps or an overlapping deployment are insufficient.
    receipt = deployment.get('shadow_payload_sha256')
    if (not isinstance(receipt, str) or not re.fullmatch(r'[0-9a-f]{64}', receipt)
            or verified.get('live_payload_sha256') != receipt):
        return False
    return _generation_in_run(runlog.data.get('started_at'), deployment.get('completed_at'),
                              verified.get('generated_at'))


def _generation_in_run(started_at, completed_at, timestamp):
    """Require the same Sydney time evidence for delivery and content."""
    try:
        started = datetime.fromisoformat(started_at)
        finished = datetime.fromisoformat(completed_at)
        if (started.utcoffset() is None or finished.utcoffset() is None
                or not isinstance(timestamp, str)
                or not re.fullmatch(r'\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)?', timestamp)):
            return False
        seen = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
        if seen.utcoffset() is None:
            local = seen.replace(tzinfo=ZoneInfo(TIMEZONE))
            if local.utcoffset() != local.replace(fold=1).utcoffset():
                return False
            seen = local
        return started.timestamp() <= seen.timestamp() <= finished.timestamp()
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        return False


def _card_delivery(runlog, folders, *, dashboard_ok, evidence_ok, skip_deploy):
    """Return (can notify, run delivery ok). A skipped card is not a verified card."""
    share = _can_share_refreshed_card(
        runlog, dashboard_ok=dashboard_ok, evidence_ok=evidence_ok, skip_deploy=skip_deploy)
    if share or skip_deploy or not folders:
        return share, dashboard_ok
    deployment = runlog.data.get('cloudflare_deployment')
    if (dashboard_ok is True and evidence_ok is True and not runlog.data.get('publication_rejected')
            and isinstance(deployment, dict) and deployment.get('ok') is True
            and deployment.get('skipped') == 'no-change'):
        runlog.step("card-content", "unchanged")
        return False, True
    runlog.step("card-content", "held", detail="no verified current publication")
    runlog.error("card-content", "未核實今次賽卡發佈同網頁版本一致，已暫停發送賽卡。")
    return False, False


def _parse_iso_aware(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(TIMEZONE) if ZoneInfo is not None else datetime.now().astimezone().tzinfo)
    return dt


def is_killed_run(run: dict) -> bool:
    """判斷一個 evening／evening-analyse run log 係咪中途被殺（有 start 冇 finish 或 SIGTERM）。"""
    if not isinstance(run, dict) or run.get("mode") not in EVENING_MODES:
        return False
    if run.get("interrupted_signal") == "SIGTERM":
        return True
    if run.get("status") == "interrupted":
        return True
    return bool(run.get("status") == "running" and run.get("started_at") and not run.get("completed_at"))


def _still_waiting_for_network(run: dict) -> bool:
    """`waiting-*.json`（等網期間嘅記錄）嘅等候程序仲生存，即係未死，唔好補跑。

    睇埋指令內容：重開機之後 pid 會俾其他程序用返。查唔到就當仲等緊，寧願遲補都唔好撞班。
    """
    pid = run.get("waiting_pid")
    if not isinstance(pid, int):
        return False
    try:
        done = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "command="],
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return True
    return "network_readiness" in done.stdout


def _au_morning_schedule_time() -> tuple[int, int]:
    """讀 AU morning 排程時間（單一標準：`control_plane.FIXED_MODE_SLOTS`；後備 10:00）。"""
    try:
        from control_plane import Domain, FIXED_MODE_SLOTS  # noqa: PLC0415
        raw = FIXED_MODE_SLOTS[(Domain.AU, "morning")]
        hour, minute = raw.split(":", 1)
        return int(hour), int(minute)
    except Exception:  # noqa: BLE001
        return 10, 0


def in_evening_recovery_window(
    mode: str,
    started_at: str | None,
    now: datetime,
    *,
    review_day: str | None = None,
) -> bool:
    """被殺嘅 run 而家係咪仍喺當晚可補窗口內（Australia/Sydney）。

    - `evening-analyse`：當日 22:15 前（之後 22:30 `evening` 會完整重新分析）。
    - `evening`：當晚到翌日 02:00 前，**而且**唔可以喺 AU `morning` 排程前 60 分鐘內開。
      （若跨過午夜先開跑，例如 00:10 被殺，02:00 上限鎖喺同一個朝早，唔可以推遲到再下一日。）
    """
    start = _parse_iso_aware(started_at)
    if start is None or mode not in EVENING_MODES:
        return False
    tz = ZoneInfo(TIMEZONE) if ZoneInfo is not None else now.astimezone().tzinfo
    syd_now = now.astimezone(tz)
    syd_start = start.astimezone(tz)
    if syd_now < syd_start:
        return False
    rev_date: date | None = None
    if review_day and isinstance(review_day, str):
        try:
            rev_date = date.fromisoformat(review_day)
        except ValueError:
            rev_date = None
    if mode == "evening-analyse":
        base_day = min(syd_start.date(), rev_date) if rev_date is not None else syd_start.date()
        cutoff = datetime(base_day.year, base_day.month, base_day.day, 22, 15, tzinfo=tz)
        return syd_now < cutoff
    # `evening`: if started after midnight (hour < 12), the 02:00 cutoff is that same morning.
    cutoff_day = syd_start.date() if syd_start.hour < 12 else (syd_start.date() + timedelta(days=1))
    if rev_date is not None:
        cutoff_day = min(cutoff_day, rev_date + timedelta(days=1))
    cutoff = datetime(cutoff_day.year, cutoff_day.month, cutoff_day.day, 2, 0, tzinfo=tz)
    if syd_now >= cutoff:
        return False
    m_hour, m_min = _au_morning_schedule_time()
    for offset in (0, 1):
        m_day = syd_now.date() + timedelta(days=offset)
        morning_at = datetime(m_day.year, m_day.month, m_day.day, m_hour, m_min, tzinfo=tz)
        if morning_at - timedelta(minutes=60) <= syd_now < morning_at:
            return False
    return True


_RUNLOG_TS_RE = re.compile(r"^run-[a-z-]+-(\d{8}T\d{6})\.json$")


def _runlog_filename_dt(path: Path) -> datetime | None:
    match = _RUNLOG_TS_RE.match(path.name)
    if not match:
        return None
    tz = ZoneInfo(TIMEZONE) if ZoneInfo is not None else datetime.now().astimezone().tzinfo
    try:
        return datetime.strptime(match.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=tz)
    except ValueError:
        return None


def _runlog_started_after(path: Path, data: dict, cutoff: datetime) -> bool:
    """若 runlog 開始時間或檔名時間晚於判斷時間 `cutoff`，唔可以當死。"""
    started = _parse_iso_aware(data.get("started_at")) if isinstance(data, dict) else None
    if started is not None and started > cutoff.astimezone(started.tzinfo):
        return True
    fname_dt = _runlog_filename_dt(path)
    if fname_dt is not None and fname_dt > cutoff.astimezone(fname_dt.tzinfo):
        return True
    return False


# 被殺 run 只報最近兩日：冇上限嘅話，log 入面幾個月前嘅舊紀錄會每次體檢／開機逐單報
# （2026-12-22 安裝 boot-recovery 即刻報咗 10-22 嗰單）。補跑窗口遠短過呢個數，唔受影響。
KILLED_RUN_MAX_AGE_HOURS = 48


def find_killed_evening_run(
    now: datetime,
    *,
    log_dir: Path | None = None,
    attempted: set[str] | None = None,
) -> tuple[Path, dict] | None:
    """搵最近一個未被後續成功 run 取代、而且未處理過嘅被殺 evening／evening-analyse run。"""
    base = Path(log_dir) if log_dir is not None else LOG_DIR
    if not base.is_dir():
        return None
    seen = attempted or set()
    entries: list[tuple[float, str, Path, dict]] = []
    # `run-evening-*.json` 同時會 match 到 `run-evening-analyse-*.json`，用 seen_paths 去重。
    seen_paths: set[Path] = set()
    # `waiting-*`：等網期間被殺，未去到寫 run log（I253）。
    for path in (*base.glob("run-evening-*.json"), *base.glob("waiting-evening*.json")):
        if path in seen_paths:
            continue
        seen_paths.add(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            mtime = path.stat().st_mtime
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("mode") not in EVENING_MODES:
            continue
        started = _parse_iso_aware(data.get("started_at"))
        sort_ts = started.timestamp() if started is not None else mtime
        entries.append((sort_ts, path.name, path, data))
    entries.sort(key=lambda item: (item[0], item[1]), reverse=True)
    oldest = now.timestamp() - KILLED_RUN_MAX_AGE_HOURS * 3600
    ok_evening_days: set[str] = set()
    ok_analyse_days: set[str] = set()
    newer_seen: set[tuple[str, str]] = set()
    for _ts, name, path, data in entries:
        mode = str(data.get("mode") or "")
        day = str(data.get("review_day") or "")
        status = str(data.get("status") or "")
        if status == "ok":
            if mode == "evening":
                ok_evening_days.add(day)
            elif mode == "evening-analyse":
                ok_analyse_days.add(day)
            continue
        if not is_killed_run(data):
            continue
        # 太舊嘅被殺紀錄唔再處理；entries 由新到舊排，之後嘅只會更舊。
        if _ts < oldest:
            break
        # 同一晚同一班已經有更新嘅記錄（仲等緊、處理過、人手再開）：舊死記錄唔再補（I254）。
        if day and (mode, day) in newer_seen:
            continue
        if day:
            newer_seen.add((mode, day))
        # 放鎖後先開跑嘅新 run 唔可以當成被殺。
        if _runlog_started_after(path, data, now):
            continue
        if day and (day in ok_evening_days or (mode == "evening-analyse" and day in ok_analyse_days)):
            continue
        if name in seen or _still_waiting_for_network(data):
            continue
        return path, data
    return None


def classify_killed_evening_recovery(
    now: datetime,
    *,
    log_dir: Path | None = None,
    attempted: set[str] | None = None,
) -> dict | None:
    """回傳補跑判斷：window 內 `action='rerun'`，過窗口 `action='alert'`。"""
    found = find_killed_evening_run(now, log_dir=log_dir, attempted=attempted)
    if found is None:
        return None
    path, data = found
    mode = str(data["mode"])
    started_at = data.get("started_at")
    reason = (
        "sigterm"
        if data.get("interrupted_signal") == "SIGTERM" or data.get("status") == "interrupted"
        else "no_finish"
    )
    action = (
        "rerun"
        if in_evening_recovery_window(mode, started_at, now, review_day=data.get("review_day"))
        else "alert"
    )
    return {
        "path": path,
        "run": data,
        "mode": mode,
        "review_day": data.get("review_day"),
        "started_at": started_at,
        "reason": reason,
        "action": action,
    }


def _mark_existing_pending_on_failure(target: str, venue: str, reason: str) -> None:
    """完整重跑失敗時，替已存在嘅非歸檔場次寫入 `.analysis_pending`，唔准舊卡出單或上板。"""
    existing = find_meeting_dir(target, venue)
    if existing is None or not existing.is_dir():
        return
    try:
        if ARCHIVE_ROOT.resolve() in existing.resolve().parents:
            return
    except OSError:
        return
    try:
        (existing / ANALYSIS_PENDING).write_text(f"{reason}\n", encoding="utf-8")
    except OSError:
        pass


def _quarantine_unplanned_meetings(runlog: RunLog, target: str, planned: list[dict]) -> list[str]:
    """22:30 完整分析時，19:00 留低但今次 plan 冇嘅同日場次（例如取消咗）標 `.analysis_pending`，唔准上板或出單。"""
    planned_keys = {(target, _venue_key(p["venue"])) for p in planned if p.get("venue")}
    try:
        arch_resolved = ARCHIVE_ROOT.resolve()
    except OSError:
        arch_resolved = None
    quarantined: list[str] = []
    for folder in live_meeting_dirs():
        ident = _meeting_identity(folder.name)
        if ident is None or ident[0] != target or ident in planned_keys:
            continue
        if arch_resolved is not None:
            try:
                if arch_resolved in folder.resolve().parents:
                    continue
            except OSError:
                continue
        try:
            (folder / ANALYSIS_PENDING).write_text(
                f"Not in {target} live plan (stale/cancelled before run); excluded from dashboard and betting.\n",
                encoding="utf-8",
            )
        except OSError as exc:
            runlog.warn(f"{folder.name}: 無法標記 {ANALYSIS_PENDING}（{type(exc).__name__}: {exc}）")
        quarantined.append(folder.name)
    if quarantined:
        existing = runlog.data.setdefault("unplanned_excluded_meetings", [])
        for name in quarantined:
            if name not in existing:
                existing.append(name)
        runlog.step("unplanned-quarantine", "ok", race_day=target, meetings=quarantined)
    return quarantined


def _meeting_identity(name: str) -> tuple[str, str] | None:
    """正規化場次名稱（支援 `YYYY-MM-DD Venue` 同 `YYYY-MM-DD Venue Race 1-N`）。"""
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) (.+?)(?: Race 1-\d+)?", str(name or "").strip())
    if not match:
        return None
    return match.group(1), _venue_key(match.group(2))


_BAD_MEETING_STATUSES = frozenset({
    "failed",
    "pending_extraction",
    "analysed_partial",
    "awaiting_source",
    "refresh_deferred",
})


def _failed_meeting_keys(runlog: RunLog) -> set[tuple[str, str]]:
    """按場次最新狀態找出今次 run 失敗／未完成嘅場次 identity。"""
    latest: dict[tuple[str, str], str] = {}
    for entry in (runlog.data.get("meetings_processed") or []):
        if not isinstance(entry, dict) or not entry.get("meeting"):
            continue
        ident = _meeting_identity(str(entry["meeting"]))
        if ident is None:
            continue
        status = str(entry.get("status") or "")
        if status == "skipped_already_analysed":
            continue
        complete_unchanged = status == "unchanged" and entry.get("refresh_complete") is True
        if latest.get(ident) == "refresh_deferred" and not complete_unchanged and status not in (_BAD_MEETING_STATUSES | {"rescored", "analysed"}):
            continue
        latest[ident] = status
    return {ident for ident, status in latest.items() if status in _BAD_MEETING_STATUSES}


def _failed_meeting_names(runlog: RunLog) -> set[str]:
    """回傳今次 run 失敗／未完成場次嘅原始名稱。"""
    bad_keys = _failed_meeting_keys(runlog)
    names: set[str] = set()
    for entry in (runlog.data.get("meetings_processed") or []):
        if not isinstance(entry, dict) or not entry.get("meeting"):
            continue
        raw = str(entry["meeting"])
        if _meeting_identity(raw) in bad_keys:
            names.add(raw)
    processed_keys = {_meeting_identity(str(entry["meeting"]))
                      for entry in (runlog.data.get("meetings_processed") or [])
                      if isinstance(entry, dict) and entry.get("meeting")
                      and entry.get("status") not in (None, "", "skipped_already_analysed")}
    latest_added = {}
    for entry in (runlog.data.get("races_added") or []):
        if not isinstance(entry, dict) or not entry.get("meeting"):
            continue
        raw = str(entry["meeting"])
        ident = _meeting_identity(raw)
        latest_added[ident or raw] = entry
        if ident in bad_keys:
            names.add(raw)
    for ident, entry in latest_added.items():
        if ident not in processed_keys and entry.get("complete") is False:
            names.add(str(entry["meeting"]))
    return names


def run_evening_analyse(runlog: RunLog, args, review_day: date) -> int:
    """19:00 純分析段：只做下一日分析＋封存預測證據，結果寫本機。

    唔做覆盤／結算、唔 deploy dashboard、唔發 content Telegram、唔出單。
    """
    analysed: list[Path] = []
    temporary = False
    try:
        try:
            analysed = step_analyse_next_day(
                runlog,
                review_day,
                max_meetings=args.max_meetings,
                rounds=args.rounds,
                round_gap=args.round_gap,
            )
        except TemporaryFailure as exc:
            runlog.error("analyse-next-day", f"暫時性：{exc}")
            alert_now(
                runlog,
                f"❌ 晚更分析（19:00）暫時做唔到：{str(exc)[:300]}\n"
                f"22:30 晚更會完整重新分析",
            )
            temporary = True
        evidence_ok = step_prediction_evidence(runlog, analysed)
        if not evidence_ok:
            temporary = True
        runlog.data["evening_analyse_meetings"] = [f.name for f in analysed]
        runlog.step(
            "evening-analyse",
            "ok" if not temporary else "partial",
            meetings=len(analysed),
            evidence_ok=evidence_ok,
            deploy_skipped=True,
            content_telegram_skipped=True,
        )
        return finish_run(runlog, True, temporary)
    finally:
        close_browser(runlog)


def _seal_evening_paper(runlog: RunLog, args, analysed: list[Path]) -> None:
    """紙上封存跟分析同預測證據，唔跟網站發佈成敗（2026-12-22：發佈排隊超時，55 場封存一齊冇咗）。
    預設唔封：只封今轉有成功證據收據、又冇被拒發佈嘅場次。"""
    if ((runlog.data.get("model_blend") or {}).get("cloud_unverified")
            or not analysed or args.skip_deploy or args.skip_analysis
            or getattr(args, "skip_speed_shadow", False)):
        return
    verified = {m.get("meeting") for step in runlog.data.get("steps", [])
                if step.get("step") == "prediction-evidence" and step.get("status") == "ok"
                for m in step.get("meetings", []) if m.get("prediction_id")}
    verified -= set(runlog.data.get("publication_rejected") or {})
    sealable = [folder for folder in analysed if Path(folder).name in verified]
    if sealable:
        step_au_tabicl_paper(runlog, sealable)


def _evening_followups(runlog: RunLog, args, review_day: date) -> None:
    """唔影響聽日張單嘅夜間工作（前向測試、覆盤、紙上注）。

    2026-12-23 呢批嘢排喺分析前面，22:30 開工到 00:34 先開始出單；所以一律排喺出單之後。
    入分或者網站勝率要用到嘅步驟唔准放喺度。逐步捕錯：張單已經出咗，唔可以因為測試壞咗而重跑成晚、重發張單。
    """
    if getattr(args, "skip_speed_shadow", False):
        return
    steps = (
        lambda: step_speed_shadow(runlog),
        lambda: step_speed_recency_shadow(runlog),
        lambda: step_l600_recency_forward(runlog),
        lambda: step_draw_forward(runlog),
        lambda: step_overseas_proxy_forward(runlog),
        lambda: step_heavy_h2_forward(runlog),
        lambda: step_debut_neutral_forward(runlog),
        lambda: step_lpos_forward(runlog),
        lambda: step_age_upnil_forward(runlog),
        lambda: step_pr1_shadow_forward(runlog),
        lambda: step_fq_floor_forward(runlog),
        lambda: step_speed_forward(runlog),
        lambda: step_s2_forward(runlog),
        lambda: step_h1_forward(runlog),
        lambda: step_hyp_forward(runlog),
        lambda: step_sb_betfair_forward(runlog),
        lambda: step_post_review(runlog, review_day),
        lambda: step_benter_stage2(runlog, review_day),
        lambda: step_forward_tracker(runlog),
        lambda: step_lagged_trip(runlog, review_day),
    )
    before = os.environ.get("WC_AU_RUN_DAY")
    os.environ["WC_AU_RUN_DAY"] = review_day.isoformat()     # 前向測試嘅到期日唔可以因為跨午夜而郁
    failed = []
    try:
        for step in steps:
            try:
                step()
            except Exception as exc:  # noqa: BLE001
                failed.append(f"{type(exc).__name__}: {str(exc)[:120]}")
    finally:
        if before is None:
            os.environ.pop("WC_AU_RUN_DAY", None)
        else:
            os.environ["WC_AU_RUN_DAY"] = before
    if failed:
        runlog.step("evening-followups", "failed", detail=failed)
        alert_now(runlog, "⚠️ 澳洲馬張單已處理完，但夜間測試有步驟出錯（聽晚會再做）：\n" + "\n".join(failed)[:600])


def _evening_card(runlog: RunLog, args, review_day: date) -> tuple[bool, bool]:
    """出單必需嘅步驟：賽果 → 入分參考表 → 分析 → 發佈。回傳 (ok, temporary)。"""
    archived: list[str] = []
    analysed: list[Path] = []
    temporary = False
    sealed = False

    step_au_tabicl_paper_health(runlog)

    if not args.skip_review:
        try:   # 核賽果之前記低中途取消；呢段點都唔可以整斷夜班
            step_evening_abandoned(runlog, review_day)
        except Exception as exc:  # noqa: BLE001
            with contextlib.suppress(Exception):
                runlog.warn(f"夜班取消記錄出錯，略過（{type(exc).__name__}: {exc}）")
        try:
            archived = step_review_archive(runlog, review_day,
                                           no_archive=args.no_archive)
        except TemporaryFailure as exc:
            runlog.error("review-archive", f"暫時性：{exc}")
            temporary = True
        push_reflection(runlog)
        if not step_settlement_evidence(runlog, archived):
            temporary = True
    # After the reflectors exist, before anything that reads the corpus.
    if not args.skip_results_ingest:
        if not step_ingest_results(runlog, from_date=ingest_from_date(args, review_day)):
            # Reflector fallback keeps winner/top-three settlement usable, but
            # the full-field corpus is incomplete.  Mark the run retryable so
            # launchd, /diag and the independent healthcheck all see it.
            temporary = True
    step_exotic_settlement(runlog, review_day)
    step_refund_pick_settlement(runlog, review_day)
    # 練馬師剩餘表現 overlay 要最新賽果（EXP-20261122-02）；分析下一日之前一定要重建。
    step_trainer_residual_table(runlog)
    step_trainer_residual_shadow(runlog)   # 判到明顯差就自動回退指針（EXP-20261125-08），一定要喺分析之前
    if not getattr(args, "skip_speed_shadow", False):
        step_calibration_shadow(runlog)     # 網站顯示嘅勝率用佢重 fit 嘅參數，所以要喺出單之前

    publisher = None
    progressive = (not args.skip_deploy and not args.skip_analysis
                   and os.environ.get("WC_AU_PROGRESSIVE_PUBLISH", "1") != "0")
    if progressive:
        from au_progressive_publish import ProgressivePublisher
        publisher = ProgressivePublisher(sys.modules[__name__], runlog, archived)
    try:
        if not args.skip_analysis:
            try:
                kwargs = {
                    "max_meetings": args.max_meetings,
                    "rounds": args.rounds,
                    "round_gap": args.round_gap,
                    "force_reanalyse": True,
                    "quarantine_unplanned": True,
                    "force_index": True,
                }
                if publisher is not None:
                    kwargs["on_complete"] = publisher.submit
                analysed = step_analyse_next_day(runlog, review_day, **kwargs)
            except TemporaryFailure as exc:
                runlog.error("analyse-next-day", f"暫時性：{exc}")
                alert_now(runlog, f"❌ 下一個賽日成日做唔到分析：{str(exc)[:300]}\n"
                                  f"早更 10:00 會再試")
                temporary = True

        failed_keys = _failed_meeting_keys(runlog)
        if failed_keys:
            temporary = True
        if publisher is not None:
            result = publisher.finish()
            temporary = temporary or not result.get("complete", False)
            ok = bool(result.get("published") or result.get("complete")) and not result.get("timeout")
        else:
            evidence_ok = step_prediction_evidence(runlog, analysed)
            if not evidence_ok:
                temporary = True
            ok = step_dashboard(runlog, analysed, archived,
                                skip_deploy=args.skip_deploy or not evidence_ok,
                                recover_unpublished=bool(args.skip_analysis),
                                isolate_failures=True)
        # A failed seal cannot leak through fallback messaging or a legacy mirror.
        verified_batch = (result.get("complete") if publisher is not None else evidence_ok)
        publishable, ok = _card_delivery(
            runlog, analysed, dashboard_ok=ok, evidence_ok=verified_batch, skip_deploy=args.skip_deploy)
        if publishable:
            step_mirror_reports(runlog, analysed)
            push_run_summary(runlog, "evening")
            days = sorted({
                r["meeting"][:10]
                for r in runlog.data["races_added"]
                if isinstance(r, dict) and r.get("meeting")
                and r.get("complete") is not False
                and _meeting_identity(str(r["meeting"])) not in failed_keys
            })
            for day in days:
                push_betting(runlog, day, "list")
        sealed = True
        _seal_evening_paper(runlog, args, analysed)
        return ok, temporary
    except Exception:
        if not sealed:
            with contextlib.suppress(Exception):   # 補封存出錯唔可以遮住原本嗰個錯
                _seal_evening_paper(runlog, args, analysed)
        raise
    finally:
        if publisher is not None:
            publisher.abort()


def run_evening(runlog: RunLog, args, review_day: date) -> int:
    try:
        ok, temporary = _evening_card(runlog, args, review_day)
    except Exception as exc:
        with contextlib.suppress(Exception):      # 夜間測試要成個鐘，先即刻通知；亦唔可以遮住原本嗰個錯
            runlog.error("evening-card", f"{type(exc).__name__}: {exc}")
            alert_now(runlog, f"❌ 澳洲馬今晚出單中途出錯：{type(exc).__name__}: {str(exc)[:200]}\n未發佈嘅場次，早更 10:00 會再試")
        with contextlib.suppress(Exception):
            _evening_followups(runlog, args, review_day)
        raise
    _evening_followups(runlog, args, review_day)
    return finish_run(runlog, ok, temporary)


def _early_morning_publish(runlog: RunLog, meetings: list[Path], today: date) -> None:
    """Attempt a separate, non-blocking publication without changing the final run."""
    early = RunLog("morning-early", today,
                   runlog.path.with_name("early-publication-" + runlog.path.name), notify=False)
    early._early_publication = True
    early._refresh_attempts = set(runlog._refresh_attempts)
    early._refresh_seals = copy.deepcopy(runlog._refresh_seals)
    early._pending_refresh_seals = copy.deepcopy(runlog._pending_refresh_seals)
    for key in ("per_race_refreshed", "au_shadow_receipts", "races_updated"):
        early.data[key] = copy.deepcopy(runlog.data.get(key, {} if key == "per_race_refreshed" else []))
    early.data["refresh_seals"] = [copy.deepcopy(receipt) for (folder, _), receipt
                                   in early._refresh_seals.items() if folder in meetings]
    status = "failed"
    try:
        for folder in meetings:
            races = early.data["per_race_refreshed"].get(folder.name) or []
            if not races or any((folder, int(race)) not in early._refresh_seals for race in races):
                early.error("early-publication", f"{folder.name}: 逐場封印未齊")
                return
        if not _check_refresh_cutoffs(early):
            return
        previous = os.environ.get("WC_DASHBOARD_PUBLICATION_LOCK_TIMEOUT")
        os.environ["WC_DASHBOARD_PUBLICATION_LOCK_TIMEOUT"] = "0"
        started = time.monotonic()
        try:
            with publication_lock():
                early.step("early-lock", "acquired", wait_seconds=round(time.monotonic() - started, 3))
                ok = step_dashboard(early, meetings, [], recover_unpublished=False, isolate_failures=True)
                early.step("early-publication", "ok" if ok else "failed")
                status = ("partial" if early.data.get("publication_rejected") else "success") if ok else "failed"
        finally:
            if previous is None:
                os.environ.pop("WC_DASHBOARD_PUBLICATION_LOCK_TIMEOUT", None)
            else:
                os.environ["WC_DASHBOARD_PUBLICATION_LOCK_TIMEOUT"] = previous
    except Exception as exc:  # Independent record; final run still has its own gates.
        early.error("early-publication", f"{type(exc).__name__}: {exc}")
    finally:
        early.finish(status)
        runlog.step("early-publication", "attempted", record=str(early.path))


def run_morning(runlog: RunLog, args, today: date) -> int:
    temporary = False
    updated: list[Path] = []
    archived: list[str] = []
    filled: list[Path] = []
    already_analysed: set[str] = set()

    step_au_tabicl_paper_health(runlog)

    # ⚠️ 收拾尋日一定要行喺**計合併名單之前**。倒轉嘅話名單會喺覆盤歸檔之前
    # 影低，跟住合併一啲已經搬走嘅 folder，把空殼加返上 dashboard。
    if not args.skip_review:
        try:
            archived = step_review_archive(runlog, today - timedelta(days=1))
            push_reflection(runlog)
            if not step_settlement_evidence(runlog, archived):
                temporary = True
        except TemporaryFailure as exc:
            runlog.step("morning-review", "deferred", detail=str(exc))
        except Exception as exc:  # noqa: BLE001
            runlog.error("morning-review", f"{type(exc).__name__}: {exc}")
            temporary = True

    # Before the slow refresh: times must not wait on (or die with) analysis.
    if not args.skip_refresh:
        try:
            step_race_start_times(runlog, today)
        except Exception as exc:  # noqa: BLE001 - never fails the run
            runlog.warn(f"開跑時間：{type(exc).__name__}: {exc}")

    if args.skip_refresh:
        # 唔出網。把 dashboard 上嘅場次由本機重新合併一次就算 —— 用嚟把已經改好
        # 但未發佈嘅分析推上去，唔會為咗觸發發佈而重抽幾十版。
        on_dashboard = dashboard_au_meetings(runlog) or []
        for meeting in on_dashboard:
            folder = find_meeting_dir(meeting["date"], meeting["venue"])
            if folder is not None and folder.parent != ARCHIVE_ROOT:
                updated.append(folder)
        runlog.step("refresh-active", "skipped-by-flag",
                    rebuilding=[f.name for f in updated])
    else:
        try:
            early_kwargs = {}
            if not args.skip_analysis and not args.skip_deploy:
                early_kwargs["early_publish"] = lambda meetings: _early_morning_publish(runlog, meetings, today)
            updated = step_refresh_active(runlog, today,
                                          max_meetings=args.max_meetings,
                                          rounds=args.rounds,
                                          round_gap=args.round_gap, **early_kwargs)
        except TemporaryFailure as exc:
            runlog.error("refresh-active", f"暫時性：{exc}")
            temporary = True

    # 補完當日賽日。晚更俾個站拒絕之後，呢個係唯一會再試嘅地方。已經齊嘅場次
    # 會即刻 `skipped_already_analysed`，所以冇新嘢做嗰陣成本近乎零。
    if not args.skip_analysis and not args.skip_refresh:
        try:
            meeting_log_start = len(runlog.data["meetings_processed"])
            filled = step_analyse_next_day(runlog, today,
                                           max_meetings=args.max_meetings,
                                           rounds=args.rounds,
                                           round_gap=args.round_gap,
                                           target_day=today.isoformat())
            already_analysed = {entry["meeting"] for entry in runlog.data["meetings_processed"][meeting_log_start:]
                                if entry["status"] == "skipped_already_analysed"}
            for folder in filled:
                if folder not in updated:
                    updated.append(folder)
            if (not refresh_fill_today_odds(runlog, filled, today)
                    and runlog.data.get("fill_today_odds_non_odds_failure", True)):
                temporary = True
        except TemporaryFailure as exc:
            # 今日冇賽事、索引頁攞唔到 —— 都唔應該令早更失敗。
            runlog.step("fill-today", "skipped", detail=str(exc))
        except Exception as exc:  # noqa: BLE001
            runlog.error("fill-today", f"{type(exc).__name__}: {exc}")
            temporary = True

    _settle_ranking_moves(runlog)
    per_race = runlog.data.setdefault("per_race_refreshed", {})
    filled_names = {folder.name for folder in filled}
    for entry in runlog.data.get("races_added", []):
        name = entry.get("meeting")
        if name in filled_names:
            per_race[name] = sorted(set(per_race.get(name, ())) | set(entry.get("races") or ()))
    for folder in filled:
        if not per_race.get(folder.name):
            per_race[folder.name] = race_numbers(folder)
        elif (folder.name in already_analysed and not _has_meeting_seal(folder)
              and getattr(runlog, "_refresh_status", {}).get(folder, "not_needed") == "complete"):
            # 通宵做完但未封過全場：補賠率重抓時逐場重評咗幾場，唔可以淨係封嗰幾場（I272）
            per_race[folder.name] = sorted(set(per_race[folder.name]) | set(race_numbers(folder)))
    evidence_meetings = []
    for folder in updated:
        races = [int(r) for r in per_race.get(folder.name, ()) if _race_is_future(folder, int(r))]
        if races:
            per_race[folder.name] = races
            evidence_meetings.append(folder)
    # 早更先補出單嘅場次（前一晚冇封過）要封全場快照：覆盤、校準同前向測試只認全場快照，
    # 淨係封逐場就成日冇計（2026-12-21 Tamworth 9 場）。有場次已開跑或者做過即時封印就照逐場封。
    refreshed = {folder for folder, _ in getattr(runlog, "_refresh_attempts", ())}
    runlog._first_cards = {
        folder for folder in filled
        if folder in evidence_meetings and folder not in refreshed
        and getattr(runlog, "_refresh_status", {}).get(folder, "not_needed") != "incomplete"
        and _first_card_complete(runlog, folder)
        and set(per_race[folder.name]) == {int(r) for r in race_numbers(folder)}
        and not _has_meeting_seal(folder)}
    # A new or re-timed timetable only reaches the board when its meeting is
    # merged again, even if nothing in the analysis changed.
    for raw in runlog.data.get("timetables_changed") or []:
        folder = Path(raw)
        if folder.is_dir() and folder.parent != ARCHIVE_ROOT and folder not in updated:
            updated.append(folder)
    step_exotic_shadow(runlog, today)
    evidence_ok = step_prediction_evidence(runlog, evidence_meetings)
    evidence_ok = _check_refresh_cutoffs(runlog) and evidence_ok
    if not evidence_ok:
        temporary = True
    ok = step_dashboard(
        runlog,
        updated,
        [],
        skip_deploy=args.skip_deploy or not evidence_ok,
        isolate_failures=True,
    )
    publishable, ok = _card_delivery(
        runlog, updated, dashboard_ok=ok, evidence_ok=evidence_ok, skip_deploy=args.skip_deploy)
    if publishable:
        step_mirror_reports(runlog, updated)
        push_run_summary(runlog, "morning")
    if updated and publishable:
        push_betting(runlog, sorted({f.name[:10] for f in updated})[0], "update",
                     seal=_seal_morning_day(sorted({f.name[:10] for f in updated})[0], args),
                     reuse_only=args.skip_refresh)
        if not temporary and not args.skip_refresh:
            ok = _supplement_delivered_blends(runlog, updated)
    if (getattr(args, "midday_people", False) is True and args.skip_analysis and args.skip_review
            and not args.skip_deploy and not args.skip_refresh):
        return finish_run(runlog, ok, temporary,
                          on_success=lambda: prefetch_midday_people(runlog, today, args.max_meetings))
    return finish_run(runlog, ok, temporary)


# ── 入口 ────────────────────────────────────────────────────────────────────
def _lock_holder_file(lock_path: Path) -> Path:
    return lock_path.with_name(lock_path.name + ".holder.json")


def _write_lock_holder(lock_path: Path) -> None:
    """記低邊個揸住把鎖。另開檔寫：等鎖嘅人會用 "w" 開鎖檔，會洗走入面嘅字。寫唔到唔影響開工。"""
    try:
        _lock_holder_file(lock_path).write_text(json.dumps(
            {"pid": os.getpid(), "command": " ".join(sys.argv[1:])[:200],
             "started_at": datetime.now().astimezone().isoformat(timespec="seconds")}, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        log(f"寫唔到鎖嘅佔用紀錄：{type(exc).__name__}")


def lock_holder() -> str:
    """俾人睇嘅一句：而家（或者最後）邊個揸住把鎖。"""
    try:
        info = json.loads(_lock_holder_file(Path(AU_RACING) / ".au_daily_schedule.lock").read_text(encoding="utf-8"))
        pid = int(info["pid"])
        try:
            os.kill(pid, 0)
            alive = "仲跑緊"
        except ProcessLookupError:
            alive = "已經完咗"
        except PermissionError:
            alive = "仲跑緊"
        return f"pid {pid}（{alive}）｜{info.get('command')}｜{info.get('started_at')} 開始"
    except (OSError, ValueError, KeyError, TypeError):
        return "冇紀錄"


@contextlib.contextmanager
def single_run_lock(wait_seconds: float = 0.0, poll_seconds: float = 30.0, sleep=time.sleep, clock=time.monotonic):
    """兩個 mode 共用一把鎖 —— 佢哋都會動同一批目錄同同一個 dashboard。

    `wait_seconds` > 0：鎖俾人揸住就等（每 `poll_seconds` 試一次），等夠先放棄。2026-11-27：09:15 起健康檢查補發佈
    一直揸住把鎖，10:00 正式早更撞到就即刻「今次唔開工」並當成功退出 → 成日冇早更賠率、冇 going 更新。"""
    # ⚠️ 把鎖放喺**資料根**，唔可以放喺 checkout 入面。2026-08-09 排程搬咗去自己
    # 一個 worktree，如果鎖跟住 checkout 走，排程同一個由主 repo 手動開嘅 run 就
    # 各攞各鎖、同時郁同一批 folder、同一個 Chrome profile、同一個 dashboard ——
    # 正正係當初加鎖要防嗰件事。資料根係兩邊唯一共用嘅嘢。
    lock_path = Path(AU_RACING) / ".au_daily_schedule.lock"
    try:
        handle = lock_path.open("w")
    except OSError as exc:
        # 絕對唔可以退去 checkout 私有鎖。排程 worktree 同主 repo 會各自成功攞
        # 到自己嗰把鎖，然後同時改同一批 folder、Chrome profile 同 dashboard。
        # 共用鎖攞唔到時 fail closed，等獨立 healthcheck 報漏跑。
        log(f"FATAL: 開唔到共用 AU 排程鎖 {lock_path}："
            f"{type(exc).__name__}: {exc} —— 今次唔開工")
        yield None
        return
    deadline = clock() + max(0.0, wait_seconds)
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            remaining = deadline - clock()
            if remaining <= 0:
                handle.close()
                yield False
                return
            sleep(min(poll_seconds, remaining))
    _write_lock_holder(lock_path)
    try:
        yield True
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


# 引擎相關嘅路徑。工作區呢幾個位一 dirty，跑出嚟嘅分數就唔係任何一個 commit
# 代表嘅版本 —— 呢個要講出嚟，唔可以扮唔知。
ENGINE_PATHS = (
    ".agents/skills/au_racing/au_wong_choi_auto/scripts",
    ".agents/skills/au_racing",
    "Horse_Racing_Dashboard/generate_static.py",
)

# 已追蹤但由 live runner 寫入嘅 operational state，唔係模型 code。佢哋 dirty 係
# 正常狀態；當成引擎漂移會令每一個 run 都發同一個假警報。
RUNTIME_STATE_PATHS = {
    ".agents/skills/au_racing/data/sb_archive_meeting_ids.json",
}


def engine_dirty_from_status(porcelain: str) -> list[str]:
    """`git status --porcelain` → 引擎入面相對 commit 改咗嘅已追蹤檔案。

    ⚠️ 只計已追蹤而且改咗嘅（`??` 係未追蹤，唔計）。一個未追蹤、冇人 import
    嘅新 script 唔會改變評分；cache 目錄更加唔會。冇呢個收窄嘅話每晚都會報
    「引擎 dirty」，跟住就冇人再信呢個警告。
    """
    out = set()
    for line in (porcelain or "").splitlines():
        if line.startswith("??") or len(line) < 4:
            continue
        path = line[3:].strip()
        if path in RUNTIME_STATE_PATHS:
            continue
        if any(path.startswith(prefix) for prefix in ENGINE_PATHS):
            out.add(path)
    return sorted(out)


def code_version() -> dict:
    """排程實際跑緊邊個版本嘅模型。

    ⚠️ 排程執行嘅係工作區當時嘅狀態，唔係任何一個釘死嘅 ref —— 分支、未 commit
    嘅改動全部照跑。2026-08-09 實測：我啱啱 commit 完，幾分鐘後同一個工作區已經
    俾另一個 session 換咗去 `fix/tennis-…` 分支。嗰次啱啱好仍然含住所有 AU 修正，
    但嗰個係彩數唔係保證。模型一直喺度改，所以「呢份分析係邊個版本出嘅」一定要
    留低喺 run log，否則之後對唔返賬。
    """
    import subprocess

    def git(*args):
        try:
            # ⚠️ `git status --porcelain` 印嘅係**檔名**，而檔名唔保證係
            # 合法 UTF-8。嚴格 decode 一 raise 就係 preflight 死，成個 run
            # 未開始就完 —— 見 `run_cmd` 同 test_subprocess_output_decoding。
            out = subprocess.run(["git", *args], cwd=str(PROJECT_ROOT), timeout=30,
                                 capture_output=True,
                                 encoding="utf-8", errors="replace")
            return out.stdout.strip() if out.returncode == 0 else None
        except Exception:  # noqa: BLE001
            return None

    dirty = git("status", "--porcelain") or ""
    # ⚠️ 只計**已追蹤而且相對 commit 改咗**嘅檔（`??` 係未追蹤，唔計）。一個未
    # 追蹤、冇人 import 嘅新 script 唔會改變評分；cache 目錄更加唔會。冇呢個收窄
    # 嘅話每晚都會報「引擎 dirty」，警告就冇人再信。
    engine_dirty = engine_dirty_from_status(dirty)
    return {"commit": (git("rev-parse", "--short", "HEAD") or "?"),
            "branch": (git("rev-parse", "--abbrev-ref", "HEAD") or "?"),
            "dirty_files": len(dirty.splitlines()),
            "engine_dirty": engine_dirty or None,
            "update_warning": os.environ.get("WC_AU_CODE_UPDATE_WARNING") or None}


def check_data_root(runlog: RunLog) -> bool:
    """AU 資料根 preflight。

    ⚠️ launchd 嘅 TCC context 同 Terminal 唔同 —— 實測 2026-08-04 有一次 deploy
    喺讀唔到 CloudStorage 嘅 context 跑，結果 archive filter 靜靜咁失效，發佈咗
    一份「乜都冇排除」嘅 dashboard。所以開工前要大聲講清楚讀唔讀得到。

    2026-08-05：AU_RACING 已經搬落本機硬碟，正因為 launchd 底下 CloudStorage 係
    `PermissionError: Operation not permitted`，每次排程一開工就死喺呢一步。所以
    行到呢度讀唔到，就唔再係 Full Disk Access 嘅問題 —— 而係 `AU_RACING` 指錯地方
    （`.wongchoi_au_data_root` / `WONGCHOI_AU_DATA_ROOT` 唔見咗，跌返 Drive）。
    """
    on_cloud = "CloudStorage" in str(AU_RACING)
    try:
        names = [p.name for p in AU_RACING.iterdir() if p.is_dir()]
    except OSError as exc:
        hint = ("`AU_RACING` 仍然指住 CloudStorage —— launchd 讀唔到雲端硬碟。"
                "檢查 run_au_daily_schedule.sh 有冇 export WONGCHOI_AU_DATA_ROOT，"
                "同 repo root 嘅 .wongchoi_au_data_root 仲在唔在。"
                if on_cloud else
                f"本機路徑都讀唔到，資料根可能未 mount 或者被搬走：{AU_RACING}")
        runlog.error("preflight", f"讀唔到 AU_Racing（{type(exc).__name__}: {exc}）—— "
                                 f"{hint} 分析同歸檔全部做唔到。")
        return False
    if on_cloud:
        runlog.warn(f"AU_RACING 住喺 CloudStorage（{AU_RACING}）—— 今次讀得到，但"
                    f"launchd 嘅 context 通常讀唔到。應該指去本機硬碟。")
    version = code_version()
    runlog.data["code_version"] = version
    runlog.step("preflight", "ok", au_meeting_folders=len(names),
                au_root=str(AU_RACING),
                mirror=str(AU_RACING_MIRROR) if AU_RACING_MIRROR else None,
                archive_readable=(ARCHIVE_ROOT / ".").is_dir(),
                **version)
    if version["engine_dirty"]:
        runlog.warn(
            f"引擎有 {len(version['engine_dirty'])} 個未 commit 嘅檔 —— 今次評分"
            f"唔對應任何一個 commit，之後對唔返賬："
            f"{version['engine_dirty'][:6]}")
    if version["update_warning"]:
        # wrapper 嘅 stderr 冇人會主動睇；放入 run JSON，完場 Telegram 摘要先會
        # 真正令 production branch 長期落後呢件事變成可見。
        runlog.warn(version["update_warning"])
    return True


def check_timezone(runlog: RunLog) -> None:
    """launchd 用本機 wall clock 開工。本機 TZ 唔係悉尼，排程時間就唔係悉尼時間。"""
    local = datetime.now().astimezone().tzname()
    if ZoneInfo is None:
        runlog.warn("冇 zoneinfo，日期用本機時間")
        return
    syd = datetime.now(ZoneInfo(TIMEZONE))
    if syd.utcoffset() != datetime.now().astimezone().utcoffset():
        runlog.warn(f"⚠️ 本機時區（{local}）唔等於 {TIMEZONE} —— launchd 嘅"
                    f" 19:00/22:30/10:00 已經唔係悉尼時間，要重新裝 plist 或者改機時區")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="AU Wong Choi 每日自動排程 runner")
    parser.add_argument("--mode", choices=("evening-analyse", "evening", "morning"), required=True)
    parser.add_argument("--scheduled-date", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--midday-people", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--today", help="覆寫今日日期（YYYY-MM-DD），測試用")
    parser.add_argument("--skip-review", action="store_true",
                        help="evening：唔做覆盤／歸檔")
    parser.add_argument("--skip-analysis", action="store_true",
                        help="evening：唔分析下一個賽日")
    parser.add_argument("--skip-results-ingest", action="store_true",
                        help="evening：唔將新賽果摺返 AU_Historical_Raw_Race_Results.csv")
    parser.add_argument("--skip-speed-shadow", action="store_true",
                        help="evening：唔更新 EXP-20260927-02 盲測狀態（唔影響 live 評分）")
    parser.add_argument("--ingest-from-date", default=None,
                        help="賽果摺返時由邊日開始重建 Sportsbet 全場賽果"
                             "（預設 = 覆盤日前 RESULTS_INGEST_WINDOW_DAYS 日；更早嘅場次已喺語料）")
    parser.add_argument("--no-archive", action="store_true",
                        help="evening：覆盤但唔搬 folder")
    parser.add_argument("--skip-deploy", action="store_true",
                        help="build + 驗證但唔發佈")
    parser.add_argument("--skip-refresh", action="store_true",
                        help="morning：唔出網覆核，直接由本機現有分析重建 + 發佈。"
                             "本機已經改過但發佈唔上去嗰陣用（唔會重抽任何一版）")
    parser.add_argument("--max-meetings", type=int, default=0,
                        help="每晚最多分析幾個場次（0 = 全部）")
    parser.add_argument("--rounds", type=int, default=8,
                        help="evening：個站拒絕之後最多再等幾輪（每個冷卻窗大約"
                             "夠抽一個場次）")
    parser.add_argument("--round-gap", type=int, default=900,
                        help="evening：每輪之間等幾秒（預設 900 = 15 分鐘）")
    parser.add_argument("--no-notify", action="store_true",
                        help="唔推任何通知。⚠️ 驗證用 —— 手動開嘅 run 逐個推一條"
                             "「partial」出去，會令真警報俾人一齊略過")
    parser.add_argument("--json", action="store_true", help="最後印出 run log JSON")
    args = parser.parse_args(argv)

    today = date.fromisoformat(args.today) if args.today else local_today()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"run-{args.mode}-{datetime.now().strftime('%Y%m%dT%H%M%S')}.json"

    # 正式排程 run（會抽價／分析）撞鎖就等；補發佈（--skip-refresh）照舊即刻讓路。
    midday = args.mode == "morning" and args.skip_analysis and args.skip_review
    if midday:
        default_wait = MIDDAY_LOCK_WAIT_SECONDS
    elif args.mode == "evening":
        default_wait = EVENING_LOCK_WAIT_SECONDS
    else:
        default_wait = LOCK_WAIT_SECONDS
    lock_wait = 0.0 if args.skip_refresh else float(os.environ.get("WC_AU_LOCK_WAIT_SECONDS", default_wait))
    with single_run_lock(wait_seconds=lock_wait, poll_seconds=1 if midday else 30) as acquired:
        if acquired is None:
            if args.json:
                print(json.dumps({"status": "failed", "mode": args.mode,
                                  "reason": "shared_lock_unavailable"}))
            return EXIT_FAILED
        if not acquired and lock_wait > 0:
            # 等咗都攞唔到：暫時性失敗（control plane 會重試／報警），唔可以當「完成」靜靜冇咗成程。
            holder = lock_holder()
            log(f"等咗 {lock_wait:.0f} 秒另一個 AU run 都未完，今次延後（暫時性失敗）。佔鎖：{holder}")
            if args.json:
                print(json.dumps({"status": "temporary_failure", "mode": args.mode,
                                  "reason": "another_run_active_timeout", "lock_holder": holder}))
            return EXIT_TEMPORARY
        if not acquired:
            log("另一個 AU daily run 仲喺度跑，今次唔開工（避免撞車）。")
            # The control adapter requires a status even when no run is started.
            # This is idle overlap, not a completed refresh or a pipeline failure.
            if args.json:
                print(json.dumps({"status": "dormant", "mode": args.mode,
                                  "reason": "another_run_active"}))
            return EXIT_OK
        runlog = RunLog(args.mode, today, log_path,
                        notify=not args.no_notify)
        check_timezone(runlog)
        try:
            for journal in AU_RACING.glob("*/.race-transaction-*.json"):
                _recover_race_journal(journal)
        except Exception as exc:  # noqa: BLE001
            runlog.error("race-recovery", f"Recovery failed; backups retained: {exc}")
            runlog.finish("partial")
            if args.json:
                print(json.dumps({"status": "temporary_failure", "mode": args.mode,
                                  "reason": f"race_recovery_failed: {exc}"}, ensure_ascii=False))
            return EXIT_TEMPORARY
        log(f"=== AU Wong Choi {args.mode} run · day={today} "
            f"· fetch delay={fetch_delay()}s ===")
        if not check_data_root(runlog):
            runlog.finish("failed")
            if args.json:
                print(json.dumps(runlog.data, ensure_ascii=False, indent=2))
            return EXIT_FAILED
        def _on_sigterm(signum, _frame):
            raise _TerminatedBySignal(signum)

        prev_sigterm = signal.getsignal(signal.SIGTERM)
        try:
            signal.signal(signal.SIGTERM, _on_sigterm)
        except ValueError:
            prev_sigterm = None
        try:
            if args.mode == "evening-analyse":
                code = run_evening_analyse(runlog, args, today)
            elif args.mode == "evening":
                code = run_evening(runlog, args, today)
            else:
                code = run_morning(runlog, args, today)
        except _TerminatedBySignal as exc:
            close_browser(runlog)
            runlog.data["interrupted_signal"] = "SIGTERM" if exc.signum == signal.SIGTERM else str(exc.signum)
            runlog.finish("interrupted")
            if args.json:
                print(json.dumps(runlog.data, ensure_ascii=False, indent=2))
            return 128 + exc.signum
        except KeyboardInterrupt:
            close_browser(runlog)
            runlog.finish("interrupted")
            if args.json:
                print(json.dumps(runlog.data, ensure_ascii=False, indent=2))
            return EXIT_FAILED
        except Exception as exc:  # noqa: BLE001
            # 一定要收 Chrome —— 中途炸咗留一個 headed 窗喺度，下一次 run 會撞
            # 同一個 profile lock。
            close_browser(runlog)
            runlog.error(args.mode, f"{type(exc).__name__}: {exc}")
            temporary = isinstance(exc, TemporaryFailure)
            runlog.finish("partial" if temporary else "failed")
            if args.json:
                print(json.dumps(runlog.data, ensure_ascii=False, indent=2))
            return EXIT_TEMPORARY if temporary else EXIT_FAILED
        finally:
            if prev_sigterm is not None:
                signal.signal(signal.SIGTERM, prev_sigterm)
        if args.json:
            print(json.dumps(runlog.data, ensure_ascii=False, indent=2))
        return code


if __name__ == "__main__":
    raise SystemExit(main())
