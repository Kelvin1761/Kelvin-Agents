#!/usr/bin/env python3
"""HKJC Wong Choi unattended orchestration.

This module only coordinates the existing production pipeline.  It never owns
scoring logic and never merges a model candidate.  The modes are designed
for launchd/cron:

* ``watch``: dormant off-season poll for the next materialized racecard.
* ``prerace``: run extraction -> Facts -> Logic -> scoring -> data-health -> deploy.
  Before that it snapshots HKJC SpeedPro (best-effort, never blocks; see
  ``collect_speedpro_best_effort``).
* ``intraday``: collect partial results into a prospective reverse-bias shadow only.
* ``postrace``: extract results and run the unified reflector once results exist.
  同日人手重跑要加 ``--force``，否則會 duplicate_skipped。
* ``recovery``: retry only meetings whose required sources were temporarily unavailable.
* ``weekly``: send the current performance/review state and create a non-draft
  PR only when an external candidate gate explicitly says ``passed``.
"""
from __future__ import annotations

import argparse
import copy
from contextlib import contextmanager, ExitStack
import fcntl
from glob import escape as glob_escape
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore


HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parents[3]
SHARED_RACING = PROJECT_ROOT / ".agents" / "skills" / "shared_racing" / "scripts"
SHARED_WC = PROJECT_ROOT / ".agents" / "skills"
for item in (PROJECT_ROOT, SHARED_RACING, SHARED_WC):
    if str(item) not in sys.path:
        sys.path.insert(0, str(item))

import racing_telegram  # noqa: E402
from racing_telegram import send_message  # noqa: E402
from shared_racing.live_record_exclusions import is_excluded  # noqa: E402
import hkjc_shadow_timing as shadow_timer  # noqa: E402
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import hkjc_forward_tracker as forward_tracker  # noqa: E402
from shared_wong_choi.contracts import Domain  # noqa: E402
sys.path.insert(0, str(PROJECT_ROOT / ".agents/skills/shared_racing/race_reflector/scripts"))
import hkjc_publication_receipt as publication  # noqa: E402
from shared_wong_choi.immutable_snapshot import create_immutable_snapshot, _source_record, MAX_SOURCE_BYTES, MAX_TOTAL_SOURCE_BYTES, bounded_regular_read  # noqa: E402
from shared_wong_choi.dashboard_publish_lock import inherited_fds, publication_lock  # noqa: E402
from shared_wong_choi.domain_evidence import (  # noqa: E402
    record_prediction_decision_if_configured,
    record_settlement_for_event,
)
from shared_wong_choi.evidence import DecisionState  # noqa: E402
from wongchoi_paths import (  # noqa: E402
    HK_RACING,
    HK_RACING_MIRROR,
    is_materialized_file,
    snapshot_offload_marker,
    prediction_snapshot_dir,
)


TIMEZONE = "Australia/Sydney"
DISCOVERY_URL = "https://racing.hkjc.com/zh-hk/local/information/racecard"
HKJC_ORCHESTRATOR = (
    PROJECT_ROOT
    / ".agents/skills/hkjc_racing/hkjc_wong_choi/scripts/hkjc_orchestrator.py"
)
SHARED_SCRIPTS = PROJECT_ROOT / ".agents" / "skills" / "shared_racing" / "scripts"
MISS_AUTOPSY = SHARED_SCRIPTS / "miss_autopsy.py"
CALIBRATION_BOARD = SHARED_SCRIPTS / "calibration_board.py"
POST_REVIEW = SHARED_SCRIPTS / "post_review.py"
PRERACE_NEWS = PROJECT_ROOT / ".agents" / "skills" / "shared_wong_choi" / "prerace_news.py"
REFLECTOR = (
    PROJECT_ROOT
    / ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_reflector_orchestrator.py"
)
EXTRACTOR_SCRIPTS = (
    PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_race_extractor/scripts"
)
DASHBOARD_DEPLOY = PROJECT_ROOT / "deploy.sh"
WEIGHT_REVIEW = (
    PROJECT_ROOT
    / ".agents/skills/hkjc_racing/hkjc_reflector/scripts/review_auto_weighting.py"
)
SHADOW_MONITOR = (
    PROJECT_ROOT
    / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_shadow_monitor.py"
)
REVERSE_BIAS_SHADOW = (
    PROJECT_ROOT
    / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_reverse_bias_shadow.py"
)
RAIL_DRAW_REFRESH = PROJECT_ROOT / ".agents/scripts/build_rail_draw_dataset.py"
FAST_RESULTS = EXTRACTOR_SCRIPTS / "fast_extract_results.py"
SPEEDPRO_COLLECTOR = EXTRACTOR_SCRIPTS / "collect_speedpro.py"
PIT_SECTIONS_BUILD = EXTRACTOR_SCRIPTS / "hkjc_pit_sections_build.py"
STATE_DIR = HERE / "state"
LOG_DIR = HERE / "logs"
DEFAULT_STATE = STATE_DIR / "hkjc_daily_state.json"
DEFAULT_CANDIDATE_GATE = STATE_DIR / "HKJC_Candidate_Gate.json"
DEFAULT_SHADOW_LEDGER_NAME = "HKJC_Weight_RaceShape_V3_Prospective.json"
DEFAULT_REVERSE_BIAS_LEDGER_NAME = "HKJC_Reverse_Bias_Prospective.json"
DEFAULT_FORWARD_START = date(2026, 9, 6)

EXIT_OK = 0
EXIT_TEMPORARY = 75
EXIT_FAILED = 1

_CONTROL_OUTCOME: dict[str, object] = {}
_PRERACE_STEPS: list[dict[str, object]] = []
_LOCK_TIMING: dict[str, object] = {}     # 排程鎖：等咗幾耐、等緊邊班、自己揸咗幾耐（I220）


@contextmanager
def timed_prerace_step(name: str):
    started_at = stamp()
    started = time.monotonic()
    detail = {}
    try:
        yield detail
    finally:
        _PRERACE_STEPS.append({**detail, "name": name, "started_at": started_at,
                               "finished_at": stamp(),
                               "seconds": max(0.0, time.monotonic() - started)})


def collect_pipeline_timings(output: str) -> None:
    for line in output.splitlines():
        if line.startswith("HKJC_STEP_TIMING="):
            try:
                record = json.loads(line.partition("=")[2])
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict):
                _PRERACE_STEPS.append(record)


def set_control_outcome(status: str, **detail: object) -> None:
    """Record one machine-readable scheduler outcome for the shared adapter."""
    _CONTROL_OUTCOME.clear()
    _CONTROL_OUTCOME.update({"status": status, **detail})


def emit_control_outcome(args: argparse.Namespace, code: int) -> int:
    if not args.control_json:
        return code
    if not _CONTROL_OUTCOME:
        fallback = "succeeded" if code == EXIT_OK else (
            "partial" if code == EXIT_TEMPORARY else "failed"
        )
        set_control_outcome(fallback)
    print(
        json.dumps(
            {
                **_CONTROL_OUTCOME,
                **({"steps": list(_PRERACE_STEPS)} if _PRERACE_STEPS else {}),
                **({"lock": dict(_LOCK_TIMING)} if _LOCK_TIMING else {}),
                "mode": args.mode,
                "exit_code": code,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return code


def now_local() -> datetime:
    if ZoneInfo is not None:
        return datetime.now(ZoneInfo(TIMEZONE))
    return datetime.now().astimezone()


def stamp() -> str:
    return now_local().isoformat(timespec="seconds")


def log(message: str) -> None:
    log_dir = Path(os.environ.get("WC_HKJC_SCHED_LOG_DIR") or LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)
    line = f"[{stamp()}] {message}"
    print(line, flush=True)
    with (log_dir / "hkjc_daily_schedule.log").open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def _atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            temp_path = Path(handle.name)
        os.replace(temp_path, path)
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()


def load_state(path: Path) -> dict:
    if not is_materialized_file(path):
        return {"schema_version": 1, "meetings": {}, "notifications": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {"schema_version": 1, "meetings": {}, "notifications": {}}
    payload.setdefault("schema_version", 1)
    payload.setdefault("meetings", {})
    payload.setdefault("notifications", {})
    return payload


def save_state(path: Path, state: dict) -> None:
    state["updated_at"] = stamp()
    _atomic_json(path, state)


def fetch_text(url: str) -> str:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read().decode("utf-8", errors="replace")


def discover_meetings(page_text: str, *, today: date | None = None) -> list[dict]:
    """Return unique current/future ST/HV meeting links in chronological order."""
    today = today or hk_today()
    decoded = html.unescape(page_text).replace("&amp;", "&")
    pattern = re.compile(
        r"racedate=(20\d{2})/(\d{2})/(\d{2})&Racecourse=(ST|HV)", re.I
    )
    found: dict[tuple[date, str], dict] = {}
    for match in pattern.finditer(decoded):
        meeting_date = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if meeting_date < today:
            continue
        course = match.group(4).upper()
        venue = "ShaTin" if course == "ST" else "HappyValley"
        url = (
            "https://racing.hkjc.com/zh-hk/local/information/racecard"
            f"?racedate={meeting_date:%Y/%m/%d}&Racecourse={course}&RaceNo=1"
        )
        found[(meeting_date, course)] = {
            "date": meeting_date.isoformat(),
            "course": course,
            "venue": venue,
            "url": url,
        }
    return [found[key] for key in sorted(found)]


def discover_next_meeting(
    *,
    today: date | None = None,
    fetcher: Callable[[str], str] = fetch_text,
) -> dict | None:
    meetings = discover_meetings(fetcher(DISCOVERY_URL), today=today)
    return meetings[0] if meetings else None


def meeting_dir_for(meeting: dict, *, create: bool = False) -> Path:
    prefix = f"{meeting['date']}_{meeting['venue']}"
    try:
        matches = sorted(
            path for path in HK_RACING.glob(f"{prefix}*") if path.is_dir()
        )
    except OSError as exc:
        raise RuntimeError(
            f"HKJC data root unavailable: {HK_RACING}. "
            "Make the Google Drive HK_Racing folder available offline and grant "
            "the background Python process file access."
        ) from exc
    if len(matches) > 1:
        raise RuntimeError(
            f"meeting folder ambiguity for {prefix}: "
            + ", ".join(path.name for path in matches)
        )
    if matches:
        return matches[0]
    path = HK_RACING / prefix
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def meeting_date_from_dir(path: Path) -> date | None:
    match = re.match(r"(20\d{2}-\d{2}-\d{2})", path.name)
    if not match:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


def results_url(meeting_date: date) -> str:
    return (
        "https://racing.hkjc.com/racing/information/Chinese/Racing/"
        f"LocalResults.aspx?RaceDate={meeting_date:%Y/%m/%d}&RaceNo=1"
    )


def run_cmd(cmd: list[str], *, timeout: int = 7200,
            env_overlay: dict | None = None) -> tuple[int, str]:
    log("$ " + " ".join(str(part) for part in cmd))
    env = os.environ.copy()
    env.update(env_overlay or {})
    existing = env.get("PYTHONPATH", "")
    if str(PROJECT_ROOT) not in existing.split(os.pathsep):
        env["PYTHONPATH"] = (
            f"{PROJECT_ROOT}{os.pathsep}{existing}" if existing else str(PROJECT_ROOT)
        )
    try:
        completed = subprocess.run(
            [str(part) for part in cmd],
            cwd=PROJECT_ROOT,
            env=env,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
            pass_fds=inherited_fds(),  # 持發佈鎖時 deploy.sh 要繼承同一個鎖 fd
        )
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or ""
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        return 124, f"{output}\nTIMEOUT after {timeout}s"
    output = (completed.stdout or "").strip()
    if output:
        for line in output.splitlines()[-20:]:
            log("   | " + line)
    return completed.returncode, output


_PIPELINE_LOCK_FD: int | None = None   # main() 攞到主鎖之後先設
ORPHAN_GRACE_SECONDS = 60              # 正常由主排程喺 timeout 停佢，看守只係後備
# 看守：自己揸住主鎖（唔傳落去），喺重評程序組外面。收工、過鐘或者俾主排程叫停（SIGTERM）都係：
# 停晒重評成組 → 等到組入面一個程序都冇 → 自己收工先放鎖，所以放鎖之後唔會仲有人寫檔。
_LOCK_KEEPER = """
import os, signal, sys, time
SIGNALS = {signal.SIGALRM, signal.SIGTERM}
def stop(*_):
    signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
    while True:
        try:
            os.killpg(child, signal.SIGKILL)
        except ProcessLookupError:
            return
        except PermissionError:      # macOS：組入面淨返未回收嘅殭屍
            pass
        try:
            os.waitpid(child, os.WNOHANG)
        except ChildProcessError:
            pass
        time.sleep(0.02)
def expire(*_):
    stop()
    os._exit(124)
signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
signal.signal(signal.SIGALRM, expire)
signal.signal(signal.SIGTERM, expire)
signal.alarm(int(sys.argv[1]))
os.set_inheritable(int(sys.argv[2]), False)
child = os.fork()       # 唔用 Popen：佢會等 exec 成功先返回，exec 卡住就停唔到重評
if child == 0:
    try:
        os.setpgid(0, 0)
        for number in SIGNALS | {signal.SIGPIPE}:
            signal.signal(number, signal.SIG_DFL)
        signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)
        os.execvp(sys.argv[3], sys.argv[3:])
    except BaseException as exc:
        os.write(2, f"重評開唔到：{exc}\\n".encode("utf-8", "replace"))
    finally:
        os._exit(127)
try:
    os.setpgid(child, child)    # 兩邊都設，邊個先都得
except OSError:
    pass
signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)
code = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
stop()
os._exit(code if code >= 0 else 128 - code)
"""


def _run_group(cmd, *, timeout: float, env_overlay: dict, hold_lock: bool = False) -> tuple[int, str]:
    """同 run_cmd，但逾時／中斷會殺成組程序，返回之後冇子程序仲會寫檔。

    主排程俾人強殺（SIGKILL）就執行唔到收尾；`hold_lock` 加一個看守程序揸住主鎖，
    重評未收工，補跑嗰班就攞唔到鎖，唔會兩邊同時寫同一場次；過鐘看守會停晒成組，唔會永久霸鎖（I196）。
    """
    held = (_PIPELINE_LOCK_FD,) if hold_lock and _PIPELINE_LOCK_FD is not None else ()
    log("$ " + " ".join(str(part) for part in cmd))
    env = {**os.environ, **env_overlay}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(PROJECT_ROOT), env.get("PYTHONPATH", ""))))
    argv = [str(part) for part in cmd]
    if held:
        argv = [sys.executable, "-c", _LOCK_KEEPER, str(int(timeout) + ORPHAN_GRACE_SECONDS),
                str(_PIPELINE_LOCK_FD), *argv]
    process = subprocess.Popen(argv, cwd=PROJECT_ROOT, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, start_new_session=True, encoding="utf-8", errors="replace",
                               pass_fds=held)
    try:
        try:
            output, _ = process.communicate(timeout=timeout)
        finally:
            if held and process.poll() is None:   # 重評喺看守嘅組外面：要由看守停，唔可以直接殺看守
                process.terminate()
                process.wait()
            shadow_timer.stop_owned_group(process)
    except subprocess.TimeoutExpired:
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.stdout.close()
            process.wait(timeout=1)
        return 124, f"TIMEOUT after {timeout:.0f}s"
    output = (output or "").strip()
    for line in output.splitlines()[-20:]:
        log("   | " + line)
    return process.returncode, output


_PROCESS_STARTED = time.monotonic()
CONTROL_PLANE_SECONDS = 7200     # shared_wong_choi DEFAULT_RUN_TIMEOUT_SECONDS：夠鐘會斬走成個 run
SHADOW_LEAD_SECONDS = 1800       # 首場前半個鐘起唔再做退出對照
AFTER_BLEND_RESERVE = 2700       # 留畀快照、合約同 deploy（deploy 自己上限 1800 秒）


def _blend_budget(meeting_dir: Path, now: datetime) -> float:
    """重評秒數上限：最多 15 分鐘、臨近下一場最多用剩餘時間三分一、唔食入發佈要用嘅時間；唔夠 45 秒就唔做。

    重評係成個主程式再跑一次：11 場平時約 2–4 分鐘，部機忙嗰陣單係評分試過 10 分鐘以上。
    2026-12-24 用 240 秒上限，一日兩次超時退返未混合排名（I219）。
    """
    try:   # 開跑時間只信正式排位表；有場次讀唔到就唔做
        sealed = json.loads(_sealed_race_start_times(meeting_dir, now))
        if sealed["missing"]:
            return 0.0
        left = [s for s in ((datetime.fromisoformat(t) - now).total_seconds() for t in sealed["races"].values()) if s > 0]
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0
    spare = CONTROL_PLANE_SECONDS - AFTER_BLEND_RESERVE - (time.monotonic() - _PROCESS_STARTED)
    return max(0.0, min(900.0, min(left) / 3, spare)) if left else 0.0


def _raw_scores(meeting_dir: Path) -> dict:
    """{(場檔, 馬號): 混合之前嘅原始分}。"""
    out = {}
    for path in meeting_dir.glob("Race_*_Logic.json"):
        for number, horse in json.loads(path.read_text(encoding="utf-8"))["horses"].items():
            auto = horse["python_auto"]
            out[path.name, number] = float(auto["ability_score_raw"]) - float(auto.get("model_blend_delta") or 0)
    return out


def apply_model_blend(meeting_dir: Path, gate_mode: str, stats_root: str) -> str:
    """新模型混合（EXP-20261222-38）：攞預測 → 帶住 WC_HKJC_MODEL_BLEND=1 重新評分一次。

    重評行返正式主程式（連 data health／compliance）；扣返混合分之後一定要同第一次逐匹一樣。
    任何一步失敗都還原第一次評分嘅輸出，照發現有模型；永遠唔會令 prerace 失敗。
    """
    path = f"{Path.home() / '.local/bin'}:/opt/homebrew/bin:/usr/local/bin:{os.environ.get('PATH', '/usr/bin:/bin')}"
    live = [sys.executable, str(HERE / "hkjc_model_blend_live.py"), str(meeting_dir)]
    code, output = _run_group(live, timeout=2400, env_overlay={"PATH": path})
    refreshed = code == 0
    if not refreshed:
        log(f"⚠️ 新模型預測更新失敗：{output[-300:]}")
        if code == 124:   # 外層殺咗：即刻核實雲端機已停
            _run_group([*live, "--recover"], timeout=180, env_overlay={"PATH": path})
    if not (meeting_dir / "Model_Blend.json").is_file():
        return "no_prediction"
    env = {"WC_HKJC_GATE": gate_mode, "WC_HKJC_LIVE_CARD": "1", "WC_HKJC_MODEL_BLEND": "1", "WC_DISABLE_POST_SUCCESS_DEPLOY": "1"}
    if (Path(stats_root) / ".complete").is_file():   # 凍結失敗 = 第一次都係用正常來源
        env["WC_HKJC_STATS_ROOT"] = stats_root

    def outputs():
        # 只還原重評自己會寫嘅檔；其他（賠率歷史、賽前預覽、鎖檔）即場程式同時寫緊，還原會冚走新資料
        return {p for p in meeting_dir.iterdir() if p.is_file() and (p.name.startswith(("Race_", ".Race_")) or p.name in {
            "HKJC_Auto_Scoring.csv", "evaluation_summary.json", "Data_Health.json", "Data_Health.md"})}

    with tempfile.TemporaryDirectory(prefix="hkjc-blend-backup-") as backup:
        originals = outputs()
        for p in originals:
            shutil.copy2(p, Path(backup) / p.name)
        baseline = _raw_scores(meeting_dir)
        budget = _blend_budget(meeting_dir, datetime.now(timezone.utc))
        if budget < 45:
            log("⚠️ 太近開跑或者開跑時間未齊，唔再重評，照發現有模型")
            return "too_close"
        problem = "crashed"
        try:
            code, output = _run_group([sys.executable, str(HKJC_ORCHESTRATOR), str(meeting_dir), "--skip-extract", "--skip-facts",
                                    "--skip-logic", "--validate-engine", "--skip-cloudflare-deploy"], timeout=budget, env_overlay=env, hold_lock=True)
            if code:
                problem = output[-300:] or f"rc={code}"
            else:   # 核對過先清 problem：讀分拋例外都要行還原
                again = _raw_scores(meeting_dir)
                problem = ""
                if again.keys() != baseline.keys() or any(abs(again[k] - baseline[k]) > 3e-4 for k in baseline):
                    problem = "扣返混合分之後同第一次評分唔一樣"
        finally:
            if problem:
                for p in outputs() - originals:
                    p.unlink()
                for p in originals:
                    temp = p.with_name(f".{p.name}.restore")
                    shutil.copy2(Path(backup) / p.name, temp)
                    os.replace(temp, p)
    if problem:
        log(f"⚠️ 新模型混合重評失敗，已還原現有模型輸出：{problem}")
        return "failed_restored"
    return _blend_summary(meeting_dir, "預測已更新" if refreshed else "預測未更新，沿用排位冇變嘅上一份")


def _blend_in_one_pass(meeting_dir: Path, now: datetime) -> bool:
    """首場前半個鐘內或者已開跑：新預測攞唔到，退出對照亦收咗工，主程式直接帶住上一份預測評分一次。

    2026-12-26 沙田：返網補跑喺賽事中途做「先純引擎、再重評」，重評只剩 83 秒而超時，網站跌返舊模型排名（I371）。
    排位有變嘅場次由 `model_blend._load` 逐場擋，照用現有模型。
    """
    if not (meeting_dir / "Model_Blend.json").is_file():
        return False
    try:
        sealed = json.loads(_sealed_race_start_times(meeting_dir, now))
        first = min(datetime.fromisoformat(t) for t in sealed["races"].values())
        return not sealed["missing"] and now >= first - timedelta(seconds=SHADOW_LEAD_SECONDS)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _blend_summary(meeting_dir: Path, how: str) -> str:
    states = [json.loads(p.read_text(encoding="utf-8")).get("python_auto_model_blend") or {} for p in sorted(meeting_dir.glob("Race_*_Logic.json"))]
    used = sum(bool(s.get("applied")) for s in states)
    log(f"新模型混合：{used}/{len(states)} 場用咗（{how}）")
    return f"applied_{used}_of_{len(states)}"


def _notify_blend(state: dict, meeting: dict, result: str) -> None:
    """混合冇用齊就通知，唔可以淨係寫 log；同一場次同一結果只發一次。只講今次評分，發唔發佈仲未知。"""
    record = state.setdefault("meetings", {}).setdefault(f"{meeting['date']}|{meeting['venue']}", {})
    used = re.fullmatch(r"applied_(\d+)_of_(\d+)", result)
    if used and used[1] == used[2] != "0":
        record.pop("blend_notice", None)
        return
    if record.get("blend_notice") == result:
        return
    if used:
        what = f"{used[2]} 場入面得 {used[1]} 場用到合併試驗模型嘅排名，其餘用返原有模型"
    else:
        why = {"failed_restored": "重新評分失敗或者超時", "no_prediction": "攞唔到試驗模型預測",
               "too_close": "剩餘時間唔夠，或者開跑時間未齊"}.get(result, "程式出錯")
        what = f"今次評分用返原有模型排名，冇合併試驗模型（{why}）"
    if notify(f"⚠️ HKJC 混合排名｜{meeting['date']} {meeting['venue']}\n{what}。"):
        record["blend_notice"] = result


def _shadow_deadline(meeting_dir: Path, now: datetime) -> float:
    sealed = json.loads(_sealed_race_start_times(meeting_dir, now))
    if sealed.get("missing") or "1" not in sealed.get("races", {}):
        return 0.0
    start = datetime.fromisoformat(sealed["races"]["1"])
    return max(0.0, min(900.0, (start - now).total_seconds() - SHADOW_LEAD_SECONDS))


def _run_shadow(cmd, timeout, env_overlay):
    env = os.environ.copy()
    env.update(env_overlay)
    env["WC_HKJC_OUTER_SHADOW"] = "1"
    env.pop("WC_HKJC_FREEZE_STATS_TO", None)
    env.pop(shadow_timer.ENV, None)
    try:
        timer = tempfile.TemporaryFile()
    except OSError:
        timer = None
    fds = ()
    timed_out = False
    try:
        if timer is not None:
            env[shadow_timer.ENV] = str(timer.fileno())
            fds = (timer.fileno(),)
        process = subprocess.Popen(cmd, cwd=PROJECT_ROOT, env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, start_new_session=True, pass_fds=fds,
                                   encoding="utf-8", errors="replace")
        try:
            try:
                output, _ = process.communicate(timeout=timeout)
            finally:
                # Even a normal exit can leave descendants holding a timer or a copy.
                shadow_timer.stop_owned_group(process)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                # A detached pipe holder must not block the next pre-race step.
                process.stdout.close()
                process.wait(timeout=1)
            return 124, "shadow_timeout"
        return process.returncode, output
    finally:
        if timer is not None:
            try:
                _PRERACE_STEPS.extend(shadow_timer.collect(timer, timed_out=timed_out))
            except (OSError, ValueError):
                log("HKJC 退出馬測試分段用時未能核實")
            finally:
                timer.close()


def notify(message: str, *, audience: str = "primary", require_complete: bool = False) -> bool:
    try:
        result = send_message(message, audience=audience)
        if not result.get("ok"):
            log(f"Telegram warning: {result}")
        if require_complete:
            return (result.get("ok") is True and result.get("status") == "sent"
                    and result.get("total_parts", 0) > 0
                    and result.get("sent_parts") == result.get("total_parts"))
        return result.get("status") not in {"disabled", "dry_run"} and result.get("sent_parts", 0) > 0
    except Exception as exc:  # noqa: BLE001
        log(f"Telegram warning: {type(exc).__name__}: {exc}")
        return False


def notify_key(key: str, message: str, *, audience: str = "primary", legacy_sent: bool = False) -> str:
    """一次性提醒（新賽日、外隊馬、SpeedPro）：防重交畀共用 notify_once，回傳 sent／pending／unsent。
    確定未送出（包括通知停用）下次照補；結果不明唔重發，由健康檢查列出。"""
    try:
        status = racing_telegram.notify_once(key, message, audience=audience, legacy_sent=legacy_sent)
    except Exception as exc:  # noqa: BLE001 —— 連狀態都寫唔到：唔知發咗未，當 pending
        log(f"Telegram warning: {key}: {type(exc).__name__}: {exc}")
        return "pending"
    if status != "sent":
        log(f"Telegram {key}: {status}")
    return status


def mirror_meeting(meeting_dir: Path) -> dict:
    """Best-effort copy from the local HK primary to the familiar Drive folder."""
    if HK_RACING_MIRROR is None or HK_RACING_MIRROR == HK_RACING:
        return {"status": "not_configured", "copied": 0, "failed": 0}
    copied = 0
    failures: list[str] = []
    try:
        relative = meeting_dir.resolve().relative_to(HK_RACING.resolve())
    except ValueError:
        return {"status": "outside_primary", "copied": 0, "failed": 1}
    destination_root = HK_RACING_MIRROR / relative
    for source in sorted(path for path in meeting_dir.rglob("*") if path.is_file()):
        target = destination_root / source.relative_to(meeting_dir)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            copied += 1
        except OSError as exc:
            failures.append(f"{source.name}: {type(exc).__name__}")
            if len(failures) >= 8:
                break
    status = "ok" if not failures else ("partial" if copied else "unavailable")
    if failures:
        log("HKJC Drive mirror warning: " + ", ".join(failures))
    return {"status": status, "copied": copied, "failed": len(failures)}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


SNAPSHOT_SOURCE_PATTERNS = (
    "* Facts.md",
    "* 排位表.md",
    "* 晨操.md",
    "* 晨操.json",
)
SNAPSHOT_PATTERNS = (
    *SNAPSHOT_SOURCE_PATTERNS,
    "Race_*_Logic.json",
    "Race_*_Auto_Analysis.md",
    "Race_*_Auto_Scoring.csv",
    "HKJC_Auto_Scoring.csv",
    "HKJC_Scratched_Starts_Shadow.json",
    "Data_Health.json",
    "Data_Health.md",
)


def _bounded_card_read(path: Path, limit: int = MAX_SOURCE_BYTES) -> bytes:
    return bounded_regular_read(path, limit)


def _sealed_race_start_times(meeting_dir: Path, captured_at: datetime, card_bytes=None, readiness_raw=None) -> bytes:
    """Seal each racecard's Hong Kong post time and its source bytes."""
    try:
        meeting_day = date.fromisoformat(meeting_dir.name[:10])
        cards = sorted(meeting_dir.glob("* Race * 排位表.md"))
        if not cards:
            raise ValueError("no racecards")
        known = {m.group(1) for path in meeting_dir.glob("Race_*_*")
                 if (m := re.fullmatch(r"Race_(\d+)_(?:Logic\.json|Auto_Scoring\.csv)", path.name))}
        readiness = json.loads(readiness_raw if readiness_raw is not None else _bounded_card_read(meeting_dir / "Extraction_Readiness.json"))
        official = {str(row["race"]) for row in readiness["races"]}
        if (readiness.get("meeting_date", "").replace("/", "-") != meeting_day.isoformat()
                or not official or len(official) != len(readiness["races"])
                or len(official) != readiness["expected_races"]
                or any(not re.fullmatch(r"[1-9]\d?", n) or int(n) > 14 for n in official)
                or official != {str(n) for n in range(1, len(official) + 1)}):
            raise ValueError("invalid official race inventory")
        known.update(official)
        races, sources = {}, {}
        seen = set()
        venue = {"ShaTin": "沙田", "HappyValley": "跑馬地", "沙田": "沙田", "跑馬地": "跑馬地"}.get(meeting_dir.name[11:])
        if venue is None:
            raise ValueError("unknown meeting venue")
        for card in cards:
            match = re.search(r"Race\s+(\d+)\s+排位表\.md$", card.name, re.I)
            if not match:
                continue
            race = match.group(1)
            if race in seen:
                raise ValueError("duplicate racecard")
            seen.add(race)
            known.add(race)
            try:
                raw = card_bytes[card.name] if card_bytes is not None else _bounded_card_read(card)
                from shared_wong_choi.learning_racing_time import parse_hkjc_card
                if not card.name.startswith(meeting_day.strftime("%m-%d") + " "):
                    raise ValueError("racecard identity mismatch")
                start = parse_hkjc_card(raw, meeting_dir.name, int(race))
                races[race] = start.astimezone(timezone.utc).isoformat()
                sources[race] = {"name": card.name, "sha256": hashlib.sha256(raw).hexdigest()}
            except (OSError, UnicodeError, ValueError):
                continue
        if not races:
            raise ValueError("no readable race start times")
        if any(not re.fullmatch(r"[1-9]\d?", n) or int(n) > 14 for n in known):
            raise ValueError("invalid race number")
        known.update(str(n) for n in range(1, max(map(int, known)) + 1))
        result = {"decision_at": captured_at.astimezone(timezone.utc).isoformat(),
                  "source": sources, "races": races, "missing": sorted(known - races.keys())}
    except Exception as exc:  # timetable failure must never block a prediction snapshot
        result = {"status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}
    return (json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def create_prediction_snapshot(meeting_dir: Path, *, at: datetime | None = None, include_scratched_shadow: bool = True) -> Path:
    """Retry a bounded number of times if a source refresh interrupts capture."""
    for attempt in range(3):
        try:
            return _create_prediction_snapshot_once(meeting_dir, at=at, include_scratched_shadow=include_scratched_shadow)
        except (OSError, ValueError, RuntimeError):
            if attempt == 2:
                raise


def write_l200c_shadow(meeting_dir: Path, snapshot: Path, *, table_path: Path | None = None, at: datetime | None = None) -> Path:
    """Freeze the separate shadow beside snapshots, before the first race starts."""
    scripts = PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from hkjc_racing_engine.last200 import shadow_features
    from hkjc_shadow_monitor import _first_post_time

    captured = at or now_local()
    post = _first_post_time(meeting_dir)
    if post is None or captured.tzinfo is None or post.tzinfo is None or captured >= post:
        raise ValueError("L200C shadow capture time is not verifiably before first post")
    race_date = meeting_dir.name[:10]
    date.fromisoformat(race_date)
    table_path = table_path or (Path(HK_RACING) / "HKJC_Sections" / "last200.json")
    table = json.loads(table_path.read_text(encoding="utf-8"))
    if not isinstance(table.get("horses"), dict):
        raise ValueError("invalid L200C observations")
    manifest_raw = (snapshot / "manifest.json").read_bytes()
    manifest = json.loads(manifest_raw)
    if manifest.get("immutable_prediction_snapshot") is not True:
        raise ValueError("snapshot is not immutable")
    expected = {row["name"]: row["sha256"] for row in manifest["files"]}
    races = {}
    for path in sorted(snapshot.glob("Race_*_Logic.json")):
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected.get(path.name):
            raise ValueError("snapshot logic hash mismatch")
        match = re.fullmatch(r"Race_(\d+)_Logic\.json", path.name)
        if match:
            horses = json.loads(raw).get("horses") or {}
            features = shadow_features(horses, race_date, table)
            for item in features.values():
                record = item.get("last200") or {}
                item["has_value"] = record.get("c") is not None
                item["source_date"] = record.get("date")
            races[match.group(1)] = features
    if not races:
        raise ValueError("snapshot has no races")
    payload = {"version": 1, "snapshot": snapshot.name,
               "manifest_sha256": hashlib.sha256(manifest_raw).hexdigest(),
               "captured_at": captured.isoformat(), "races": races}
    target = meeting_dir / "L200C_Shadow" / snapshot.name / "L200C_Shadow.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    # Never replace an earlier decision, including on unchanged snapshot reruns.
    encoded = (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode()
    fd, tmp = tempfile.mkstemp(prefix=".l200c-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(encoded)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.link(tmp, target)
        except FileExistsError:
            pass
    finally:
        os.unlink(tmp)
    return target


def _create_prediction_snapshot_once(meeting_dir: Path, *, at: datetime | None = None, include_scratched_shadow: bool = True) -> Path:
    """Create an immutable pre-race snapshot; identical reruns reuse the last one."""
    if snapshot_offload_marker(meeting_dir, "Prediction_Snapshots").is_file():
        # A new local folder would hide the offloaded one from every reader.
        raise RuntimeError(
            f"{meeting_dir.name}: snapshots are offloaded; restore first with "
            ".agents/scripts/offload_prediction_snapshots.py --restore"
        )
    files = sorted({
        path
        for pattern in SNAPSHOT_PATTERNS
        for path in meeting_dir.glob(pattern)
        if path.is_file() and is_materialized_file(path)
        and (include_scratched_shadow or path.name != "HKJC_Scratched_Starts_Shadow.json")
    })
    if not files:
        raise RuntimeError(f"no pre-race artifacts to snapshot in {meeting_dir}")
    captured_at = at or now_local()
    card_bytes = {}
    for p in files:
        if re.search(r" Race \d+ 排位表\.md$", p.name):
            remaining = MAX_TOTAL_SOURCE_BYTES - sum(map(len, card_bytes.values()))
            card_bytes[p.name] = _bounded_card_read(p, min(MAX_SOURCE_BYTES, remaining))
    try:
        readiness_raw = _bounded_card_read(meeting_dir / "Extraction_Readiness.json")
    except (OSError, ValueError):
        readiness_raw = None
    sealed = _sealed_race_start_times(meeting_dir, captured_at, card_bytes, readiness_raw if readiness_raw is not None else b"")
    additional = {"Race_Start_Times.sealed.json": sealed}
    if readiness_raw:
        additional["Extraction_Readiness.json"] = readiness_raw
    # Preserve the original decision clock when all timetable inputs are unchanged.
    reuse_files = None
    reuse_signature = None
    manifests = sorted((meeting_dir / "Prediction_Snapshots").glob("*/manifest.json"), reverse=True)
    if manifests:
        try:
            previous = manifests[0].parent / "Race_Start_Times.sealed.json"
            old_raw = bounded_regular_read(previous)
            old, new = json.loads(old_raw), json.loads(sealed)
            manifest = json.loads(bounded_regular_read(manifests[0]))
            entry = next(x for x in manifest["files"] if x["name"] == previous.name)
            previous_sources = {x["name"]: x["sha256"] for x in manifest["files"]
                                if x["name"] not in {previous.name, "Research_Source_File_Metadata.json", "Extraction_Readiness.json"}}
            current_sources = {p.name: _source_record(p)[0]["sha256"] for p in files}
            old_readiness = next((x["sha256"] for x in manifest["files"] if x["name"] == "Extraction_Readiness.json"), None)
            new_readiness = hashlib.sha256(readiness_raw).hexdigest() if readiness_raw else None
            metadata_raw = bounded_regular_read(manifests[0].parent / "Research_Source_File_Metadata.json")
            metadata = json.loads(metadata_raw)
            metadata_entry = next(x for x in manifest["files"] if x["name"] == "Research_Source_File_Metadata.json")
            metadata_names = sorted({path.name for pattern in SNAPSHOT_SOURCE_PATTERNS
                                     for path in meeting_dir.glob(pattern) if path in files})
            current_metadata = [_source_record(meeting_dir / name)[0] for name in metadata_names]
            old_at = datetime.fromisoformat(old["decision_at"].replace("Z", "+00:00"))
            manifest_at = datetime.fromisoformat(manifest["created_at"].replace("Z", "+00:00"))
            if (old_at.utcoffset() is not None and manifest_at.utcoffset() is not None
                    and hashlib.sha256(old_raw).hexdigest() == entry["sha256"]
                    and old_at == manifest_at and previous_sources == current_sources and old_readiness == new_readiness
                    and hashlib.sha256(metadata_raw).hexdigest() == metadata_entry["sha256"]
                    and metadata["files"] == current_metadata
                    and {k: v for k, v in old.items() if k != "decision_at"}
                    == {k: v for k, v in new.items() if k != "decision_at"}):
                reuse_files = dict(additional, **{"Race_Start_Times.sealed.json": old_raw})
                reuse_signature = manifest["signature"]
        except (OSError, ValueError, KeyError, TypeError, StopIteration):
            pass
    snapshot_args = dict(
        domain="hkjc", event_id=meeting_dir.name,
        patterns=[glob_escape(source.name) for source in files], root_name="Prediction_Snapshots",
        at=captured_at, capture_file_metadata=True,
        expected_source_hashes={name: hashlib.sha256(raw).hexdigest() for name, raw in card_bytes.items()},
        additional_files=additional,
        reuse_latest_only=True, reuse_additional_files=reuse_files, reuse_signature=reuse_signature,
        metadata_source_names=sorted({path.name for pattern in SNAPSHOT_SOURCE_PATTERNS
            for path in meeting_dir.glob(pattern) if path in files}),
    )
    try:
        return create_immutable_snapshot(meeting_dir, **snapshot_args)
    except RuntimeError as exc:
        if str(exc) != "snapshot source changed after timetable capture":
            raise
        # The captured timetable no longer describes the source being archived.
        # Preserve the snapshot, but never publish an unverified timetable.
        snapshot_args["additional_files"] = dict(additional, **{
            "Race_Start_Times.sealed.json": b'{"status": "unavailable", "reason": "racecard_changed"}\n',
        })
        snapshot_args["expected_source_hashes"] = None
        snapshot_args["reuse_additional_files"] = None
        snapshot_args["reuse_signature"] = None
        return create_immutable_snapshot(meeting_dir, **snapshot_args)


ODDS_ALERT_EVERY = 6


def capture_prerace_odds(
    state: dict,
    state_path: Path,
    meeting: dict,
    meeting_dir: Path,
    label: str,
    *,
    capture: Callable[..., dict] | None = None,
) -> dict:
    """影一次 HKJC 賽前 WIN/PLA 賠率快照。**永遠唔會拋，亦唔會改 exit code。**

    賠率係將來研究用嘅 forward 證據（市場混合／去水／位獨一致／落飛），唔係
    評分輸入 —— 所以佢失敗唔可以拖冧預測 pipeline。但都唔可以靜靜失敗：
    「無輸出唔會報錯」呢個 repo 已經中過好多次。所以失敗寫入 state
    （`odds_capture.failure_streak`）、寫 log，第一次同之後每 6 次推 Telegram，
    恢復時再推一次。
    """
    key = f"{meeting['date']}|{meeting['venue']}"
    # 開關：`WC_HKJC_ODDS_CAPTURE=0` 關閉（測試 conftest 預設關，防止單元測試
    # 真係打 HKJC）。注入 `capture` 嘅呼叫唔受影響。
    if capture is None and os.environ.get("WC_HKJC_ODDS_CAPTURE", "1") == "0":
        log(f"HKJC odds capture disabled（{label}）")
        return {"status": "disabled"}
    try:
        if capture is None:
            if str(EXTRACTOR_SCRIPTS) not in sys.path:
                sys.path.insert(0, str(EXTRACTOR_SCRIPTS))
            from hkjc_odds_capture import capture_meeting as capture
        result = capture(
            meeting_dir,
            race_date=meeting["date"],
            venue=meeting["venue"],
            venue_code=meeting.get("course") or ("ST" if meeting["venue"] == "ShaTin" else "HV"),
            label=label,
        )
        error = ""
    except Exception as exc:  # noqa: BLE001 — 任何錯都只係「今次影唔到」
        result = {"status": "error"}
        error = f"{type(exc).__name__}: {exc}"
    try:
        record = state.setdefault("meetings", {}).setdefault(key, {})
        odds = record.setdefault("odds_capture", {})
        previous_streak = int(odds.get("failure_streak") or 0)
        odds.update({"last_attempt": stamp(), "last_label": label,
                     "last_status": result.get("status")})
        if error:
            streak = previous_streak + 1
            odds.update({"failure_streak": streak, "last_error": error[-300:]})
            log(f"HKJC odds capture 失敗（{label}，第 {streak} 次）：{error}")
            if streak == 1 or streak % ODDS_ALERT_EVERY == 0:
                notify(f"⚠️ HKJC 賽前賠率快照失敗｜{meeting['date']} {meeting['venue']}\n"
                       f"{label}｜連續第 {streak} 次\n{error[-300:]}\n"
                       "預測 pipeline 照常行；只係少咗一個賠率時間點。")
        else:
            odds.update({"failure_streak": 0, "last_error": ""})
            if result.get("status") == "ok":
                odds["last_success"] = stamp()
                odds["snapshots"] = int(odds.get("snapshots") or 0) + 1
            log(f"HKJC odds capture {result.get('status')}（{label}）："
                f"{result.get('races', 0)} 場 / {result.get('runners', 0)} 匹")
            if previous_streak:
                notify(f"✅ HKJC 賽前賠率快照恢復｜{meeting['date']} {meeting['venue']}\n"
                       f"{label}｜之前連續失敗 {previous_streak} 次")
        save_state(state_path, state)
    except Exception as exc:  # noqa: BLE001
        log(f"HKJC odds capture state 寫入失敗：{type(exc).__name__}: {exc}")
    return {**result, "error": error} if error else result


def capture_exotic_shadow_odds(meeting_dir: Path, meeting: dict) -> None:
    if os.environ.get("WC_HKJC_ODDS_CAPTURE", "1") == "0":
        return
    try:
        from hkjc_exotic_shadow import capture_exotic_prices
        capture_exotic_prices(meeting_dir, meeting["date"], meeting.get("course") or
                              ("ST" if meeting["venue"] == "ShaTin" else "HV"))
    except Exception as exc:  # noqa: BLE001
        log(f"⚠️ HKJC exotic odds capture {meeting_dir.name}: {type(exc).__name__}: {exc}")


def seal_l200c_shadow(meeting_dir: Path, snapshot: Path) -> None:
    """每份快照各有自己一份，forward 只讀真係發佈過嗰份，所以部署前封都得，今次塊板先讀到。唔可以阻住發佈。"""
    try:
        if any(t.kind == "l200c" and not t.decided for t in forward_tracker.FORWARD_TESTS):
            write_l200c_shadow(meeting_dir, snapshot)
    except Exception as exc:  # shadow is observational and must not block scoring
        log(f"⚠️ L200C shadow 寫入失敗：{type(exc).__name__}: {exc}")


def step_exotic_shadow(meeting_dir: Path, phase: str):
    """Best-effort observational seal or settlement; never block the run."""
    try:
        from hkjc_exotic_shadow import run_for_meeting
        result = run_for_meeting(meeting_dir)
        status = result.get("status")
        vetoes = result.get("quote_vetoes") or {}
        if vetoes:
            log(f"⚠️ HKJC 組合 {meeting_dir.name} 部分場次停封新價 {vetoes}")
        if status not in ("sealed", "settled"):
            log(f"⚠️ HKJC exotic shadow {phase} {meeting_dir.name}: {status}")
        else:
            log(f"HKJC exotic shadow {phase} {meeting_dir.name}: {status}")
        return status
    except Exception as exc:  # shadow must not affect the daily run
        log(f"⚠️ HKJC exotic shadow {phase} {meeting_dir.name}: {type(exc).__name__}: {exc}")


def settle_unverified_shadows(meeting_dir: Path, state_path: Path) -> bool:
    """獨立封印唔依賴正式覆盤；失敗保留賽日供下次重試。"""
    try:
        success = True
        root = prediction_snapshot_dir(meeting_dir, "Prediction_Snapshots") / "Reverse_Bias"
        if publication.scan(root, "reverse_bias_after_R*.json"):
            code, output = run_cmd([sys.executable, str(REVERSE_BIAS_SHADOW), str(meeting_dir),
                                    "--settle", "--ledger", str(state_path.parent / DEFAULT_REVERSE_BIAS_LEDGER_NAME)])
            if code or json.loads(output).get("status") != "settled":
                log(f"reverse-bias shadow settlement pending {meeting_dir.name}: {output[-600:]}")
                success = False
        if (meeting_dir / "HKJC_Exotic_Shadow.json").exists():
            if step_exotic_shadow(meeting_dir, "postrace") != "settled":
                success = False
        return success
    except Exception as exc:  # 留返下次重試
        log(f"independent shadow settlement pending {meeting_dir.name}: {type(exc).__name__}: {exc}")
        return False


def health_status(meeting_dir: Path) -> str:
    path = meeting_dir / "Data_Health.json"
    if not is_materialized_file(path):
        return "❌ Data health report missing"
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        summary = report["summary"]
    except (KeyError, OSError, UnicodeError, json.JSONDecodeError):
        return "❌ Data health report invalid"
    coverage = summary.get("average_coverage_pct")
    coverage_text = "—" if coverage is None else f"{float(coverage):.1f}%"
    policy_features = summary.get("policy_neutral_features") or []
    policy_labels = {"track_going_score": "場地適性"}
    policy_text = ""
    if policy_features:
        labels = [policy_labels.get(key, key) for key in policy_features]
        policy_text = f"｜policy-neutral {','.join(labels)}"
    coverage_label = (
        "evidence coverage"
        if summary.get("coverage_metric") == "applicable_pre_race_evidence"
        else "legacy coverage"
    )
    return (
        f"{report.get('status', 'unknown').upper()}｜{summary.get('races', 0)}場／"
        f"{summary.get('horses', 0)}匹｜{summary.get('errors', 0)} errors／"
        f"{summary.get('warnings', 0)} warnings｜{coverage_label} {coverage_text}{policy_text}"
    )


def run_watch(state: dict, state_path: Path, *, meeting: dict | None = None) -> int:
    try:
        meeting = meeting or discover_next_meeting()
    except Exception as exc:  # noqa: BLE001
        log(f"HKJC racecard poll temporary failure: {exc}")
        set_control_outcome("partial", reason="racecard_discovery_failed")
        return EXIT_TEMPORARY
    if meeting is None:
        log("HKJC dormant: official site has no future racecard yet")
        set_control_outcome("dormant", reason="no_future_racecard")
        return EXIT_OK
    key = f"{meeting['date']}|{meeting['venue']}"
    notice_key = f"hkjc-racecard:{key}"
    notes = state["notifications"]
    # 防重由 notify_once 負責；舊版 racecard_available 等於呢個賽日＝當已發
    legacy = not notes.get("racecard_notice_migrated") and notes.get("racecard_available") == key
    notify_key(
        notice_key,
        "🏇 HKJC 新賽季／下一賽日 racecard 已可用\n"
        f"{meeting['date']} {meeting['venue']}\n"
        "automation 會開始 pre-race extraction、scoring、data-health 同 snapshot。",
        legacy_sent=legacy,
    )
    # 舊標記要等共用通知帳真係登記咗先算遷移完；寫帳失敗就保留舊標記，下次再登記，唔會重發。
    # 唔係舊標記嗰個賽日（新賽日）就冇嘢要遷移。
    try:
        registered = racing_telegram.notice_status(notice_key) is not None
    except Exception:  # noqa: BLE001
        registered = False
    migrated = bool(notes.get("racecard_notice_migrated")) or not legacy or registered
    # racecard_available 唔再係通知標記，只係「最近見到嘅賽日」：data_health_daily 靠佢認賽日
    if notes.get("racecard_available") != key or bool(notes.get("racecard_notice_migrated")) != migrated:
        notes["racecard_available"] = key
        notes["racecard_notice_migrated"] = migrated
        save_state(state_path, state)
    set_control_outcome("succeeded", meeting=key)
    return EXIT_OK


DASHBOARD_DIR = PROJECT_ROOT / "Horse_Racing_Dashboard"
DASHBOARD_GENERATOR = DASHBOARD_DIR / "generate_static.py"
DASHBOARD_FETCH_LIVE = DASHBOARD_DIR / "scripts" / "fetch_live_snapshot.py"
DASHBOARD_LIVE_URL = os.environ.get(
    "WC_DASHBOARD_LIVE_SNAPSHOT_URL",
    "https://wongchoi-dashboard.pages.dev/dashboard-data.json",
)


RESULTS_DB_SCRIPTS = PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_reflector/scripts"
COMPREHENSIVE_STATS_SCRIPT = PROJECT_ROOT / ".agents/scripts/build_comprehensive_stats.py"


def remind_foreign_horses(state: dict, state_path: Path, key: str, meeting_dir: Path) -> None:
    """有外隊馬嘅賽日（國際賽日）提一次（Kelvin 2026-11-14 決定 4）：外隊馬冇本地往績、維度用中性；
    要檢查 HKJC formguide／全日出賽 PDF 有冇海外往績，再諗點用（只用 HKJC 數據）。每個賽日只推一次。"""
    try:
        notice_key = f"hkjc-foreign-horses:{key}"
        status = racing_telegram.notice_status(notice_key)
        if status in ("sent", "pending"):          # 已發／待核對：唔再掃、唔再發
            return
        if status is None and (state.get("meetings") or {}).get(key, {}).get("foreign_reminded"):
            # 舊標記＝當已發：只登記，唔發
            racing_telegram.notify_once(notice_key, "（舊標記：已提醒）", audience="primary", legacy_sent=True)
            return
        found = []
        scripts = PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        from hkjc_racing_engine.visitor import is_foreign  # 一個標準（12-11）
        for lf in sorted(meeting_dir.glob("Race_*_Logic.json")):
            horses = (json.loads(lf.read_text(encoding="utf-8")).get("horses") or {})
            for no, h in horses.items():
                if isinstance(h, dict) and is_foreign(h):
                    found.append(f"{lf.stem.split('_')[1]}場 {no}號 {h.get('horse_name', '')}")
        if found:
            notify_key(notice_key,
                       "🌏 HKJC 國際賽日：有外隊馬（冇本地往績嘅維度用外隊馬評估分入分，EXP-20261211-04）\n"
                       + "\n".join(found[:20])
                       + "\n👉 dashboard tooltip 有「評估分入分第 N 名（中性做法第 M 名）」；賽後睇 forward 追蹤")
    except Exception as exc:  # 提示失敗唔可以令賽前流程失敗
        log(f"foreign-horse reminder failed: {exc}")


def update_pit_sections_async() -> None:
    """賽果入庫後喺背景更新段速 FT 表（EXP-20261114-04；Kelvin 2026-11-14 決定上線）。

    背景跑係因為補抓分段頁會慢速（4–8 秒／頁）而且香港賽馬時段會暫停 —— 唔可以卡住覆盤。
    失敗／外置碟冇掛載由腳本自己推 Telegram（primary），live 繼續用上一版表。
    測試入面唔准真係開（2026-11-15 發現：發佈 gate 跑測試時真係抓 HKJC、重寫外置碟同本機表）。"""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("WC_DISABLE_PIT_UPDATE"):
        log("pit-sections: 測試／停用中，唔開背景更新")
        return
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / "pit_sections_update.log", "a", encoding="utf-8") as fh:
            subprocess.Popen([sys.executable, str(PIT_SECTIONS_BUILD), "update"], cwd=str(PROJECT_ROOT),
                             stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
        log("pit-sections: 背景更新已開始")
    except Exception as exc:  # 更新表唔可以令覆盤失敗
        log(f"pit-sections: 開唔到背景更新：{exc}")


def update_calibration_shadow_async() -> None:
    """校準機率 shadow（EXP-20261125-07）：賽果入庫後喺背景重 fit `HKJC_Prob_Calibration.json` 同重建
    `<WongChoiControl>/calibration_board.json`。純 JSON、未上 dashboard、唔郁排名；失敗只寫 log，唔影響覆盤。"""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("WC_DISABLE_CALIBRATION_SHADOW"):
        log("calibration-shadow: 測試／停用中，唔開背景更新")
        return
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / "calibration_shadow.log", "a", encoding="utf-8") as fh:
            subprocess.Popen([sys.executable, str(CALIBRATION_BOARD), "--refit", "hkjc"], cwd=str(PROJECT_ROOT),
                             stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
        log("calibration-shadow: 背景更新已開始")
    except Exception as exc:  # noqa: BLE001 —— shadow 唔可以令覆盤失敗
        log(f"calibration-shadow: 開唔到背景更新：{exc}")


def capture_prerace_news_async() -> None:
    """官方新聞庫（K147／I28）：賽前喺背景抓低馬會公告同時間，只畀賽後覆盤睇，唔入評分；失敗只寫 log。"""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("WC_DISABLE_PRERACE_NEWS"):
        return
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / "prerace_news.log", "a", encoding="utf-8") as fh:
            subprocess.Popen([sys.executable, str(PRERACE_NEWS), "capture", "--domain", "hkjc"], cwd=str(PROJECT_ROOT),
                             stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    except Exception as exc:  # noqa: BLE001 —— 新聞唔可以令賽前分析失敗
        log(f"prerace-news: 開唔到：{exc}")


def update_post_review_async(meeting_dirs) -> None:
    """自動覆盤（自學循環 L1，2026-11-26）：每個完成嘅賽日喺背景出 `<WongChoiControl>/reviews/hkjc/<日>.json/.md`，
    並發 content 摘要（Kelvin＋Heison）。只描述、唔改模型；失敗只寫 log，唔影響覆盤。"""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("WC_DISABLE_POST_REVIEW"):
        log("post-review: 測試／停用中，唔開")
        return
    days = sorted({Path(m).name[:10] for m in meeting_dirs})
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / "post_review.log", "a", encoding="utf-8") as fh:
            for day in days:
                subprocess.Popen([sys.executable, str(POST_REVIEW), "--platform", "hkjc", "--date", day, "--telegram"],
                                 cwd=str(PROJECT_ROOT), stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
        log(f"post-review: 背景開始 {days}")
    except Exception as exc:  # noqa: BLE001 —— 覆盤報告唔可以令覆盤失敗
        log(f"post-review: 開唔到：{exc}")


def store_meeting_results(meeting_dir: Path) -> dict:
    """Put this meeting's results into the canonical database, then restat.

    The reflector writes `<date>_<venue>_全日賽果.json` into the meeting folder
    for every meeting that runs, but nothing copied it into
    `HKJC_Race_Results_Database`; the only writer in the repo was a one-off
    migration. Measured 2026-09-04: five meetings had results on disk and no
    database row, including the most recent (2026-07-12), and the
    `comprehensive_stats` that `live_priors` reads had not moved since
    2026-07-14. Never raises: a settled meeting must still be recorded even if
    the restat or the Drive mirror fails.
    """
    if str(RESULTS_DB_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(RESULTS_DB_SCRIPTS))
    outcome = {"stored": None, "stats": None, "mirror": None}
    try:
        from hkjc_results_db import get_results_database_root, sync_meeting_results
        outcome["stored"] = sync_meeting_results(meeting_dir)
    except Exception as exc:  # noqa: BLE001
        outcome["stored"] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
        log(f"results-db: 寫入失敗 {meeting_dir.name}：{exc}")
        return outcome
    if (outcome["stored"] or {}).get("copied"):
        code, output = run_cmd([sys.executable, str(COMPREHENSIVE_STATS_SCRIPT), "--write"],
                               timeout=1800)
        outcome["stats"] = {"exit": code}
        if code != 0:
            log(f"results-db: 重建 comprehensive_stats 失敗（rc={code}）：{output[-300:]}")
        try:
            outcome["mirror"] = mirror_results_database(get_results_database_root())
        except Exception as exc:  # noqa: BLE001
            outcome["mirror"] = {"status": "failed", "error": str(exc)}
    return outcome


def results_stored(stored) -> bool:
    """入庫成功只認 ok／already_present；其他（failed、no_results、incomplete、conflict…）一律未入庫要重試。"""
    return isinstance(stored, dict) and stored.get("status") in {"ok", "already_present"}


def mirror_results_database(db_root: Path) -> dict:
    """Best-effort copy of the results database to the Drive mirror.

    Meeting folders are already mirrored by `mirror_meeting`; the database sits
    beside them and was never included, so the Drive copy held analyses but no
    results history.
    """
    if HK_RACING_MIRROR is None or HK_RACING_MIRROR == HK_RACING:
        return {"status": "not_configured", "copied": 0}
    try:
        relative = Path(db_root).resolve().relative_to(HK_RACING.resolve())
    except ValueError:
        return {"status": "outside_primary", "copied": 0}
    destination_root = HK_RACING_MIRROR / relative
    copied = 0
    failures: list[str] = []
    for source in sorted(path for path in Path(db_root).rglob("*") if path.is_file()):
        target = destination_root / source.relative_to(db_root)
        try:
            if target.exists() and target.stat().st_size == source.stat().st_size:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            copied += 1
        except OSError as exc:
            failures.append(f"{source.name}: {type(exc).__name__}")
            if len(failures) >= 8:
                break
    return {"status": "ok" if not failures else ("partial" if copied else "unavailable"),
            "copied": copied, "failed": len(failures)}


DATA_CONTRACT = (PROJECT_ROOT / ".agents" / "skills" / "shared_racing"
                 / "scripts" / "data_contract.py")


def check_data_contract(meeting_dir: Path) -> list[str]:
    """Field-level contract for this meeting; returns blocking dead-field lines.

    AU has run this before publishing since 2026-08-22, when ten meetings scored
    with `pace_figure_score` flat at 60 -- 12.2% of the ranking weight silently
    dead -- while extraction reported success, every suite was green and the logs
    were clean. HKJC had no equivalent: `health_status()` is a Telegram string
    that gates nothing. The contract already supports `--platform hkjc`; only
    the wiring was missing.

    ⚠️ Only DEAD fields block (nearly every runner neutral on a field the
    baseline says normally carries values). Thin small-field data warns only --
    a gate that blocks normal days is a gate someone eventually switches off.
    """
    if not DATA_CONTRACT.exists():
        log("data_contract.py 唔見咗 —— 今次冇跑欄位級合約")
        return []
    if not list(meeting_dir.glob("Race_*_Logic.json")):
        return []
    rc, out = run_cmd([sys.executable, str(DATA_CONTRACT), "--platform", "hkjc",
                       "--meeting", str(meeting_dir), "--gate"], timeout=300)
    dead = [line.strip() for line in (out or "").splitlines() if "dead-field" in line]
    if rc != 0:
        return [f"{meeting_dir.name}: {line}" for line in (dead or [f"exit={rc}"])]
    if dead:
        # Gate passed but a dead line slipped through: surface, do not swallow.
        log(f"{meeting_dir.name}: 合約有 dead-field 但閘放行：{dead[0]}")
    return []


def build_dashboard_snapshot(*meeting_dirs: Path) -> Path | None:
    """Live projection + this meeting -> a snapshot for `deploy.sh` to publish.

    Without it `deploy.sh` falls through to its "no scheduler snapshot" branch,
    which downloads the live projection and republishes it **unchanged**. AU
    passes `WC_DASHBOARD_BASE_SNAPSHOT` (au_daily_schedule); HKJC never did, so
    every prerace run reported a successful deploy while no HKJC meeting
    analysed after 2026-07-12 ever reached the board.

    Returns None on failure; the caller must skip deployment.
    """
    dirs = [Path(d) for d in meeting_dirs if d]
    if not dirs:
        return None
    work = dirs[-1] / "Dashboard_Snapshot"
    work.mkdir(parents=True, exist_ok=True)
    live = work / "live-dashboard-data.json"
    code, output = run_cmd(
        [sys.executable, str(DASHBOARD_FETCH_LIVE),
         "--url", DASHBOARD_LIVE_URL, "--output", str(live)],
        timeout=600,
    )
    if code != 0 or not live.exists():
        log(f"dashboard: 攞唔到 live snapshot（rc={code}）；跳過部署")
        return None
    # Chain the merges: each meeting is folded into the result of the previous
    # one. Re-fetching live per meeting would silently keep only the last.
    base = live
    merged = None
    for index, meeting_dir in enumerate(dirs):
        merged = work / f"dashboard-data-{index}.json"
        code, output = run_cmd(
            [sys.executable, str(DASHBOARD_GENERATOR),
             "--base-snapshot", str(base),
             "--meeting-dir", str(meeting_dir),
             "--output-json", str(merged),
             "--json-only"],
            timeout=1800,
        )
        if code != 0 or not merged.exists():
            log(f"dashboard: 合併 {meeting_dir.name} 失敗（rc={code}）：{output[-300:]}")
            return None
        base = merged
    return merged


def readiness_digest(meeting_dir: Path) -> str:
    """One compact line per fact from `Extraction_Readiness.json`.

    The failure notice used to paste `output[-1200:]` -- 1,200 characters of raw
    extractor stdout. Telegram clipped it, and what survived was the middle of a
    per-race checklist with the header gone, so the one thing a reader needs
    ("what is missing, and will it fix itself") was the part that got cut.
    Returns "" when the file is absent or unreadable: a missing digest must not
    stop the notice going out.
    """
    try:
        data = json.loads((meeting_dir / "Extraction_Readiness.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    expected = data.get("expected_races") or 0
    # PDF 失敗：軟閘（2026-11-03 起）用 ⚠️，舊硬閘 readiness 檔照用 ❌。
    pdf_mark = "✅" if data.get("starter_pdf_ready") else (
        "⚠️" if data.get("starter_pdf_gate") == "soft" else "❌")
    lines = [
        f"排位表 {data.get('racecards_ready', 0)}/{expected}"
        f" · 賽績 {data.get('formguides_ready', 0)}/{expected}"
        f" · 晨操 {data.get('trackwork_ready', 0)}/{expected}"
        f" · PDF {pdf_mark}"
    ]
    # 上面幾個數係「今次刷新成功幾多場」。佢哋唔等於「有幾多場有數據」——
    # `_keep_valid_candidate` 刷新失敗時會保留上次有效檔。2026-09-05 09-06 沙田
    # 就係咁：警報寫「未齊：R1賽績、R2賽績、R3賽績」，但三份檔都喺碟上而且完整
    # （每匹 14.5 / 12.7 / 12.5 條賽績線，全日最高），只係 HKJC 嗰一次回空
    # runner rows。09-04 同一形狀（8/10）。所以下面要分開兩種狀態講：
    #   ♻️ 刷新失敗但有舊有效檔 —— 分析照跑得，等下次重試就得
    #   ❌ 完全冇有效檔       —— 真係要人睇
    # 2026-11-22 起發佈閘接受「舊賽績檔逐匹對得上今次 fresh 排位表」（見
    # batch_extract `_kept_formguide_matches_racecard`），所以去到呢度嘅 ♻️ 係
    # 排位表都未 fresh、或者舊檔對唔上嗰啲 —— 照樣要等重試。
    stale, gone = [], []
    for race in data.get("races") or []:
        num = race.get("race")
        for ok_key, state_key, label in (("racecard_ok", "racecard_state", "排位"),
                                         ("formguide_ok", "formguide_state", "賽績")):
            if race.get(ok_key):
                continue
            # 舊 readiness 檔冇 `*_state`；當時分唔到，保守當「冇」。
            (stale if race.get(state_key) == "kept" else gone).append(f"R{num}{label}")

    def _fold(items, cap=8):
        shown = "、".join(items[:cap])
        return shown + (f" 等 {len(items)} 項" if len(items) > cap else "")

    if gone:
        lines.append(f"冇有效檔（要人睇）：{_fold(gone)}")
    if stale:
        lines.append(f"刷新失敗但有舊有效檔（照跑得）：{_fold(stale)}")

    # 發佈閘 2026-11-03 起係 `ready = 排位表齊 and 賽績齊` —— **PDF 同晨操都唔喺入面**。
    # PDF 以前係硬條件（2026-09-06 沙田 22 次 run 有 20 次卡喺佢），而家降做警告：
    # 海外往績改用 fsc 來港前賽績（見 batch_extract）。但 PDF 出事一定要講出嚟，
    # 而且要講明「唔阻塞」，唔好令人以為成個場次卡住。舊 readiness 檔冇
    # `starter_pdf_gate`，嗰陣 PDF 仍然係硬條件，照舊講「卡住」。
    if not data.get("starter_pdf_ready"):
        state = data.get("starter_pdf_state")
        reason = (data.get("starter_pdf_error") or "").strip()
        soft = data.get("starter_pdf_gate") == "soft"
        if state == "kept":
            head = "⚠️ PDF 刷新失敗但有舊有效檔"
        elif soft:
            head = "⚠️ PDF 冇有效檔 —— 唔阻塞發佈；海外往績改用 fsc 來港前賽績，官方傷患記錄缺"
        elif state == "missing":
            head = "⛔ PDF 冇有效檔 —— 呢個就係卡住成個場次嘅嘢"
        else:
            head = "⛔ PDF 未 ready —— 呢個就係卡住成個場次嘅嘢"
        if reason:
            head += f"：{reason[:120]}"
        lines.append(head)
    if not data.get("trackwork_ready") and (data.get("expected_races") or 0):
        # 講明佢唔阻塞，唔好令人以為要處理。
        lines.append("（晨操 0 —— 唔喺發佈閘條件內，唔會阻住上板）")
    return "\n".join(lines)


SPEEDPRO_TIMEOUT = 300
SPEEDPRO_MIN_INTERVAL = max(0, int(os.environ.get("WC_HKJC_SPEEDPRO_MIN_INTERVAL", "3000")))
SPEEDPRO_WARN_AFTER = 3


def collect_speedpro_best_effort(state: dict, state_path: Path, meeting: dict) -> str:
    """抓一份 HKJC SpeedPro 快照。**永遠唔會 raise、永遠唔會擋賽前流程。**

    HKJC 只喺 `current/` 公布 SpeedPro、冇歷史檔，錯過一個場次就永遠冇咗，
    所以 prerace（前一晚 + 賽日早上）同 lineup（賽日同前一日每 30 分鐘）
    都會叫。內容冇變就只記一行 fetch log，唔會抄多份；`SPEEDPRO_MIN_INTERVAL`
    限住 lineup 唔好每半個鐘都去敲 HKJC。

    用 subprocess 行（有 timeout）：收集器吊死、import 錯、寫檔錯都只係
    呢度嘅一行 log。純資料收集，冇任何評分讀佢。

    回傳 status 字串（畀 log／測試用）：saved / duplicate / not_current /
    failed / throttled / disabled。
    """
    if os.environ.get("WC_HKJC_SPEEDPRO_DISABLE") == "1":
        return "disabled"
    try:
        key = f"{meeting['date']}|{meeting['venue']}"
        record = state.setdefault("meetings", {}).setdefault(key, {})
        info = record.setdefault("speedpro", {})
        now_ts = time.time()
        last = float(info.get("last_attempt_ts") or 0)
        if SPEEDPRO_MIN_INTERVAL and now_ts - last < SPEEDPRO_MIN_INTERVAL:
            return "throttled"
        cmd = [
            sys.executable, str(SPEEDPRO_COLLECTOR),
            "--date", meeting["date"],
            "--timeout", "15", "--retries", "2", "--json",
        ]
        course = meeting.get("course")
        if course in ("ST", "HV"):
            cmd += ["--course", course]
        log("$ " + " ".join(cmd))
        try:
            completed = subprocess.run(
                cmd, cwd=PROJECT_ROOT, encoding="utf-8", errors="replace",
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=SPEEDPRO_TIMEOUT, check=False,
            )
            code, out, err = completed.returncode, completed.stdout or "", completed.stderr or ""
        except subprocess.TimeoutExpired:
            code, out, err = 124, "", f"TIMEOUT after {SPEEDPRO_TIMEOUT}s"
        status = "failed"
        detail = (err.strip().splitlines() or [""])[-1][:300]
        if code == 0:
            try:
                status = json.loads(out).get("status") or "saved"
                detail = json.loads(out).get("snapshot") or ""
            except ValueError:
                status = "saved"
        elif code == 3:
            status = "not_current"
        info.update({"last_attempt_ts": now_ts, "last_attempt": stamp(),
                     "last_status": status, "last_exit": code, "last_detail": detail})
        if status in ("saved", "duplicate"):
            info["last_success"] = stamp()
            info["failure_streak"] = 0
            if status == "saved":
                info["versions"] = int(info.get("versions") or 0) + 1
        else:
            info["failure_streak"] = int(info.get("failure_streak") or 0) + 1
        log(f"HKJC SpeedPro {key}: {status}（exit {code}）{detail}")
        # 只係警告：賽日連續幾次都攞唔到、而且呢個場次一份都未存過，先嗌一次。
        # `not_current` 喺前兩日好正常（HKJC 仲掛住上一場），唔好每次都嗌。
        race_day = meeting["date"] == hk_today().isoformat()
        # 防重交畀 notify_once（每個場次一個 key）；舊版 warned 標記＝當已發
        if (race_day and not info.get("last_success")
                and int(info.get("failure_streak") or 0) >= SPEEDPRO_WARN_AFTER):
            notify_key(f"hkjc-speedpro-missing:{key}",
                       f"⚠️ HKJC SpeedPro 未存到｜{meeting['date']} {meeting['venue']}\n"
                       f"連續 {info['failure_streak']} 次：{status}｜{detail}\n"
                       "唔影響分析同發佈；但 HKJC 冇歷史檔，今場錯過就冇得補。",
                       legacy_sent=bool(info.get("warned")))
        save_state(state_path, state)
        return status
    except Exception as exc:  # noqa: BLE001 —— 任何意外都唔可以傳上去
        log(f"HKJC SpeedPro best-effort error: {type(exc).__name__}: {exc}")
        return "failed"


def observe_jackpots_after_lineup(folder: Path):
    """Public reference data only, after urgent runner checks and odds collection."""
    if os.environ.get("WC_HKJC_ODDS_CAPTURE", "1") == "0":
        return {"status": "skipped", "detail": "disabled"}
    try:
        from wongchoi_paths import control_state_root
        from hkjc_jackpot_observation import observe
        result = observe(folder, control_state_root(), datetime.now(timezone.utc))
    except Exception:  # noqa: BLE001 - an optional observation cannot fail the lineup
        result = {"status": "failed", "detail": "unavailable"}
    try:
        log(f"HKJC jackpot observation {result.get('status')} {result.get('detail')}")
    except Exception:  # noqa: BLE001 - diagnostic logging cannot fail the lineup either
        pass
    return result


def run_lineup(
    state: dict,
    state_path: Path,
    *,
    meeting: dict | None = None,
    force: bool = False,
) -> int:
    """賽日掃出賽名單；有變動就重跑成個場次。

    `run_prerace` 排喺 21:30 / 23:30 / 00:30 / 08:00 / 11:00（悉尼）。香港頭場
    大約 13:00 HK = 15:00 悉尼 —— **最後一次分析喺開賽前 4 個鐘，成個賽日
    完全冇覆蓋**。香港退出馬好多喺賽日早上先公布，所以板上可以一路掛住一隻
    已經退出嘅馬做首選。呢個 mode 補返嗰段窗。

    ⚠️ 掃唔到 ≠ 名單變咗。抓取失敗只會寫入 log，唔會通知、唔會重跑 ——
    否則一次 HKJC timeout 就會觸發一次冇必要嘅全場重跑。
    """
    if str(EXTRACTOR_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(EXTRACTOR_SCRIPTS))
    import scan_lineup
    # 用抽取器嗰份 URL 推導，唔好喺呢度抄多份 —— 一抄就會有一日行開。
    from batch_extract import derive_urls

    try:
        meeting = meeting or discover_next_meeting()
    except Exception as exc:  # noqa: BLE001
        log(f"HKJC lineup discovery 失敗：{exc}")
        set_control_outcome("partial", reason="lineup_discovery_failed")
        return EXIT_TEMPORARY
    if meeting is None:
        set_control_outcome("dormant", reason="no_future_racecard")
        return EXIT_OK

    meeting_date = date.fromisoformat(meeting["date"])
    today = hk_today()
    # 只喺賽日同前一日掃。再早啲名單基本上唔會郁，掃只係嘥 HKJC 請求。
    if not force and not (0 <= (meeting_date - today).days <= 1):
        log(f"HKJC lineup not due: {meeting['date']}")
        set_control_outcome("dormant", reason="lineup_not_due", meeting=meeting["date"])
        return EXIT_OK

    # SpeedPro 同分析有冇做完無關 —— 放喺「未分析過」嘅 early return 之前。
    collect_speedpro_best_effort(state, state_path, meeting)

    meeting_dir = meeting_dir_for(meeting)
    # 賽日每 30 分鐘一格，係最接近頭場嘅定期排程 —— 賠率快照放喺度。
    # 唔使等 Logic：賠率同我哋有冇分析過無關。
    if meeting_dir.is_dir():
        odds_capture = capture_prerace_odds(state, state_path, meeting, meeting_dir, "lineup")
        if (meeting_dir / "HKJC_Exotic_Shadow.json").is_file():
            capture_exotic_shadow_odds(meeting_dir, meeting)
            step_exotic_shadow(meeting_dir, "odds_capture")
        if not force and meeting_date == today and (odds_capture or {}).get("status") == "closed":
            set_control_outcome("dormant", reason="meeting_pools_closed", meeting=meeting["date"])
            return EXIT_OK
    logic_files = sorted(meeting_dir.glob("Race_*_Logic.json"))
    if not logic_files:
        if meeting_dir.is_dir():
            observe_jackpots_after_lineup(meeting_dir)
        log(f"HKJC lineup skipped: {meeting_dir.name} 未分析過")
        set_control_outcome("dormant", reason="not_analysed_yet", meeting=meeting["date"])
        return EXIT_OK

    changes: dict[int, dict] = {}
    errors: dict[int, str] = {}
    for path in logic_files:
        try:
            race = int(path.stem.split("_")[1])
        except (IndexError, ValueError):
            continue
        racecard_url, formguide_url = derive_urls(meeting["url"], race)
        scan = scan_lineup.scan_race(racecard_url, path, formguide_url=formguide_url)
        if scan["error"]:
            errors[race] = scan["error"]
            continue
        if scan.get("source_disagreement"):
            log(f"HKJC lineup R{race} 兩個來源唔一致：{scan['source_disagreement']}")
        if scan["changed"]:
            scan["logic_path"] = path
            changes[race] = scan

    key = f"{meeting['date']}|{meeting['venue']}"
    record = state.setdefault("meetings", {}).setdefault(key, {})
    record["last_lineup_scan"] = stamp()
    if errors:
        log(f"HKJC lineup 掃唔到 {len(errors)} 場：{sorted(errors)}")
    if not changes:
        record["last_lineup_scan_changes"] = 0
        save_state(state_path, state)
        log(f"HKJC lineup: {meeting_dir.name} 名單冇變（{len(logic_files)} 場）")
        observe_jackpots_after_lineup(meeting_dir)
        set_control_outcome("ok", reason="lineup_unchanged", meeting=meeting["date"])
        return EXIT_OK

    summary = scan_lineup.describe(changes)
    # 同一批變動唔好重複通知同重複重跑 —— 重跑要 7 分鐘，賽日唔可以打圈。
    if record.get("last_lineup_signature") == summary:
        log(f"HKJC lineup: 同一批變動已經處理過，唔重複重跑\n{summary}")
        observe_jackpots_after_lineup(meeting_dir)
        set_control_outcome("ok", reason="lineup_already_applied", meeting=meeting["date"])
        return EXIT_OK

    notify(
        f"🔄 HKJC 出賽名單有變｜{meeting['date']} {meeting['venue']}\n"
        f"{summary}\n"
        f"正在重跑受影響場次並更新板面。"
    )
    record["last_lineup_signature"] = summary
    record["last_lineup_scan_changes"] = len(changes)
    save_state(state_path, state)

    # 名單變動嘅重跑要收窄嘅閘：PDF 只需 `valid`，排位表／賽績照樣要 fresh。
    # 唔咁做嘅話，一次 PDF 失敗就可以令一隻已退出嘅馬留喺板上。
    code = run_prerace(state, state_path, meeting=meeting, force=True,
                       gate_mode="field_change", collect_speedpro=False)
    if code != EXIT_OK:
        # 重跑失敗就唔可以當處理咗，下次掃描要再試。
        record.pop("last_lineup_signature", None)
        save_state(state_path, state)
        return code

    # ⚠️ 重跑回 0 只代表條 pipeline 行完，**唔代表改動真係入咗**。
    # 一定要重讀 Logic 驗返。2026-09-05 呢個掃描器最初比對排位表，而重建鏈
    # 食嘅係賽績 —— 咁樣會次次回 0、次次冇改到嘢，而 signature 去重會令佢
    # 靜靜收檔，板上一直掛住隻已退出嘅馬。驗結果先擋得住呢種形狀。
    unapplied = {race: reason for race, scan in changes.items()
                 if (reason := scan_lineup.verify_applied(scan["logic_path"], scan))}
    if unapplied:
        record.pop("last_lineup_signature", None)
        record["lineup_unapplied_streak"] = int(record.get("lineup_unapplied_streak") or 0) + 1
        save_state(state_path, state)
        detail = "\n".join(f"R{race}：{reason}" for race, reason in sorted(unapplied.items()))
        notify(
            f"⛔ HKJC 名單變動重跑咗但**冇反映到**｜{meeting['date']} {meeting['venue']}\n"
            f"{detail}\n"
            f"板上仲係掛住舊名單，要人手睇。（第 {record['lineup_unapplied_streak']} 次）"
        )
        set_control_outcome("failed", reason="lineup_change_not_applied",
                            meeting=meeting["date"])
        return EXIT_FAILED

    record["lineup_unapplied_streak"] = 0
    save_state(state_path, state)
    # 更新咗嘅分析係內容 —— Kelvin + Heison（2026-11-05 Kelvin 定）。
    notify(f"✅ HKJC 名單變動已反映｜{meeting['date']} {meeting['venue']}\n{summary}",
           audience="content")
    return code


def _record_prerace_failure(state, state_path, meeting, meeting_dir, code, output):
    key = f"{meeting['date']}|{meeting['venue']}"
    record = state.setdefault("meetings", {}).setdefault(key, {})
    temporary = code in (EXIT_TEMPORARY, 124)
    streak = int(record.get("failure_streak") or 0) + 1
    record.update({
        "meeting_dir": str(meeting_dir) if meeting_dir else "", "last_prerace_attempt": stamp(),
        "last_prerace_exit": code, "failure_streak": streak,
        "recovery_pending": temporary or not record.get("failed_recovery_attempted", False),
        "failed_recovery_due_ts": time.time() + (0 if temporary else 1200),
        "last_failure_excerpt": str(output)[-1200:],
    })
    save_state(state_path, state)
    return key, record, streak, temporary


def _run_prerace_impl(
    state: dict,
    state_path: Path,
    *,
    meeting: dict | None = None,
    force: bool = False,
    gate_mode: str = "strict",
    collect_speedpro: bool = True,
    recovery: bool = False,
) -> int:
    try:
        with timed_prerace_step("discovery"):
            meeting = meeting or discover_next_meeting()
    except Exception as exc:  # noqa: BLE001
        notify(f"⚠️ HKJC pre-race discovery 暫時失敗：{exc}")
        set_control_outcome("partial", reason="racecard_discovery_failed")
        return EXIT_TEMPORARY
    if meeting is None:
        log("HKJC pre-race dormant: no racecard")
        set_control_outcome("dormant", reason="no_future_racecard")
        return EXIT_OK
    meeting_date = date.fromisoformat(meeting["date"])
    today = hk_today()
    lead_days = max(0, int(os.environ.get("WC_HKJC_ANALYSIS_LEAD_DAYS", "2")))
    if meeting_date < today or ((meeting_date - today).days > lead_days and not force):
        log(f"HKJC pre-race not due: {meeting['date']} (lead={lead_days})")
        set_control_outcome("dormant", reason="meeting_not_due", meeting=meeting["date"])
        return EXIT_OK
    if force:
        log(f"HKJC manual force requested for {meeting['date']} {meeting['venue']}")

    if collect_speedpro:
        # 喺 full pipeline 之前、best-effort：SpeedPro 失敗永遠唔影響下面。
        with timed_prerace_step("speedpro"):
            collect_speedpro_best_effort(state, state_path, meeting)
    meeting_dir = meeting_dir_for(meeting, create=True)
    # 賠率快照排喺 pipeline **之前**：抽取／評分失敗都照樣留到呢個時間點，
    # 而佢自己失敗亦唔會影響下面任何嘢（見 `capture_prerace_odds`）。
    with timed_prerace_step("odds_capture"):
        odds_capture = capture_prerace_odds(state, state_path, meeting, meeting_dir, "prerace")
    if (meeting_dir / "HKJC_Exotic_Shadow.json").is_file():
        capture_exotic_shadow_odds(meeting_dir, meeting)
        step_exotic_shadow(meeting_dir, "odds_capture")
    if not force and meeting_date == today and (odds_capture or {}).get("status") == "closed":
        log(f"HKJC pre-race dormant: all betting pools closed for {meeting['date']}")
        record = state.setdefault("meetings", {}).setdefault(f"{meeting['date']}|{meeting['venue']}", {})
        record["recovery_pending"] = False
        save_state(state_path, state)
        set_control_outcome("dormant", reason="meeting_pools_closed", meeting=meeting["date"])
        return EXIT_OK
    # `field_change` 只會由 `run_lineup` 傳入：見 batch_extract 個閘度嘅說明。
    # 佢以前只鬆 starter PDF 一格；2026-11-03 起 PDF 已經唔入閘，兩個模式嘅
    # 閘一樣（排位表同賽績照樣要 fresh），呢個值只係照記低。
    frozen_stats = tempfile.TemporaryDirectory(prefix="hkjc-prerace-stats-")
    one_pass = _blend_in_one_pass(meeting_dir, datetime.now(timezone.utc))
    with timed_prerace_step("pipeline"):
        code, output = run_cmd(
            [
                sys.executable,
                str(HKJC_ORCHESTRATOR),
                meeting["url"],
                "--auto",
                "--validate-engine",
                "--skip-cloudflare-deploy",
            ],
            # Live card by construction: the engine refuses to fall back to
            # replay-mode (neutral J/T) scoring if its date check ever disagrees.
            env_overlay={"WC_HKJC_GATE": gate_mode, "WC_HKJC_LIVE_CARD": "1",
                         "WC_HKJC_FREEZE_STATS_TO": frozen_stats.name,
                         **({"WC_HKJC_MODEL_BLEND": "1"} if one_pass else {})},
        )
    collect_pipeline_timings(output)
    if code != 0:
        frozen_stats.cleanup()
        key, record, streak, temporary = _record_prerace_failure(
            state, state_path, meeting, meeting_dir, code, output)
        # First failure is actionable; later retries stay quiet except for
        # periodic reminders so an unpublished formguide cannot flood Telegram.
        if not temporary or streak == 1 or streak % 6 == 0:
            status = ("資料未齊，30 分鐘後自動重試" if temporary and record["recovery_pending"]
                      else "約 30 分鐘後自動重試一次" if record["recovery_pending"]
                      else "自動重試已用完，需要人工檢查")
            digest = readiness_digest(meeting_dir)
            parts = [
                f"{'⏳' if temporary else '❌'} HKJC 未完成｜"
                f"{meeting['date']} {meeting['venue']}",
                f"exit={code}｜第{streak}次｜{status}",
            ]
            if digest:
                parts.append(digest)
            if not temporary:
                # A genuine failure still needs the extractor's own words, but
                # 300 characters of tail is enough to name the exception.
                parts.append(output[-300:].strip())
            elif not digest:
                parts.append(output[-300:].strip())
            notify("\n".join(parts))
        if temporary:
            set_control_outcome("partial", reason="prerace_source_incomplete", meeting=key)
            return EXIT_TEMPORARY
        set_control_outcome("failed", reason="prerace_pipeline_failed", meeting=key)
        return EXIT_FAILED
    shadow_ok = False
    try:
        (meeting_dir / "HKJC_Scratched_Starts_Shadow.json").unlink(missing_ok=True)
        with timed_prerace_step("scratched_shadow") as step:
            step["result"] = "failed"
            # 對照要同純引擎輸出逐位比；直接混合嗰次一定唔做
            timeout = 0 if one_pass else _shadow_deadline(meeting_dir, datetime.now(timezone.utc))
            if timeout <= 0:
                step["result"] = "outside_window"
                shadow_code, shadow_output = 124, "shadow_window_closed"
            elif not (Path(frozen_stats.name) / ".complete").is_file():
                shadow_code, shadow_output = 1, "shadow_stats_unavailable"
            else:
                shadow_code, shadow_output = _run_shadow(
                    [sys.executable, str(HERE / "hkjc_scratched_shadow.py"), str(meeting_dir),
                     str(HK_RACING / "HKJC_Prob_Calibration.json")], timeout,
                    {"WC_HKJC_GATE": gate_mode, "WC_HKJC_LIVE_CARD": "1",
                     "WC_HKJC_STATS_ROOT": frozen_stats.name})
            if timeout <= 0:
                log("scratched starts shadow 已過賽前時限，略過對照")
            elif shadow_code:
                if shadow_code == 124:
                    step["result"] = "timeout"
                log(f"⚠️ scratched starts shadow 失敗：{shadow_output[-500:]}")
            else:
                shadow_ok = True
                step["result"] = "complete"
                if "control_mismatch" in shadow_output:
                    step["result"] = "mismatch"
                    log(shadow_output[-500:])
    except Exception as exc:  # observation must never block the production run
        log(f"⚠️ scratched starts shadow 失敗：{type(exc).__name__}: {exc}")
    blend_result = "failed"
    try:   # 一定要喺退出對照之後（佢同純引擎輸出逐位比較）、快照之前
        with timed_prerace_step("model_blend") as step:
            step["result"] = "failed"
            step["result"] = blend_result = (_blend_summary(meeting_dir, "臨近或已開跑，沿用上一份預測") if one_pass
                                             else apply_model_blend(meeting_dir, gate_mode, frozen_stats.name))
    except Exception as exc:  # noqa: BLE001 — 混合永遠唔可以阻住現有模型發佈
        log(f"⚠️ 新模型混合失敗：{type(exc).__name__}: {exc}")
    finally:
        frozen_stats.cleanup()
    _notify_blend(state, meeting, blend_result)
    try:
        with timed_prerace_step("snapshot"):
            snapshot = create_prediction_snapshot(meeting_dir, include_scratched_shadow=shadow_ok)
    except Exception as exc:  # noqa: BLE001
        notify(f"❌ HKJC scoring 完成但 prediction snapshot 失敗：{exc}")
        _record_prerace_failure(state, state_path, meeting, meeting_dir, EXIT_FAILED, exc)
        set_control_outcome("failed", reason="prediction_snapshot_failed")
        return EXIT_FAILED
    # 組合對照成個賽日得一份，所以切換日起要上板成功先封；之前嘅賽日照舊次序，唔追溯改。
    if not publication.requires_receipt(meeting_dir):
        step_exotic_shadow(meeting_dir, "prerace")
    seal_l200c_shadow(meeting_dir, snapshot)
    try:
        with timed_prerace_step("evidence"):
            evidence = record_prediction_decision_if_configured(
                domain=Domain.HKJC,
                event_id=f"{meeting['date']}|{meeting['venue']}",
                snapshot=snapshot,
                evidence_root=Path(
                    os.environ.get(
                        "WONGCHOI_CONTROL_STATE_ROOT",
                        Path.home() / "WongChoiData" / "WongChoiControl",
                    )
                )
                / "evidence",
                decision_state=DecisionState.RECOMMEND,
            )
    except Exception as exc:  # noqa: BLE001
        notify(f"❌ HKJC prediction evidence 寫入失敗，Dashboard 已攔截：{exc}")
        _record_prerace_failure(state, state_path, meeting, meeting_dir, EXIT_FAILED, exc)
        set_control_outcome("failed", reason="prediction_evidence_failed")
        return EXIT_FAILED
    with timed_prerace_step("data_contract"):
        blocking = check_data_contract(meeting_dir)
    if blocking:
        notify("⛔ HKJC 發佈已攔｜"
               f"{meeting['date']} {meeting['venue']}\n"
               "欄位級合約發現死欄位，唔會上板：\n" + "\n".join(blocking[:4]))
        _record_prerace_failure(state, state_path, meeting, meeting_dir, EXIT_FAILED, "\n".join(blocking))
        set_control_outcome("failed", reason="data_contract_dead_field",
                            meeting=f"{meeting['date']}|{meeting['venue']}")
        return EXIT_FAILED
    input_problem = publication_input_problem(meeting_dir, snapshot)  # 部署前後各核對一次
    try:
        attempt = publication.begin_publication(meeting_dir, snapshot, started_at=datetime.now(timezone.utc))
    except Exception as exc:  # noqa: BLE001
        log(f"⚠️ HKJC 發佈準備記錄寫唔到：{type(exc).__name__}: {exc}")
        attempt = ""
        if publication.requires_receipt(meeting_dir):  # 照部署就會有一次冇人知嘅發佈，覆盤會評錯版本
            notify(f"⚠️ HKJC 未上板：發佈準備記錄寫唔到，會自動再試｜{meeting['date']} {meeting['venue']}")
            _record_prerace_failure(state, state_path, meeting, meeting_dir, EXIT_TEMPORARY, exc)
            set_control_outcome("partial", reason="publication_attempt_unrecorded")
            return EXIT_TEMPORARY
    with timed_prerace_step("deploy"):
        deployment = publish_dashboard_meetings(meeting_dir)
        deploy_code, deploy_output = deployment
    published_at = datetime.now(timezone.utc)
    if deploy_code != 0:
        record_not_published(meeting_dir, attempt, getattr(deployment, 'outcome', 'unknown'))
        notify(f"⏳ HKJC evidence 已保存但 Dashboard deploy 失敗：{deploy_output[-1200:]}")
        _record_prerace_failure(state, state_path, meeting, meeting_dir, EXIT_TEMPORARY, deploy_output)
        set_control_outcome("partial", reason="dashboard_deploy_failed")
        return EXIT_TEMPORARY
    run_id = uuid.uuid4().hex  # 收據同中央 run 記錄都寫低呢個，兩邊對得返
    unverified = record_publication(meeting_dir, snapshot, deploy_output, before=input_problem,
                                    published_at=published_at, attempt=attempt, run_id=run_id)
    # 切換日之前未靠收據，寫唔到只記 log；之後冇收據 = 覆盤認唔到，要當未完成再試。
    if unverified and publication.requires_receipt(meeting_dir):
        notify(f"⚠️ HKJC 已上板，但發佈收據未核實，會自動再試｜{meeting['date']} {meeting['venue']}\n{unverified[:300]}")
        _record_prerace_failure(state, state_path, meeting, meeting_dir, EXIT_TEMPORARY, unverified)
        set_control_outcome("partial", reason="publication_receipt_unverified")
        return EXIT_TEMPORARY
    if publication.requires_receipt(meeting_dir):
        step_exotic_shadow(meeting_dir, "prerace")
    with timed_prerace_step("mirror"):
        mirror = mirror_meeting(meeting_dir)

    key = f"{meeting['date']}|{meeting['venue']}"
    record = state.setdefault("meetings", {}).setdefault(key, {})
    previous_snapshot = record.get("latest_snapshot")
    recovered = bool(record.get("failure_streak"))
    record.update(
        {
            "meeting_dir": str(meeting_dir),
            "last_prerace_success": stamp(),
            "latest_snapshot": str(snapshot),
            "latest_evidence": evidence,
            "last_mirror": mirror,
            "last_prerace_exit": 0,
            "failure_streak": 0,
            "failed_recovery_attempted": False,
            "failed_recovery_due_ts": 0,
            "recovery_pending": False,
            "last_failure_excerpt": "",
        }
    )
    save_state(state_path, state)
    if previous_snapshot != str(snapshot) or recovered:
        notify(
            f"✅ HKJC analysis {'自動恢復並' if recovered else ''}完成｜"
            f"{meeting['date']} {meeting['venue']}\n"
            f"{health_status(meeting_dir)}\n"
            f"Prediction snapshot：{snapshot.name}\nDashboard 已按 health gate 結果處理。"
            f"\nDrive mirror：{mirror['status']}（{mirror['copied']} files）",
            audience="content",
        )
        remind_foreign_horses(state, state_path, key, meeting_dir)
    else:
        log(f"HKJC unchanged rerun: reuse snapshot {snapshot.name}; Telegram skipped")
    set_control_outcome(
        "succeeded",
        meeting=key,
        snapshot=str(snapshot),
        evidence=evidence,
        recovered=recovered,
        publication_run_id=run_id,
    )
    return EXIT_OK


def run_prerace(state, state_path, *, meeting=None, **kwargs):
    capture_prerace_news_async()
    if meeting is None:
        try:
            meeting = discover_next_meeting()
        except Exception as exc:
            notify(f"⚠️ HKJC pre-race discovery 暫時失敗：{exc}")
            set_control_outcome("partial", reason="racecard_discovery_failed")
            return EXIT_TEMPORARY
        if meeting is None:
            set_control_outcome("dormant", reason="no_future_racecard")
            return EXIT_OK
    try:
        return _run_prerace_impl(state, state_path, meeting=meeting, **kwargs)
    except Exception as exc:
        if meeting is not None:
            try:
                failed_dir = meeting_dir_for(meeting, create=False)
            except Exception:  # noqa: BLE001 — 目錄有歧義都要登記復原
                failed_dir = None
            _record_prerace_failure(state, state_path, meeting, failed_dir, EXIT_FAILED, exc)
        raise


def _meeting_from_state_key(key: str) -> dict | None:
    try:
        date_text, venue = key.split("|", 1)
        date.fromisoformat(date_text)
    except (ValueError, TypeError):
        return None
    if venue not in {"ShaTin", "HappyValley"}:
        return None
    course = "ST" if venue == "ShaTin" else "HV"
    return {
        "date": date_text,
        "venue": venue,
        "course": course,
        "url": (
            "https://racing.hkjc.com/zh-hk/local/information/racecard"
            f"?racedate={date_text.replace('-', '/')}&Racecourse={course}&RaceNo=1"
        ),
    }


def hk_today():
    """香港日期：一個標準 = `hkjc_racing_engine.live_priors.hk_today()`（AGENTS.md HKJC 賽日規則）。"""
    scripts = PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from hkjc_racing_engine.live_priors import hk_today as _engine_hk_today
    return _engine_hk_today()


def run_recovery(state: dict, state_path: Path) -> int:
    """Retry only a due meeting previously classified as temporary/incomplete."""
    today = hk_today()
    pending: list[tuple[str, dict]] = []
    changed = False
    for key, record in state.get("meetings", {}).items():
        if not isinstance(record, dict) or not record.get("recovery_pending"):
            continue
        meeting = _meeting_from_state_key(key)
        if meeting is None or date.fromisoformat(meeting["date"]) < today:
            record["recovery_pending"] = False
            changed = True
            continue
        pending.append((key, meeting))
    if changed:
        save_state(state_path, state)
    if not pending:
        log("HKJC recovery dormant: no pending temporary failure")
        set_control_outcome("dormant", reason="no_pending_recovery")
        return EXIT_OK
    eligible = [(key, meeting) for key, meeting in pending
                if time.time() >= state["meetings"][key].get("failed_recovery_due_ts", 0)
                and (not state["meetings"][key].get("recovery_in_progress_ts")
                     or time.time() - state["meetings"][key]["recovery_in_progress_ts"] >= 7200)]
    if not eligible:
        set_control_outcome("dormant", reason="recovery_not_due")
        return EXIT_OK
    key, meeting = min(eligible, key=lambda item: (state["meetings"][item[0]].get("last_recovery_ts", 0), item[0]))
    record = state["meetings"][key]
    record["last_recovery_ts"] = time.time()
    record["recovery_in_progress_ts"] = time.time()
    delayed = record.get("last_prerace_exit") not in (EXIT_TEMPORARY, 124)
    save_state(state_path, state)
    log(f"HKJC self-recovery retry: {key}")
    try:
        result = run_prerace(state, state_path, meeting=meeting, recovery=True)
    except Exception:
        record = state["meetings"].setdefault(key, record)
        record.pop("recovery_in_progress_ts", None)
        if delayed:
            record["failed_recovery_attempted"] = True
            record["recovery_pending"] = False
        save_state(state_path, state)
        raise
    record = state["meetings"].setdefault(key, record)
    record.pop("recovery_in_progress_ts", None)
    if delayed and result != EXIT_OK:
        record["failed_recovery_attempted"] = True
        if result not in (EXIT_TEMPORARY, 124):
            record["recovery_pending"] = False
    save_state(state_path, state)
    return result


def intraday_meeting_dirs(*, today: date | None = None) -> list[Path]:
    """Return analysed meetings that can still produce same-day evidence."""
    today = today or hk_today()
    if not HK_RACING.exists():
        return []
    candidates = []
    for path in HK_RACING.iterdir():
        meeting_date = meeting_date_from_dir(path) if path.is_dir() else None
        if meeting_date not in {today, today - timedelta(days=1)}:
            continue
        if not list(path.glob("Race_*_Logic.json")):
            continue
        if is_materialized_file(path / "HKJC_Reflection_Report.md"):
            continue
        try:
            venue_from_meeting_dir(path)
        except ValueError:
            continue
        candidates.append(path)
    return sorted(candidates, key=lambda path: path.name)


def intraday_window(meeting_dir: Path, *, at: datetime | None = None) -> bool:
    """Use broad venue windows; a missing published result remains a cheap no-op."""
    at = at or now_local()
    meeting_date = meeting_date_from_dir(meeting_dir)
    if meeting_date is None:
        return False
    return _inside_intraday_window(venue_from_meeting_dir(meeting_dir), meeting_date, at)


def _inside_intraday_window(venue: str, meeting_date: date, at: datetime) -> bool:
    minutes = at.hour * 60 + at.minute
    if meeting_date == at.date():
        if venue == "ShaTin":
            return 12 * 60 <= minutes <= 22 * 60
        return 18 * 60 + 15 <= minutes
    return (
        venue == "HappyValley"
        and meeting_date == at.date() - timedelta(days=1)
        and minutes <= 2 * 60
    )


def _intraday_must_be_dormant(at: datetime, wait_seconds: float) -> bool:
    """Skip lock contention only if no supported venue could open during the wait.

    Use the same Sydney venue windows as run_intraday. Inspect no changing
    files before the lock. Explicit requests always take the regular path.
    """
    if (ZoneInfo is None or at.tzinfo is None
            or not isinstance(wait_seconds, (int, float)) or isinstance(wait_seconds, bool)
            or not 0 <= wait_seconds <= 3600):
        return False
    local = at.astimezone(ZoneInfo(TIMEZONE))
    end = (local.astimezone(timezone.utc) + timedelta(seconds=wait_seconds)).astimezone(ZoneInfo(TIMEZONE))
    if local.date() != end.date() or local.utcoffset() != end.utcoffset():
        return False
    # Every existing venue window lasts over an hour. With the bounded
    # wait above, at least one endpoint will intersect any active window.
    return not any(
        _inside_intraday_window(venue, race_day, instant)
        for instant in (local, end)
        for race_day in (local.date(), local.date() - timedelta(days=1))
        for venue in ("ShaTin", "HappyValley")
    )


def live_results_prefix(meeting_date: date) -> dict:
    """The contiguous R1..Rn already captured by hkjc_live_results.py, in fast_extract_results shape."""
    path = HK_RACING / "HKJC_Race_Results_Database" / "_live" / f"{meeting_date.isoformat()}.json"
    try:
        captured = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    try:
        progress = json.loads(path.with_name(f"{meeting_date.isoformat()}.state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        progress = {}
    from hkjc_live_results import is_official
    prefix = {}
    race = 1
    # A provisional top four (no running positions) is for the dashboard only.
    # A race the live poller gave up on (cancelled, e.g. 2026-11-14 Sha Tin R6) is skipped, not the end of the day:
    # before, one cancelled race froze the intraday shadow for every race after it (EXP-20261120-01).
    while isinstance(captured, dict) and race <= 14:
        row = captured.get(str(race))
        if is_official(row):
            prefix[str(race)] = row
        elif not (row is None and (progress.get(str(race)) or {}).get("gave_up")):
            break
        race += 1
    return prefix


def run_intraday(
    state: dict,
    state_path: Path,
    *,
    meeting: dict | None = None,
    at: datetime | None = None,
) -> int:
    """Freeze point-in-time reverse-bias scenarios without changing live ranks."""
    at = at or now_local()
    if meeting is not None:
        meeting_dir = meeting_dir_for(meeting)
        candidates = [meeting_dir] if meeting_dir.exists() else []
    else:
        # 揀候選用 `at` 嘅香港日期（賽日），窗口時間照用悉尼時鐘（Sol 12-12）
        hk_date = at.astimezone(ZoneInfo("Asia/Hong_Kong")).date() if ZoneInfo and at.tzinfo else at.date()
        candidates = intraday_meeting_dirs(today=hk_date)
    active = [path for path in candidates if intraday_window(path, at=at)]
    if not active:
        log("HKJC intraday shadow dormant: no analysed meeting in race window")
        set_control_outcome("dormant", reason="no_intraday_meeting")
        return EXIT_OK

    meeting_dir = active[-1]
    meeting_date = meeting_date_from_dir(meeting_dir)
    if meeting_date is None:
        set_control_outcome("dormant", reason="invalid_meeting_date")
        return EXIT_OK
    venue = venue_from_meeting_dir(meeting_dir)
    venue_zh = "沙田" if venue == "ShaTin" else "跑馬地"
    with tempfile.TemporaryDirectory(prefix="hkjc-reverse-bias-") as temp_dir:
        results_path = Path(temp_dir) / "partial_results.json"
        # hkjc_live_results.py already fetches each race 5 minutes after its start;
        # reuse that capture instead of fetching the whole card from HKJC again.
        live = live_results_prefix(meeting_date)
        if live:
            results_path.write_text(json.dumps(live, ensure_ascii=False), encoding="utf-8")
            code, output = 0, f"live capture R1-R{len(live)}"
        else:
            code, output = run_cmd(
                [
                    sys.executable,
                    str(FAST_RESULTS),
                    meeting_date.isoformat(),
                    str(results_path),
                    venue_zh,
                    "--partial",
                ],
                timeout=600,
            )
        if code != 0:
            log(f"HKJC intraday result extraction pending: {output[-600:]}")
            set_control_outcome("partial", reason="partial_results_unavailable")
            return EXIT_TEMPORARY
        if not is_materialized_file(results_path):
            log("HKJC intraday shadow dormant: no completed race published")
            set_control_outcome("dormant", reason="no_completed_race")
            return EXIT_OK
        shadow_code, shadow_output = run_cmd(
            [
                sys.executable,
                str(REVERSE_BIAS_SHADOW),
                str(meeting_dir),
                "--results-file",
                str(results_path),
                "--snapshot-dir",
                str(meeting_dir / "Prediction_Snapshots" / "Reverse_Bias"),
            ],
            timeout=300,
        )
    if shadow_code != 0:
        log(f"HKJC intraday reverse-bias shadow failed: {shadow_output[-600:]}")
        set_control_outcome("partial", reason="reverse_bias_shadow_failed")
        return EXIT_TEMPORARY
    try:
        payload = json.loads(shadow_output)
    except json.JSONDecodeError:
        log("HKJC intraday reverse-bias shadow returned invalid JSON")
        set_control_outcome("partial", reason="reverse_bias_shadow_invalid_json")
        return EXIT_TEMPORARY

    key = meeting_dir.name
    record = state["meetings"].setdefault(key, {})
    record["reverse_bias_shadow"] = {
        "status": payload.get("status"),
        "snapshot": payload.get("snapshot"),
        "completed_prefix": payload.get("completed_prefix") or [],
        "reverse_bias_targets": payload.get("reverse_bias_targets") or [],
        "candidate_applied_races": payload.get("candidate_applied_races") or [],
        "live_score_changed": False,
        "updated_at": stamp(),
    }
    save_state(state_path, state)
    risk_targets = payload.get("reverse_bias_targets") or []
    if payload.get("status") == "snapshot_created" and risk_targets:
        notify(
            f"🧪 HKJC reverse-bias shadow｜{key}\n"
            f"R{', R'.join(str(value) for value in risk_targets)} 出現偏後追＋外檔情境；"
            "只保存 shadow Top4 作前瞻驗證，正式排名冇改。"
        )
    set_control_outcome(
        "succeeded" if payload.get("snapshot") else "dormant",
        reason=str(payload.get("status") or "unknown"),
        meeting=key,
        completed_prefix=payload.get("completed_prefix") or [],
        reverse_bias_targets=risk_targets,
        live_score_changed=False,
    )
    return EXIT_OK


RESULT_RECHECK_DAYS = 14  # 同 Benter 補跑一樣嘅回望日數；更舊嘅歷史只列清單，唔自動重跑


def verified_meeting_results(meeting_dir: Path):
    """排程只經統一入口判斷賽果狀態；資料夾名只係搵檔。"""
    from hkjc_verified_results import folder_request, load_verified_results
    return load_verified_results(*folder_request(meeting_dir), meeting_dir=meeting_dir)


def results_conflict_stop(state: dict, state_path: Path, meeting_dir: Path) -> bool:
    """賽果衝突就停低呢個賽日；同一個原因只提示一次。"""
    verified = verified_meeting_results(meeting_dir)
    record = state["meetings"].get(meeting_dir.name) or {}
    if verified.status != "conflict":
        if record.pop("results_conflict", None) is not None:
            save_state(state_path, state)
        return False
    log(f"post-race stopped {meeting_dir.name}: 賽果衝突：{verified.reason}")
    if record.get("results_conflict") != verified.reason:
        if notify(f"⛔ HKJC 賽果衝突｜{meeting_dir.name}\n{verified.reason}\n覆盤、封存、入庫已停，等人手核實。"):
            state["meetings"].setdefault(meeting_dir.name, {})["results_conflict"] = verified.reason
            save_state(state_path, state)
    return True


def results_retry_timed_out(state: dict, state_path: Path, meeting_dir: Path, reason: str) -> bool:
    """賽果超過回望日數仍未齊（例如官方取消一場，而家冇取消狀態）：提示一次、停自動重試，
    唔可以令排程永遠重試。人手核實後刪走 `results_timeout` 就會再排。"""
    meeting_date = meeting_date_from_dir(meeting_dir)
    if meeting_date is None or (hk_today() - meeting_date).days <= RESULT_RECHECK_DAYS:
        return False
    if notify(f"⚠️ HKJC 賽果 {RESULT_RECHECK_DAYS} 日後仍未齊｜{meeting_dir.name}\n{reason}\n"
              "已停自動重試（覆盤、封存、入庫），請人手核實；刪走 state 入面 results_timeout 會再排。"):
        state["meetings"].setdefault(meeting_dir.name, {})["results_timeout"] = {
            "reason": reason[-600:], "at": stamp()}
        save_state(state_path, state)
    return True


def pending_postrace_meetings(*, today: date | None = None, state: dict | None = None) -> list[Path]:
    """未有覆盤報告；或者有報告但賽果證據未入帳（`settlement_retry`）；
    已有報告只會按原有重試標記重跑，唔會因重查而改寫歷史報告。
    逾時未齊已提示（`results_timeout`）、或者收據核實唔到已收尾（`review_unverified`）嘅賽日唔再自動排。"""
    meetings = (state or {}).get("meetings") or {}
    today = today or hk_today()
    pending = []
    if not HK_RACING.exists():
        return pending
    try:
        paths = list(HK_RACING.iterdir())
    except OSError as exc:
        raise RuntimeError(
            f"HKJC data root unavailable for post-race scan: {HK_RACING}"
        ) from exc
    for path in paths:
        meeting_date = meeting_date_from_dir(path) if path.is_dir() else None
        if meeting_date is None or meeting_date >= today:
            continue
        if not list(path.glob("Race_*_Logic.json")):
            continue
        row = meetings.get(path.name) or {}
        if row.get("results_timeout") or row.get("review_unverified"):
            continue
        if is_materialized_file(path / "HKJC_Reflection_Report.md") and not (
            meetings.get(path.name) or {}
        ).get("settlement_retry"):
            continue
        pending.append(path)
    return sorted(pending, key=lambda path: path.name)


def venue_from_meeting_dir(path: Path) -> str:
    for venue in ("ShaTin", "HappyValley"):
        if venue in path.name:
            return venue
    raise ValueError(f"cannot infer HKJC venue from meeting folder: {path.name}")


def deployed_payload_path(meeting_dir: Path) -> Path:
    return Path(meeting_dir) / "Dashboard_Snapshot" / "deployed-dashboard-data.json"


def record_publication(meeting_dir: Path, snapshot: Path, output: str, *, before: str, published_at: datetime,
                       attempt: str, run_id: str) -> str:
    """部署成功之後寫發佈收據。→ 空字串 = 已核實；否則係原因（永遠唔拋）。"""
    payload = deployed_payload_path(meeting_dir)
    try:
        if before:
            raise publication.ReceiptError(before)
        path = publication.write_receipt(meeting_dir, snapshot, deploy_output=output, payload_path=payload,
                                         published_at=published_at, attempt=attempt, run_id=run_id)
        log(f"HKJC 發佈收據：{path.name}")
        return ""
    except Exception as exc:  # noqa: BLE001 — 板已經上咗，收據問題要報但唔可以炸走 state
        log(f"⚠️ HKJC 發佈收據未核實：{type(exc).__name__}: {exc}")
        return str(exc) or type(exc).__name__
    finally:
        try:
            payload.unlink(missing_ok=True)
        except OSError:
            pass


def record_not_published(meeting_dir: Path, attempt: str, outcome, output=None) -> None:
    """只有肯定未提交先標記失敗；連線失敗唔證明伺服器冇接收。"""
    if attempt and outcome == 'not_submitted':
        publication.mark_not_published(meeting_dir, attempt)


class DeploymentResult(tuple):
    def __new__(cls, code, output, outcome):
        obj = super().__new__(cls, (code, output))
        obj.outcome = outcome
        return obj


def publication_input_problem(meeting_dir: Path, snapshot: Path) -> str:
    try:
        publication.verify_inputs(meeting_dir, snapshot)
        return ""
    except Exception as exc:  # noqa: BLE001
        return str(exc) or type(exc).__name__


def publish_dashboard_meetings(*meeting_dirs: Path) -> tuple[int, str]:
    with ExitStack() as stack:
        try:
            stack.enter_context(publication_lock())
        except TimeoutError as exc:
            return DeploymentResult(124, str(exc), 'not_submitted')
        except Exception as exc:
            return DeploymentResult(1, f"publication lock failed: {type(exc).__name__}: {exc}", 'not_submitted')
        return _publish_dashboard_meetings_locked(*meeting_dirs)


def _publish_dashboard_meetings_locked(*meeting_dirs: Path) -> tuple[int, str]:
    try:
        # 兩段分開計時；賽前班 `deploy` 減去呢兩段，就係等發佈鎖嘅時間（I220）。
        with timed_prerace_step("dashboard_build"):
            snapshot = build_dashboard_snapshot(*meeting_dirs)
        if snapshot is not None:
            copy = deployed_payload_path(meeting_dirs[-1])
            copy.unlink(missing_ok=True)
    except Exception as exc:
        return DeploymentResult(1, f"dashboard preparation failed: {type(exc).__name__}: {exc}", 'not_submitted')
    if snapshot is None:
        return DeploymentResult(1, "dashboard: live fetch or snapshot merge failed; deploy skipped", 'not_submitted')
    env = {"WC_DASHBOARD_BASE_SNAPSHOT": str(snapshot),
           "WC_DASHBOARD_JSON_COPY": str(copy),
           "WC_DASHBOARD_HKJC_REPLACEMENT": "1"}
    try:
        with timed_prerace_step("dashboard_upload"):
            code, output = run_cmd([str(DASHBOARD_DEPLOY)], timeout=1800, env_overlay=env)
    except Exception as exc:
        return DeploymentResult(1, f"dashboard deploy outcome unknown: {type(exc).__name__}: {exc}", 'unknown')
    if code != 0:
        try:
            copy.unlink(missing_ok=True)
        except OSError as exc:
            return DeploymentResult(code, f"{output}\npayload cleanup failed: {exc}", 'unknown')
    outcome = 'submitted' if code == 0 else (
        'not_submitted' if output.splitlines()[-1:] == ['WC_DEPLOY_OUTCOME_V1: not_submitted'] else 'unknown')
    return DeploymentResult(code, output, outcome)


def refresh_dashboard_after_results(
    state: dict,
    state_path: Path,
    *,
    meeting_dirs: list[Path],
) -> bool:
    """Re-publish after settlement. It does NOT take the meeting off the board.

    The docstring used to claim reflected meetings disappear here. They must
    not: a settled card stays visible until the next one is analysed (Kelvin,
    2026-09-04), and that removal happens in the pre-race merge instead, where
    `collect_incremental_au_data` drops superseded HKJC meetings.

    What this step is for is the other half: re-merging the settled meeting so
    its reflected result replaces the pre-race card in place. Passing no
    snapshot made `deploy.sh` republish the live projection unchanged, so the
    board kept showing the pre-race state until the next meeting pushed it off.
    """
    # Merge each settled meeting again so its reflected result reaches the
    # board. Without a snapshot `deploy.sh` republishes the live projection
    # unchanged, so the card kept showing its pre-race state for ever.
    try:
        code, output = publish_dashboard_meetings(*meeting_dirs)
    except TimeoutError as exc:
        code, output = 124, str(exc)
    finally:
        if meeting_dirs:
            deployed_payload_path(meeting_dirs[-1]).unlink(missing_ok=True)
    if code != 0:
        state["pending_dashboard_refresh"] = {
            "meeting_dirs": [str(path) for path in meeting_dirs],
            "failed_at": stamp(),
            "exit": code,
            "error_excerpt": output[-1200:],
        }
        save_state(state_path, state)
        log(f"HKJC post-race dashboard refresh pending: exit={code}")
        return False
    state.pop("pending_dashboard_refresh", None)
    state["last_postrace_dashboard_refresh"] = stamp()
    save_state(state_path, state)
    return True


def capture_postrace_artifacts(meeting_dir: Path, *, ledgers: list[Path], results_file: Path,
                               event_id: str, warm_root: Path) -> tuple[Path, ...]:
    from shared_wong_choi.immutable_settlement_artifacts import capture_settlement_artifacts

    warm = Path(warm_root).absolute()

    def mounted():
        if (not warm.is_dir() or any(p.is_symlink() for p in (warm, *warm.parents))
                or not any(os.path.ismount(p) for p in (warm, *warm.parents)
                           if p != Path("/"))):
            raise ValueError("HKJC settlement WARM root is unavailable or unmounted")

    mounted()
    # 封存統一入口驗證過嗰份（可能係補抓版本或者資料庫檔），唔再假設本地原件名
    artifacts = [meeting_dir / "HKJC_Reflection_Report.md", Path(results_file)]
    artifacts.extend(path for path in ledgers if is_materialized_file(path))
    return capture_settlement_artifacts(
        artifacts=artifacts, event_id=event_id, domain="hkjc", root=warm,
        checkpoint=mounted,
    )


def _retry_unverified_notices(state: dict, state_path: Path) -> None:
    for key, row in state.get('meetings', {}).items():
        if row.get('review_unverified_notice_pending') and notify(
                f"⚠️ HKJC {key} 唔計入正式覆盤：搵唔到已核實嘅賽前發佈版本。賽果已照入庫。"):
            row.pop('review_unverified_notice_pending', None)
            save_state(state_path, state)


def reflector_snapshot_digest(output: str) -> str:
    matches = re.findall(r"^HKJC_REVIEW_SNAPSHOT_SHA256=([0-9a-f]{64})$", output, re.MULTILINE)
    if len(matches) != 1:
        raise ValueError("missing or ambiguous verified reflector snapshot")
    return matches[0]


def run_postrace(state: dict, state_path: Path) -> int:
    _retry_unverified_notices(state, state_path)
    for key, row in state.get("meetings", {}).items():
        if row.get("shadow_settlement_pending") and settle_unverified_shadows(HK_RACING / key, state_path):
            row.pop("shadow_settlement_pending", None)
            save_state(state_path, state)
    step_benter_stage2(benter_retry_meetings())
    pending = pending_postrace_meetings(state=state)
    retry_payload = state.get("pending_dashboard_refresh") or {}
    retry_dirs = [Path(path) for path in retry_payload.get("meeting_dirs", [])]
    if not pending and not retry_dirs and not state.get("postrace_followup"):
        log("HKJC post-race: no pending analyzed meeting")
        set_control_outcome("dormant", reason="no_pending_postrace")
        return EXIT_OK
    overall = EXIT_OK
    completed: list[Path] = []
    unreviewed: list[Path] = []   # 覆盤評唔到，但賽果入咗庫：網站同段速表照收尾
    for meeting_dir in pending:
        meeting_date = meeting_date_from_dir(meeting_dir)
        if meeting_date is None:
            continue
        if results_conflict_stop(state, state_path, meeting_dir):
            overall = max(overall, EXIT_TEMPORARY)
            continue
        state["meetings"].setdefault(meeting_dir.name, {})["settlement_retry"] = True
        save_state(state_path, state)
        code, output = run_cmd(
            [
                sys.executable,
                str(REFLECTOR),
                str(meeting_dir),
                "--results-url",
                results_url(meeting_date),
                "--json",
            ]
        )
        key = meeting_dir.name
        # 覆盤之後、shadow／封存／入庫之前再過一次統一入口：唔完整就唔准封存，留低重試
        verified = verified_meeting_results(meeting_dir)
        if code != 0 and publication.UNVERIFIED in output and verified.complete:
            # 收據唔可以事後補，再試都冇用：賽果照入庫，表現就唔計，只報一次。
            # 賽果未齊就唔入呢條路，落去下面當普通未齊留低重試。
            stored = store_meeting_results(meeting_dir)["stored"]
            log(f"results-db {key}: {stored}")
            if not results_stored(stored):
                overall = max(overall, EXIT_TEMPORARY)  # 未入庫（包括 conflict／incomplete）就唔好標完成，下次再試
                continue
            rail_code, rail_output = run_cmd([sys.executable, str(RAIL_DRAW_REFRESH)])
            if rail_code:
                log(f"rail-draw history refresh pending {key}: {rail_output[-600:]}")
                overall = max(overall, EXIT_TEMPORARY)
                continue
            shadow_ok = settle_unverified_shadows(meeting_dir, state_path)
            row = state["meetings"].setdefault(key, {})
            if not shadow_ok:
                row["shadow_settlement_pending"] = True
                notify(f"⚠️ HKJC {key} 獨立 shadow 結算失敗，會再重試；其他賽後收尾照常。")
            else:
                row.pop("shadow_settlement_pending", None)
            state["meetings"].setdefault(key, {})["review_unverified"] = stamp()
            state["meetings"][key]["review_unverified_notice_pending"] = True
            state["postrace_followup"] = sorted({*state.get("postrace_followup", []), str(meeting_dir)})
            save_state(state_path, state)
            _retry_unverified_notices(state, state_path)
            unreviewed.append(meeting_dir)
            continue
        if code != 0 or not verified.complete:
            if code != 0 and (meeting_dir / "HKJC_Reflection_Report.md").exists():
                state["meetings"].setdefault(key, {})["settlement_retry"] = True
                save_state(state_path, state)
            # Results not published yet is expected on the first morning poll.
            log(f"post-race pending {key}: exit={code} results={verified.status} {verified.reason}")
            overall = max(overall, EXIT_TEMPORARY)
            if not verified.complete:
                results_retry_timed_out(state, state_path, meeting_dir, verified.reason or output[-600:])
            continue
        # 失手體檢：只做診斷，唔准餵返落權重；失敗唔影響 post-race 狀態。
        autopsy_code, autopsy_output = run_cmd(
            [sys.executable, str(MISS_AUTOPSY), "--platform", "hkjc",
             "--meeting", str(meeting_dir), "--write", "--append-report"],
            timeout=600,
        )
        if autopsy_code != 0:
            log(f"miss autopsy failed {key} (non-blocking): {autopsy_output[-600:]}")
        rail_code, rail_output = run_cmd(
            [sys.executable, str(RAIL_DRAW_REFRESH)]
        )
        if rail_code != 0:
            log(f"rail-draw history refresh pending {key}: {rail_output[-600:]}")
            overall = max(overall, EXIT_TEMPORARY)
            state["meetings"].setdefault(key, {})["rail_draw_history"] = {
                "status": "pending",
                "updated_at": stamp(),
            }
        else:
            state["meetings"].setdefault(key, {})["rail_draw_history"] = {
                "status": "refreshed",
                "updated_at": stamp(),
            }
        report = meeting_dir / "HKJC_Reflection_Report.md"
        shadow_ledger = state_path.parent / DEFAULT_SHADOW_LEDGER_NAME
        shadow_code, shadow_output = run_cmd(
            [
                sys.executable,
                str(SHADOW_MONITOR),
                str(meeting_dir),
                "--ledger",
                str(shadow_ledger),
            ]
        )
        if shadow_code != 0:
            log(f"prospective shadow settlement pending {key}: {shadow_output[-600:]}")
            overall = max(overall, EXIT_TEMPORARY)
            state["meetings"].setdefault(key, {})["shadow_monitor"] = {
                "status": "pending",
                "updated_at": stamp(),
            }
        else:
            state["meetings"].setdefault(key, {})["shadow_monitor"] = {
                "status": "settled",
                "ledger": str(shadow_ledger),
                "updated_at": stamp(),
            }
        reverse_bias_ledger = state_path.parent / DEFAULT_REVERSE_BIAS_LEDGER_NAME
        reverse_code, reverse_output = run_cmd(
            [
                sys.executable,
                str(REVERSE_BIAS_SHADOW),
                str(meeting_dir),
                "--settle",
                "--ledger",
                str(reverse_bias_ledger),
            ]
        )
        if reverse_code != 0:
            log(f"reverse-bias shadow settlement pending {key}: {reverse_output[-600:]}")
            overall = max(overall, EXIT_TEMPORARY)
            state["meetings"].setdefault(key, {})["reverse_bias_shadow"] = {
                "status": "settlement_pending",
                "updated_at": stamp(),
            }
        else:
            state["meetings"].setdefault(key, {})["reverse_bias_shadow"] = {
                "status": "settled",
                "ledger": str(reverse_bias_ledger),
                "live_score_changed": False,
                "updated_at": stamp(),
            }
        try:
            event_id = f"{meeting_date.isoformat()}|{venue_from_meeting_dir(meeting_dir)}"
            settlement_artifacts = capture_postrace_artifacts(
                meeting_dir, ledgers=[shadow_ledger, reverse_bias_ledger], event_id=event_id,
                results_file=verified.path,
                warm_root=Path(os.environ.get(
                    "WC_WARM_ARCHIVE_ROOT", "/Volumes/Kelvin Hardisk 1/WongChoi-Archive",
                )),
            )
            snapshot_digest = reflector_snapshot_digest(output) if publication.requires_receipt(meeting_dir) else None
            settlement = record_settlement_for_event(
                domain=Domain.HKJC,
                snapshot_manifest_sha256=snapshot_digest,
                event_id=event_id,
                evidence_root=Path(
                    os.environ.get(
                        "WONGCHOI_CONTROL_STATE_ROOT",
                        Path.home() / "WongChoiData" / "WongChoiControl",
                    )
                )
                / "evidence",
                summary={"meeting": key, "reflector_exit": code},
                artifacts=settlement_artifacts,
            )
        except Exception as exc:  # noqa: BLE001
            log(f"settlement evidence pending {key}: {type(exc).__name__}: {exc}")
            overall = max(overall, EXIT_TEMPORARY)
            # 報告已經寫咗；唔記低嘅話下次會當做完，證據同入庫永遠漏咗。
            state["meetings"].setdefault(key, {})["settlement_retry"] = True
            save_state(state_path, state)
            continue
        state["meetings"].setdefault(key, {}).update(
            {
                "last_reflector_success": stamp(),
                "report": str(report),
                "settlement_evidence": settlement,
            }
        )
        mirror = mirror_meeting(meeting_dir)
        results = store_meeting_results(meeting_dir)
        log(f"results-db {meeting_dir.name}: {results['stored']}")
        stored = results['stored']
        if not results_stored(stored):
            state["meetings"][key]["settlement_retry"] = True
            save_state(state_path, state)
            overall = max(overall, EXIT_TEMPORARY)
            continue
        state["meetings"][key].pop("settlement_retry", None)
        state["meetings"][key]["last_mirror"] = mirror
        state["postrace_followup"] = sorted({*state.get("postrace_followup", []), str(meeting_dir)})
        save_state(state_path, state)
        step_exotic_shadow(meeting_dir, "postrace")
        completed.append(meeting_dir)

    # A dashboard deployment failure must not suppress the independent review.
    if completed:
        update_post_review_async(completed)
        forward_tracker_remind(state, state_path)

    if completed or unreviewed:
        step_benter_stage2([*completed, *unreviewed])

    dashboard_targets = sorted({*retry_dirs, *completed, *unreviewed,
                                *(Path(path) for path in state.get("postrace_followup", []))}, key=lambda path: str(path))
    # 網站未更新成功就欠住收尾（完成通知、段速表、校準）；下次重試成功嗰刻先一次過補。
    owed = sorted({*state.get("postrace_followup", []), *(str(path) for path in [*completed, *unreviewed])})
    state["postrace_followup"] = owed
    save_state(state_path, state)
    if dashboard_targets or owed:
        refreshed = not dashboard_targets or refresh_dashboard_after_results(
            state, state_path, meeting_dirs=dashboard_targets
        )
        if not refreshed:
            # 補跑會密密重試：同一批賽日每個香港日只報一次。
            alert = [hk_today().isoformat(), *(path.name for path in dashboard_targets)]
            if state.get("dashboard_refresh_alert") != alert:
                sent = notify(
                    "⚠️ HKJC 賽後 dashboard 更新失敗；"
                    "排程會自動重試。\n"
                    + "、".join(path.name for path in dashboard_targets)
                )
                if sent:
                    state["dashboard_refresh_alert"] = alert
                    save_state(state_path, state)
            set_control_outcome("partial", reason="dashboard_refresh_pending")
            return max(overall, EXIT_TEMPORARY)
        for meeting_dir in map(Path, owed):
            if (state["meetings"].get(meeting_dir.name) or {}).get("review_unverified"):
                continue  # 冇做過覆盤，唔可以報「覆盤完成」
            # 覆盤完成係內容 —— Kelvin + Heison（2026-11-05 Kelvin 定）。
            notify(
                f"🏁 HKJC 覆盤完成｜{meeting_dir.name}\n"
                "正式賽果已對齊賽前預測；已由 Wong Choi dashboard 移除已完成賽日。",
                audience="content",
            )
        if owed:
            update_pit_sections_async()     # 全部賽日入咗庫先更新一次段速表
            update_calibration_shadow_async()   # 校準機率 shadow（EXP-20261125-07）
        # 做完先銷帳：中途斷咗下次會再做（寧願重覆一次通知，唔好永久漏）。
        state.pop("postrace_followup", None)
        save_state(state_path, state)
    if overall == EXIT_TEMPORARY:
        set_control_outcome("partial", reason="results_pending")
    else:
        set_control_outcome(
            "succeeded",
            meetings=[path.name for path in completed],
            **({"unreviewed": [path.name for path in unreviewed]} if unreviewed else {}),
        )
    return overall


def run_startup(state: dict, state_path: Path) -> int:
    """Catch up pre-race and post-race work once after macOS user login."""
    log("HKJC startup catch-up begins")
    prerace = run_prerace(state, state_path)
    prerace_status = str(_CONTROL_OUTCOME.get("status") or "")
    publication_run_id = _CONTROL_OUTCOME.get("publication_run_id")
    postrace = run_postrace(state, state_path)
    postrace_status = str(_CONTROL_OUTCOME.get("status") or "")
    results = (prerace, postrace)
    if EXIT_FAILED in results:
        set_control_outcome("failed", reason="startup_subrun_failed", **({"publication_run_id": publication_run_id} if publication_run_id else {}))
        return EXIT_FAILED
    if EXIT_TEMPORARY in results:
        set_control_outcome("partial", reason="startup_subrun_partial", **({"publication_run_id": publication_run_id} if publication_run_id else {}))
        return EXIT_TEMPORARY
    if "succeeded" in {prerace_status, postrace_status}:
        set_control_outcome("succeeded", reason="startup_catchup_complete", **({"publication_run_id": publication_run_id} if publication_run_id else {}))
    else:
        set_control_outcome("dormant", reason="startup_nothing_due")
    return EXIT_OK


def _parse_forward_start() -> date:
    raw = os.environ.get("WC_HKJC_FORWARD_START", DEFAULT_FORWARD_START.isoformat())
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return DEFAULT_FORWARD_START


def forward_meeting_count(*, start: date | None = None) -> int:
    start = start or _parse_forward_start()
    try:
        paths = list(HK_RACING.iterdir()) if HK_RACING.exists() else []
    except OSError:
        return 0
    return sum(
        1
        for path in paths
        if path.is_dir()
        and (meeting_date := meeting_date_from_dir(path)) is not None
        and meeting_date >= start
        and not is_excluded("hkjc", path)
        and is_materialized_file(path / "HKJC_Reflection_Report.md")
    )


def _review_summary(payload: dict) -> str:
    coverage = payload.get("coverage") or {}
    models = payload.get("model_summary") or {}
    current = models.get("current_live") or models.get("published_mainline") or {}
    races = coverage.get("valid_races") or coverage.get("races") or current.get("races") or 0
    if not races:
        return "reference corpus 未 materialize／今次無可評估 races"
    fields = (
        ("gold", "Gold"),
        ("good", "Good"),
        ("min_threshold", "Pass"),
        ("champion", "Champion"),
        ("top3_has_champion", "Winner@3"),
    )
    metrics = "｜".join(f"{label} {current[key]}" for key, label in fields if key in current)
    return f"historical/reference {races} races" + (f"｜{metrics}" if metrics else "")


def process_candidate_gate(path: Path) -> tuple[str, str | None]:
    """Create a PR for an externally passed gate.  Never merge or deploy it."""
    if not is_materialized_file(path):
        return "none", None
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("status") != "passed":
        return str(payload.get("status") or "not_passed"), None
    if payload.get("pr_url"):
        return "existing", str(payload["pr_url"])
    required = ("branch", "title", "body_file", "performance_summary")
    missing = [key for key in required if not payload.get(key)]
    if missing:
        raise ValueError("candidate gate missing: " + ", ".join(missing))
    body_file = Path(payload["body_file"])
    if not is_materialized_file(body_file):
        raise ValueError(f"candidate PR body is not materialized: {body_file}")
    code, output = run_cmd(
        [
            "gh",
            "pr",
            "create",
            "--base",
            "main",
            "--head",
            str(payload["branch"]),
            "--title",
            str(payload["title"]),
            "--body-file",
            str(body_file),
        ],
        timeout=120,
    )
    if code != 0:
        raise RuntimeError(f"gh pr create failed: {output[-1000:]}")
    url_match = re.search(r"https://github\.com/\S+/pull/\d+", output)
    if not url_match:
        raise RuntimeError("gh pr create succeeded but no PR URL was returned")
    payload["pr_url"] = url_match.group(0)
    payload["pr_created_at"] = stamp()
    payload["merge_requires_user_approval"] = True
    _atomic_json(path, payload)
    return "created", payload["pr_url"]




def learning_lines(root: Path | None = None) -> list[str]:
    """覆盤累積緊乜：歸因假設佇列頭三項 + 賽道偏差 ledger 進度。失敗就唔出，唔影響 review。"""
    root = root or HK_RACING
    lines: list[str] = []
    try:
        sys.path.insert(0, str(PROJECT_ROOT / ".agents/skills/shared_racing/race_reflector/scripts"))
        import dimension_attribution as attribution

        queue = attribution.queue_summary(root / attribution.LEDGER_NAME)[:3]
        if queue:
            lines.append("歸因佇列（同一維度累積 %d 匹先開實驗）：" % attribution.QUEUE_THRESHOLD)
            lines.extend(
                f"・{'漏馬' if q['kind'] == 'missed' else '高估'}主因 {q['label']} {q['horses']} 匹／{q['meetings']} 日"
                for q in queue)
    except Exception:  # noqa: BLE001
        pass
    try:
        sys.path.insert(0, str(PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_reflector/scripts"))
        import hkjc_rail_bias_ledger as rail_ledger

        summary = rail_ledger.meeting_summary(root / rail_ledger.LEDGER_NAME)
        if summary:
            per_venue = {}
            for row in summary:
                per_venue.setdefault(row["venue"], set()).add(row["meeting"])
            progress = "、".join(f"{v} {len(m)}/{rail_ledger.READY_MEETINGS}" for v, m in sorted(per_venue.items()))
            lines.append(f"賽道偏差 ledger：{progress} 個賽日（夠數先測賽道配置能否預測偏差）")
    except Exception:  # noqa: BLE001
        pass
    # 配備「除去」−3 forward 進度已經搬去 forward 追蹤表（hkjc_forward_tracker），會自動判。
    return lines


def field_health_section(today: date | None = None) -> str:
    """每週 review 尾加欄位健康 + 失手體檢摘要。任何失敗都只係少一段，唔影響 review。"""
    try:
        if str(SHARED_SCRIPTS) not in sys.path:
            sys.path.insert(0, str(SHARED_SCRIPTS))
        import field_health
        import field_health_digest

        today = today or hk_today()
        since = (today - timedelta(weeks=field_health.DEFAULT_RECORD_WEEKS)).isoformat()
        field_health.record("hkjc", HK_RACING, since, field_health.ledger_path("hkjc", HK_RACING))
        return "\n\n" + field_health_digest.build("hkjc", HK_RACING, today=today)
    except Exception as exc:  # noqa: BLE001
        log(f"field health digest failed (non-blocking): {exc}")
        return ""


def results_db_reconcile_section() -> str:
    """每週 review 尾加「官方騎練排名 vs 賽果庫」對數。

    官方本季頭馬／名次／出賽數應該同我哋 full_day_results.json 數出嚟嘅逐人一樣；
    對唔上 = 賽果庫漏賽日（2026-08 曾經停七週冇人知）。只係數據質素檢查，唔入評分；
    任何失敗都只係少一段，永遠唔可以拖冧 review。
    """
    try:
        if str(EXTRACTOR_SCRIPTS) not in sys.path:
            sys.path.insert(0, str(EXTRACTOR_SCRIPTS))
        import crawl_hkjc_jockey_trainer as ranking

        report = ranking.build_report(HK_RACING / "HKJC_Race_Results_Database")
        if report.get("status") == "warn":
            log("results-db reconcile WARN: " + "；".join(report.get("problems") or []))
        return "\n\n" + ranking.format_report(report)
    except Exception as exc:  # noqa: BLE001
        log(f"results-db reconcile failed (non-blocking): {exc}")
        return ""


# EXP-20261016-53 最快第一段 forward 退回條件。窗口、指標、門檻全部預先登記，
# 喺判定器入面，呢度唔准改；呢度只係每週代跑一次同轉述。
FIRST_SECTION_EXP_DOC = "docs/experiments/EXP-20261016-53-hkjc-first-section-owner-release.md"
FIRST_SECTION_SINCE = "2026-10-17"
FIRST_SECTION_FINAL_RACES = 150
EVAL_HARNESS = PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_eval_harness.py"
# 2026-10-27 退回：live = 冇前速，arm = 有前速；判定器方向唔變（有 vs 冇）。
FIRST_SECTION_ARM = PROJECT_ROOT / "docs/experiments/patches/hkjc_arm_with_first_section.py"
FIRST_SECTION_JUDGE = PROJECT_ROOT / "docs/experiments/patches/hkjc_first_section_forward.py"
_JUDGE_NUMBERS_RE = re.compile(
    r"races=(\d+)\s+頭2換馬淨上名=([+-]\d+)\s+Good Δ=([+-][\d.]+)pp\s+Gold Δ=([+-][\d.]+)pp")


def _jsonl_dropped(path: Path) -> tuple[int, int]:
    """(score 失敗行數, speed_score 死咗而被判定器剔走嘅行數)。"""
    errors = dead = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if "error" in row:
            errors += 1
        elif "speed_score" in (row.get("meeting_dead_fields") or []):
            dead += 1
    return errors, dead


def first_section_forward_section(state: dict, out_dir: Path | None = None) -> str:
    """每週 review 尾加「前速 forward」一行（EXP-20261016-53）。

    同其他尾段唔同：失敗唔可以靜靜少一段 —— 呢個係 Kelvin 上線時嘅退回條件，
    冇咗呢行就冇人知要唔要退。所以任何失敗都印 ⚠️ 行。
    只報告，**永遠唔自動退回**。REVERT 或者 ≥150 場嘅最終判定會凍結入 state
    （最終「只判一次」），之後每週照印，唔再重跑。
    """
    frozen = state.get("first_section_forward_final")
    if isinstance(frozen, dict) and frozen.get("line"):
        return f"\n\n{frozen['line']}\n（{frozen.get('decided_at', '?')} 已定案，唔再重跑；見 {FIRST_SECTION_EXP_DOC}）"

    head = f"🏇 前速 forward（EXP-20261016-53，由 {FIRST_SECTION_SINCE} 起）"
    try:
        out_dir = out_dir or HK_RACING / "Forward_Checks" / "EXP-20261016-53"
        out_dir.mkdir(parents=True, exist_ok=True)
        live, cf = out_dir / "live_without.jsonl", out_dir / "with_first_section.jsonl"
        env = {"PYTHONDONTWRITEBYTECODE": "1"}
        steps = (
            ("live harness", [sys.executable, str(EVAL_HARNESS), "run",
                              "--since", FIRST_SECTION_SINCE, "--out", str(live)]),
            ("前速 arm harness", [sys.executable, str(EVAL_HARNESS), "run", "--since", FIRST_SECTION_SINCE,
                                 "--arm", str(FIRST_SECTION_ARM), "--out", str(cf)]),
            # 判定器第一個檔 = 有前速，第二個 = 冇前速
            ("判定器", [sys.executable, str(FIRST_SECTION_JUDGE), str(cf), str(live)]),
        )
        output = ""
        for name, cmd in steps:
            code, output = run_cmd(cmd, timeout=3600, env_overlay=env)
            if code != 0:
                raise RuntimeError(f"{name} exit={code}｜{output[-300:]}")
        numbers = _JUDGE_NUMBERS_RE.search(output)
        verdict = re.search(r"判定:\s*(.+)", output)
        if not numbers or not verdict:
            raise RuntimeError(f"判定器輸出對唔上格式｜{output[-300:]}")
        races, swap, good, gold = numbers.groups()
        verdict_text = verdict.group(1).strip()
        line = (f"{head}：{races} 場｜頭2換馬淨上名 {swap}｜Good Δ {good}pp｜Gold Δ {gold}pp"
                f"｜判定 {verdict_text}")
        live_err, live_dead = _jsonl_dropped(live)
        cf_err, cf_dead = _jsonl_dropped(cf)
        if live_err or cf_err:
            line += f"\n⚠️ score 失敗已剔除：live {live_err} 場、前速 arm {cf_err} 場 —— 先查數據"
        if live_dead or cf_dead:
            line += f"\n⚠️ speed_score 死欄位已剔除：live {live_dead} 場、前速 arm {cf_dead} 場"
        if verdict_text.startswith("REVERT"):
            line += (f"\n🛑 forward 判定前速唔好（已經喺 2026-10-27 退回）—— 唔好重新上線；見 {FIRST_SECTION_EXP_DOC}")
        elif verdict_text.startswith("KEEP"):
            line += (f"\n✅ forward 夠 150 場同方向 —— 可以考慮重新上線（arm 權重寫返 scoring.py，用 保存.sh 發佈）；"
                     f"見 {FIRST_SECTION_EXP_DOC}")
        if verdict_text.startswith("REVERT") or int(races) >= FIRST_SECTION_FINAL_RACES:
            state["first_section_forward_final"] = {"line": line, "decided_at": stamp(), "races": int(races)}
        return "\n\n" + line
    except Exception as exc:  # noqa: BLE001
        log(f"first-section forward check failed: {exc}")
        return f"\n\n⚠️ {head} 檢查失敗，今個星期冇判定：{type(exc).__name__}: {exc}"


# EXP-20261020-02 B1（官方傷患記錄當醫療事故）forward 一次性確認。規則喺判定器入面，呢度唔准改；
# 同前速 forward 一樣：每週代跑、轉述、任何失敗都印 ⚠️、永遠唔自動改設定。
INJURY_EXP_DOC = "docs/experiments/EXP-20261020-02-hkjc-official-injury-forward.md"
INJURY_SINCE = "2026-10-21"
INJURY_ARM = PROJECT_ROOT / "docs/experiments/patches/hkjc_arm_official_injury_issue.py"
INJURY_JUDGE = PROJECT_ROOT / "docs/experiments/patches/hkjc_official_injury_forward.py"
_INJURY_NUMBERS_RE = re.compile(
    r"races=(\d+)\s+Gold Δ=([+-][\d.]+)pp\s+Good Δ=([+-][\d.]+)pp\s+NDCG Δ=([+-][\d.]+)\s+排序改變=(\d+)場")


def official_injury_forward_section(state: dict, out_dir: Path | None = None) -> str:
    """每週 review 尾加「傷患記錄 forward」一行（EXP-20261020-02 B1）。

    ≥ 60 場嘅判定（CONFIRM／STAY_OFF）凍結入 state，只判一次。CONFIRM 都唔會自動轉 issue ——
    要 Kelvin 決定，用 保存.sh 將 `scoring.OFFICIAL_INJURY_SCORING` 改做 "issue"。
    """
    frozen = state.get("official_injury_forward_final")
    if isinstance(frozen, dict) and frozen.get("line"):
        return f"\n\n{frozen['line']}\n（{frozen.get('decided_at', '?')} 已定案，唔再重跑；見 {INJURY_EXP_DOC}）"

    head = f"🩺 傷患記錄 forward（EXP-20261020-02 B1，由 {INJURY_SINCE} 起）"
    try:
        out_dir = out_dir or HK_RACING / "Forward_Checks" / "EXP-20261020-02"
        out_dir.mkdir(parents=True, exist_ok=True)
        live, cand = out_dir / "live.jsonl", out_dir / "candidate_issue.jsonl"
        env = {"PYTHONDONTWRITEBYTECODE": "1"}
        steps = (
            ("live harness", [sys.executable, str(EVAL_HARNESS), "run",
                              "--since", INJURY_SINCE, "--out", str(live)]),
            ("候選 harness", [sys.executable, str(EVAL_HARNESS), "run", "--since", INJURY_SINCE,
                             "--arm", str(INJURY_ARM), "--out", str(cand)]),
            ("判定器", [sys.executable, str(INJURY_JUDGE), str(live), str(cand)]),
        )
        output = ""
        for name, cmd in steps:
            code, output = run_cmd(cmd, timeout=3600, env_overlay=env)
            if code != 0:
                raise RuntimeError(f"{name} exit={code}｜{output[-300:]}")
        numbers = _INJURY_NUMBERS_RE.search(output)
        verdict = re.search(r"判定:\s*(.+)", output)
        if not numbers or not verdict:
            raise RuntimeError(f"判定器輸出對唔上格式｜{output[-300:]}")
        races, gold, good, ndcg, changed = numbers.groups()
        verdict_text = verdict.group(1).strip()
        line = (f"{head}：{races} 場｜Gold Δ {gold}pp｜Good Δ {good}pp｜NDCG Δ {ndcg}｜排序改變 {changed} 場"
                f"｜判定 {verdict_text}")
        live_err, _ = _jsonl_dropped(live)
        cand_err, _ = _jsonl_dropped(cand)
        if live_err or cand_err:
            line += f"\n⚠️ score 失敗已剔除：live {live_err} 場、候選 {cand_err} 場 —— 先查數據"
        if verdict_text.startswith("CONFIRM"):
            line += (f"\n✅ 預先登記確認條件達到。唔會自動轉 —— 你決定；做法見 {INJURY_EXP_DOC}"
                     "（OFFICIAL_INJURY_SCORING 改做 \"issue\"，用 保存.sh 發佈）")
        if not verdict_text.startswith("WAIT"):
            state["official_injury_forward_final"] = {"line": line, "decided_at": stamp(), "races": int(races)}
        return "\n\n" + line
    except Exception as exc:  # noqa: BLE001
        log(f"official-injury forward check failed: {exc}")
        return f"\n\n⚠️ {head} 檢查失敗，今個星期冇判定：{type(exc).__name__}: {exc}"


def benter_retry_meetings(today=None):
    """Retry recent completed meetings independently of the main postrace state."""
    today = today or hk_today()
    meetings = []
    for meeting in HK_RACING.glob("????-??-??_*"):
        try:
            day = date.fromisoformat(meeting.name[:10])
        except ValueError:
            continue
        if 0 <= (today - day).days <= RESULT_RECHECK_DAYS and any(meeting.glob("*全日賽果.json")):
            meetings.append(meeting)
    return sorted(meetings)


def step_benter_stage2(meeting_dirs):
    """賽後 shadow 失敗只記警告，不阻正式覆盤。"""
    try:
        import hkjc_benter_stage2 as stage2
        for meeting in meeting_dirs:
            try:
                result = stage2.run_for_meeting(meeting, data_root=HK_RACING)
                if result["skipped"]:
                    log(f"WARN Benter shadow {meeting.name}: {result['skipped']}")
            except Exception as exc:
                log(f"WARN Benter shadow {meeting.name}: {type(exc).__name__}: {exc}")
    except Exception as exc:
        log(f"WARN Benter shadow: {type(exc).__name__}: {exc}")


def forward_tracker_remind(state: dict, state_path: Path) -> bool:
    """賽後：forward 測試第一次夠數（或者冇累積）就即刻 Telegram 一次。失敗唔影響覆盤。

    回 False = 有通知發唔出或者計算出錯，下一轉要即刻重試。
    """
    failed = []

    def tracked_notify(message):
        failed.append(message)          # notify 拋錯都要當未送到
        delivered = notify(message)
        if delivered:
            failed.pop()
        return delivered

    try:
        forward_tracker.remind(state, root=HK_RACING,
                               ledger_path=state_path.parent / DEFAULT_SHADOW_LEDGER_NAME, notify=tracked_notify,
                               persist=lambda: save_state(state_path, state))
        save_state(state_path, state)
    except Exception as exc:  # noqa: BLE001
        log(f"forward tracker reminder failed (non-blocking): {exc}")
        failed.append(str(exc))
    failed.extend(forward_tracker.refresh_errors(state))
    if failed:
        _mark_forward_dirty(state_path)
    return not failed


def forward_tracker_section(state: dict, state_path: Path) -> str:
    """每週 review：先自動判已夠數嘅預先登記 A/B，再列晒所有 forward 測試進度。"""
    text = ""
    try:
        judged = forward_tracker.judge_ready(
            state, root=HK_RACING, run_cmd=run_cmd, harness=EVAL_HARNESS, python=sys.executable,
            out_dir=HK_RACING / "Forward_Checks", stamp=stamp)
        if judged:
            text += "\n\n" + "\n".join(judged)
        forward_tracker_remind(state, state_path)
        text += forward_tracker.section(state, root=HK_RACING,
                                        ledger_path=state_path.parent / DEFAULT_SHADOW_LEDGER_NAME)
    except Exception as exc:  # noqa: BLE001
        log(f"forward tracker section failed: {exc}")
        text += f"\n\n⚠️ Forward 測試進度表失敗：{type(exc).__name__}: {exc}"
    return text


def win_tracking_section() -> str:
    """首選 vs 熱門頭馬率（Kelvin 2026-11-09：主 KPI 唔轉，只追蹤）。失敗唔阻 review。"""
    try:
        import hkjc_win_tracking
        return hkjc_win_tracking.section(HK_RACING)
    except Exception as exc:  # noqa: BLE001
        return f"\n\n🏁 頭馬追蹤計唔到：{type(exc).__name__}: {exc}"


def run_weekly(state: dict, state_path: Path, candidate_gate: Path) -> int:
    # Persist intent before any work, so a killed weekly can be recovered.
    state.setdefault("weekly_forward_pending", stamp())
    save_state(state_path, state)
    code, output = run_cmd([sys.executable, str(WEIGHT_REVIEW), "--json"])
    if code != 0:
        notify(f"⚠️ HKJC weekly review 失敗｜exit={code}\n{output[-1000:]}")
        return EXIT_FAILED
    try:
        review = json.loads(output)
    except json.JSONDecodeError:
        notify("⚠️ HKJC weekly review JSON 無法解析，請人手檢查 log。")
        return EXIT_FAILED
    count = forward_meeting_count()
    forward_status = (
        "已達正式 forward diagnosis 門檻"
        if count >= 8
        else f"繼續觀察（距離 8 meetings 門檻尚欠 {8 - count}）"
    )
    gate_status, pr_url = process_candidate_gate(candidate_gate)
    gate_text = {
        "none": "冇候選 gate",
        "existing": "候選 PR 已存在",
        "created": "候選 non-draft PR 已建立，等待你批准",
    }.get(gate_status, f"候選 gate={gate_status}")
    message = (
        "📊 HKJC 每週模型 review\n"
        f"Forward：{count} meetings（由 {_parse_forward_start().isoformat()} 起）— {forward_status}\n"
        f"Reference：{_review_summary(review)}\n"
        f"Candidate：{gate_text}"
    )
    for line in learning_lines():
        message += f"\n{line}"
    if is_materialized_file(candidate_gate):
        try:
            gate_payload = json.loads(candidate_gate.read_text(encoding="utf-8"))
            performance = str(gate_payload.get("performance_summary") or "").strip()
            recommendation = str(gate_payload.get("recommendation") or "").strip()
            if performance:
                message += f"\nCandidate performance：{performance}"
            if recommendation:
                message += f"\n建議：{recommendation}"
            elif gate_status in {"created", "existing"}:
                message += "\n建議：批准前先查看 paired metrics、cohort regression 同 rollback。"
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
    if pr_url:
        message += f"\n{pr_url}"
    message += field_health_section()
    message += results_db_reconcile_section()
    message += win_tracking_section()
    notify(message)
    state["weekly_review_ready"] = True
    save_state(state_path, state)
    return EXIT_OK


# 冇新賽後工作都定時重計：萬一有讀檔失敗冇被認出，夠數提醒最遲約三個半鐘就會補返
#（recovery 半個鐘一轉）。
FORWARD_REFRESH_SECONDS = 3 * 3600


def _forward_refresh_path(state_path: Path) -> Path:
    """mtime = 上次完整成功嗰次「開始計」嘅時間。"""
    return state_path.with_name(state_path.name + ".forward-refresh")


def _forward_dirty_path(state_path: Path) -> Path:
    """mtime = 最近一次有新賽後工作，或者計算／通知失敗。"""
    return state_path.with_name(state_path.name + ".forward-dirty")


def _stamp_file(path: Path, when: int) -> None:
    """一步到位：中途死機或者 utime 失敗都唔會留低錯嘅時間。"""
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temp.touch()
        os.utime(temp, ns=(when, when))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _mark_forward_dirty(state_path: Path) -> None:
    try:
        _stamp_file(_forward_dirty_path(state_path), time.time_ns())
    except OSError as exc:
        log(f"forward 待重計標記寫唔到：{exc}")
        try:                                # 退一步：冇成功記錄就一定會重計
            _forward_refresh_path(state_path).unlink(missing_ok=True)
        except OSError as again:
            log(f"forward 成功記錄都清唔到：{again}")


def _forward_refresh_recent(state_path: Path) -> bool:
    """上限內完整計過、而且之後冇新嘢先叫新鮮；有任何懷疑都重計。"""
    try:
        started = _forward_refresh_path(state_path).stat().st_mtime_ns
        try:
            if _forward_dirty_path(state_path).stat().st_mtime_ns >= started:
                return False
        except FileNotFoundError:
            pass
    except OSError:
        return False
    return 0 <= time.time() - started / 1e9 < FORWARD_REFRESH_SECONDS


def run_l200c_forward(state_path: Path) -> None:
    """Fit outside the scheduler lock; merge only an unchanged decision."""
    with state_path.with_suffix(".l200c-forward.lock").open("a", encoding="utf-8") as lock:
        if _acquire_lock(lock, 0) is None:
            return
        started = time.time_ns()        # 計緊期間先嚟嘅新賽果唔算計咗
        before = load_state(state_path).get(forward_tracker.STATE_KEY, {})
        calculated = copy.deepcopy(before)
        for test in forward_tracker.FORWARD_TESTS:
            if test.kind == "l200c" and not test.decided:
                forward_tracker._judge_l200c(test, calculated, HK_RACING, stamp)
            elif test.kind == "fix1213":
                forward_tracker._judge_fix1213(test, calculated, HK_RACING, stamp)
        lock_path = state_path.with_suffix(".lock")
        with lock_path.open("a", encoding="utf-8") as scheduler_lock:
            if _acquire_lock(scheduler_lock, LOCK_WAIT_SECONDS) is None:
                raise RuntimeError("L200C 無法取得排程鎖保存判決")
            _write_holder(lock_path, "forward-tracker")
            try:
                current = load_state(state_path)
                target = current.setdefault(forward_tracker.STATE_KEY, {})
                for field in ("judged", "l200c_progress", "fix1213_progress"):
                    old, new = before.get(field, {}), calculated.get(field, {})
                    dest = target.setdefault(field, {})
                    for test in forward_tracker.FORWARD_TESTS:
                        key = test.key
                        if test.kind in {"l200c", "fix1213"} and new.get(key) != old.get(key) and dest.get(key) == old.get(key):
                            if key in new:
                                dest[key] = new[key]
                            else:
                                dest.pop(key, None)
                save_state(state_path, current)
                complete = forward_tracker_remind(current, state_path)
            finally:
                _clear_holder(lock_path)
        if complete:            # 唔齊就唔記，下一轉 recovery 即刻重試
            try:
                _stamp_file(_forward_refresh_path(state_path), started)
            except OSError as exc:
                log(f"forward 計算時間寫唔到（下次照計）：{exc}")


def run_weekly_forward(state_path: Path) -> int:
    """Replay under a separate lock; merge decisions under the scheduler lock."""
    forward_lock = state_path.with_suffix(".weekly-forward.lock")
    with forward_lock.open("a", encoding="utf-8") as lock:
        if _acquire_lock(lock, 0) is None:
            log("HKJC weekly-forward already running")
            return EXIT_OK
        state = load_state(state_path)
        before = copy.deepcopy(state)
        first_text = first_section_forward_section(state)
        if state.get("first_section_forward_final"):
            first_text = ""  # 凍結後由 tracker 統一顯示及結案
        # Kelvin 已於 2026-12-17 決定 B1 唔轉 issue；tracker 記錄決定。
        injury_text = ""
        try:
            forward_tracker.judge_ready(
                state, root=HK_RACING, run_cmd=run_cmd, harness=EVAL_HARNESS,
                python=sys.executable, out_dir=HK_RACING / "Forward_Checks", stamp=stamp)
        except Exception as exc:  # noqa: BLE001
            log(f"forward tracker section failed: {exc}")
            raise

        lock_path = state_path.with_suffix(".lock")
        with lock_path.open("a", encoding="utf-8") as scheduler_lock:
            if _acquire_lock(scheduler_lock, LOCK_WAIT_SECONDS) is None:
                raise RuntimeError("weekly-forward 無法取得排程鎖保存判決")
            _write_holder(lock_path, "weekly-forward")
            try:
                current = load_state(state_path)
                for key in ("first_section_forward_final", "official_injury_forward_final"):
                    if key in state and key not in before:
                        current.setdefault(key, state[key])
                tracker_key = forward_tracker.STATE_KEY
                old_tracker = before.get(tracker_key, {})
                new_tracker = state.get(tracker_key, {})
                current_tracker = current.setdefault(tracker_key, {})
                for field in ("judged", "paired", "comparison_issues"):
                    old = old_tracker.get(field, {})
                    new = new_tracker.get(field, {})
                    target = current_tracker.setdefault(field, {})
                    for key in old.keys() | new.keys():
                        if old.get(key) != new.get(key) and target.get(key) == old.get(key):
                            if key in new:
                                target[key] = new[key]
                            else:
                                target.pop(key, None)
                # Only the merged state is authoritative, including a decision
                # frozen by postrace while this replay was running.
                for key in ("first_section_forward_final", "official_injury_forward_final"):
                    frozen = current.get(key)
                    if isinstance(frozen, dict) and frozen.get("line") and frozen != state.get(key):
                        if key == "first_section_forward_final":
                            first_text = ""
                        # B1 已由 Kelvin 決定；唔再重播舊建議。
                save_state(state_path, current)
                forward_tracker_remind(current, state_path)
                text = first_text + injury_text
                reported_versions = {}
                text += forward_tracker.section(current, root=HK_RACING,
                                                ledger_path=state_path.parent / DEFAULT_SHADOW_LEDGER_NAME,
                                                shown_versions=reported_versions)
            finally:
                _clear_holder(lock_path)
        if notify("📊 HKJC 每週模型 review｜forward" + text, require_complete=True):
            with lock_path.open("a", encoding="utf-8") as scheduler_lock:
                if _acquire_lock(scheduler_lock, LOCK_WAIT_SECONDS) is None:
                    raise RuntimeError("weekly-forward 無法保存已報狀態")
                _write_holder(lock_path, "weekly-forward")
                try:
                    latest = load_state(state_path)
                    forward_tracker.mark_weekly_reported(latest, root=HK_RACING,
                        ledger_path=state_path.parent / DEFAULT_SHADOW_LEDGER_NAME, shown_versions=reported_versions)
                    if (latest.get("weekly_forward_pending")
                            and latest.get("weekly_forward_pending") == before.get("weekly_forward_pending")
                            and latest.get("weekly_review_ready")):
                        latest.pop("weekly_forward_pending", None)
                        latest.pop("weekly_review_ready", None)
                        latest["last_weekly_review"] = stamp()
                    save_state(state_path, latest)
                finally:
                    _clear_holder(lock_path)
    return EXIT_OK


def previous_calendar_month(today: date) -> tuple[date, date]:
    first_this_month = today.replace(day=1)
    last_previous_month = first_this_month - timedelta(days=1)
    return last_previous_month.replace(day=1), last_previous_month


def monthly_review_prompt(period_start: date, period_end: date) -> str:
    return (
        "請用約15分鐘，為 AU Wong Choi 同 HKJC Wong Choi 做月度整體 review，"
        f"評估期間只限 {period_start.isoformat()} 至 {period_end.isoformat()}。\n"
        "先凍結正式 pre-race prediction snapshots，再對齊官方賽果；嚴禁用賽後資料"
        "重建當時預測。請：\n"
        "1. 分開列 AU/HKJC 場數、有效樣本、Gold/Good/Pass、Top1 win/place、"
        "Top2 place coverage、Top4 coverage，同上月及既有 reference baseline 比較；"
        "沿用現有 canonical metric 定義，唔好重新解釋。\n"
        "2. 分析高賠率 Top2 包尾、熱門馬排模型底部但勝出/上名，按場地、途程、"
        "going、班次、檔位、步速、分差及 data coverage 分 cohort。\n"
        "3. 檢查每個 Matrix 維度、維度 crossover、draw score、資料缺失/neutral fallback，"
        "指出係真訊號、資料問題定細樣本。\n"
        "4. 檢查 racecard/formguide/results/horse identity/track-turf-distance alignment、"
        "placeholder、Top4 drift、排程漏跑、自動修復、Telegram、mirror 同 deploy。\n"
        "5. 只提出有 forward/holdout 證據、無 cohort regression 嘅 Matrix/ML candidate；"
        "唔好為 micro-adjustment 犧牲 Top2，亦唔好自動改 model。\n"
        "最後輸出：今月結論、可信度、要保持嘅地方、最多3個優先改善項、"
        "所需實驗、rollback gate，以及 Keep / Observe / Prepare PR 建議；任何 PR 都等我批准。"
    )


def run_monthly_review_reminder(state: dict, state_path: Path) -> int:
    period_start, period_end = previous_calendar_month(now_local().date())
    period_key = f"{period_start.isoformat()}|{period_end.isoformat()}"
    if state.get("last_monthly_review_reminder") == period_key:
        log(f"Wong Choi monthly review reminder already sent: {period_key}")
        return EXIT_OK
    message = (
        "🗓️ AU + HKJC Wong Choi 月度 review（約15分鐘）\n"
        f"期間：{period_start.isoformat()} 至 {period_end.isoformat()}\n\n"
        "請將以下 prompt 貼返入 Codex：\n\n"
        + monthly_review_prompt(period_start, period_end)
    )
    if not notify(message):
        return EXIT_FAILED
    state["last_monthly_review_reminder"] = period_key
    save_state(state_path, state)
    return EXIT_OK


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="HKJC Wong Choi daily automation")
    parser.add_argument(
        "--mode",
        choices=(
            "watch",
            "prerace",
            "lineup",
            "intraday",
            "recovery",
            "postrace",
            "startup",
            "weekly",
            "monthly",
        ),
        required=True,
    )
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--candidate-gate", type=Path, default=DEFAULT_CANDIDATE_GATE)
    parser.add_argument("--meeting-url", help="Optional explicit HKJC racecard URL")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Run an available future meeting even outside the normal lead-day window",
    )
    parser.add_argument(
        "--control-json",
        action="store_true",
        help="Emit one final machine-readable control-plane outcome.",
    )
    return parser.parse_args(argv)


def _meeting_from_url(url: str) -> dict:
    match = re.search(
        r"racedate=(20\d{2})/(\d{2})/(\d{2}).*?Racecourse=(ST|HV)", url, re.I
    )
    if not match:
        raise ValueError("meeting URL must contain racedate and Racecourse=ST/HV")
    meeting_date = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    course = match.group(4).upper()
    return {
        "date": meeting_date.isoformat(),
        "course": course,
        "venue": "ShaTin" if course == "ST" else "HappyValley",
        "url": url,
    }


# 排程鎖。一個全域 `flock` 防止兩條 pipeline 同時寫同一個 meeting folder 同
# state —— 呢個目的係啱嘅，所以個鎖要留。問題喺**攞唔到之後點做**。
#
# 2026-09-05：`prerace` 因為一個 starter PDF bug 每 30 分鐘重試一次、每次跑
# 7 分鐘，幾乎長期霸住個鎖。`watch`（09:15）同 `postrace`（08:30）撞正就即刻
# 放棄，成日一次都冇跑到 —— 而個訊息淨係「already running」，冇講邊個霸住，
# 所以收到 `severity: critical` 都唔知去邊度查。
#
# 三個修正：
#   1. **有界等待**：唔再一撞就走。`prerace` 大約 7 分鐘，等到就入到。
#   2. **講得出邊個霸住**：holder 檔記低 mode / pid / 開始時間。
#   3. **記低被擋次數**：連續被擋就係餓死訊號，要嗌。
LOCK_WAIT_SECONDS = max(0, int(os.environ.get("WC_HKJC_LOCK_WAIT", "900")))
POSTRACE_RETRY_WAIT_SECONDS = 900
LOCK_STARVE_ALERT_AFTER = max(1, int(os.environ.get("WC_HKJC_LOCK_STARVE_AFTER", "3")))


def _holder_path(lock_path: Path) -> Path:
    # 另開一個檔，唔好寫入 lock 檔本身 —— 等緊嘅人要讀得到，而
    # 寫 lock 檔會同 flock 語意混埋一齊。
    return lock_path.with_name(lock_path.name + ".holder")


def _write_holder(lock_path: Path, mode: str) -> None:
    try:
        _holder_path(lock_path).write_text(json.dumps(
            {"mode": mode, "pid": os.getpid(), "since": stamp()},
            ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass          # 純診斷，唔可以因為佢而搞冧個 run


def _clear_holder(lock_path: Path) -> None:
    try:
        _holder_path(lock_path).unlink()
    except OSError:
        pass


def _describe_holder(lock_path: Path) -> str:
    """「邊個霸住、霸咗幾耐」。攞唔到就照樣要回一句嘢。"""
    try:
        data = json.loads(_holder_path(lock_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "唔知邊個 run 霸住（冇 holder 記錄）"
    mode = data.get("mode") or "?"
    since = str(data.get("since") or "")
    held = ""
    try:
        started = datetime.fromisoformat(since)
        held = f"，已經跑咗 {int((now_local() - started).total_seconds() // 60)} 分鐘"
    except ValueError:
        pass
    return f"{mode}（pid {data.get('pid')}）霸住{held}"


def _holder_pid(lock_path: Path):
    try:
        return json.loads(_holder_path(lock_path).read_text(encoding="utf-8")).get("pid")
    except (OSError, ValueError, AttributeError):
        return None


def _acquire_lock(lock, timeout: float) -> float | None:
    """等到攞到為止，最多等 `timeout` 秒。回等咗幾耐；攞唔到回 None。"""
    deadline = time.monotonic() + timeout
    delay = 0.5
    started = time.monotonic()
    while True:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return time.monotonic() - started
        except BlockingIOError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, 15.0)


def _skips_path(lock_path: Path) -> Path:
    return lock_path.with_name(lock_path.name + "-skips.json")


def _load_skips(lock_path: Path) -> dict:
    try:
        return json.loads(_skips_path(lock_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_skips(lock_path: Path, data: dict) -> None:
    # 獨立細檔，唔用主 state —— 被擋嗰個 run 冇攞到鎖，唔應該寫主 state。
    try:
        _skips_path(lock_path).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _record_skip(lock_path: Path, mode: str, holder: str) -> int:
    data = _load_skips(lock_path)
    entry = data.setdefault(mode, {"count": 0})
    entry["count"] = int(entry.get("count") or 0) + 1
    entry["last"] = stamp()
    entry["holder"] = holder
    _save_skips(lock_path, data)
    return entry["count"]


def _clear_skip(lock_path: Path, mode: str) -> None:
    data = _load_skips(lock_path)
    if data.pop(mode, None) is not None:
        _save_skips(lock_path, data)


def _pending_dir(state_path: Path) -> Path:
    return state_path.with_name(state_path.name + ".pending-fixed")


def _mark_fixed_pending(state_path: Path, mode: str, target: date) -> None:
    """Each blocked invocation gets its own marker, avoiding lost concurrent writes."""
    folder = _pending_dir(state_path)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{mode}_{target.isoformat()}_{uuid.uuid4().hex}").touch(exist_ok=False)


def _fixed_pending(state_path: Path, today: date) -> dict[str, list[Path]]:
    result: dict[str, list[Path]] = {"postrace": [], "watch": []}
    folder = _pending_dir(state_path)
    if not folder.is_dir():
        return result
    for path in folder.iterdir():
        match = re.fullmatch(r"(postrace|watch)_(\d{4}-\d{2}-\d{2})_[0-9a-f]{32}", path.name)
        if not match:
            continue
        try:
            target = date.fromisoformat(match.group(2))
        except ValueError:
            continue
        if target < today - timedelta(days=2):
            path.unlink(missing_ok=True)
            log(f"HKJC {match.group(1)} 待補標記過期：{target}")
        elif target <= today:
            result[match.group(1)].append(path)
    return result


def _clear_fixed_pending(markers: list[Path]) -> None:
    for marker in markers:
        marker.unlink(missing_ok=True)


def _catch_up_fixed(state: dict, state_path: Path) -> list[str]:
    """補跑失敗只留低標記俾下一格再試；絕對唔可以擋住 recovery 自己嘅工作。"""
    failed: list[str] = []
    try:
        pending = _fixed_pending(state_path, hk_today())
    except OSError as exc:
        log(f"⚠️ HKJC 待補標記讀唔到：{exc}")
        return ["marker_io"]
    for mode in ("postrace", "watch"):
        markers = pending[mode]
        if not markers:
            continue
        log(f"HKJC {mode} 補跑：{len(markers)} 個待補標記")
        _mark_forward_dirty(state_path)
        try:
            code = run_postrace(state, state_path) if mode == "postrace" else run_watch(state, state_path)
        except Exception as exc:  # noqa: BLE001 — 一樣出錯唔可以連累另一樣同 recovery
            log(f"⚠️ HKJC {mode} 補跑出錯：{type(exc).__name__}: {exc}")
            failed.append(mode)
            continue
        finally:
            _mark_forward_dirty(state_path)     # 補跑期間嚟嘅賽果都要計
        if code != EXIT_OK:
            log(f"HKJC {mode} 補跑未成功（code {code}），標記留低下次再試")
            failed.append(mode)
            continue
        try:
            _clear_fixed_pending(markers)
        except OSError as exc:
            log(f"⚠️ HKJC {mode} 待補標記清唔到：{exc}")
            failed.append(mode)
    return failed


def main(argv: list[str] | None = None) -> int:
    global _PIPELINE_LOCK_FD
    _PRERACE_STEPS.clear()
    args = parse_args(argv)
    target_date = hk_today()
    _CONTROL_OUTCOME.clear()
    _LOCK_TIMING.clear()
    if (args.mode == "intraday" and not args.meeting_url and not args.force
            and _intraday_must_be_dormant(now_local(), LOCK_WAIT_SECONDS)):
        set_control_outcome("dormant", reason="no_intraday_meeting")
        return emit_control_outcome(args, EXIT_OK)
    args.state_file.parent.mkdir(parents=True, exist_ok=True)
    lock_path = args.state_file.with_suffix(".lock")
    with lock_path.open("a", encoding="utf-8") as lock:
        holder = _describe_holder(lock_path)
        first_pid = _holder_pid(lock_path)
        wait_started = time.monotonic()
        waited = _acquire_lock(lock, LOCK_WAIT_SECONDS)
        retry_postrace = args.mode == "postrace" and LOCK_WAIT_SECONDS > 0  # WC_HKJC_LOCK_WAIT=0 = 即退（測試／人手）
        if waited is None and retry_postrace:
            # Postrace has only one daily slot; recovery only retries prerace.
            log("HKJC postrace 撞鎖，再等最多 900 秒重試一次")
            waited = _acquire_lock(lock, POSTRACE_RETRY_WAIT_SECONDS)
        acquired_at = time.monotonic()
        total_waited = acquired_at - wait_started      # 覆盤班會等兩轉，要計埋第一轉
        _LOCK_TIMING.update(acquired=waited is not None, waited_seconds=round(total_waited, 1))
        if waited is None or total_waited > 1.0:       # 即刻攞到 = 冇人霸住，holder 檔可能係舊記錄
            _LOCK_TIMING["holder_at_start"] = holder
        if waited is None:
            # ⚠️ 要喺等完之後重新讀。2026-11-03：開始等嗰陣係 recovery 66276，
            # 00:41 已經交咗畀 prerace，但 Telegram 照報 66276「霸住」，叫人去查
            # 一個已經收工嘅 run。換過手 = 排程擠，唔係卡死。
            before = holder
            holder = _describe_holder(lock_path)
            handed_over = first_pid is not None and _holder_pid(lock_path) != first_pid
            _LOCK_TIMING["holder_at_end"] = holder
            if handed_over:
                holder = f"{holder}（等緊嗰陣換過手，之前係 {before}）"
            if args.mode in {"postrace", "watch"}:
                _mark_fixed_pending(args.state_file, args.mode, target_date)
            skips = _record_skip(lock_path, args.mode, holder)
            total_wait = LOCK_WAIT_SECONDS + (POSTRACE_RETRY_WAIT_SECONDS if retry_postrace else 0)
            log(f"HKJC {args.mode} 等咗最多 {total_wait}s 都攞唔到鎖：{holder}"
                f"（連續第 {skips} 次被擋）")
            # 連續被擋就係餓死，唔係一次巧合。`watch` 一日得四格、`postrace`
            # 一日一格 —— 靜靜跳過幾次就等於嗰個 mode 實質停咗。
            if skips >= LOCK_STARVE_ALERT_AFTER:
                verdict = ("鎖有換手，唔係 run 卡死 —— 係幾個長 run 輪住霸，"
                           "排程太擠" if handed_over else
                           "成段時間都係同一個 run 霸住，要睇下佢係咪卡住。")
                notify(
                    f"⚠️ HKJC `{args.mode}` 連續 {skips} 次攞唔到排程鎖\n"
                    f"而家霸住嘅係：{holder}\n"
                    f"{verdict}"
                )
            set_control_outcome("blocked", reason="scheduler_locked", holder=holder,
                                consecutive_skips=skips)
            return emit_control_outcome(args, EXIT_OK)
        if total_waited > 1.0:
            log(f"HKJC {args.mode} 等咗 {total_waited:.0f}s 攞到鎖（之前：{holder}）")
        _write_holder(lock_path, args.mode)
        _clear_skip(lock_path, args.mode)
        state = load_state(args.state_file)
        fixed_markers = (_fixed_pending(args.state_file, hk_today()).get(args.mode, [])
                         if args.mode in {"postrace", "watch"} else [])
        meeting = _meeting_from_url(args.meeting_url) if args.meeting_url else None
        if args.mode in {"postrace", "weekly", "startup"}:
            _mark_forward_dirty(args.state_file)
        _PIPELINE_LOCK_FD = lock.fileno()
        try:
            if args.mode == "watch":
                code = run_watch(state, args.state_file, meeting=meeting)
            elif args.mode == "prerace":
                code = run_prerace(
                    state, args.state_file, meeting=meeting, force=args.force
                )
            elif args.mode == "lineup":
                code = run_lineup(
                    state, args.state_file, meeting=meeting, force=args.force
                )
            elif args.mode == "intraday":
                code = run_intraday(state, args.state_file, meeting=meeting)
            elif args.mode == "recovery":
                failed_catchup = _catch_up_fixed(state, args.state_file)
                catchup_publication_id = _CONTROL_OUTCOME.get("publication_run_id")
                _CONTROL_OUTCOME.clear()
                code = run_recovery(state, args.state_file)
                recovery_publication_id = _CONTROL_OUTCOME.get("publication_run_id") or catchup_publication_id
                if failed_catchup and code == EXIT_OK:
                    # 唔可以報 dormant：可靠度會當之前撞鎖已經補返。
                    set_control_outcome("partial", reason="fixed_catchup_failed", modes=failed_catchup)
                if code == EXIT_OK and state.get("weekly_forward_pending") and not state.get("weekly_review_ready"):
                    code = run_weekly(state, args.state_file, args.candidate_gate)
                if recovery_publication_id:
                    _CONTROL_OUTCOME.setdefault("publication_run_id", recovery_publication_id)
            elif args.mode == "postrace":
                code = run_postrace(state, args.state_file)
            elif args.mode == "startup":
                code = run_startup(state, args.state_file)
            elif args.mode == "monthly":
                code = run_monthly_review_reminder(state, args.state_file)
            else:
                code = run_weekly(state, args.state_file, args.candidate_gate)
            if code == EXIT_OK and fixed_markers:
                _clear_fixed_pending(fixed_markers)
        except Exception as exc:  # noqa: BLE001
            log(f"HKJC {args.mode} failed: {type(exc).__name__}: {exc}")
            notify(f"❌ HKJC {args.mode} automation failed：{type(exc).__name__}: {exc}")
            set_control_outcome("failed", reason=f"{type(exc).__name__}: {exc}")
            code = EXIT_FAILED
        finally:
            # flock 本身會喺 process 死嗰陣自動放，所以呢度唔使處理殘留鎖；
            # 要清嘅係 holder 記錄，唔然下一個等緊嘅人會讀到過咗期嘅資料。
            if args.mode in {"postrace", "weekly", "startup"}:
                _mark_forward_dirty(args.state_file)
            _clear_holder(lock_path)
            _PIPELINE_LOCK_FD = None
            _LOCK_TIMING["held_seconds"] = round(time.monotonic() - acquired_at, 1)
    # 冇嘢要補嘅 recovery 一日約 40 轉，每轉都揸住主鎖重讀成個語料，會擋住排位班；
    # 有真補跑、postrace 同 weekly 照樣即刻計。
    idle_recovery = (args.mode == "recovery" and _CONTROL_OUTCOME.get("status") == "dormant"
                     and not state.get("weekly_forward_pending")
                     and _forward_refresh_recent(args.state_file))
    if args.mode in {"postrace", "recovery", "weekly"} and code == EXIT_OK and not idle_recovery:
        try:
            run_l200c_forward(args.state_file)
        except Exception as exc:
            log(f"L200C forward failed (non-blocking): {type(exc).__name__}: {exc}")
            _mark_forward_dirty(args.state_file)
    if ((args.mode == "weekly" and code == EXIT_OK)
            or (args.mode == "recovery" and code == EXIT_OK and state.get("weekly_forward_pending"))):
        try:
            code = run_weekly_forward(args.state_file)
        except Exception as exc:  # noqa: BLE001
            log(f"HKJC weekly-forward failed: {type(exc).__name__}: {exc}")
            notify(f"❌ HKJC weekly-forward automation failed：{type(exc).__name__}: {exc}")
            set_control_outcome("failed", reason=f"{type(exc).__name__}: {exc}")
            code = EXIT_FAILED
    return emit_control_outcome(args, code)


if __name__ == "__main__":
    raise SystemExit(main())
