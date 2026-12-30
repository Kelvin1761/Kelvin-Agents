#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack, contextmanager, suppress
from functools import wraps
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(PROJECT_ROOT / ".agents/skills"))
from shared_wong_choi.hkjc_prediction_deployments import record_deployment  # noqa: E402
from shared_wong_choi.dashboard_publish_lock import inherited_fds, publication_lock  # noqa: E402

DEPLOY_SCRIPT = PROJECT_ROOT / "deploy.sh"
DASHBOARD_ROOT = PROJECT_ROOT / "Horse_Racing_Dashboard"
DASHBOARD_FETCH_LIVE = DASHBOARD_ROOT / "scripts" / "fetch_live_snapshot.py"
DASHBOARD_GENERATOR = DASHBOARD_ROOT / "generate_static.py"
DASHBOARD_LIVE_URL = "https://wongchoi-dashboard.pages.dev/dashboard-data.json"
DISABLE_ENV = "WC_DISABLE_POST_SUCCESS_DEPLOY"
BATCH_MODE_ENV = "WC_POST_SUCCESS_DEPLOY_MODE"
TIMEOUT_ENV = "WC_POST_SUCCESS_DEPLOY_TIMEOUT_SEC"
DEFAULT_TIMEOUT_SEC = 1800
QUEUE_PATH = PROJECT_ROOT / "_temporary_files" / "post_success_deploy_queue.json"
GROUP_EXIT_GRACE_SEC = 10  # 每個訊號後等子孫退出嘅時間


@dataclass(frozen=True)
class DeployResult:
    ok: bool
    detail: str = ""
    error_class: str = "other"

    def __bool__(self) -> bool:
        return self.ok


def _redact_output(text: str) -> str:
    text = re.sub(r"(?i)(bearer\s+|CLOUDFLARE_API_TOKEN\s*=\s*)[^\s\"']+", r"\1[REDACTED]", text)
    return re.sub(r"(?<![A-Za-z0-9_])[A-Za-z0-9_+/=-]{32,}(?![A-Za-z0-9_])", "[REDACTED]", text)


def run_post_success_cloudflare_deploy(**kwargs) -> bool:
    """Compatibility wrapper for callers expecting a bool."""
    return bool(run_post_success_cloudflare_deploy_result(**kwargs))


def run_post_success_cloudflare_deploy_result(
    *,
    source: str,
    target_dir: Path | None = None,
    skip: bool = False,
    batch: bool = False,
    flush_batch: bool = False,
    allow_failure: bool = True,
    allow_hkjc_replacement: bool = False,
) -> DeployResult:
    if skip:
        print(f"⏭️ Cloudflare deploy skipped for {source} (--skip-cloudflare-deploy)")
        return DeployResult(False, "skipped")

    if _env_truthy(DISABLE_ENV):
        print(f"⏭️ Cloudflare deploy skipped for {source} ({DISABLE_ENV}=1)")
        return DeployResult(False, "disabled")

    if batch or _deploy_mode() == "batch":
        queue_post_success_deploy(source=source, target_dir=target_dir)
        if flush_batch:
            return _flush_result(source=f"{source} batch flush", allow_failure=allow_failure)
        print(f"📦 Cloudflare deploy queued for {source}; flush later with cloudflare_deploy_hook.py --flush-batch")
        return DeployResult(False, "queued")

    return _run_deploy(
        source=source,
        target_dir=target_dir,
        allow_failure=allow_failure,
        clear_queue_on_success=True,
        allow_hkjc_replacement=allow_hkjc_replacement,
    )


def _env_truthy(name: str) -> bool:
    value = str(os.environ.get(name, "")).strip().lower()
    return value in {"1", "true", "yes", "on"}


def _deploy_mode() -> str:
    return str(os.environ.get(BATCH_MODE_ENV, "")).strip().lower()


def queue_post_success_deploy(*, source: str, target_dir: Path | None = None) -> None:
    # 入隊只加唔改：同一場再入隊都照加一行，唔去郁舊嗰行。
    entry = {
        "source": source,
        "target_dir": str(target_dir) if target_dir else "",
        "queued_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "queue_id": uuid.uuid4().hex,
    }
    with _queue_locked():
        _write_queue(_read_queue() + [entry])


def flush_post_success_cloudflare_deploy(*, source: str = "batch", allow_failure: bool = True) -> bool:
    return bool(_flush_result(source=source, allow_failure=allow_failure))


def _flush_result(*, source: str, allow_failure: bool) -> DeployResult:
    with _queue_locked():
        queue = _read_queue()
    if not queue:
        print("📦 Cloudflare deploy queue empty; nothing to flush")
        return DeployResult(False, "queue empty")
    print(f"📦 Flushing Cloudflare deploy queue ({len(queue)} queued item(s))")
    return _run_deploy(source=source, target_dir=None, allow_failure=allow_failure, clear_queue_on_success=True)


@contextmanager
def _timed_stage(name: str):
    started = time.monotonic()
    result = {"status": "ok"}
    try:
        yield result
    except BaseException:
        result["status"] = "failed"
        raise
    finally:
        try:
            print(json.dumps({"stage": name, "elapsed_s": round(time.monotonic() - started, 3), **result}))
        except Exception as exc:
            try:
                print(f"Warning: deploy timing could not be recorded: {type(exc).__name__}", file=sys.stderr)
            except Exception:
                pass


def _timed_publication(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with ExitStack() as stack:
            with _timed_stage("publication_lock_wait"):
                stack.enter_context(publication_lock())
            return function(*args, **kwargs)
    return wrapped


@_timed_publication
def _run_deploy(
    *,
    source: str,
    target_dir: Path | None,
    allow_failure: bool,
    clear_queue_on_success: bool,
    allow_hkjc_replacement: bool = False,
) -> DeployResult:
    if not DEPLOY_SCRIPT.exists():
        message = f"⚠️ Cloudflare deploy hook missing: {DEPLOY_SCRIPT}"
        if allow_failure:
            print(message)
            return DeployResult(False, message)
        raise FileNotFoundError(message)

    timeout_sec = _deploy_timeout_seconds()
    # 開始發佈嗰刻讀到嘅隊列；成功之後只清走呢一段。
    started_queue: list[dict[str, str]] = []
    if clear_queue_on_success:
        with _queue_locked():
            started_queue = _read_queue()
    target_hint = f" [{target_dir}]" if target_dir else ""
    print("=" * 68)
    print(f"☁️ Post-Success Cloudflare Deploy — {source}{target_hint}")
    print("=" * 68)

    deploy_env = os.environ.copy()
    if allow_hkjc_replacement:
        deploy_env["WC_DASHBOARD_HKJC_REPLACEMENT"] = "1"
    with _timed_stage("snapshot_generation") as timing:
        scored_meeting = _is_scored_meeting(target_dir)
        snapshot = _build_target_snapshot(target_dir, scored=scored_meeting)
        if snapshot is None:
            timing["status"] = "failed" if scored_meeting else "skipped"
    if scored_meeting and snapshot is None:
        message = (
            "⚠️ Fresh meeting snapshot could not be built; refusing to "
            "report a successful stale Dashboard deploy"
        )
        if allow_failure:
            print(message)
            return DeployResult(False, message)
        raise RuntimeError(message)
    if snapshot is not None:
        deploy_env["WC_DASHBOARD_BASE_SNAPSHOT"] = str(snapshot)
        print(f"📦 Merged fresh meeting into deploy snapshot: {snapshot}")

    try:
        result = _run_group([str(DEPLOY_SCRIPT)], timeout=timeout_sec, cwd=PROJECT_ROOT, env=deploy_env)
    except subprocess.TimeoutExpired as exc:
        partial = []
        for stream in (exc.stdout, exc.stderr):
            if stream:
                text = stream.decode(errors="replace") if isinstance(stream, bytes) else stream
                text = _redact_output(text)
                print(text)
                partial.append(text)
        message = f"⚠️ Cloudflare deploy timed out after {timeout_sec}s"
        if partial:
            message += ": " + "\n".join(partial)[-2000:]
        if allow_failure:
            print(message)
            return DeployResult(False, message, "timeout")
        raise SystemExit(message)

    output = _redact_output((getattr(result, "stdout", "") or "") + (getattr(result, "stderr", "") or ""))
    if output:
        print(output, end="" if output.endswith("\n") else "\n")
    if result.returncode == 0:
        if allow_hkjc_replacement and snapshot is not None:
            record_deployment(target_dir, None)  # Direct run published mutable meeting files.
        if clear_queue_on_success:
            _drop_published(started_queue)
        print(f"✅ Cloudflare deploy finished for {source}")
        return DeployResult(True, "deployed")

    errors = [line for line in output.splitlines() if "[ERROR]" in line or "Cloudflare 未登入" in line]
    detail = "\n".join(errors)[-2000:]
    message = f"⚠️ Cloudflare deploy failed for {source} (exit {result.returncode})" + (f": {detail}" if detail else "")
    if allow_failure:
        print(message)
        return DeployResult(False, message, "auth" if result.returncode == 77 else "other")
    raise SystemExit(result.returncode)


def _is_scored_meeting(target_dir: Path | None) -> bool:
    if target_dir is None:
        return False
    meeting = Path(target_dir)
    return meeting.is_dir() and any(meeting.glob("Race_*_Auto_Analysis.md"))


def _build_target_snapshot(target_dir: Path | None, *, scored: bool | None = None) -> Path | None:
    """Merge a freshly scored meeting into live before invoking deploy.sh.

    ``deploy.sh`` intentionally preserves the live projection when no scheduler
    snapshot is supplied.  A direct orchestrator run used to pass ``target_dir``
    only as a log hint, so it could report a successful Cloudflare deploy while
    republishing the old card unchanged.  Build the same incremental snapshot
    used by the daily scheduler whenever the target is a scored meeting.
    """
    # One scan decides both snapshot building and the stale-deploy refusal.
    if not (_is_scored_meeting(target_dir) if scored is None else scored):
        return None
    meeting = Path(target_dir)
    if not DASHBOARD_FETCH_LIVE.exists() or not DASHBOARD_GENERATOR.exists():
        print("⚠️ Dashboard snapshot tools missing; deploy will preserve live projection")
        return None

    work = meeting / "Dashboard_Snapshot"
    work.mkdir(parents=True, exist_ok=True)
    live = work / "live-dashboard-data.json"
    merged = work / "post-success-dashboard-data.json"
    try:
        fetch = subprocess.run(
            [sys.executable, str(DASHBOARD_FETCH_LIVE),
             "--url", DASHBOARD_LIVE_URL, "--output", str(live)],
            cwd=PROJECT_ROOT,
            text=True,
            timeout=600,
        )
        if fetch.returncode != 0 or not live.exists():
            print(f"⚠️ Could not fetch live snapshot (exit {fetch.returncode}); preserving live projection")
            return None
        merge = subprocess.run(
            [sys.executable, str(DASHBOARD_GENERATOR),
             "--base-snapshot", str(live),
             "--meeting-dir", str(meeting),
             "--output-json", str(merged),
             "--json-only"],
            cwd=DASHBOARD_ROOT,
            text=True,
            timeout=1800,
        )
        if merge.returncode != 0 or not merged.exists():
            print(f"⚠️ Could not merge meeting snapshot (exit {merge.returncode}); preserving live projection")
            return None
        return merged
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"⚠️ Could not build meeting snapshot ({exc}); preserving live projection")
        return None


def _run_group(command: list[str], *, timeout: int, **kwargs) -> subprocess.CompletedProcess:
    """沿用外層程序組；自己逾時時清理子孫，確認退出後先返回。"""
    proc = subprocess.Popen(command, pass_fds=inherited_fds(), text=True, encoding="utf-8", errors="replace",
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
    try:
        out, err = proc.communicate(timeout=timeout)
        return subprocess.CompletedProcess(command, proc.returncode, out, err)
    except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
        failure = exc
    tracked = {proc.pid}
    def descendants():
        try:
            return _deploy_descendants(tracked)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            # 查唔到完整清單，仍要殺已知程序同回收直屬子程序。
            for pid in reversed(list(tracked)):
                with suppress(OSError):
                    os.kill(pid, signal.SIGKILL)
            try:
                proc.wait(timeout=GROUP_EXIT_GRACE_SEC)
            except subprocess.TimeoutExpired as wait_error:
                raise RuntimeError("直屬發佈程序未退出，未能確認清理") from wait_error
            raise RuntimeError("程序清單查詢失敗，未能確認所有發佈子孫已退出") from error
    for sig in (signal.SIGTERM, signal.SIGKILL):
        deadline = time.monotonic() + GROUP_EXIT_GRACE_SEC
        while time.monotonic() < deadline:
            proc.poll()
            alive = descendants()
            if not alive:
                break
            # 先停子程序，讓父程序有機會收回佢哋。
            for pid in reversed(alive):
                with suppress(ProcessLookupError):
                    os.kill(pid, sig)
            time.sleep(0.2)
        if not descendants():
            break
    else:
        raise RuntimeError(f"deploy.sh 子孫 {proc.pid} SIGKILL 之後仍然未退出；唔當逾時已處理")
    try:
        out, err = proc.communicate(timeout=GROUP_EXIT_GRACE_SEC)
    except subprocess.TimeoutExpired:  # 組外有程序仲揸住輸出管道：唔等，照報逾時
        out, err = "", ""
    if isinstance(failure, KeyboardInterrupt):
        raise failure
    raise subprocess.TimeoutExpired(command, timeout, output=out, stderr=err)


def _deploy_descendants(tracked: set[int]) -> list[int]:
    """用 ps 同時追蹤已知子孫及新子孫；殭屍已退出，唔會再持鎖。"""
    result = subprocess.run(["ps", "-axo", "pid=,ppid=,stat="], capture_output=True,
                            text=True, check=True, timeout=5)
    rows = [line.split(None, 2) for line in result.stdout.splitlines()]
    rows = [(int(pid), int(ppid), state) for pid, ppid, state in rows]
    ordered = list(tracked)
    for parent in ordered:
        for pid, ppid, _ in rows:
            if ppid == parent and pid not in tracked:
                tracked.add(pid)
                ordered.append(pid)
    states = {pid: state for pid, _, state in rows}
    return [pid for pid in ordered if pid in states and not states[pid].startswith("Z")]


@contextmanager
def _queue_locked():
    """隊列讀改寫一律喺呢把短鎖入面做；同發佈鎖分開，入隊唔使等發佈完。"""
    QUEUE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with QUEUE_PATH.with_name(QUEUE_PATH.name + ".lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _read_queue() -> list[dict[str, str]]:
    # 讀唔到或者壞咗就拋錯：當空隊列再寫返落去會靜靜食咗啲要求。
    if not QUEUE_PATH.exists():
        return []
    data = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Cloudflare deploy queue 唔係 list：{QUEUE_PATH}")
    return data


def _write_queue(queue: list[dict[str, str]]) -> None:
    if not queue:
        QUEUE_PATH.unlink(missing_ok=True)
        return
    tmp = QUEUE_PATH.with_name(QUEUE_PATH.name + ".tmp")
    tmp.write_text(json.dumps(queue, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, QUEUE_PATH)


def _drop_published(started: list[dict[str, str]]) -> None:
    """只清走開始發佈嗰刻讀到嘅前段；之後先入隊嘅（包括同一場再入隊）全部保留。"""
    with _queue_locked():
        current = _read_queue()
        if current[:len(started)] != started:
            print("⚠️ 發佈期間隊列前段俾人改過（例如 --clear-batch）；今次唔清隊列，下次 flush 會再發佈",
                  file=sys.stderr)
            return
        _write_queue(current[len(started):])


def _clear_queue() -> None:
    with _queue_locked():
        _write_queue([])


def _deploy_timeout_seconds() -> int:
    raw = str(os.environ.get(TIMEOUT_ENV, "")).strip()
    if not raw:
        return DEFAULT_TIMEOUT_SEC
    try:
        parsed = int(raw)
    except ValueError:
        return DEFAULT_TIMEOUT_SEC
    return max(parsed, 30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Post-success Cloudflare deploy helper")
    parser.add_argument("--flush-batch", action="store_true", help="Deploy once for all queued analysis runs")
    parser.add_argument("--status", action="store_true", help="Show queued deploy items")
    parser.add_argument("--clear-batch", action="store_true", help="Clear queued deploy items without deploying")
    args = parser.parse_args()

    if args.status:
        queue = _read_queue()
        print(json.dumps(queue, ensure_ascii=False, indent=2))
    elif args.clear_batch:
        _clear_queue()
        print("📦 Cloudflare deploy queue cleared")
    elif args.flush_batch:
        flush_post_success_cloudflare_deploy(source="manual batch flush", allow_failure=False)
    else:
        run_post_success_cloudflare_deploy(source="manual")
