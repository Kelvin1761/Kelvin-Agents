#!/usr/bin/env python3
"""排程自動維修（Kelvin 2026-11-25：「scheduler 有問題你可以自動幫我維修」）。

只修**已知形狀**嘅故障，每樣都係冪等、每個 job 每日有上限，預設 dry-run（淨係講會做咩）：

  1. `REPAIR_SAFE` 入面嘅 tick job 冇 load（launchctl 明確答「service 唔存在」，exit 113）但
     `~/Library/LaunchAgents/<label>.plist` 喺度 → `launchctl bootstrap`。要連續兩輪（≥25 分鐘）
     都見到先做。`launchctl disable` 咗、`self_repair_ignore.json`、`WongChoiControl/paused-launchd/`
     入面有嘅唔郁。日曆 slot job 冇 load → 只診斷。launchctl 其他錯誤 → 只診斷，唔當冇 load。
  2. `REPAIR_SAFE` 入面嘅 tick job 輸出過期 + 已 load + 冇跑緊 → `launchctl kickstart` 一次（冇 `-k`）。
     呢啲 job 自己有 flock 防重疊、自己決定做唔做。主排程 flock 有人開住就等。
     日曆 slot job（AU morning、HKJC prerace、NBA production…）唔 kickstart —— slot 由觸發時間決定。
  3. 內置碟淨 < 10GB → 只跑現成安全清理：`compress_data_root.py`（APFS 透明壓縮，內容唔變）同
     `offload_prediction_snapshots.py`（sha256 驗完先刪本機；外置碟冇掛載就唔跑）。
  其他一律只診斷：寫診斷包去 `WongChoiControl/self_repair/<日期>/`，live 模式同一 job 每日只發一條
  primary Telegram。死 PID 嘅鎖 holder 紀錄都只係診斷（附人手命令）—— 自動刪有 TOCTOU 競態。

安全閘（Sol 覆核 2026-11-25）：
  * 整個 run 揸 `self_repair.lock` flock；第二個 instance 即走。
  * 每日上限喺**動手之前**先原子寫落 state；中途 crash 都唔會重做。
  * state 檔讀唔到／壞咗 → 拒絕動手（只診斷 + 通知），唔會當空白重新開始。
  * release／activation 進行中（auto-release flock 有人開住、holder pid 仲生、或者 activation-recovery
    啱啱有新 snapshot）→ 一樣都唔郁。
  * `--allow-llm-diagnosis`（預設關，只喺 --live）：detached worktree 入面開 `self_repair_triage.py` ——
    Hydrogen（唯讀）診斷、Python 核證據、分流去「Opus 收貨」或者「升 Opus 處理」；輸出 diagnosis markdown，唔會改檔、唔會跑命令。

永遠唔會：改 code、merge、部署、改 plist 內容、掂 secrets、刪資料。

    python3 self_repair.py              # dry-run（預設；寫 latest-dryrun.json）
    python3 self_repair.py --live       # 真係做（寫 latest.json）
    python3 self_repair.py --json
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / ".agents/skills"))
from shared_wong_choi import network_readiness  # noqa: E402
import job_freshness  # noqa: E402
import self_repair_triage  # noqa: E402

HOME = Path.home()
CONTROL = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT", HOME / "WongChoiData" / "WongChoiControl"))
LAUNCH_AGENTS = HOME / "Library" / "LaunchAgents"
PREFIX = "com.antigravity."
SCHED = job_freshness.SCHED
EXTERNAL_DISK = Path("/Volumes/Kelvin Hardisk 1")
MAIN_REPO = Path("/Users/imac/Antigravity-repo")

LAUNCHCTL_NOT_FOUND = 113  # "Could not find service"
DISK_MIN_GB = 10.0
UNLOADED_CONFIRM_SECONDS = 25 * 60
ACTIVATION_RECENT_SECONDS = 2 * 3600
DAILY_LIMIT = {"bootstrap": 2, "kickstart": 1, "cleaner": 1, "llm": 6}
STATE_KEEP_DAYS = 14
LOCK_STARVATION_STREAK = job_freshness.LOCK_STARVATION_STREAK  # 同一 job 連續 N 輪見到新嘅撞鎖 run = 餓死，要報
SUMMARY_HOUR = 20                    # 淨係 benign／pending 嘅日子，本機 20:00 後發一次每日摘要
VERIFY_OK_STATES = {"ok", "succeeded", "complete", "completed"}
VERIFY_WAIT_STATES = {"ready", "running", "dormant", "pending", "queued", "started"}
LOG_APPROX_WINDOW = 600.0            # 冇 manifest（純 log job）：以檔案最後寫入前 10 分鐘估算

# 唯一可以自動 bootstrap／kickstart 嘅 job：StartInterval／密集日曆 tick，有自己 flock，晚咗開一次唔會雙重做嘢。
REPAIR_SAFE: dict[str, str] = {
    "au-wong-choi.betfair-snapshot": "60 秒 tick，只讀 Betfair 快照",
    "au-wong-choi.bot": "120 秒 poll，bot 自己 flock",
    "hkjc-wong-choi.intraday": "15 分鐘 tick，HKJC 全域 flock（有界等待）",
    "hkjc-wong-choi.recovery": "30 分鐘復原 tick，本身就係重試",
    "nba-wong-choi.postgame": "15 分鐘 incremental，flock + notify_once 去重",
    "tennis-wong-choi.betfair": "15 分鐘 tick，tennis_betfair_tick.lock flock；決定凍結唔會重做",
    "tennis-wong-choi.preclose": "30 分鐘 tick，自己 flock",
    "tennis-wong-choi.settle": "結算 tick，自己 flock、已結算唔重做",
    "central-wong-choi.durability": "central-durability.lock flock，冪等備份",
}
KICKSTART_SAFE = REPAIR_SAFE  # 舊名

# 主排程 flock：有人開住 = 主 pipeline 跑緊，唔好 kickstart 搶資源（等下一輪）。
PRODUCTION_LOCKS = [
    HOME / "WongChoiData" / "Wong Choi Horse Race Analysis" / "AU_Racing" / ".au_daily_schedule.lock",
    SCHED / ".agents/skills/hkjc_racing/hkjc_daily_auto/state/hkjc_daily_state.lock",
    SCHED / ".agents/skills/nba/nba_daily_auto/state/nba_daily_schedule.lock",
    SCHED / "tennis-wong-choi/data/logs/tennis_daily_schedule.lock",
]

# (holder 紀錄, 佢對應嘅 flock 檔)。只診斷，唔自動刪。
HOLDER_RECORDS = [
    (CONTROL / "auto-release.lock.json", CONTROL / "auto-release.lock"),
    (SCHED / ".agents/skills/hkjc_racing/hkjc_daily_auto/state/hkjc_daily_state.lock.holder",
     SCHED / ".agents/skills/hkjc_racing/hkjc_daily_auto/state/hkjc_daily_state.lock"),
]


class StateCorrupt(Exception):
    pass


# ───────────────────────── 系統介面（測試用 fake 換走） ─────────────────────────

class System:
    """所有郁到機器嘅嘢都經呢度；測試換 FakeSystem，唔會真係叫 launchctl。"""

    uid = os.getuid()

    def unresolved_network_hosts(self) -> list[str]:
        return network_readiness.unresolved_hosts(network_readiness.ONLINE_HOSTS)

    def worktree_unremovable(self, wt: Path) -> str | None:
        import self_repair_triage as triage
        return triage.removable_self_repair_worktree(wt)

    def _run(self, cmd: list[str], timeout: float = 30) -> tuple[int, str]:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=timeout)
            return p.returncode, (p.stdout or "") + (p.stderr or "")
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 127, f"{type(exc).__name__}: {exc}"

    def installed_plists(self) -> dict[str, Path]:
        return {p.name[len(PREFIX):-len(".plist")]: p for p in sorted(LAUNCH_AGENTS.glob(f"{PREFIX}*.plist"))}

    def launchctl_print(self, label: str) -> tuple[str, dict | str | None]:
        """→ ("loaded", info) ／ ("missing", None) ／ ("error", 訊息)。只有 exit 113 先算冇 load。"""
        rc, out = self._run(["launchctl", "print", f"gui/{self.uid}/{PREFIX}{label}"])
        if rc == 0:
            return "loaded", parse_launchctl_print(out)
        if rc == LAUNCHCTL_NOT_FOUND:
            return "missing", None
        return "error", f"launchctl print rc={rc}: {out.strip()[-200:]}"

    def disabled_labels(self) -> set[str] | None:
        rc, out = self._run(["launchctl", "print-disabled", f"gui/{self.uid}"])
        if rc != 0:
            return None  # 唔知邊個 disable 咗 → 唔好 bootstrap
        return {m.group(1)[len(PREFIX):] for m in re.finditer(r'"([^"]+)"\s*=>\s*(?:disabled|true)', out)
                if m.group(1).startswith(PREFIX)}

    def paused_labels(self) -> set[str]:
        folder = CONTROL / "paused-launchd"
        # 只認 "<label>.plist"；".plist.reinstalled-…"／".plist.bak" 係存檔，唔係暫停標記
        return ({p.name[len(PREFIX):-len(".plist")] for p in folder.glob(f"{PREFIX}*.plist") if p.is_file()}
                if folder.is_dir() else set())

    def bootstrap(self, plist: Path) -> tuple[int, str]:
        return self._run(["launchctl", "bootstrap", f"gui/{self.uid}", str(plist)])

    def kickstart(self, label: str) -> tuple[int, str]:
        # 冇 -k：如果佢啱啱自己開咗，唔會殺咗佢重開。
        return self._run(["launchctl", "kickstart", f"gui/{self.uid}/{PREFIX}{label}"])

    def file_in_use(self, path: Path) -> bool:
        """有冇任何 process 開住呢個檔（flock 持有者一定開住）。唔試攞鎖 —— 試攞會令真 job skip。"""
        if not path.exists():
            return False
        rc, out = self._run(["/usr/sbin/lsof", "-t", "--", str(path)], timeout=20)
        return rc == 0 and bool(out.strip())

    def pid_alive(self, pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def process_start_token(self, pid: int) -> str | None:
        # Use the same stable OS identity recorded in RunManifest.create.
        sys.path.insert(0, str(REPO / '.agents' / 'skills'))
        from shared_wong_choi.research_liveness import probe_process_start_token
        return probe_process_start_token(pid)

    def newest_mtime(self, folder: Path) -> float | None:
        try:
            return max((p.stat().st_mtime for p in folder.iterdir()), default=None)
        except OSError:
            return None

    def disk_free_gb(self) -> float:
        return shutil.disk_usage("/System/Volumes/Data" if Path("/System/Volumes/Data").exists() else "/").free / 1e9

    def is_mounted(self, path: Path) -> bool:
        return os.path.ismount(path)

    def run_cleaner(self, cmd: list[str]) -> tuple[int, str]:
        return self._run(cmd, timeout=1900)

    def tail(self, path: Path, lines: int = 80) -> str:
        try:
            with path.open("rb") as fh:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 64_000))
                text = fh.read().decode("utf-8", "replace")
        except OSError as exc:
            return f"(讀唔到 {path}：{type(exc).__name__})"
        return "\n".join(text.splitlines()[-lines:])

    def newest_output(self, patterns: list[str]):
        return job_freshness.newest(patterns)

    def read_json(self, path: str) -> dict | None:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def mtime(self, path: Path) -> float | None:
        try:
            return path.stat().st_mtime
        except OSError:
            return None

    def commit_deployed(self, sha: str) -> bool:
        """修正 commit 已經喺生產 scheduler checkout 入面（祖先 of HEAD）。"""
        rc, _ = self._run(["git", "-C", str(SCHED), "merge-base", "--is-ancestor", sha, "HEAD"], timeout=20)
        return rc == 0

    def send_telegram(self, text: str) -> dict:
        sys.path.insert(0, str(REPO / ".agents/skills/shared_racing/scripts"))
        import racing_telegram  # noqa: PLC0415
        return racing_telegram.send_message(text, audience="primary")

    def spawn_llm(self, cmd: list[str], cwd: Path, out: Path) -> int:
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("a", encoding="utf-8") as fh:
            proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=fh,
                                    stderr=subprocess.STDOUT, start_new_session=True)
        return proc.pid


_LOG_TS_RE = re.compile(r"(\d{4}[-/]\d{2}[-/]\d{2})[T ](\d{2}:\d{2}:\d{2})(?:[.,](\d{1,9}))?\s?(Z|[+-]\d{2}:?\d{2})?")
_ERR_CLASS_RE = re.compile(r"\b([A-Z][A-Za-z0-9_]*(?:Error|Exception|Timeout|Interrupt|Exit))\b")


def _line_ts(line: str) -> float | None:
    """行頭（前 48 個字）嘅時間戳 → epoch。支援 ISO／`YYYY-MM-DD`/`YYYY/MM/DD HH:MM:SS`／有冇時區；
    冇時區當本機時間。唔係行頭嘅日期（訊息內文）唔認。"""
    m = _LOG_TS_RE.search(line[:48])
    if not m:
        return None
    day, clock, frac, tz = m.groups()
    day = day.replace("/", "-")
    text = f"{day}T{clock}" + (f".{frac[:6]}" if frac else "")
    if tz:
        tz = "+00:00" if tz == "Z" else (tz if ":" in tz else tz[:3] + ":" + tz[3:])
        text += tz
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.timestamp()


def run_window(manifest: dict | None) -> tuple[float, float | None] | None:
    """run manifest → (開始, 結束)。結束冇（仲跑緊）= None（開放）。冇 manifest 但知 log 最後寫入時間 = 估算窗。"""
    if not manifest:
        return None
    started, completed = manifest.get("started_at"), manifest.get("completed_at")
    if not started and manifest.get("text"):      # 舊格式：manifest["text"] 係 JSON 文字
        try:
            data = json.loads(manifest["text"])
            started, completed = data.get("started_at"), data.get("completed_at")
        except (TypeError, ValueError, AttributeError):
            pass
    start = _parse_iso_ts(started)
    if start is not None:
        return start, _parse_iso_ts(completed)
    approx = manifest.get("approx_end")
    if isinstance(approx, (int, float)):
        return approx - LOG_APPROX_WINDOW, float(approx)
    return None


def _historical_cutoff(manifest: dict | None) -> tuple[str | None, float | None]:
    """Return verifiable (iso_timestamp, epoch) lower bound for a historical run."""
    end = (manifest or {}).get("completed_at")
    end_ts = _parse_iso_ts(end)
    if end_ts is not None:
        return str(end), end_ts
    approx = (manifest or {}).get("approx_end")
    if isinstance(approx, (int, float)):
        ts = float(approx)
        return _iso(ts), ts
    return None, None


MANIFEST_ERROR_KEYS = ("errors", "error", "problem", "colab_db_error")   # 後三個係 Colab 隊列狀態檔嘅單數寫法


def diagnostic_manifest_text(data: dict) -> str:
    """Keep the important failure fields before the bounded remainder."""
    keys = MANIFEST_ERROR_KEYS + ("warnings", "retries", "cloudflare_deployment", "status", "state", "failed_step")
    important = {key: data[key] for key in keys if key in data}
    remaining = {key: value for key, value in data.items() if key not in keys}
    other = json.dumps(remaining, ensure_ascii=False, indent=1).splitlines()
    return json.dumps(important, ensure_ascii=False, indent=1) + "\n" + "\n".join(other[-200:])


def last_log_section(text: str, manifest: dict | None = None) -> str:
    """Use the last explicit run header; without a verifiable current header, omit old history."""
    lines = text.splitlines()
    end, end_ts = _historical_cutoff(manifest)
    headers = [i for i, line in enumerate(lines) if re.match(r"^== .*offsite backup", line, re.I)]
    if headers:
        last_idx = headers[-1]
        if manifest is None:
            return "\n".join(lines[last_idx:])
        if end_ts is not None:
            m = re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", lines[last_idx])
            hdr_ts = _parse_iso_ts(m.group(1)) if m else None
            if hdr_ts is not None and hdr_ts >= end_ts:
                return "\n".join(lines[last_idx:])
    return recent_log(text, {"started_at": end} if end else None)


def recent_log(text: str, manifest: dict | None, file_mtime: float | None = None) -> str:
    """只保留屬於本次 run 嘅 log（開始 ≤ 行頭時間戳 ≤ 結束，前後留少少誤差）。
    冇時間戳嘅行（traceback、續行）跟住上一行有時間戳嘅行去留，所以 traceback 會連埋。
    成份 log 都冇時間戳（共用 stderr）：run 開始時冇記低檔案位置，分唔到邊啲係本次 run 寫嘅 = 唔收（fail closed）。
    `file_mtime` 只係保留參數，唔再用嚟收尾段。結束時間之後嘅行一律唔收。"""
    win = run_window(manifest)
    if win is None:
        return "(無可靠 run 開始時間，省略 log)"
    start, end = win
    lo = start                                     # 嚴格由 manifest 開始時間起（唔收前一輪）
    hi = end                                       # 結束後一行都唔收（冇容差）
    lines = text.splitlines()
    stamps = [_line_ts(ln) for ln in lines]
    keep: list[str] = []
    if any(t is not None for t in stamps):
        inside = False
        for ln, ts in zip(lines, stamps):
            if ts is not None:
                inside = ts >= lo and (hi is None or ts <= hi)
            if inside:
                keep.append(ln)
    return "\n".join(keep[-120:]) if keep else "(無可核實屬於本次 run 嘅 log)"


def error_class(*texts: str | None) -> str:
    """診斷包入面最後一個 Xxx(Error|Exception|Timeout…) 類別；冇 = "none"。"""
    found = "none"
    for text in texts:
        for m in _ERR_CLASS_RE.finditer(text or ""):
            found = m.group(1)
    return found


def cause_fingerprint(cause: dict) -> str:
    key = json.dumps([cause.get("label"), cause.get("state"), cause.get("exit"), cause.get("error")],
                     ensure_ascii=False)
    return hashlib.sha256(key.encode()).hexdigest()


def parse_launchctl_print(text: str) -> dict:
    """頂層 state／pid／last exit code／signal。子區段（endpoints…）入面都有 `state =`，所以攞第一個。"""
    info: dict = {"loaded": True, "state": None, "pid": None, "last_exit": None, "last_signal": None}
    for line in text.splitlines():
        s = line.strip()
        if info["state"] is None and s.startswith("state = "):
            info["state"] = s.split("=", 1)[1].strip()
        elif info["pid"] is None and s.startswith("pid = "):
            v = s.split("=", 1)[1].strip()
            info["pid"] = int(v) if v.isdigit() else None
        elif info["last_exit"] is None and s.startswith("last exit code = "):
            m = re.match(r"-?\d+", s.split("=", 1)[1].strip())  # 「75: EX_TEMPFAIL」
            info["last_exit"] = int(m.group(0)) if m else None
        elif info["last_signal"] is None and s.startswith("last terminating signal = "):
            sig = s.split("=", 1)[1].strip()
            if sig and sig.lower() not in {"(never exited)", "none", "0"}:
                info["last_signal"] = sig
    info["running"] = info["state"] == "running" or info["pid"] is not None
    return info


# ───────────────────────── state（每日上限） ─────────────────────────

def load_state(path: Path) -> dict:
    """冇檔 = 新開始；有檔但讀唔到／唔係 JSON object = StateCorrupt（唔准當空白）。"""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StateCorrupt(f"{type(exc).__name__}: {exc}") from exc
    if not isinstance(data, dict):
        raise StateCorrupt(f"state 唔係 object：{type(data).__name__}")
    return data


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat()


def _parse_iso_ts(val: str | None) -> float | None:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.astimezone()
        return dt.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _fresh_run_ts(fresh: dict | None, now: float) -> float | None:
    if not isinstance(fresh, dict):
        return None
    ts = _parse_iso_ts(fresh.get("run_at"))
    if ts is not None:
        return ts
    age_hours = fresh.get("age_hours")
    if isinstance(age_hours, (int, float)) and not isinstance(age_hours, bool):
        return now - float(age_hours) * 3600
    return None


def prune_state(state: dict, today: str) -> dict:
    # 舊格式先需要從 notified 遷移；空字典係有效新格式，唔可以重新回填舊事故。
    if "first_seen_migrated" not in state and "incident_first_seen" in state:
        state["first_seen_migrated"] = True
    cutoff = (datetime.fromisoformat(today) - timedelta(days=STATE_KEEP_DAYS)).date().isoformat()
    for key in ("actions", "notified", "daily_stats"):
        state[key] = {d: v for d, v in (state.get(key) or {}).items() if d >= cutoff}
    members = state.setdefault("network_outage_runs", {})
    if not isinstance(members, dict) or not all(
            isinstance(label, str) and type(ts) in (int, float) and math.isfinite(ts) and ts >= 0
            for label, ts in members.items()):
        raise StateCorrupt("斷網核對名單格式唔啱")
    state.setdefault("unloaded_seen", {})
    state.setdefault("pending_verification", {})
    state.setdefault("incident_first_seen", {})
    state.setdefault("rejected_commits", {})
    state.setdefault("lock_streak", {})
    state.setdefault("llm_by_label", {})
    state.setdefault("verification_outbox", [])
    raw_rec = state.get("recovery_outbox")
    state["recovery_outbox"] = [k for k in raw_rec if isinstance(k, str)] if isinstance(raw_rec, list) else []
    llm_cut = datetime.fromisoformat(today).timestamp() - 8 * 86400
    state["llm_fingerprints"] = {k: v for k, v in (state.get("llm_fingerprints") or {}).items()
                                 if isinstance(v, (int, float)) and v >= llm_cut}
    return state


def atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)


@dataclass
class Report:
    dry_run: bool
    today: str
    actions: list = field(default_factory=list)      # 做咗／會做嘅修理
    skipped: list = field(default_factory=list)      # 見到但唔郁（同埋原因）
    unknown: list = field(default_factory=list)      # 要人／LLM 睇
    notes: list = field(default_factory=list)
    summary: dict = field(default_factory=dict)
    summary_line: str = ""

    def as_dict(self) -> dict:
        return {"dry_run": self.dry_run, "date": self.today, "actions": self.actions,
                "skipped": self.skipped, "unknown": self.unknown, "notes": self.notes,
                "summary": self.summary, "summary_line": self.summary_line}


class SelfRepair:
    def __init__(self, system: System | None = None, *, dry_run: bool = True, now: float | None = None,
                 control: Path = CONTROL, freshness=job_freshness.check,
                 allow_llm: bool = False, holder_records=None, summary_hour: int = SUMMARY_HOUR,
                 worktree_root: Path | None = None):
        self.sys = system or System()
        # 只有生產 control root 先預設掃真 worktree；測試用臨時 control 唔會郁真 repo。
        self.worktree_root = worktree_root or (MAIN_REPO / ".claude" / "worktrees" if control == CONTROL else None)
        self.dry_run = dry_run
        self.now = time.time() if now is None else now
        self.today = datetime.fromtimestamp(self.now).date().isoformat()
        self.control = control
        self.state_path = control / "self_repair_state.json"
        self.alert_path = control / "self_repair" / "alert_state.json"
        self.alert_state = {}
        self._alerts_loaded = False
        self.resolved_alerts = set()
        self._shadow_observations = []
        def observed_freshness(label, at):
            result = freshness(label, at)
            if isinstance(result, dict) and result.get('manifest_path'):
                self._shadow_observations.append((label, result['manifest_path']))
            return result
        self.freshness = observed_freshness
        self.allow_llm = allow_llm
        self.holder_records = HOLDER_RECORDS if holder_records is None else holder_records
        self.report = Report(dry_run=dry_run, today=self.today)
        self.frozen_reason: str | None = None  # 有值 = 今輪一律唔動手
        self._pending_probe: dict[str, tuple[str, dict | str | None, dict | None]] = {}
        self.summary_hour = summary_hour
        self._missing_hosts: list[str] | None = None
        self._fetch_ok: bool | None = None
        try:
            self.state = prune_state(load_state(self.state_path), self.today)
            self.state_ok = True
        except StateCorrupt as exc:
            self.state = prune_state({}, self.today)
            self.state_ok = False
            self.frozen_reason = f"state 檔壞咗（{exc}）"
            self.report.unknown.append({"label": "self_repair.state", "reason":
                                        f"{self.state_path} 讀唔到：{exc}。今輪唔動手；人手睇完先刪／修個檔"})

    def _load_alert_state(self) -> dict:
        try:
            data = load_state(self.alert_path)
        except StateCorrupt:
            return {}
        def valid(v):
            try:
                return valid_entry(v)
            except (OverflowError, ValueError, TypeError):
                return False
        def valid_entry(v):
            return (isinstance(v, dict) and isinstance(v.get("fingerprint"), str)
                    and all(isinstance(v.get(k), (int, float)) and not isinstance(v.get(k), bool)
                            and math.isfinite(v[k]) and v[k] >= 0
                            for k in ("last_sent", "first_seen", "severity"))
                    and ("last_seen" not in v or (isinstance(v["last_seen"], (int, float))
                         and not isinstance(v["last_seen"], bool) and math.isfinite(v["last_seen"])
                         and v["last_seen"] >= 0)))
        return {k: v for k, v in data.items() if valid(v)}

    def _clear_alert_state(self, label: str) -> list[str]:
        if not self._alerts_loaded:
            self.alert_state = self._load_alert_state()
            self._alerts_loaded = True
        targets = (label, f"{label}:lock_starvation")
        removed = [key for key in targets if key in self.alert_state]
        if not removed:
            return []
        updated = {k: v for k, v in self.alert_state.items() if k not in targets}
        if not self.dry_run:
            atomic_write(self.alert_path, updated)
        self.alert_state = updated
        return removed

    def _resolve_alert(self, label: str) -> None:
        if label in self.state.get("incident_ledger", {}) or label in self.state["incident_first_seen"]:
            self._safe_ledger_event(label, "resolved")
            self.state.get("incident_ledger", {}).pop(label, None)
        self.state["incident_first_seen"].pop(label, None)
        self.state.get("incident_seeds", {}).pop(label, None)
        self._resolve_llm(label)
        self.resolved_alerts.add(label)
        if not self._alerts_loaded:
            self.alert_state = self._load_alert_state()
            self._alerts_loaded = True
        keys = [key for key in (label, f"{label}:lock_starvation") if key in self.alert_state]
        if not keys:
            return
        pending_ok = {ev.get("label") for ev in (self.state.get("verification_outbox") or []) if ev.get("kind") == "ok"}
        if label not in pending_ok:
            outbox = self.state.setdefault("recovery_outbox", [])
            for key in keys:
                if key not in outbox:
                    outbox.append(key)
        self._save_state()
        self._clear_alert_state(label)

    def _success_after_alert(self, label: str, fresh: dict, info: dict) -> bool:
        if (not fresh.get("fresh") or not fresh.get("current_run_evidence", True)
                or (fresh.get("state") or "").lower() not in VERIFY_OK_STATES
                or info.get("running") or info.get("last_signal") or not (info.get("last_exit") == 0 or
                    (info.get("last_exit") == 1 and label in job_freshness.EXIT_1_BY_DESIGN))):
            return False
        entries = [v for k, v in self.alert_state.items() if k == label or k == label + ":lock_starvation"]
        threshold = max((e.get("last_seen", e["first_seen"]) for e in entries), default=None)
        if not job_freshness.has_work_evidence(label, fresh, threshold):
            return False
        if not entries:
            return True
        completed = _parse_iso_ts(fresh.get("completed_at"))
        return completed is not None and all(completed > e.get("last_seen", e["first_seen"]) for e in entries)

    # ── 上限：動手之前先寫落碟 ──
    def _used(self, kind: str, label: str) -> int:
        return int(((self.state["actions"].get(self.today) or {}).get(f"{kind}:{label}")) or 0)

    def _allowed(self, kind: str, label: str) -> bool:
        return self._used(kind, label) < DAILY_LIMIT[kind]

    def _reserve(self, kind: str, label: str) -> None:
        day = self.state["actions"].setdefault(self.today, {})
        day[f"{kind}:{label}"] = int(day.get(f"{kind}:{label}") or 0) + 1
        atomic_write(self.state_path, self.state)

    def _save_state(self) -> None:
        if not self.dry_run and self.state_ok:
            atomic_write(self.state_path, self.state)

    def _safe_ledger_event(self, label: str, event: str, kind: str = "") -> None:
        try:
            self._ledger_event(label, event, kind)
        except OSError as exc:
            self.report.notes.append(f"warning: 事故帳寫入失敗 {label}/{event}: {exc}")

    def _ledger_event(self, label: str, event: str, kind: str = "") -> None:
        # run() holds self_repair.lock for both state and ledger writes.
        if self.dry_run or not self.state_ok:
            return
        incidents = self.state.setdefault("incident_ledger", {})
        incident = incidents.get(label)
        if incident is None:
            seeds = self.state.setdefault("incident_seeds", {})
            if label not in seeds:
                seeds[label] = self.state.get("incident_first_seen", {}).get(label) or _iso(self.now)
                self._save_state()  # stable identity even if the append succeeds and the process dies
            first = seeds[label]
            incident = {"id": json.dumps([label, first], ensure_ascii=False), "escalations": []}
            first_ts = _parse_iso_ts(first)
            self._append_ledger(incident["id"], label, "seen", "", first_ts)
            incidents[label] = incident  # only after durable append
        if event == "seen":
            return
        if event.startswith("escalated_") and event in incident["escalations"]:
            return
        self._append_ledger(incident["id"], label, event, kind)
        if event.startswith("escalated_"):
            incident["escalations"].append(event)

    def _append_ledger(self, incident_id: str, label: str, event: str, kind: str,
                       timestamp: float | None = None) -> None:
        ts = _iso(self.now if timestamp is None else timestamp)
        day = ts[:10]
        identity = json.dumps([incident_id, event, kind, day], ensure_ascii=False, separators=(",", ":"))
        record = {"incident_id": incident_id, "label": label, "event": event,
                  "kind": kind, "ts": ts, "event_id": hashlib.sha256(identity.encode()).hexdigest()}
        pending = self.state.setdefault("incident_ledger_pending", [])
        pending.append(record)
        if len(pending) > 500:
            del pending[:-500]
            self.report.notes.append("warning: 事故帳待補隊列超過 500，已丟棄最舊事件")
        self._save_state()  # persist before append; replay after a crash keeps the same event id
        self._flush_ledger_pending()

    def _write_ledger_record(self, record: dict) -> None:
        path = self.control / "self_repair_incidents.jsonl"
        with path.open("ab") as fh:
            # 磁碟滿可能留低半行；先補換行，唔好將新事件接落殘行（週報會當成壞行跳過）。
            if fh.tell() > 0:
                with path.open("rb") as tail:
                    tail.seek(-1, os.SEEK_END)
                    if tail.read(1) != b"\n":
                        fh.write(b"\n")
            fh.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())

    def _flush_ledger_pending(self) -> None:
        if self.dry_run or not self.state_ok:
            return
        pending = self.state.get("incident_ledger_pending", [])
        while pending:
            record = pending[0]
            try:
                self._write_ledger_record(record)
            except OSError as exc:
                self.report.notes.append(f"warning: 事故帳寫入失敗 {record['label']}/{record['event']}: {exc}")
                return
            pending.pop(0)
            self._save_state()

    def _act(self, kind: str, label: str, detail: str, fn) -> None:
        entry = {"kind": kind, "label": label, "detail": detail}
        if self.frozen_reason:
            entry["result"] = f"冇做：{self.frozen_reason}"
            self.report.skipped.append({"label": label, "reason": entry["result"], "would": kind})
            return
        if self.dry_run:
            entry["result"] = "dry-run（冇做）"
        else:
            self._reserve(kind, label)  # crash 喺下一行都唔會今日再做多次
            rc, out = fn()
            self._safe_ledger_event("disk" if kind == "cleaner" else label, "action", kind)
            entry["result"] = "ok" if rc == 0 else f"失敗 rc={rc}: {out.strip()[-300:]}"
        self.report.actions.append(entry)

    def _ignored(self) -> set[str]:
        try:
            return set(json.loads((self.control / "self_repair_ignore.json").read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return set()

    # ── release／activation 互鎖 ──
    def check_release_activity(self) -> None:
        record, lock = self.control / "auto-release.lock.json", self.control / "auto-release.lock"
        reason = None
        if self.sys.file_in_use(lock):
            reason = "auto-release flock 有人開住（release 進行中）"
        elif record.exists():
            try:
                pid = int(json.loads(record.read_text(encoding="utf-8")).get("pid"))
                if self.sys.pid_alive(pid):
                    reason = f"auto-release holder pid {pid} 仲生"
            except (OSError, ValueError, TypeError, AttributeError):
                reason = "auto-release holder 紀錄讀唔到，當 release 進行中"
        if reason is None:
            newest = self.sys.newest_mtime(self.control / "activation-recovery")
            if newest is not None and self.now - newest < ACTIVATION_RECENT_SECONDS:
                reason = "activation-recovery 兩個鐘內有新 snapshot（cutover 可能未完）"
        if reason:
            self.frozen_reason = self.frozen_reason or reason
            self.report.notes.append(f"release 互鎖：{reason}，今輪唔動手")

    def _record_daily(self, bucket: str, key: str) -> None:
        day = self.state.setdefault("daily_stats", {}).setdefault(self.today, {})
        items = day.setdefault(bucket, [])
        if key not in items:
            items.append(key)

    def _fresh_benign(self, label: str, fresh: dict) -> str | None:
        benign = fresh.get("benign")
        if benign is None and "benign" not in fresh and isinstance(fresh.get("run_json"), dict):
            benign = job_freshness.benign_failure(label, fresh["run_json"])
        return benign

    def _fresh_known_benign(self, label: str, state: str, fresh: dict, plist: Path | None) -> str | None:
        benign = self._fresh_benign(label, fresh)
        if not benign and fresh.get("current_run_evidence", True) and fresh.get("manifest_path"):
            manifest_data = self.sys.read_json(fresh["manifest_path"]) or {}
            known = self_repair_triage.known_cause(manifest_data)
            if known and known[0] == "benign":
                return known[1]
            if state == "partial" and self_repair_triage.later_success(
                    manifest_data, self.control / "runs", manifest_path=fresh.get("manifest_path")):
                return "已被後續 run 接住"
            if state == "failed" and plist is not None:
                patterns, reg_age = job_freshness.REGISTRY.get(label, ([], 0))
                if self_repair_triage.termination_benign(
                        manifest_data, plist, patterns, self.now, fresh.get("max_age_hours") or reg_age):
                    return "被終止（可能重開機），等下一格"
        return benign

    def summary_counts(self) -> dict[str, int]:
        day_stats = (self.state.get("daily_stats") or {}).get(self.today) or {}
        actions_today = (self.state.get("actions") or {}).get(self.today) or {}
        auto_n = sum(int(v or 0) for k, v in actions_today.items() if not str(k).startswith("llm:"))
        if self.dry_run:
            auto_n += len(self.report.actions)
        return {
            "benign": len(day_stats.get("benign") or []),
            "pending": len(self.state.get("pending_verification") or {}),
            "verified": len(day_stats.get("verified") or []),
            "opus": len(day_stats.get("opus") or []),
            "kelvin": len(day_stats.get("kelvin") or []),
            "auto": auto_n,
        }

    def summary_line(self) -> str:
        c = self.summary_counts()
        return (f"今日：benign {c['benign']}｜等驗證 {c['pending']}｜已驗證 {c['verified']}"
                f"｜要 Opus {c['opus']}｜自動動作 {c['auto']}｜要 Kelvin {c['kelvin']}")

    # ── 1 + 2：launchd job ──
    def check_jobs(self) -> None:
        plists = self.sys.installed_plists()
        disabled = self.sys.disabled_labels()
        paused = self.sys.paused_labels()
        ignored = self._ignored()
        busy = [str(p) for p in PRODUCTION_LOCKS if self.sys.file_in_use(p)]
        seen = self.state["unloaded_seen"]
        pending = self.state.get("pending_verification") or {}
        outage = self.state["network_outage_runs"]
        pending_outage_labels = set(outage)
        for label, plist in plists.items():
            if label in ignored:
                self.report.skipped.append({"label": label, "reason": "self_repair_ignore.json"})
                continue
            status, info = self.sys.launchctl_print(label)
            if label in pending:
                seen.pop(label, None)
                if status == "missing" or label not in job_freshness.REGISTRY:
                    # job 已卸載／未登記輸出 = 永遠驗證唔到；取消 pending，照常處理（bootstrap／告警）
                    self._drop_pending(label, "job 冇 load" if status == "missing" else "未登記輸出，驗證唔到")
                else:
                    fresh = self.freshness(label, self.now) if status == "loaded" else None
                    self._pending_probe[label] = (status, info, fresh)
                    if (fresh and fresh.get("fresh") and not
                            (fresh.get("state") == "blocked" and
                             (fresh.get("lock_blocked") or fresh.get("skipped_locked"))) and
                            fresh.get("current_run_evidence", True)):
                        self.state["lock_streak"].pop(label, None)
                    if (fresh and fresh.get("fresh") and fresh.get("state") == "blocked"
                            and (fresh.get("lock_blocked") or fresh.get("skipped_locked"))
                            and not self._fresh_benign(label, fresh)):
                        streak = self._lock_streak(label, fresh)
                        if streak >= LOCK_STARVATION_STREAK:
                            self._unknown(label, plist, info, fresh,
                                          f"連續 {streak} 輪撞鎖跳過（主排程長期揸住鎖，餓死緊）")
                    continue
            if status == "error":
                self._unknown(label, plist, None, None, f"launchctl 查唔到狀態：{info}")
                continue
            if status == "missing":
                self._unloaded(label, plist, disabled, paused, seen)
                continue
            seen.pop(label, None)
            if label not in job_freshness.REGISTRY:
                continue  # 冇可靠輸出可以核對（live／startup）→ 健康.sh 照睇退出碼
            fresh = self.freshness(label, self.now)
            state = (fresh.get("state") or "").lower()
            if fresh.get("pending_first_run"):
                self.report.skipped.append({"label": label, "reason": "新裝、未到第一次排程"})
                continue
            benign = self._fresh_known_benign(label, state, fresh, plist)
            exit_code = info.get("last_exit")
            last_signal = info.get("last_signal")
            exit_bad = bool(last_signal) or (
                exit_code not in (None, 0) and not (exit_code == 1 and label in job_freshness.EXIT_1_BY_DESIGN)
            )
            lock_blocked = bool(fresh.get("fresh") and state == "blocked" and
                                (fresh.get("lock_blocked") or fresh.get("skipped_locked")))
            if fresh.get("fresh") and not lock_blocked:
                self.state["lock_streak"].pop(label, None)
            completed = _parse_iso_ts(fresh.get("completed_at"))
            if fresh.get("fresh") and benign and not (exit_bad and not fresh.get("current_run_evidence", True)):
                if label in outage and benign == "已被後續 run 接住" and completed == outage[label]:
                    outage.pop(label)
                self._record_daily("benign", f"{label}:{fresh.get('run_at') or benign}")
                self.report.skipped.append({"label": label, "reason": f"benign（{benign}）"})
                continue
            running_leftover = bool(not info.get("running")
                                    and state in (job_freshness.HEALTHY_STATES - job_freshness.COMPLETED_HEALTHY_STATES))
            run_evidence = "unknown"
            if running_leftover and state == "running" and fresh.get("manifest_path"):
                data = self.sys.read_json(fresh["manifest_path"]) or {}
                # Old manifests do not contain a PID. The per-identity lock
                # also detects a manual control-plane attempt outside launchd.
                if data.get("state") == "running" and data.get("started_at"):
                    run_evidence = self_repair_triage.running_evidence(
                        data, self.control, self.sys, self_repair_triage.boot_time())
                if run_evidence in {"pid_alive", "identity_lock_in_use"}:
                    self.report.skipped.append({"label": label, "reason":
                                                f"run 有活動證據（{run_evidence}），等佢完成"})
                    continue
            uncertain = not state or running_leftover or (
                (benign or state in job_freshness.HEALTHY_STATES)
                and not fresh.get("current_run_evidence", True)
            )
            if fresh.get("fresh") and info.get("running") and state == "running":
                detail = f"（上一輪 {last_signal or f'退出碼 {exit_code}'}）" if exit_bad else ""
                self.report.skipped.append({"label": label, "reason":
                                            f"job 進行中{detail}，等佢完成再核對"})
                continue
            if fresh.get("fresh") and uncertain:
                if exit_bad or running_leftover:
                    exit_desc = last_signal or f"退出碼 {exit_code}"
                    reason = (("interrupted_by_reboot：重開機前開始，未有完成記錄；需核實後復原"
                               if run_evidence == "interrupted_by_reboot" else
                               f"launchd 冇跑（{exit_desc}），manifest 仲係 {state}；無法確認 run 有否停止")
                              if running_leftover else f"退出碼 {exit_code}，冇當前 run 狀態證明已自癒")
                    self._unknown(label, plist, info, fresh, reason)
                continue
            if fresh.get("fresh") and state not in job_freshness.FAILED_STATES:
                if self._success_after_alert(label, fresh, info):
                    self._resolve_alert(label)
                    if label in outage and completed is not None and outage[label] < completed <= self.now:
                        outage.pop(label)
                continue
            if lock_blocked:
                streak = self._lock_streak(label, fresh)
                if streak >= LOCK_STARVATION_STREAK:
                    self._unknown(label, plist, info, fresh,
                                  f"連續 {streak} 輪撞鎖跳過（主排程長期揸住鎖，餓死緊）")
                else:
                    self.report.skipped.append({"label": label, "reason": f"最新 run 撞鎖跳過（連續 {streak}），下一轉會做返"})
                continue
            if fresh.get("fresh"):
                self._unknown(label, plist, info, fresh, fresh.get("note") or "最新 run 自己寫住失敗（新鮮但 failed）",
                              check_outage=True)
                continue
            if info["running"] and (state == "running" or (fresh.get("current_run_evidence") and fresh.get("raw_state") == "running")):      # 過期嗰個就係而家呢轉 = 卡死，唔係舊輸出等緊新一轉
                self._unknown(label, plist, info, fresh, f"跑咗 {fresh.get('age_hours')} 個鐘仲未完（上限 {fresh.get('max_age_hours')}），可能卡死")
                continue
            if info["running"]:
                self.report.skipped.append({"label": label, "reason": "輸出過期但正在跑，等佢完"})
                continue
            if label not in REPAIR_SAFE:
                self._unknown(label, plist, info, fresh, "輸出過期；日曆 slot job 唔自動 kickstart")
                continue
            if busy:
                self.report.skipped.append({"label": label, "reason": f"主排程跑緊（{busy[0]}），下輪先 kickstart"})
                continue
            if not self._allowed("kickstart", label):
                self._unknown(label, plist, info, fresh, "今日已 kickstart 過一次仍然過期")
                continue
            self._act("kickstart", label,
                      f"輸出 {fresh.get('age_hours')} 鐘前（上限 {fresh.get('max_age_hours')}）；{REPAIR_SAFE[label]}",
                      lambda label=label: self.sys.kickstart(label))

        verified = sorted(pending_outage_labels - outage.keys())
        if verified:
            self.report.notes.append("斷網後核對，已有較新成功紀錄：" + "、".join(verified))
        if outage:
            missing = self._outage_probe()
            phase = "網絡未就緒" if missing else "DNS 已恢復"
            self.report.unknown.append({
                "label": "network.outage", "bucket": "network",
                "reason": f"{phase}，等後續成功紀錄逐班核對：" + "、".join(sorted(outage)),
                "cause": {"state": "partial", "error": "network_outage", "message": "同次斷網，等班次核對"},
            })
        elif verified:
            self._resolve_alert("network.outage")

    def _lock_streak(self, label: str, fresh: dict) -> int:
        """撞鎖連續輪數。manifest 有可靠連續數（job_freshness.lock_streak > 0）就以佢為準；
        冇（無工作範圍 / 無計數）先用跨巡查累計（同一個 run 唔重覆數；見到任何非撞鎖 run 喺 check_jobs 歸零）。"""
        shared = fresh.get("lock_streak")
        shared = shared if isinstance(shared, int) and not isinstance(shared, bool) and shared > 0 else 0
        streaks = self.state.setdefault("lock_streak", {})
        cur = streaks.get(label) or {"n": 0, "last": None}
        marker = fresh.get("run_at") or fresh.get("age_hours")
        if marker != cur.get("last"):
            cur = {"n": int(cur.get("n") or 0) + 1, "last": marker}
        streaks[label] = cur
        if shared > 0:                               # 有可靠 manifest 連續數 = 權威（交替成功／撞鎖唔會被累計誤升級）
            streaks[label] = {"n": 0, "last": marker}
            return shared
        return cur["n"]                              # 冇 manifest 連續數嘅 job 先用跨巡查累計（見到非撞鎖 run 會歸零）

    def _resolve_llm(self, label: str) -> None:
        """事故解決 → 清走 LLM 去重指紋，之後同一個 job 再出事會重新診斷。"""
        fps = (self.state.get("llm_by_label") or {}).pop(label, None)
        if isinstance(fps, str):                      # 舊 state：一個 label 一個指紋
            fps = [fps]
        for fp in fps or []:
            (self.state.get("llm_fingerprints") or {}).pop(fp, None)

    def _queue_event(self, kind: str, label: str, commit: str, why: str = "") -> None:
        snapshots = {}
        if kind == "fail":
            for item in self.report.unknown:
                if item.get("label") == label:
                    key, fp, severity = self._alert_details(item)
                    snapshots[key] = {"fingerprint": fp, "severity": severity,
                                      "reason": str(item.get("reason") or "")[:500],
                                      "cause": item.get("cause") or {}}
        self.state.setdefault("verification_outbox", []).append(
            {"kind": kind, "label": label, "commit": commit, "why": why, "alerts": snapshots})

    def _drop_pending(self, label: str, why: str) -> None:
        pending = self.state.setdefault("pending_verification", {})
        pinfo = pending.pop(label, None) or {}
        commit = str(pinfo.get("commit") or "")
        if commit:
            rej = self.state.setdefault("rejected_commits", {}).setdefault(label, [])
            if commit not in rej:
                rej.append(commit)
        self._queue_event("dropped", label, commit, why)

    def _unloaded(self, label: str, plist: Path, disabled: set[str] | None, paused: set[str], seen: dict) -> None:
        if label in paused:
            self.report.skipped.append({"label": label, "reason": "paused-launchd 入面有，人手暫停"})
            return
        if disabled is None or label in disabled:
            why = "launchctl print-disabled 讀唔到" if disabled is None else "launchctl disable 咗（人手決定）"
            self.report.skipped.append({"label": label, "reason": f"{why}，唔 bootstrap"})
            return
        if label not in REPAIR_SAFE:
            self._unknown(label, plist, None, None, "plist 喺度但冇 load；日曆 slot job 唔自動 bootstrap")
            return
        first = seen.get(label)
        if first is None and not self.dry_run:
            seen[label] = self.now
            self._save_state()
            self.report.skipped.append({"label": label, "reason": "第一次見到冇 load；下一輪仍然冇先 bootstrap"})
            return
        if first is not None and self.now - first < UNLOADED_CONFIRM_SECONDS:
            self.report.skipped.append({"label": label, "reason": "冇 load 未夠 25 分鐘（可能 release cutover 中）"})
            return
        if not self._allowed("bootstrap", label):
            self._unknown(label, plist, None, None, "今日 bootstrap 咗兩次仍然冇 load")
            return
        detail = "plist 喺 LaunchAgents 但冇 load" + ("（dry-run：live 要連續兩輪見到先做）" if first is None else "")
        self._act("bootstrap", label, detail, lambda: self.sys.bootstrap(plist))
        if not self.dry_run and not self.frozen_reason:
            seen.pop(label, None)
            self._save_state()

    # ── 鎖 holder 紀錄：只診斷 ──
    def check_holders(self) -> None:
        for record, lock in self.holder_records:
            if not record.exists():
                continue
            try:
                pid = int(json.loads(record.read_text(encoding="utf-8")).get("pid"))
            except (OSError, ValueError, TypeError, AttributeError):
                continue
            if self.sys.pid_alive(pid) or self.sys.file_in_use(lock):
                continue
            self.report.unknown.append({
                "label": f"holder:{record.name}",
                "reason": (f"holder 紀錄 pid {pid} 已死、{lock.name} 冇人開住。佢只係 advisory，唔會擋 flock；"
                           f"要清就人手：lsof -- '{lock}' 冇輸出，再 rm -- '{record}'")})

    # ── 舊診斷 worktree（E1b）──
    STALE_WORKTREE_DAYS = 2

    def check_stale_worktrees(self, root: Path | None = None) -> None:
        """剷走 2 日以上嘅 self-repair-* detached worktree（診斷 process 自己清唔到嗰啲，例如中途死咗）。

        要同時：git 登記為 detached（self_repair_triage.removable_self_repair_worktree）、
        攞到逐樹鎖（triage 用緊就揸住）。掛住 branch／攞唔到鎖嘅一律唔郁。
        """
        root = root or self.worktree_root
        if root is None or not root.is_dir():
            return
        cutoff = self.now - self.STALE_WORKTREE_DAYS * 86400
        stale = [p for p in sorted(root.glob("self-repair-*"))
                 if p.is_dir() and not p.is_symlink() and p.stat().st_mtime < cutoff]
        if not stale:
            return
        if self.dry_run:
            self.report.notes.append(f"會清 {len(stale)} 個舊診斷 worktree（dry-run 唔郁）")
            return
        import self_repair_triage as triage
        removed = 0
        for wt in stale:
            with triage.worktree_lock_path(wt).open("a") as lock:
                try:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue                                   # 診斷仲用緊
                reason = self.sys.worktree_unremovable(wt)
                if reason:
                    self.report.notes.append(f"舊診斷 worktree 唔清 {wt.name}：{reason}")
                    continue
                rc, out = self.sys._run(["git", "-C", str(root.parent.parent), "worktree", "remove", "--force", str(wt)])
            if rc == 0:
                removed += 1
                triage.worktree_owner_path(wt).unlink(missing_ok=True)   # 鎖檔唔刪：等緊鎖嘅人可能揸住舊 inode
            else:
                self.report.notes.append(f"清舊診斷 worktree 失敗 {wt.name}：{out.strip()[-200:]}")
        if removed:
            self.report.notes.append(f"清咗 {removed} 個舊診斷 worktree")

    # ── 磁碟 ──
    def check_disk(self) -> None:
        free = self.sys.disk_free_gb()
        self.report.notes.append(f"內置碟淨 {free:.1f} GB")
        if free >= DISK_MIN_GB:
            for label in ("disk", "compress", "offload"):
                self._resolve_alert(label)
            return
        py = sys.executable
        cleaners = [("compress", [py, str(REPO / ".agents/scripts/compress_data_root.py"),
                                  str(HOME / "WongChoiData"), "--time-budget", "900"])]
        if self.sys.is_mounted(EXTERNAL_DISK):
            cleaners.append(("offload", [py, str(REPO / ".agents/scripts/offload_prediction_snapshots.py"),
                                         "--time-budget", "900"]))
        else:
            self.report.skipped.append({"label": "offload", "reason": "外置碟冇掛載，唔搬快照"})
        ran_before = self._used("cleaner", "compress") > 0
        for name, cmd in cleaners:
            if not self._allowed("cleaner", name):
                self.report.skipped.append({"label": name, "reason": "今日已跑過"})
                continue
            self._act("cleaner", name, f"碟淨 {free:.1f} GB < {DISK_MIN_GB:g}", lambda cmd=cmd: self.sys.run_cleaner(cmd))
        if ran_before:
            self.report.unknown.append({"label": "disk", "reason": f"碟淨 {free:.1f} GB；安全清理今日已跑過，要人手揀刪咩"})

    def _outage_probe(self):
        if self._missing_hosts is None:
            self._missing_hosts = self.sys.unresolved_network_hosts()
        return self._missing_hosts

    def _group_network_failure(self, label, info, fresh, data, stderr) -> bool:
        # An offline machine alone does not explain a bad run. Require current
        # terminal failure evidence and a matching exit, never warnings from an
        # older run or a successful job whose notification happened to fail.
        if not (fresh and fresh.get("current_run_evidence") and info):
            return False
        state = data.get("state") or data.get("status")
        completed = _parse_iso_ts(data.get("completed_at"))
        if (state not in ("partial", "failed") or state != fresh.get("state")
                or completed is None or completed > self.now
                or completed != _parse_iso_ts(fresh.get("completed_at"))):
            return False
        ops = data.get("operations")
        if ops is not None:
            last = ops[-1] if isinstance(ops, list) and ops else None
            detail = last.get("detail") if isinstance(last, dict) else None
            if not isinstance(detail, dict):
                return False
            if info.get("running"):
                # launchd's last exit belongs to the preceding invocation during the DNS wait.
                return (state == "partial" and detail.get("network_failure") == "outage"
                        and detail.get("exit_code") in (75, 124)
                        and type(info.get("pid")) is int and info["pid"] == data.get("pid")
                        and self.now - completed <= network_readiness.RETRY_WAIT_SECONDS)
            if (info.get("running") is not False or info.get("last_signal")
                    or detail.get("exit_code") != info.get("last_exit")):
                return False
            if detail.get("network_failure") == "outage" and detail.get("exit_code") in (75, 124):
                return True
            source = detail.get("source_payload")
            if not isinstance(source, dict) or detail.get("network_failure") == "connection":
                return False
            stderr = detail.get("stderr_tail") or ""
        else:
            if "exit_code" in data and data["exit_code"] != info.get("last_exit"):
                return False
            source = data
        # Native jobs and old adapters have no DNS observation in the manifest.
        # Match a known transport failure to the current half-hour inspection.
        if (info.get("running") is not False or info.get("last_signal") or info.get("last_exit") in (None, 0)
                or not network_readiness.transport_failure(source, stderr)):
            return False
        outage = self.state.get("network_outage_runs", {})
        return (outage.get(label) == completed or
                (0 <= self.now - completed <= 1800 and
                 len(self._outage_probe()) == len(network_readiness.ONLINE_HOSTS)))

    # ── 未知：診斷包 ──
    def _unknown(self, label: str, plist: Path, info: dict | None, fresh: dict | None, reason: str,
                 *, check_outage: bool = False) -> None:
        bundle = self.control / "self_repair" / self.today / f"{label}.json"
        err_path = out_path = None
        try:
            spec = plistlib.loads(plist.read_bytes())
            err_path, out_path = spec.get("StandardErrorPath"), spec.get("StandardOutPath")
        except (OSError, plistlib.InvalidFileException, ValueError):
            pass
        manifest = None
        data = {}
        chosen = (fresh or {}).get("manifest_path")
        hit = None
        if chosen:                                           # 沿用健康檢查揀中嘅 manifest（唔好再按 mtime 重揀）
            hit = (0.0, str(chosen))
        else:
            hit = self.sys.newest_output(job_freshness.REGISTRY.get(label, ([], 0))[0])
        if hit and hit[1].endswith(".json"):
            data = self.sys.read_json(hit[1]) or {}          # 讀成個 manifest（唔係尾 200 行，會截斷）
            manifest = {"path": hit[1], "mtime": self.sys.mtime(Path(hit[1])),
                        "text": diagnostic_manifest_text(data),
                        "started_at": data.get("started_at") or (fresh or {}).get("started_at"),
                        "completed_at": data.get("completed_at") or (fresh or {}).get("completed_at")}
        elif hit:                                            # 純 log job：冇 manifest，用最後寫入時間估算
            manifest = {"path": hit[1], "approx_end": hit[0]}
        historical = bool(fresh and fresh.get("current_run_evidence") is False)
        if historical and manifest:
            manifest["historical"] = True
        err_log = ((last_log_section(self.sys.tail(Path(err_path), 120), manifest or {}) if historical else recent_log(self.sys.tail(Path(err_path), 120), manifest, self.sys.mtime(Path(err_path))))
                   if err_path else None)
        out_log = ((last_log_section(self.sys.tail(Path(out_path), 120), manifest or {}) if historical else recent_log(self.sys.tail(Path(out_path), 120), manifest, self.sys.mtime(Path(out_path))))
                   if out_path else None)
        sys.path.insert(0, str(REPO / ".agents/skills"))
        from shared_wong_choi import run_log
        own_log = run_log.tail(hit[1]) if hit and hit[1].endswith(".json") and not historical else None
        fingerprint_err, fingerprint_out = err_log, out_log
        if historical:
            # 舊 manifest 完成之後（或純 log job 嘅 approx_end 之後）有時間戳嘅行先可歸屬後續執行；無時間戳唔猜。
            end, _ = _historical_cutoff(manifest)
            window = {"started_at": end} if end else None
            fingerprint_err = recent_log(err_log or "", window)
            fingerprint_out = recent_log(out_log or "", window)
        cause = {"label": label,
                 "state": ("unknown" if historical else ((fresh or {}).get("state") or ("stale" if fresh and fresh.get("fresh") is False else "none")).lower()),
                 "exit": info.get("last_exit") if isinstance(info, dict) else None,
                 "started_at": data.get("started_at") or (fresh or {}).get("started_at"),
                 "failed_step": data.get("failed_step") if not historical else None,
                 "error": error_class(fingerprint_err, fingerprint_out, json.dumps(data.get("errors", []) if not historical else [], ensure_ascii=False),
                                    *(str(data[k]) for k in MANIFEST_ERROR_KEYS[1:] if not historical and data.get(k)))}
        errors = data.get("errors") or []
        error_lines = [line.strip() for line in ((fingerprint_err or "") + "\n" + (fingerprint_out or "")).splitlines()
                       if _ERR_CLASS_RE.search(line)]
        first_error = errors[0] if errors and not historical else None
        if isinstance(first_error, dict):
            first_error = first_error.get("message") or first_error.get("error") or first_error.get("step")
        cause["message"] = str(first_error or (error_lines[-1] if error_lines else reason))[:500]
        known = self_repair_triage.known_cause(
            data if hit and not historical else None, fingerprint_err or "", fingerprint_out or "")
        if check_outage and not known and self._group_network_failure(label, info, fresh, data, err_log or ""):
            outage = self.state["network_outage_runs"]
            completed = _parse_iso_ts(data["completed_at"])
            outage[label] = max(outage.get(label, completed), completed)
            return
        payload = {"label": label, "reason": reason, "cause": cause,
                   "at": datetime.fromtimestamp(self.now).astimezone().isoformat(),
                   "launchctl": info, "freshness": fresh, "plist": str(plist),
                   "stderr_tail": err_log, "stdout_tail": out_log, "manifest": manifest,
                   # 實際故障時間後備：新 run 未寫 manifest 就死，都會留低 log 寫入時間
                   "log_mtime": max((t for t in (self.sys.mtime(Path(p)) for p in (err_path, out_path) if p)
                                     if t is not None), default=None),
                   "run_log_tail": own_log or "(呢次 run 冇獨立 log)"}
        bundle.parent.mkdir(parents=True, exist_ok=True)
        payload = run_log.redact_all(payload)               # 診斷包會貼俾 AI：寫出之前成份再遮一次
        bundle.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        bucket, detail = known if known else ("opus", reason)
        self.report.unknown.append({"label": label, "reason": detail, "bundle": str(bundle), "cause": cause, "bucket": bucket})

    # ── 通知 + 可選 LLM（唯讀） ──
    def diagnosis_command(self, label: str, bundle: str, worktree: Path | None = None) -> list[str]:
        """第二層（Kelvin 2026-11-26）：Hydrogen 先診斷（唯讀，Gemini 停派退 Terra），Python 核證據，
        細修補＋高信心 → Opus 收貨；其他 → 升 Opus 處理。AI 唔改檔（`self_repair_triage.py`）。"""
        return [sys.executable, str(REPO / ".agents" / "scripts" / "self_repair_triage.py"), "--bundle", str(bundle),
                "--label", f"{PREFIX}{label}", "--worktree", str(worktree or self.worktree_for(label))]

    def worktree_for(self, label: str) -> Path:
        name = f"self-repair-{label.replace('.', '-')}-{self.today.replace('-', '')}"
        # 生產 = 主 repo 嘅 .claude/worktrees；測試（臨時 control）= control 底下，唔會寫入真 repo。
        return (self.worktree_root or (self.control / "worktrees")) / name

    def _git_fetch(self, args: list[str], timeout: float) -> bool:
        rc, out = self.sys._run(["git", "-C", str(MAIN_REPO), *args], timeout=timeout)
        if rc != 0:
            reason = f"git fetch 失敗 rc={rc}: {out.strip()[-200:]}"
            self.state["last_fetch_failure"] = {"at": _iso(self.now), "reason": reason}
            self.report.notes.append(f"{reason}；今輪唔接納候選修正 commit，下輪再試")
            return False
        self.state.pop("last_fetch_failure", None)
        return True

    def _find_fix_commit(self, label: str, since_iso: str) -> str | None:
        rejected = set((self.state.get("rejected_commits") or {}).get(label) or [])
        if self._fetch_ok is None:                   # origin/main 要新，否則永遠見唔到修正
            self._fetch_ok = self._git_fetch(["fetch", "-q", "origin", "main"], 60)
        if not self._fetch_ok:                       # 舊 origin/main 搵到嘅 SHA 唔可信 → 下輪再試
            return None
        # 只認 commit message 明寫呢個 label；唔好用「self-repair」—— 一個修正會令全部事故當已修（2026-11-30）
        rc, out = self.sys._run([
            "git", "-C", str(MAIN_REPO), "log", "origin/main",
            f"--since={since_iso}",
            "--fixed-strings", "--grep", label,
            "--format=%H",
            "-n", "10",
        ])
        if rc != 0 or not out.strip():
            return None
        for line in out.splitlines():
            sha = line.strip()
            if sha and sha not in rejected:
                return sha
        return None

    def check_verifications(self) -> None:
        if not self.state_ok:
            return
        pending = self.state.setdefault("pending_verification", {})
        first_seen = self.state.setdefault("incident_first_seen", {})
        notified_days = self.state.get("notified") or {}
        for label, pinfo in list(pending.items()):
            commit = str(pinfo.get("commit") or "")
            since_ts = _parse_iso_ts(pinfo.get("since"))
            # 修正要真係部署到生產 scheduler 先開始計；之後開跑嘅 run 先可以驗證
            deployed_ts = _parse_iso_ts(pinfo.get("deployed_at"))
            if deployed_ts is None and commit and self.sys.commit_deployed(commit):
                pinfo["deployed_at"] = _iso(self.now)
                deployed_ts = self.now
            max_age = job_freshness.REGISTRY.get(label, ([], 1.0))[1]
            deadline = max(2 * float(max_age), 1.0) * 3600
            anchor = deployed_ts if deployed_ts is not None else since_ts
            timed_out = anchor is not None and self.now - anchor > deadline

            def _expire(why: str) -> None:
                pending.pop(label, None)
                self._queue_event("expired", label, commit, why)
                if commit:
                    rej = self.state.setdefault("rejected_commits", {}).setdefault(label, [])
                    if commit not in rej:
                        rej.append(commit)

            def _wait(why: str) -> None:
                # 已完成但未算驗證到（撞鎖／退出碼未知／輸出過期…）都計落限期；過咗限期就恢復正常告警
                if timed_out:
                    _expire(f"{deadline / 3600:g} 鐘內未能驗證：{why}")
                else:
                    self.report.skipped.append({"label": label, "reason": f"等驗證中（commit {commit[:7]}）：{why}"})

            probe = self._pending_probe.get(label)
            fresh = probe[2] if probe else None
            info = probe[1] if probe else None
            # 合資格 run：知道開始時間（≥ 部署時間）同完成時間。淨係 log mtime／run_at 一律唔算。
            started = _parse_iso_ts(fresh.get("started_at")) if isinstance(fresh, dict) else None
            completed = _parse_iso_ts(fresh.get("completed_at")) if isinstance(fresh, dict) else None
            eligible = (deployed_ts is not None and started is not None and completed is not None
                        and started >= deployed_ts and completed >= started)
            if eligible and anchor is not None and completed - anchor > deadline:
                _expire(f"{deadline / 3600:g} 鐘限期內未見到已完成嘅新 run（最新 run 完成得太遲）")
                continue
            if timed_out and not eligible:
                _expire(f"{deadline / 3600:g} 鐘內未見到已完成嘅新 run")
                continue
            if probe is None:
                continue
            if deployed_ts is None:
                self.report.skipped.append({"label": label, "reason": f"等驗證中：修正 {commit[:7]} 未部署到 scheduler"})
                continue
            if fresh is None:
                continue
            if fresh.get("current_run_evidence") is False:
                _wait("manifest 未能對應當前 run")
                continue
            state = (fresh.get("state") or "").lower()
            running = bool(isinstance(info, dict) and info.get("running"))
            wait = None
            if started is None or completed is None:
                wait = "最新 run 冇明確開始／完成時間（淨係 log 更新唔夠）"
            elif completed < started:
                wait = "最新 run 完成時間早過開始時間（manifest 矛盾）"
            elif started < deployed_ts:
                wait = "未有修正部署後開跑嘅新 run"
            elif running or state in VERIFY_WAIT_STATES:
                wait = f"最新 run 未完成（{state or 'running'}）"
            if wait:
                _wait(wait)
                continue
            benign = self._fresh_benign(label, fresh)
            # 先判斷有冇實跑：撞鎖跳過（無論連續第幾次）都未執行待驗證工作，只可以繼續等，唔可以驗證或者判無效。
            # 撞鎖嘅告警級別由 check_jobs 另外處理。
            if state == "blocked" and (fresh.get("lock_blocked") or fresh.get("skipped_locked")):
                _wait("新 run 撞鎖跳過（未實跑），等下一次實跑")
                continue
            last_exit = info.get("last_exit") if isinstance(info, dict) else None
            exit_ok = last_exit == 0 or (last_exit == 1 and label in job_freshness.EXIT_1_BY_DESIGN)
            fresh_ok = fresh.get("fresh_manifest", fresh.get("fresh"))
            if fresh_ok and state in job_freshness.FAILED_STATES and not benign:
                if state == "blocked" and fresh.get("skipped_locked"):
                    _wait("新 run 撞鎖跳過，等下一次實跑")
                    continue
                verdict = "fail"
            elif benign == "superseded_blocked":
                _wait("新 run 撞鎖、被取代，唔算實跑")
                continue
            elif fresh_ok and state in VERIFY_OK_STATES:
                if not job_freshness.has_work_evidence(label, fresh, deployed_ts):
                    _wait("未有部署後實際工作嘅證據")
                    continue
                if last_exit is None:
                    _wait("退出碼未知")
                    continue
                if not exit_ok or (isinstance(info, dict) and info.get("last_signal")):
                    _wait(f"run {state} 但退出碼 {last_exit}")
                    continue
                verdict = "ok"
            else:
                _wait("輸出未新鮮或狀態唔係健康")
                continue
            if verdict == "ok":
                self._safe_ledger_event(label, "verified_ok", commit)
                self._safe_ledger_event(label, "resolved")
                self._clear_alert_state(label)
                pending.pop(label, None)
                rec_outbox = self.state.setdefault("recovery_outbox", [])
                rec_outbox[:] = [k for k in rec_outbox if k not in (label, f"{label}:lock_starvation")]
                self._queue_event("ok", label, commit)
                self.state.get("incident_ledger", {}).pop(label, None)
                self.state.get("incident_seeds", {}).pop(label, None)
                first_seen.pop(label, None)
                self._resolve_llm(label)
                self._record_daily("verified", label)
                self._save_state()
            else:
                self._safe_ledger_event(label, "verify_failed", commit)
                self._safe_ledger_event(label, "escalated_opus")
                pending.pop(label, None)
                plist = self.sys.installed_plists().get(label)
                if plist is not None:
                    self._unknown(label, plist, info, fresh, "最新 run 自己寫住失敗（新鮮但 failed）")
                self._queue_event("fail", label, commit)
                first_seen[label] = _iso(self.now)
                if commit:
                    rej = self.state.setdefault("rejected_commits", {}).setdefault(label, [])
                    if commit not in rej:
                        rej.append(commit)
                self._record_daily("opus", label)

        just_seen: set[str] = set()
        # incident_first_seen = 第一次偵測到嘅時間（搵修正 commit 嘅起點），同告警送達狀態無關。
        # 舊 state（冇 incident_first_seen）靠 notified 補值只做一次（遷移）；之後復發一律用本次偵測時間，
        # 否則舊 SHA 會被重新揀入 pending，吞咗新告警（Sol round 5 (e)）。
        migrate = not self.state.get("first_seen_migrated")
        for u in self.report.unknown:
            lab = u["label"]
            if lab not in first_seen and lab not in pending:
                if migrate:
                    for day, labs in sorted(notified_days.items()):
                        if lab in (labs or []):
                            first_seen[lab] = f"{day}T00:00:00"
                            break
                    else:
                        first_seen[lab] = _iso(self.now)
                        just_seen.add(lab)
                else:
                    first_seen[lab] = _iso(self.now)
                    just_seen.add(lab)
        for lab in first_seen:
            self._safe_ledger_event(lab, "seen")
        self.state["first_seen_migrated"] = True

        for label, since_iso in list(first_seen.items()):
            if label in pending or label in just_seen:    # 今輪先偵測到：修正一定喺之後，下輪先搵
                continue
            sha = self._find_fix_commit(label, since_iso)
            if sha:
                pending[label] = {"since": _iso(self.now), "commit": sha}
                moved_keys = {self._alert_details(u)[0] for u in self.report.unknown if u["label"] == label}
                self.report.unknown = [u for u in self.report.unknown if u["label"] != label]
                rec_outbox = self.state.setdefault("recovery_outbox", [])
                if rec_outbox:
                    drop = moved_keys | {label, f"{label}:lock_starvation"}
                    rec_outbox[:] = [k for k in rec_outbox if k not in drop]
                self.report.skipped.append({
                    "label": label,
                    "reason": f"已有修正 commit {sha[:7]}，入 pending 等新 run 驗證",
                })

    @staticmethod
    def _sent_ok(result) -> bool:
        """真係送達先算：disabled／dry_run／empty／零 part 都唔算（留 outbox 重試）。"""
        if not isinstance(result, dict):
            return False
        if result.get("status") in ("disabled", "dry_run", "empty_message", "not_configured"):
            return False
        parts = result.get("sent_parts")
        if isinstance(parts, int) and not isinstance(parts, bool) and parts <= 0:
            return False
        return result.get("ok") is True or result.get("status") in ("sent", "ok")

    _EVENT_HEAD = {
        "ok": "✅ {label} 修正已驗證",
        "fail": "❌ {label} 修正無效",
        "expired": "⏱️ {label} 修正驗證逾時，恢復正常告警",
        "dropped": "⚠️ {label} 修正驗證取消，恢復正常告警",
    }

    _TMP_ROOT_RE = r"/(?:(?:private/)?(?:tmp|var/folders)|Volumes/[^/\"'\n]+/(?:(?:WongChoi-Archive/)?scratch|tmp))/"
    _TMP_QUOTED_RE = re.compile(r"""(["'])""" + _TMP_ROOT_RE + r"""([^"'\n]*)\1""")
    _TMP_UNQUOTED_RE = re.compile(
        r"(?<![\w])"
        + _TMP_ROOT_RE
        + r"((?:[^\s/\"'<>()\[\]{},;:=]+(?: (?!/)[^\s/\"'<>()\[\]{},;:=]+){0,2}/)*"
        + r"(?:tmp[a-z0-9_]+(?: [a-z0-9_]*\d[a-z0-9_]*)+[^\s/\"'<>()\[\]{},;:]*|[^\s/\"'<>()\[\]{},;:]*))"
    )
    _TMP_BASENAME_RE = re.compile(
        r"(?<![A-Za-z0-9_-])"
        r"tmp(?:(?=[a-z0-9_]*\d)[a-z0-9_]{6,}(?: [a-z0-9_]*\d[a-z0-9_]*)*"
        r"|[a-z0-9_]+(?: [a-z0-9_]*\d[a-z0-9_]*)+)\b"
    )
    _TMP_ID_RE = re.compile(
        r"^tmp(?:(?=[a-z0-9_ ]*\d)[a-z0-9_ ]{5,}(?<![ ])|[a-z0-9_]{6,})"
    )
    _DASH_ID_RE = re.compile(r"""(?<=-)\d{6,}(?=$|[\s"')\]\},;:!?]|\.(?=$|\s))""")

    @classmethod
    def _mask_tmp_path(cls, body: str) -> str:
        trimmed = body.rstrip("/")
        name = trimmed.rsplit("/", 1)[-1] if trimmed else ""
        return "<tmp>/" + cls._TMP_ID_RE.sub("<id>", name)

    @classmethod
    def _alert_details(cls, u: dict) -> tuple[str, str, int]:
        cause = u.get("cause") or {}
        key = u["label"] + ":lock_starvation" if "連續 " in u.get("reason", "") and "撞鎖" in u.get("reason", "") else u["label"]
        message = cause.get("message") or u.get("reason") or ""
        incident_reason = str(u.get("reason") or message)
        interrupted_night = (key == "tennis-wong-choi.night" and cause.get("state") == "interrupted"
                and incident_reason.startswith("夜班開始咗") and "冇完成紀錄" in incident_reason)
        if interrupted_night:
            message = "夜班開始咗但冇完成紀錄，當中斷"
        message = re.sub(r"連續\s+\d+\s+輪撞鎖", "連續撞鎖", str(message))
        message = re.sub(r"(開始咗|跑咗)\s*\d+(?:\.\d+)?\s*個鐘", r"\1 <n> 個鐘", message)      # 卡死嘅 run 每轉都會加
        message = re.sub(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?", "<time>", message)
        message = re.sub(r"(?i)\bpid[=: ]+\d+", "pid=<pid>", message)
        # 只正規化暫存路徑（tmp／var/folders／外置 scratch），保留穩定檔名；支援引號／含空格路徑同暫存檔名。
        message = cls._TMP_QUOTED_RE.sub(lambda m: m.group(1) + cls._mask_tmp_path(m.group(2)) + m.group(1), message)
        message = cls._TMP_UNQUOTED_RE.sub(lambda m: cls._mask_tmp_path(m.group(1)), message)
        message = cls._TMP_BASENAME_RE.sub("<id>", message)
        message = cls._DASH_ID_RE.sub("<id>", message)
        if key == "disk":
            # 低磁碟：餘量只供顯示，唔入指紋（其他告警嘅數值照計）。
            message = re.sub(r"\d+(?:\.\d+)?\s*(?:GB|MB|%)", "<n>", message)
        fp = hashlib.sha256(json.dumps([key, None if interrupted_night else cause.get("error"), message, cause.get("started_at") if interrupted_night else cause.get("exit"), None if interrupted_night else cause.get("failed_step")], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        severity = {"none": 0, "unknown": 0, "stale": 1, "partial": 2, "blocked": 2, "failed": 3, "interrupted": 3}.get(cause.get("state"), 0)
        return key, fp, severity

    def _send_outbox(self, summary_line: str) -> bool:
        """驗證結果訊息：發送失敗就留喺 outbox，下輪重試。→ 今輪有冇真係發出去。"""
        outbox = self.state.setdefault("verification_outbox", [])
        active_labels = {item.get("label") for item in self.report.unknown}
        sent_any = False
        for ev in list(outbox):
            head = self._EVENT_HEAD.get(ev.get("kind"), "ℹ️ {label} 驗證事件").format(label=ev.get("label"))
            if ev.get("commit"):
                head += f"（commit {str(ev['commit'])[:7]}）"
            if ev.get("why"):
                head += f"：{ev['why']}"
            if ev.get("kind") == "ok" and ev.get("label") in active_labels:
                head += "\n（補發：驗證後已再復發，見新告警）"
            if ev.get("kind") == "fail":
                for snapshot in (ev.get("alerts") or {}).values():
                    if isinstance(snapshot, dict) and snapshot.get("reason"):
                        head += "\n原因：" + snapshot["reason"]
                    if isinstance(snapshot, dict) and isinstance(snapshot.get("cause"), dict):
                        cause = snapshot["cause"]
                        head += "\n故障：" + str(cause.get("error") or "unknown") + " " + str(cause.get("message") or "")[:500]
                        head += f"（退出碼 {cause.get('exit')}，步驟 {cause.get('failed_step')}）"
            msg = f"{head}\n{summary_line}"
            if self.dry_run:
                self.report.notes.append("dry-run：唔發 Telegram。會發：\n" + msg)
                continue
            result = self.sys.send_telegram(msg)
            self.report.notes.append(f"Telegram primary：{result.get('status') or result.get('ok')}")
            if self._sent_ok(result):
                outbox.remove(ev)
                snapshots = ev.get("alerts") or {}
                if ev.get("kind") == "fail":
                    changed = False
                    for key, snapshot in snapshots.items():
                        if not isinstance(snapshot, dict) or not snapshot.get("fingerprint"):
                            continue
                        observed = [self._alert_details(item) for item in self.report.unknown
                                    if self._alert_details(item)[0] == key]
                        if observed and not any(fp == snapshot["fingerprint"] for _, fp, _ in observed):
                            continue
                        if not observed and ev.get("label") in self.resolved_alerts:
                            continue
                        self.alert_state[key] = {"fingerprint": snapshot["fingerprint"],
                                                 "severity": snapshot.get("severity", 0), "first_seen": self.now,
                                                 "last_seen": self.now, "last_sent": self.now}
                        changed = True
                    if changed:
                        atomic_write(self.alert_path, self.alert_state)
                sent_any = True
            else:
                self.report.notes.append(f"驗證訊息發送失敗（{ev.get('label')}），保留喺 outbox 下輪重試")
        return sent_any

    def _maybe_daily_summary(self, summary_line: str, carried: bool) -> None:
        """每日摘要（一日最多一次）：今日有 benign／等驗證／已驗證／Opus／自動動作先發。
        已經喺今輪另一條訊息帶咗摘要行 → 當今日發過。純摘要等到 `summary_hour` 之後先發，數字先有意義。"""
        if not self.state_ok or self.state.get("summary_sent") == self.today:
            return
        if carried:
            if not self.dry_run:
                self.state["summary_sent"] = self.today
            return
        counts = self.summary_counts()
        counts["opus"] = counts["kelvin"] = 0  # persistent incidents have their own weekly reminder
        if not any(counts.values()) or datetime.fromtimestamp(self.now).hour < self.summary_hour:
            return
        msg = "📋 排程自動維修每日摘要\n" + summary_line
        if self.dry_run:
            self.report.notes.append("dry-run：唔發 Telegram。會發：\n" + msg)
            return
        result = self.sys.send_telegram(msg)
        self.report.notes.append(f"Telegram primary：{result.get('status') or result.get('ok')}")
        if self._sent_ok(result):
            self.state["summary_sent"] = self.today

    def notify(self) -> None:
        if not self._alerts_loaded:
            self.alert_state = self._load_alert_state()
            self._alerts_loaded = True
        if self.state_ok:
            for u in self.report.unknown:
                bucket = u.get("bucket", "opus")
                if bucket in ("opus", "kelvin"):
                    self._safe_ledger_event(u["label"], "escalated_" + bucket)
                self._record_daily(bucket, u["label"])
        summary_line = self.summary_line()
        self.report.summary = self.summary_counts()
        self.report.summary_line = summary_line
        # 兼容舊版未送達 ok outbox：若 alert_state 仲留住舊 snapshot，先清事故去重狀態，避免吞新復發。
        legacy_cleared = False
        for ev in self.state.get("verification_outbox") or []:
            if ev.get("kind") == "ok":
                for key, snapshot in (ev.get("alerts") or {}).items():
                    if isinstance(snapshot, dict) and self.alert_state.get(key) == snapshot:
                        self.alert_state.pop(key, None)
                        legacy_cleared = True
        if legacy_cleared and not self.dry_run:
            atomic_write(self.alert_path, self.alert_state)
        carried = self._send_outbox(summary_line) if self.state_ok else False
        notified = self.state["notified"].setdefault(self.today, [])
        def notification_key(u):
            return u["label"] + ":lock_starvation" if "連續 " in u.get("reason", "") and "撞鎖" in u.get("reason", "") else u["label"]
        fresh = []
        active_keys = set()
        observed_changed = False
        for u in self.report.unknown:
            key, fingerprint, severity = self._alert_details(u)
            active_keys.add(key)
            old = self.alert_state.get(key, {})
            last = old.get("last_sent", 0)
            first = old.get("first_seen", self.now)
            if old and not self.dry_run:
                old["last_seen"] = max(old.get("last_seen", old["first_seen"]), self.now)
                observed_changed = True
            if old.get("fingerprint") != fingerprint or severity > old.get("severity", 0) or self.now - last >= 7 * 86400:
                item = dict(u, _key=key, _fingerprint=fingerprint, _severity=severity,
                            _first=first if old.get("fingerprint") == fingerprint else self.now,
                            _weekly=bool(old.get("fingerprint") == fingerprint and severity <= old.get("severity", 0)))
                fresh.append(item)
        if observed_changed:
            atomic_write(self.alert_path, self.alert_state)
        pending_ok = {ev.get("label") for ev in (self.state.get("verification_outbox") or []) if ev.get("kind") == "ok"}
        pending_labels = set(self.state.get("pending_verification") or {})
        recovery_outbox = self.state.setdefault("recovery_outbox", [])
        if pending_ok:
            recovery_outbox[:] = [key for key in recovery_outbox if key.removesuffix(":lock_starvation") not in pending_ok]
        expired_rec = [
            key for key in recovery_outbox
            if key in active_keys or key.removesuffix(":lock_starvation") in pending_labels
        ]
        if expired_rec and not self.dry_run:
            expired_set = set(expired_rec)
            recovery_outbox[:] = [key for key in recovery_outbox if key not in expired_set]
            self.report.notes.append("過期恢復訊息已略過（故障已復發）：" + "、".join(expired_rec))
            self._save_state()
        to_recover = [key for key in recovery_outbox if key not in active_keys]
        if to_recover and not self.dry_run:
            result = self.sys.send_telegram("✅ 排程自動維修：已恢復 " + "、".join(to_recover))
            if self._sent_ok(result):
                sent_keys = set(to_recover)
                recovery_outbox[:] = [key for key in recovery_outbox if key not in sent_keys]
        if not fresh:
            if self.allow_llm and self.state_ok and not self.dry_run:
                for item in self.report.unknown:
                    if item.get("bundle") and item.get("bucket") != "kelvin":
                        self._launch_llm(item)
            self._maybe_daily_summary(summary_line, carried)
            return
        lines = [f"🛠️ 排程自動維修：{len(fresh)} 個問題唔識自己修"]
        for u in fresh:
            owner = {"network": "自動核對", "kelvin": "要 Kelvin"}.get(u.get("bucket"), "要 Opus")
            why = f"已知未修 {int((self.now - u['_first']) // 86400)} 日" if u["_weekly"] else u["reason"]
            lines.append(f"• {u['label']}（{owner}）：{why}")
        if self.report.actions:
            lines.append("已自動處理：" + "、".join(f"{a['kind']} {a['label']}（{a['result']}）" for a in self.report.actions))
        first = next((u for u in fresh if u.get("bundle")), None)
        if first:
            lines.append(f"診斷包：{Path(first['bundle']).parent}")
            if self.allow_llm and any(u.get("bucket") != "kelvin" for u in fresh):
                lines.append("Hydrogen 會先診斷（唯讀），結果另一條 Telegram；搞唔掂會講明要 Opus 處理。")
            else:
                lines.append("手動診斷：開 Claude Code，叫佢讀上面嘅診斷包。")
        lines.append(summary_line)
        text = "\n".join(lines)
        if self.dry_run:
            self.report.notes.append("dry-run：唔發 Telegram。會發：\n" + text)
            return
        result = self.sys.send_telegram(text)
        self.report.notes.append(f"Telegram primary：{result.get('status') or result.get('ok')}")
        if self._sent_ok(result):
            # 送達咗先記已通知；帶咗摘要行嘅告警就當今日摘要（失敗／disabled／零 part 都唔算，下輪重試）
            notified.extend(notification_key(u) for u in fresh)
            for u in fresh:
                self.alert_state[u["_key"]] = {"fingerprint": u["_fingerprint"], "severity": u["_severity"], "first_seen": u["_first"], "last_seen": self.now, "last_sent": self.now}
            atomic_write(self.alert_path, self.alert_state)
            if self.state_ok:
                self._maybe_daily_summary(summary_line, True)
        else:
            self.report.notes.append("告警發送失敗，唔記已通知，下輪重試")
        self._save_state()
        if self.allow_llm and self.state_ok:
            for item in self.report.unknown:
                if item.get("bundle") and item.get("bucket") != "kelvin":
                    self._launch_llm(item)

    def _launch_llm(self, item: dict) -> None:
        cause = item.get("cause") or {"label": item["label"], "state": "unknown", "exit": None, "error": "none"}
        fingerprint = cause_fingerprint(cause)
        diagnosed = self.state.setdefault("llm_fingerprints", {})
        previous = diagnosed.get(fingerprint)
        if previous is not None and self.now - previous < 3 * 86400:
            return
        if not self._allowed("llm", "all"):
            self.report.notes.append("LLM 診斷今日已達上限")
            return
        wt = self.worktree_for(item["label"])
        if wt.exists():
            # 重用舊樹：刷新 mtime，同一輪稍後嘅舊樹清理唔會揀中佢（self_repair.lock 令兩輪唔會並行）。
            # 唔補寫 ownership —— 冇紀錄嘅樹只報唔刪。
            os.utime(wt)
        else:
            if not self._git_fetch(["fetch", "origin"], 120):    # 舊 origin/main 開 worktree 會診斷錯 code
                self.report.notes.append("LLM 診斷延後：fetch 失敗，下輪再試")
                return
            rc, out = self.sys._run(["git", "-C", str(MAIN_REPO), "worktree", "add", "--detach", str(wt), "origin/main"])
            if rc != 0:
                self.report.notes.append(f"開 worktree 失敗：{out.strip()[-200:]}")
                return
            try:
                import self_repair_triage as triage
                triage.write_owner_record(wt, item["label"], self.now)
            except OSError as exc:
                self.report.notes.append(f"寫 worktree ownership 失敗（呢棵樹之後只報唔刪）：{exc}")
        diagnosed[fingerprint] = self.now
        by_label = self.state.setdefault("llm_by_label", {})
        fps = by_label.get(item["label"])
        fps = [fps] if isinstance(fps, str) else list(fps or [])
        if fingerprint not in fps:
            fps.append(fingerprint)                   # 同一 label 每種故障各自追蹤；恢復先一次清晒
        by_label[item["label"]] = fps
        self._reserve("llm", "all")
        out = Path(item["bundle"]).with_suffix(".diagnosis.md")
        pid = self.sys.spawn_llm(self.diagnosis_command(item["label"], item["bundle"], wt), wt, out.with_suffix(".log"))
        self.report.notes.append(f"已開 Hydrogen 診斷 pid {pid} → {out}（detached worktree {wt}）")

    # ── 主流程 ──
    def check_shadow(self) -> None:
        if self.dry_run:
            return
        try:
            import self_repair_shadow
            if not self_repair_shadow.observe(self.control, self._shadow_observations,
                                              datetime.fromtimestamp(self.now).astimezone()):
                self.report.notes.append("shadow 帳鎖忙：今輪略過")
        except Exception as exc:  # shadow must not alter repairs or notifications
            self.report.notes.append(f"shadow 記錄失敗：{type(exc).__name__}")

    def check_saved_candidates(self) -> None:
        if self.dry_run:
            return
        sys.path.insert(0, str(REPO / ".agents/skills/shared_wong_choi"))
        import self_repair_worker
        observations = []
        for item in self.report.unknown:
            if item.get("bundle"):
                data = self.sys.read_json(item["bundle"])
                if isinstance(data, dict):
                    observations.append(data)
        try:                                                     # 通知類事故冇 launchd 狀態可睇，靠通知有冇再出現
            sys.path.insert(0, str(REPO / ".agents/skills"))
            from shared_wong_choi import board_intake, notice_intake
            seen, notices_readable = notice_intake.observations(
                self.control, datetime.fromtimestamp(self.now).astimezone())
            observations += seen + board_intake.observations(self.control, datetime.fromtimestamp(self.now).astimezone())
            if not notices_readable:
                self.report.notes.append("通知紀錄有行讀唔到，今輪唔判已修好")
        except Exception as exc:  # noqa: BLE001
            self.report.notes.append(f"通知紀錄讀唔到，今輪唔判已修好：{type(exc).__name__}")
            notices_readable = False
        self_repair_worker.verify_saved(
            self.control, observations, lambda label: (
                board_intake.freshness(self.control, label, datetime.fromtimestamp(self.now).astimezone())
                if label.startswith(board_intake.LABEL) else self.freshness(label, self.now)),
            self.sys.send_telegram, datetime.fromtimestamp(self.now).astimezone(), allow_completion=notices_readable)

    def run(self) -> Report:
        self.control.mkdir(parents=True, exist_ok=True)
        with (self.control / "self_repair.lock").open("a") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                self.report.notes.append("另一個 self_repair 跑緊，今輪唔做")
                return self.report
            try:
                self.state = prune_state(load_state(self.state_path), self.today)
                self.state_ok = True
                if self.frozen_reason and self.frozen_reason.startswith("state 檔壞咗"):
                    self.frozen_reason = None
                self.report.unknown = [u for u in self.report.unknown if u.get("label") != "self_repair.state"]
            except StateCorrupt as exc:
                self.state = prune_state({}, self.today)
                self.state_ok = False
                self.frozen_reason = f"state 檔壞咗（{exc}）"
                if not any(u.get("label") == "self_repair.state" for u in self.report.unknown):
                    self.report.unknown.append({"label": "self_repair.state", "reason": self.frozen_reason})
            self._flush_ledger_pending()
            self.alert_state = self._load_alert_state()
            self._alerts_loaded = True
            jobs_checked = False
            for step in (self.check_release_activity, self.check_jobs, self.check_saved_candidates, self.check_shadow, self.check_holders,
                         self.check_disk, self.check_verifications, self.check_stale_worktrees):
                if step == self.check_saved_candidates and not jobs_checked:
                    self.report.notes.append("job 巡查失敗，暫緩發佈後驗證")
                    continue
                try:
                    step()
                    if step == self.check_jobs:
                        jobs_checked = True
                except Exception as exc:  # noqa: BLE001 — 一步壞唔好令其他步唔做
                    self.report.unknown.append({"label": f"self_repair.{step.__name__}",
                                                "reason": f"{type(exc).__name__}: {exc}"})
            self.notify()
            self._save_state()
            name = "latest-dryrun.json" if self.dry_run else "latest.json"
            atomic_write(self.control / "self_repair" / name, self.report.as_dict())
        return self.report


def render(report: Report) -> str:
    out = [f"== 排程自動維修 {report.today} {'(dry-run)' if report.dry_run else '(live)'}"]
    for a in report.actions:
        out.append(f"🔧 {a['kind']:9s} {a['label']}：{a['detail']} → {a['result']}")
    for s in report.skipped:
        out.append(f"⏸  {s['label']}：{s['reason']}")
    for u in report.unknown:
        out.append(f"❓ {u['label']}：{u['reason']}" + (f"（{u['bundle']}）" if u.get("bundle") else ""))
    out.extend(f"ℹ️  {n}" for n in report.notes)
    if report.summary_line:
        out.append(f"📊 {report.summary_line}")
    if len(out) == 1 or (len(out) == 2 and report.summary_line):
        out.insert(1, "✅ 冇嘢要修")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--live", action="store_true", help="真係修（預設 dry-run）")
    ap.add_argument("--allow-llm-diagnosis", action="store_true",
                    help="live 模式下有未知問題就自動開唯讀 claude -p 診斷（detached worktree，只出 markdown）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    report = SelfRepair(dry_run=not a.live, allow_llm=a.allow_llm_diagnosis and a.live).run()
    print(json.dumps(report.as_dict(), ensure_ascii=False, indent=1) if a.json else render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
