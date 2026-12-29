#!/usr/bin/env python3
"""漏班核對兼補跑（總指揮 2026-12-27 17:05 決定；之後再收窄）。

每 30 分鐘由自動維修班（run_self_repair.sh）叫一次。唔偵測斷網，只核對細表入面每一班：
  有網、預定時間過咗 20 分鐘、未過最遲時間、冇成功證據、該 label 冇 pid
  → `launchctl kickstart`（冇 -k）。每班次最多補 2 次，每轉最多開 1 個，狀態記喺
  `<control>/missed_slot_catchup/state.json`。

成功證據逐班由寫手 code 核實（唔係睇檔案新唔新）：
  * control plane 班（AU 早更／晚更分析／晚更、網球 daily、NBA warmup）：
    `runs/<domain>/<目標日>/<mode>/<slot>/attempt-*.json` 有 succeeded／dormant。
    AU 午更亦可接續全屬暫時失敗嘅 attempts。其他班**只有一個 attempt 都冇先補**：有 attempt 但失敗／中斷 = 已經開過工，交返原有重試、
    AU boot-recovery／killed-recovery、NBA warmup-retry 同健康檢查，唔重複做。
  * mobile-sectionals：狀態檔 started_at 喺當日 03:00–09:00；截窗／頁數上限係未完整。
    斷網（連線錯誤）先補；HTTP 拒絕／內容唔啱照原設計「唔重試」。
  * betfair-settle：狀態檔 generated_at 遲過當班 23:45（wrapper 只喺結算成功先寫）。
  * data-health：`data_health/<日>.json`；problem-board：`bugs/last_run.json` 當日 succeeded；
    offsite-backup：`offsite_receipt.latest(..., day=日期)` 當日 ok；durability：`runs/central/<日>/durability/*.json`
    succeeded（05:20 本身係第二次觸發，所以 05:20 之後先當漏）。deferred（本機已驗證、外置碟未完成）
    唔算成功亦唔重踢，只喺下一條摘要另列；自己唔會觸發通知。

唔補，只通知「錯過咗」：NBA 出單（21:00／21:45 兩次都寫 21:00 slot）。AU 晚更過咗 23:50
（跨日會變成第二日班次）都唔補。最遲時間只會收得比原有截點緊：NBA warmup 用現有
warmup-retry 嘅 20:40；mobile-sectionals 用腳本自己 09:00 時間窗前嘅 08:30。

通知：補跑成功或者錯過先發；仲有班補緊就等埋，一齊合併一條 primary Telegram；確定發唔到下轉再試。
每批經共用 notify_once（<control>/notify_once）；送達不明嘅批唔重發、由健康檢查列出待核實，唔阻之後嘅批。
每項寫明「YYYY-MM-DD 班」同受影響賽日。截止用 <，真正 kickstart 前用真時鐘再驗一次。

    python3 missed_slot_catchup.py            # 正常（預設開；WC_MISSED_SLOT_CATCHUP=0 關）
    python3 missed_slot_catchup.py --dry-run  # 印每班狀態，唔 kickstart、唔寫狀態、唔發通知
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Callable
from urllib.parse import quote
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for _p in (str(HERE), str(REPO / ".agents/skills"), str(REPO / ".agents/skills/shared_wong_choi"), str(REPO / ".agents/skills/shared_racing/scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from shared_wong_choi.control import AU_MIDDAY, AU_MIDDAY_END, FORCE_ATTEMPT_CEILING, last_exit_code, resumable_midday
from shared_wong_choi.network_readiness import ONLINE_HOSTS, unresolved_hosts

SYDNEY = ZoneInfo("Australia/Sydney")
PREFIX = "com.antigravity."
ENV_SWITCH = "WC_MISSED_SLOT_CATCHUP"
DUE_GRACE = timedelta(minutes=20)
MAX_KICKS_PER_SLOT = 2
MAX_KICKS_PER_TICK = 1
REPORT_WINDOW = timedelta(hours=12)      # 過咗最遲時間幾耐之內仲會報「錯過咗」
KEEP_DAYS = 7
LAUNCHCTL_NOT_FOUND = 113

# 證據結果
OK, RUNNING, MISSING, FAILED = "ok", "running", "missing", "failed"
HANDLED, NO_RETRY, UNKNOWN, PARTIAL = "handled", "no_retry", "unknown", "partial"
DEFERRED = "deferred"      # durability：本機已驗證、外置碟副本未完成；唔算成功、唔重踢
KICKABLE = frozenset({MISSING, FAILED})

# 寫唔到可靠「指定班次成功」證據、或者總指揮收窄咗唔收嘅班（通知摘要照列）
UNVERIFIED = ("AU 開跑前抓賠率", "封存班次", "NBA postgame", "roi-summary")


@dataclass(frozen=True)
class Ctx:
    control: Path          # WongChoiControl
    aud: Path              # 排程 checkout 嘅 au_daily_auto
    now: datetime          # aware


@dataclass(frozen=True)
class Slot:
    label: str             # 去咗 com.antigravity.
    name: str
    at: time               # 預定時間（悉尼）
    latest: time           # 最遲可補（notify 班 = 幾時當錯過）
    latest_next_day: bool
    priority: int          # 0 香港／澳洲當日更新 → 1 結算 → 2 覆盤 → 3 其他
    kick: bool             # False = 唔補，只通知錯過
    evidence: Callable[[Ctx, date], tuple[str, str]]
    impact: str            # 失敗影響；{d}=班次日、{d1}=翌日、{dm1}=前一日（唔准寫今晚／明日／昨日）
    affects: str           # 受影響賽日／日期，同樣用 {d}／{d1}／{dm1}


def _fmt(template: str, day: date) -> str:
    return template.format(d=day.isoformat(), d1=(day + timedelta(days=1)).isoformat(),
                           dm1=(day - timedelta(days=1)).isoformat())


def _which(slot: Slot, day: date) -> str:
    return f"{day.isoformat()} 班 {slot.name}"


# ───────────────────────── 成功證據 ─────────────────────────

def _load_json(path: Path) -> dict | None:
    """冇檔 → None；有檔但壞 → ValueError（交 caller 當 UNKNOWN）。"""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError(f"{path.name} 唔係 JSON object")
    return doc


def _aware(raw) -> datetime:
    dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    return (dt.replace(tzinfo=SYDNEY) if dt.tzinfo is None else dt).astimezone(SYDNEY)


def control_plane(domain: str, mode: str, slot: str, day_offset: int = 0):
    def evidence(ctx: Ctx, day: date) -> tuple[str, str]:
        target = (day + timedelta(days=day_offset)).isoformat()
        folder = ctx.control / "runs" / domain / target / mode / quote(slot, safe="")
        paths = sorted(folder.glob("attempt-*.json"))
        if not paths:
            return MISSING, f"{target} {mode} {slot} 冇 manifest"
        states = []
        midday = (domain, mode, slot) == AU_MIDDAY
        retryable = []
        for path in paths:
            doc = _load_json(path)
            if (doc is None or doc.get("target_date") != target or doc.get("mode") != mode
                    or doc.get("scheduled_slot") != slot):
                return UNKNOWN, f"{path.name} 身份同 slot 唔對"
            state = str(doc.get("state") or "").lower()
            states.append(state)
            if midday:
                attempt = doc.get("attempt")
                if (doc.get("domain") != domain or type(attempt) is not int or attempt < 1
                        or path.name != f"attempt-{attempt}.json"):
                    return UNKNOWN, f"{path.name} domain／attempt 唔對"
                if state in ("succeeded", "dormant") and last_exit_code(doc) != 0:
                    return UNKNOWN, f"{path.name} 成功狀態同退出碼唔對"
                if resumable_midday(doc):
                    retryable.append(attempt)
        if any(s in ("succeeded", "dormant") for s in states):
            return OK, f"{target} {slot} {states}"
        if any(s in ("ready", "running") for s in states):
            return RUNNING, f"manifest 未收尾 {states}（交返原有恢復）"
        if (midday and len(paths) < FORCE_ATTEMPT_CEILING
                and sorted(retryable) == list(range(1, len(paths) + 1))):
            return FAILED, f"{target} {slot} 暫時失敗，可接續 attempt"
        return HANDLED, f"已開過工 {states}（交返原有重試／恢復／健康檢查）"
    return evidence


_NETWORK_ERROR = re.compile(r"Connection|DNS|Resolve|NameResolution|Network", re.I)


def mobile_sectionals(ctx: Ctx, day: date) -> tuple[str, str]:
    doc = _load_json(ctx.aud / "work/au-mobile-sectionals-fetch.json")
    if doc is None:
        return MISSING, "冇狀態檔"
    started = _aware(doc["started_at"])
    if started.date() != day or not 3 <= started.hour < 9:
        return MISSING, f"{day} 03:00–09:00 未開過工（上次 {started:%Y-%m-%d %H:%M}）"
    state, reason = doc.get("state"), str(doc.get("stop_reason") or "")
    if state == "ok":
        return OK, f"{state}（{started:%H:%M}）"
    fetched = doc.get("fetched")
    progress = f"已抓 {fetched} 版" if type(fetched) is int and fetched >= 0 else "已抓數量未能確定"
    if state in ("page_cap", "window_closed"):
        return PARTIAL, f"{state}：{progress}，未完整（{reason}）"
    if state == "stopped":
        if "HTTP" not in reason and _NETWORK_ERROR.search(reason):
            return FAILED, f"連線錯誤：{reason}；{progress}，未完整"
        if type(fetched) is int and fetched > 0:
            return PARTIAL, f"{reason}；{progress}，未完整"
        return NO_RETRY, f"來源拒絕或內容唔啱（{reason}），照原設計唔重試"
    return UNKNOWN, f"未知狀態 {state}"


def betfair_settle(ctx: Ctx, day: date) -> tuple[str, str]:
    doc = _load_json(ctx.aud / "work/au-betfair-log-status.json")
    if doc is None:
        return MISSING, "冇狀態檔"
    generated = _aware(doc["generated_at"])
    if generated >= datetime.combine(day, time(23, 45), SYDNEY):
        return OK, f"結算後狀態 {generated:%Y-%m-%d %H:%M}"
    return MISSING, f"上次成功結算 {generated:%Y-%m-%d %H:%M}，早過 {day} 23:45 班"


def data_health(ctx: Ctx, day: date) -> tuple[str, str]:
    doc = _load_json(ctx.control / "data_health" / f"{day.isoformat()}.json")
    if doc is None:
        return MISSING, f"{day} 冇報告"
    if doc.get("date") == day.isoformat() and doc.get("generated_at"):
        return OK, f"報告 {doc['generated_at']}"
    return UNKNOWN, "報告日期唔對"


def problem_board(ctx: Ctx, day: date) -> tuple[str, str]:
    doc = _load_json(ctx.control / "bugs/last_run.json")
    if doc is None or doc.get("date") != day.isoformat():
        return MISSING, f"{day} 未跑"
    if doc.get("status") == "succeeded":
        return OK, f"succeeded {doc.get('completed_at')}"
    if doc.get("status") == "failed":
        return FAILED, f"{day} 跑過但 failed"
    return UNKNOWN, f"未知狀態 {doc.get('status')}"


def offsite_backup(ctx: Ctx, day: date) -> tuple[str, str]:
    from offsite_receipt import latest
    receipt = latest(ctx.control, ctx.now.timestamp(), day=day)
    if receipt is None:
        return MISSING, "冇備份紀錄"
    if receipt["state"] == "invalid":
        return UNKNOWN, "最近一次備份紀錄無法核實"
    if Path(receipt["path"]).parents[1].name != day.isoformat():
        return MISSING, f"{day} 未有備份紀錄"
    return {"ok": (OK, f"{day} 備份 ok"), "running": (RUNNING, "備份跑緊"),
            "failed": (FAILED, f"{day} 備份 failed")}[receipt["state"]]


def durability(ctx: Ctx, day: date) -> tuple[str, str]:
    paths = sorted((ctx.control / "runs/central" / day.isoformat() / "durability").glob("*.json"))
    if not paths:
        return MISSING, f"{day} 冇 durability 紀錄"
    states = []
    deferred_backups = []
    for path in paths:
        doc = _load_json(path)
        if doc is None or doc.get("target_date") != day.isoformat():
            return UNKNOWN, f"{path.name} 日期唔對"
        states.append(doc.get("status"))
        if doc.get("status") == "deferred":
            backup = doc.get("backup") if isinstance(doc.get("backup"), dict) else {}
            deferred_backups.append(backup)
            copies = [backup.get(k) for k in ("warm", "cold")]
            reasons = [c.get("reason") for c in copies if isinstance(c, dict) and c.get("status") == "deferred"]
            deferred_reason = str(next((r for r in reasons if r), "原因未有記錄"))
    if "succeeded" in states:
        return OK, f"{states}"
    if "deferred" in states:
        # 人手補 WARM 只寫 catalog，不會改排程 run；逐個核對原 snapshot。
        from artifact_archive import artifact_digest
        def archived(backup):
            snapshot = backup.get("snapshot")
            warm, cold = backup.get("warm") or {}, backup.get("cold") or {}
            if not isinstance(snapshot, str) or not snapshot or not isinstance(warm, dict) or not isinstance(cold, dict):
                return False
            if warm.get("status") != "deferred" or (cold.get("status") == "deferred" and cold.get("reason") != "cold root not configured"):
                return False
            for path in (ctx.control / "storage/catalog/records").glob("*.json"):
                try:
                    record = _load_json(path)
                    if not record or record.get("source") != snapshot or not record.get("destination"):
                        continue
                    digest = record.get("source_digest")
                    if (digest and digest == record.get("destination_digest")
                            and Path(snapshot).exists() and Path(record["destination"]).exists()
                            and artifact_digest(Path(snapshot)) == digest
                            and artifact_digest(Path(record["destination"])) == digest):
                        return True
                except (OSError, ValueError, TypeError):
                    continue
            return False
        if deferred_backups and all(archived(backup) for backup in deferred_backups):
            return OK, "原 snapshot 外置碟副本已核實"
        # central_daily_maintenance：本機 D1 snapshot 已驗證，外置碟副本未完成。唔算成功，亦唔重踢
        # （再跑一樣攞唔到外置碟權限；要 foreground ./備份.sh）。
        return DEFERRED, f"本機備份已驗證，外置碟副本未完成（{deferred_reason}）"
    return FAILED, f"{day} 跑過但 {states}"


def _t(text: str) -> time:
    return time.fromisoformat(text)


SLOTS: tuple[Slot, ...] = (
    Slot("au-wong-choi.morning", "AU 早更 10:00", _t("10:00"), _t("11:30"), False, 0, True,
         control_plane("au", "morning", "10:00"), "{d} AU 賽日早更冇更新", "AU 賽日 {d}"),
    Slot("au-wong-choi.midday", "AU 午更 12:00", _t(AU_MIDDAY[2]), AU_MIDDAY_END, False, 0, True,
         control_plane(*AU_MIDDAY), "{d} AU 午更退出馬／場地資料未更新", "AU 賽日 {d}"),
    Slot("au-wong-choi.evening-analyse", "AU 晚更分析 19:00", _t("19:00"), _t("21:30"), False, 0, True,
         control_plane("au", "evening-analyse", "19:00"), "{d} 班 AU 預先分析未有完整成功證據；目標賽日未能確定", "{d} 班 AU 目標賽日未能確定"),
    # 過咗午夜再踢，control plane 會當成第二日班次（12-27 模擬證實），所以 23:50 截。
    Slot("au-wong-choi.evening", "AU 晚更 22:30", _t("22:30"), _t("23:50"), False, 0, True,
         control_plane("au", "evening", "22:30"), "{d} AU 賽果覆盤及下一個賽日發佈未有完整成功證據；目標賽日未能確定，要人手核實",
         "AU 賽日 {d}（覆盤）；發佈目標賽日未能確定"),
    # tennis_daily_schedule.daily()：18:00 班覆盤＋結算前一日
    Slot("tennis-wong-choi.daily", "網球 daily 18:00", _t("18:00"), _t("20:45"), False, 1, True,
         control_plane("tennis", "daily", "18:00"), "網球 {dm1} 賽日結算同 ROI 未更新", "網球賽日 {dm1}"),
    Slot("au-wong-choi.betfair-settle", "AU Betfair 結算 23:45", _t("23:45"), _t("09:00"), True, 1, True,
         betfair_settle, "{d} 及之前未結算 AU 賽日嘅 Betfair 結算延後（7 日內任何一晚成功會自動補返）",
         "AU 賽日 {d} 及之前未結算"),
    Slot("au-wong-choi.mobile-sectionals", "AU 手機分段 04:30", _t("04:30"), _t("08:30"), False, 2, True,
         mobile_sectionals, "{dm1} 及之前 AU 賽日手機分段未完整抓取（{d1} 04:30 班會再抓前 8 日）",
         "AU 賽日 {dm1} 及之前"),
    Slot("nba-wong-choi.warmup", "NBA warmup 19:00", _t("19:00"), _t("20:40"), False, 3, True,
         control_plane("nba", "pregame", "19:00", day_offset=1), "{d1} NBA 賽日出單前冇預熱", "NBA 賽日 {d1}"),
    Slot("central-wong-choi.offsite-backup", "異地備份 04:00", _t("04:00"), _t("18:00"), False, 3, True,
         offsite_backup, "{d} 冇異地備份", "日期 {d}"),
    Slot("central-wong-choi.durability", "durability 03:20／05:20", _t("05:20"), _t("18:00"), False, 3, True,
         durability, "{d} D1 備份未完成", "日期 {d}"),
    Slot("central-wong-choi.data-health", "數據健康 07:45", _t("07:45"), _t("18:00"), False, 3, True,
         data_health, "{d} 冇數據健康報告", "日期 {d}"),
    Slot("central-wong-choi.problem-board", "問題板 09:30", _t("09:30"), _t("18:00"), False, 3, True,
         problem_board, "{d} 問題板未更新", "日期 {d}"),
    # 唔補：21:00 同 21:45 都寫 21:00 slot（control_plane.NBA_ROLE_SLOTS）。21:45＋20 分鐘仲冇成功 = 錯過。
    Slot("nba-wong-choi.production", "NBA 出單 21:00／21:45", _t("21:45"), _t("22:05"), False, 3, False,
         control_plane("nba", "pregame", "21:00", day_offset=1),
         "{d1} NBA 賽日出單流程未有完整成功證據，可能已發部分單；過咗時段唔補", "NBA 賽日 {d1}"),
)


# ───────────────────────── 系統介面（測試用 fake 換走） ─────────────────────────

class System:
    uid = os.getuid()

    def _run(self, cmd: list[str], timeout: float = 30) -> tuple[int, str]:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
            return p.returncode, (p.stdout or "") + (p.stderr or "")
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 127, f"{type(exc).__name__}: {exc}"

    def online(self) -> bool:
        return not unresolved_hosts(ONLINE_HOSTS)

    def installed(self, label: str) -> bool:
        return (Path.home() / "Library/LaunchAgents" / f"{PREFIX}{label}.plist").exists()

    def paused(self) -> frozenset[str]:
        from runtime_launchd import paused_launchd_labels
        return paused_launchd_labels()

    def launchctl(self, label: str) -> tuple[str, int | None]:
        """→ ("loaded", pid 或 None)／("missing", None)／("error", None)。"""
        rc, out = self._run(["launchctl", "print", f"gui/{self.uid}/{PREFIX}{label}"])
        if rc == LAUNCHCTL_NOT_FOUND:
            return "missing", None
        if rc != 0:
            return "error", None
        match = re.search(r"^\s*pid = (\d+)\s*$", out, re.M)
        return "loaded", int(match.group(1)) if match else None

    def kickstart(self, label: str) -> tuple[int, str]:
        # 冇 -k：佢啱啱自己開咗都唔會殺咗重開。
        return self._run(["launchctl", "kickstart", f"gui/{self.uid}/{PREFIX}{label}"])

    def now(self) -> datetime:
        return datetime.now(SYDNEY)

    def notify(self, key: str, text: str, state_dir: Path) -> str:
        # state_dir = <control>/notify_once（共用登記；健康.sh／--pending-notices 預設就係睇呢度）
        import racing_telegram
        return racing_telegram.notify_once(key, text, audience="primary", state_dir=state_dir)


# ───────────────────────── 狀態檔 ─────────────────────────

class StateCorrupt(Exception):
    pass


def load_state(path: Path) -> dict | None:
    """冇檔 → None（新開始）；壞檔 → StateCorrupt。"""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise StateCorrupt(f"{type(exc).__name__}: {exc}") from exc
    if (not isinstance(doc, dict) or not isinstance(doc.get("instances"), dict)
            or not isinstance(doc.get("pending"), list) or not isinstance(doc.get("installed_at"), str)
            or not isinstance(doc.get("notice_batches", []), list)
            or any(not isinstance(b, dict) or not isinstance(b.get("keys"), list)
                   for b in doc.get("notice_batches", []))
            or any(not isinstance(v, dict) or not isinstance(v.get("kicks", []), list)
                   for v in doc["instances"].values())):
        raise StateCorrupt("結構唔啱")
    try:
        _aware(doc["installed_at"])
    except ValueError as exc:
        raise StateCorrupt("installed_at 唔啱") from exc
    return doc


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".state.", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ───────────────────────── 核對 ─────────────────────────

def _evidence(slot: Slot, ctx: Ctx, day: date) -> tuple[str, str]:
    try:
        return slot.evidence(ctx, day)
    except Exception as exc:  # noqa: BLE001 — 證據讀唔到 = 唔知，唔准當漏班亂踢
        return UNKNOWN, f"證據讀唔到：{type(exc).__name__}"


def tick(ctx: Ctx, system: System, state_path: Path, *, dry_run: bool = False,
         slots: tuple[Slot, ...] = SLOTS) -> dict:
    now = ctx.now
    report: dict = {"now": now.isoformat(timespec="minutes"), "rows": [], "kicked": [], "notes": [],
                    "notified": False}
    allow_kick = True
    try:
        state = load_state(state_path)
    except StateCorrupt as exc:
        report["notes"].append(f"狀態檔壞咗（{exc}），今轉唔踢；已另存再重新開始")
        allow_kick = False
        state = None
        if not dry_run:
            state_path.replace(state_path.with_name(f"{state_path.name}.corrupt-{now:%Y%m%d%H%M%S}"))
    if state is None:
        # 新開始：installed_at 之前已經過咗最遲時間嘅班唔報（免得第一轉或者壞檔之後倒數舊帳）
        state = {"version": 1, "installed_at": now.isoformat(), "instances": {}, "pending": []}
    installed_at = _aware(state["installed_at"])
    online = system.online()
    report["online"] = online
    if not online:
        report["notes"].append("冇網：今轉唔踢、唔發通知，等返網")
    paused = system.paused() if online else frozenset()
    today = now.date()
    candidates, busy = [], False
    for slot in slots:
        for day in (today - timedelta(days=1), today):
            due = datetime.combine(day, slot.at, SYDNEY) + DUE_GRACE
            deadline = datetime.combine(day + timedelta(days=int(slot.latest_next_day)), slot.latest, SYDNEY)
            if not slot.kick:
                deadline = due
            key = f"{slot.label}@{day.isoformat()}"
            inst = state["instances"].get(key) or {}
            row = {"key": key, "name": slot.name, "due": f"{due:%m-%d %H:%M}", "deadline": f"{deadline:%m-%d %H:%M}"}
            report["rows"].append(row)
            if now < due:
                row["status"] = "未到時間"
                continue
            if not online:
                row["status"] = "等網重新核對"
                busy = True
                continue
            if inst.get("closed"):
                row["status"] = f"已處理（{inst['closed']}）"
                continue
            if now > deadline + REPORT_WINDOW or deadline < installed_at:
                row["status"] = "太舊／啟用前，唔理"
                continue
            evidence, detail = _evidence(slot, ctx, day)
            row["evidence"], row["detail"] = evidence, detail
            kicks = inst.get("kicks", [])
            if evidence == OK:
                row["status"] = "有成功證據"
                if kicks and not dry_run:
                    state["pending"].append({"key": key, "kind": "recovered" if inst.get("started") else "observed",
                                             "text": f"{_which(slot, day)}（嘗試 {len(kicks)} 次，啟動 {len(inst.get('started', []))} 次）"
                                                     f"；受影響：{_fmt(slot.affects, day)}"})
                inst["closed"] = "recovered" if kicks else "ok"
                state["instances"][key] = inst
                # 之前記低嘅 deferred 未入批就撤回（其後已成功）
                state["pending"] = [p for p in state["pending"] if not (p["key"] == key and p["kind"] == DEFERRED)]
                continue
            if evidence == DEFERRED:
                row["status"] = f"唔補：{detail}"
                if not dry_run and not inst.get("deferred_noted"):
                    tried = f"（嘗試 {len(kicks)} 次，啟動 {len(inst.get('started', []))} 次）" if kicks else ""
                    state["pending"].append({"key": key, "kind": DEFERRED,
                                             "text": f"{_which(slot, day)}{tried}：{detail}；受影響：{_fmt(slot.affects, day)}"})
                    inst["deferred_noted"] = True
                if now >= deadline:
                    inst["closed"] = DEFERRED
                state["instances"][key] = inst
                continue
            pid = None
            loaded, pid = system.launchctl(slot.label)
            row["launchctl"] = loaded
            if loaded == "error":
                row["status"] = "launchctl error，未能核對"
                busy = True
                continue
            if evidence == RUNNING and not pid:
                evidence = HANDLED if slot.kick else FAILED
                detail += "；launchd 冇 pid"
            if pid:
                row["status"] = f"跑緊（pid {pid}）" if pid else "跑緊"
                busy = busy or bool(kicks)
                continue
            if slot.kick and now < deadline:
                if evidence not in KICKABLE:
                    row["status"] = "唔補（交返原有機制）"
                elif len(kicks) >= MAX_KICKS_PER_SLOT:
                    row["status"] = f"已補 {len(kicks)} 次，唔再補"
                elif not online:
                    row["status"] = "等網"
                    busy = True
                elif f"{PREFIX}{slot.label}" in paused or not system.installed(slot.label):
                    row["status"] = "刻意暫停／未安裝，唔郁"
                elif row.get("launchctl") != "loaded":
                    row["status"] = f"launchctl {row.get('launchctl')}，唔郁"
                else:
                    row["status"] = "可補"
                    candidates.append((slot.priority, deadline, slot, key, row))
                    busy = True
                continue
            # 過咗最遲時間（或者唔補班到咗判斷時間）
            which, impact = _which(slot, day), _fmt(slot.impact, day)
            if not slot.kick and evidence not in (OK, RUNNING, UNKNOWN):
                kind, text = "missed", f"{which}：{impact}"
            elif slot.kick and kicks:
                kind, text = "gave_up", f"{which}：嘗試 {len(kicks)} 次，啟動 {len(inst.get('started', []))} 次，未完整成功（{detail}）；受影響：{_fmt(slot.affects, day)}，需人手核實實際完成情況"
            elif slot.kick and evidence in KICKABLE | {PARTIAL}:
                kind, text = "missed", f"{which}：過咗最遲 {deadline:%Y-%m-%d %H:%M} 未能補 — {impact}；{detail}"
            else:
                row["status"] = "過咗最遲時間（交返原有機制／未能核對）"
                if evidence == UNKNOWN:
                    report["notes"].append(f"{which} 未能自動核對：{detail}（受影響：{_fmt(slot.affects, day)}）")
                inst["closed"] = "not_ours"
                state["instances"][key] = inst
                continue
            row["status"] = f"錯過咗（{kind}）"
            if not dry_run:
                state["pending"].append({"key": key, "kind": kind, "text": text})
            inst["closed"] = kind
            state["instances"][key] = inst

    # 補跑：先記數再踢（中途死咗都唔會超額）
    candidates.sort(key=lambda c: (c[0], c[1]))
    for _prio, deadline, slot, key, row in candidates[:MAX_KICKS_PER_TICK] if allow_kick else []:
        if dry_run:
            row["status"] = "可補（dry-run 唔踢）"
            continue
        # 核對期間（launchctl／讀證據）可能過咗截止：真正啟動前用真時鐘再驗一次，唔記名額
        if system.now() >= deadline:
            row["status"] = "啟動前已到最遲時間，唔踢（下轉當錯過處理）"
            continue
        inst = state["instances"].setdefault(key, {})
        inst.setdefault("kicks", []).append(now.isoformat(timespec="seconds"))
        save_state(state_path, state)
        rc, out = system.kickstart(slot.label)
        if rc == 0:
            inst.setdefault("started", []).append(now.isoformat(timespec="seconds"))
            report["kicked"].append(slot.label)
        else:
            inst["last_error"] = f"kickstart rc={rc}: {out.strip()[-200:]}"
        row["status"] = "已 kickstart" if rc == 0 else f"kickstart 失敗 rc={rc}"

    # 通知：每批一個 notify_once key，登記喺共用 <control>/notify_once（健康.sh／--pending-notices 見到）。
    # 批次互不阻塞：送達不明嘅批交 notify_once 待人手核實，佢啲事件唔再排；之後嘅新事件照開新批。
    batches = state.setdefault("notice_batches", [])
    in_batch = {k for b in batches for k in b.get("keys", [])}
    # 已過截止並標記 closed 嘅 deferred，封批前仍須核對人手補回嘅副本。
    for item in list(state["pending"]):
        if item.get("kind") == DEFERRED:
            try:
                day = date.fromisoformat(item["key"].rsplit("@", 1)[1])
                if durability(ctx, day)[0] == OK:
                    state["pending"].remove(item)
            except (OSError, ValueError, KeyError, TypeError):
                pass
    pending = state["pending"]
    evening_labels = {slot.label for slot in slots if slot.at >= time(18)}
    def evening_day(item):
        label, _, day = item.get("key", "").rpartition("@")
        return day if label in evening_labels else None
    # 同一晚只開一批（封存時已佔用；sent_evenings 沿用舊名）
    claimed = set(state.get("sent_evenings", [])) | {e for b in batches for e in b.get("evenings", [])}
    fresh = [p for p in pending if p["key"] not in in_batch]
    eligible = [p for p in fresh if evening_day(p) not in claimed]
    if len(eligible) != len(fresh):
        report["notes"].append("同晚已通知，遲到事件留待人手核實")
    # 晚間班包括翌朝 09:00 截止嘅 Betfair；等齊先封存摘要。
    wait_evening = any(
        evening_day(p) and now < datetime.combine(date.fromisoformat(evening_day(p)) + timedelta(days=1),
                                                  time(9), SYDNEY)
        for p in eligible
    )
    # 只有補跑成功／錯過先開批；durability deferred 淨係跟埋下一批講
    trigger = any(p.get("kind") != DEFERRED for p in eligible)
    if trigger and online and not busy and not dry_run and not wait_evening:
        # 先封存批次，避免發送後、保存前中斷，下一轉用另一個 key 或內容重發。
        keys = sorted(p["key"] for p in eligible)
        digest = hashlib.sha256("\n".join(keys).encode()).hexdigest()
        batches.append({"key": "missed-slot:" + digest, "keys": keys, "created": now.isoformat(),
                        "text": render(eligible, report["notes"], now),
                        "evenings": sorted({evening_day(p) for p in eligible if evening_day(p)})})
        save_state(state_path, state)
    if online and not dry_run:
        for batch in list(batches):
            outcome = system.notify(batch["key"], batch["text"], ctx.control / "notify_once")
            done = set(batch["keys"])
            if outcome == "sent":
                report["notified"] = True
                batches.remove(batch)
                state["pending"] = [p for p in state["pending"] if p["key"] not in done]
                state["sent_evenings"] = sorted(set(state.get("sent_evenings", [])) | set(batch.get("evenings", [])))
            elif outcome == "pending":
                # 唔重發；保留批次只為咗人手核實成 unsent 之後 notify_once 會補發
                state["pending"] = [p for p in state["pending"] if p["key"] not in done]
                report["notes"].append(f"Telegram 送達未能確定（{batch['key'][:20]}…），已登記 notify_once 待人手核實")
            else:
                report["notes"].append("Telegram 確定未送出，下轉再試")
        state["sent_evenings"] = sorted(set(state.get("sent_evenings", []))
                                        | {e for b in batches for e in b.get("evenings", [])})
    report["pending"] = list(state["pending"])
    old = (now - timedelta(days=KEEP_DAYS)).isoformat()
    state["notice_batches"] = [b for b in batches if str(b.get("created") or now.isoformat()) >= old]
    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    state["instances"] = {k: v for k, v in state["instances"].items() if k.rsplit("@", 1)[-1] >= cutoff}
    state["pending"] = [p for p in state["pending"]
                        if p.get("kind") != DEFERRED or p["key"].rsplit("@", 1)[-1] >= cutoff]
    if not dry_run:
        save_state(state_path, state)
    return report


def render(pending: list[dict], notes: list[str], now: datetime) -> str:
    """每項都寫明「YYYY-MM-DD 班 名」同受影響賽日；唔用相對日期（可能隔夜先發）。"""
    groups = {"recovered": "✅ 補跑成功", "missed": "❌ 錯過咗、補唔返", "gave_up": "⚠️ 補咗仍未成功", "observed": "ℹ️ 其後有成功證據（未能確認由補跑啟動）",
              DEFERRED: "⚠️ 唔算成功、唔重踢（要人手核實外置碟副本）"}
    lines = [f"🔁 漏班核對（核對時間 {now:%Y-%m-%d %H:%M} 悉尼）"]
    for kind, title in groups.items():
        items = [p["text"] for p in pending if p.get("kind") == kind]
        if items:
            lines.append(f"{title}：")
            lines += [f"  • {t}" for t in items]
    lines += [f"  ⚠️ {n}" for n in notes if "未能自動核對" in n]
    lines.append("未能自動核對（冇收入補跑）：" + "、".join(UNVERIFIED))
    manual = any(p.get("kind") in ("missed", "gave_up", DEFERRED) for p in pending)
    lines.append("要人手：" + ("有，睇上面 ❌／⚠️" if manual else "冇"))
    return "\n".join(lines)


def _default_ctx() -> Ctx:
    from hypothesis_judge import control_root
    sched = Path(os.environ.get("WC_SCHEDULER_ROOT", "/Users/imac/wongchoi-scheduler"))
    return Ctx(control=control_root(), aud=sched / ".agents/skills/au_racing/au_daily_auto",
               now=datetime.now(SYDNEY))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if os.environ.get(ENV_SWITCH, "1").strip().lower() in ("0", "false", "off", "no"):
        print(f"漏班核對已關（{ENV_SWITCH}=0）")
        return 0
    ctx = _default_ctx()
    folder = ctx.control / "missed_slot_catchup"
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("另一轉漏班核對跑緊，今轉跳過")
            return 0
        report = tick(ctx, System(), folder / "state.json", dry_run=args.dry_run)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"== 漏班核對 {report['now']} 有網={report['online']}{' (dry-run)' if args.dry_run else ''}")
        for row in report["rows"]:
            extra = f"  [{row['evidence']}] {row.get('detail', '')}" if "evidence" in row else ""
            print(f"  {row['key']:48s} 預定+20 {row['due']}  最遲 {row['deadline']}  {row['status']}{extra}")
        for note in report["notes"]:
            print(f"  ⚠️ {note}")
        if report["kicked"]:
            print("  已 kickstart：" + "、".join(report["kicked"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
