"""Exact-commit gates with live stderr, retained logs and in-process receipts."""
from __future__ import annotations

import hashlib
import fcntl
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

GATE_TIMEOUT_SECONDS = 7200
GATE_PROGRESS_SECONDS = 30
GATE_SLOT_DIRECTORY = Path(os.environ.get("WC_TEST_RELEASE_GATE_SLOT_DIRECTORY") or
                           f"/tmp/wc-release-gate-slots-{os.getuid()}")
_held_slot = ContextVar("release_gate_held_slot", default=None)


@dataclass(frozen=True)
class GateReceipt:
    commit: str
    check: str
    environment: str
    finished: float
    elapsed_seconds: float
    log: str

    def reusable(self, repo: Path, commit: str, check: str) -> bool:
        # Never deserialize receipts: resumed releases must run a new full gate.
        try:
            return (bool(self.environment) and self.commit == commit and self.check == check
                    and 0 <= time.monotonic() - self.finished < 900
                    and self.environment == environment_fingerprint(repo))
        except (OSError, ValueError, subprocess.SubprocessError):
            return False


def record_time(control: Path, check: str, commit: str, seconds: float, ok: bool) -> None:
    """每次閘用咗幾耐（每週系統成績表用）；寫唔到唔可以影響發佈。"""
    try:
        with (control / "gate_times.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "check": check,
                                     "commit": commit[:12], "seconds": round(seconds, 1), "ok": ok}) + "\n")
    except OSError:
        pass


def prune_small_logs(directory: Path, now: float | None = None) -> int:
    """測試自己開嘅細 log 會積到幾萬個；兩日以上、細過 4KB 嘅先清，真發佈 log 唔郁。"""
    removed, cutoff = 0, (time.time() if now is None else now) - 2 * 86400
    for path in directory.glob("*.log"):
        try:
            stat = path.stat()
            if stat.st_size < 4096 and stat.st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def environment_fingerprint(repo: Path) -> str:
    """Bind both the gate interpreter and run_tests.sh's optional venv."""
    interpreters = [os.environ.get("PYTHON_BIN", "python3")]
    venv = repo / ".venv/bin/python3"
    if venv.exists() and "PYTHON_BIN" not in os.environ:
        interpreters.append(str(venv))
    probe = (
        "import importlib.metadata as m,json,sys; "
        "print(json.dumps([sys.executable,sys.version,"
        "sorted((d.metadata.get('Name',''),d.version,str(d.locate_file(''))) "
        "for d in m.distributions())],sort_keys=True))"
    )
    details = []
    for interpreter in interpreters:
        result = subprocess.run([interpreter, "-c", probe], cwd=repo, text=True,
                                capture_output=True, timeout=30, check=True)
        details.append(result.stdout)
    # Exclude only shell bookkeeping and private snapshot index state.
    env = {k: v for k, v in os.environ.items()
           if k not in {"PWD", "OLDPWD", "SHLVL", "_", "GIT_INDEX_FILE"}}
    markers = {p.name: p.read_text() for p in repo.glob(".wongchoi_*root")}
    return hashlib.sha256(json.dumps([details, env, markers], sort_keys=True).encode()).hexdigest()


@contextmanager
def full_gate_slot():
    """Share a fixed pool across worktrees and TMPDIRs; the OS releases dead holders."""
    from .release_manager import ReleaseError

    held = _held_slot.get()
    if held is not None:
        yield held
        return
    raw = os.environ.get("WC_RELEASE_GATE_SLOTS", "1")
    try:
        count = int(raw)
        if count < 1 or count > 128:
            raise ValueError(raw)
    except ValueError as exc:
        raise ReleaseError("WC_RELEASE_GATE_SLOTS must be an integer from 1 to 128") from exc
    # Do not unlink slot files: flock protects inodes, not names. All gate callers
    # on this Mac must use the same slot count when changing the configuration.
    directory = GATE_SLOT_DIRECTORY
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    handles = []
    acquired = None
    queued = False
    wait_started = time.monotonic()
    try:
        for index in range(count):
            handles.append((directory / f"slot-{index}.lock").open("a"))
        while acquired is None:
            for handle in handles:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = handle
                    break
                except BlockingIOError:
                    continue
            if acquired is None:
                if not queued:
                    print("⏳ gate slot busy — queued", file=sys.stderr, flush=True)
                    queued = True
                time.sleep(0.25)
        if queued:
            print(f"⏱ gate slot wait: {time.monotonic() - wait_started:.2f}s", file=sys.stderr, flush=True)
        token = _held_slot.set(acquired.fileno())
        try:
            yield acquired.fileno()
        finally:
            _held_slot.reset(token)
    finally:
        if acquired is not None:
            fcntl.flock(acquired.fileno(), fcntl.LOCK_UN)
        for handle in handles:
            handle.close()


def run_gate(repo: Path, check: str, *, commit: str = "working-tree", attest: bool = True) -> GateReceipt:
    """One gate, one log; stdout stays available for the CLI's JSON result."""
    from .release_manager import ReleaseError

    with full_gate_slot() if check == "full" else nullcontext() as slot_fd:
        started, ok = time.monotonic(), False
        try:
            receipt = _run_gate(repo, check, commit=commit, attest=attest, slot_fd=slot_fd)
            ok = True
            return receipt
        finally:                                             # 超時、紅燈、環境變咗都要記做紅燈
            if not os.environ.get("PYTEST_CURRENT_TEST"):    # 測試入面嘅假閘唔算
                control = os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or Path.home() / "WongChoiData/WongChoiControl"
                record_time(Path(control), check, commit, time.monotonic() - started, ok)
                if check == "full":
                    prune_small_logs(Path(tempfile.gettempdir()) / "wc-release-gate-logs")


def _run_gate(repo: Path, check: str, *, commit: str, attest: bool, slot_fd: int | None) -> GateReceipt:
    from .release_manager import ReleaseError

    try:
        before = environment_fingerprint(repo) if attest else ""
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ReleaseError(f"cannot fingerprint gate environment: {exc}") from exc
    directory = Path(tempfile.gettempdir()) / "wc-release-gate-logs"
    directory.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(prefix=f"{commit[:12]}-{check}-", suffix=".log", dir=directory)
    command = ["./檢查.sh"] + (["--quick"] if check == "quick" else [])
    started = time.monotonic()
    print(f"▶ gate {check} · {commit[:12]} · log {raw}", file=sys.stderr, flush=True)
    with os.fdopen(fd, "w", encoding="utf-8") as log:
        process = subprocess.Popen(command, cwd=repo, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, start_new_session=True,
                                   env={**os.environ, "PYTHONUNBUFFERED": "1"},
                                   pass_fds=(slot_fd,) if slot_fd is not None else ())
        def relay():
            for line in process.stdout:
                log.write(line)
                log.flush()
                print(line, end="", file=sys.stderr, flush=True)
        reader = threading.Thread(target=relay, daemon=True)
        reader.start()
        try:
            while True:
                try:
                    code = process.wait(timeout=GATE_PROGRESS_SECONDS)
                    break
                except subprocess.TimeoutExpired:
                    elapsed = time.monotonic() - started
                    print(f"⏱ gate {check} · {commit[:12]} · {elapsed:.0f}s · log {raw}",
                          file=sys.stderr, flush=True)
                    if elapsed >= GATE_TIMEOUT_SECONDS:
                        raise ReleaseError(f"{check} gate timed out; log: {raw}")
        finally:
            # Include descendants: a timed-out pytest must not keep running.
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):  # macOS：成組淨低 zombie 時 killpg 報 EPERM
                pass
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):  # macOS：成組淨低 zombie 時 killpg 報 EPERM
                pass
            reader.join(timeout=5)
        elapsed = time.monotonic() - started
    if code != 0:
        raise ReleaseError(f"{check} gate failed (exit {code}); no files were staged; log: {raw}")
    try:
        after = environment_fingerprint(repo) if attest else ""
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ReleaseError(f"cannot recheck gate environment; log: {raw}") from exc
    if before != after:
        raise ReleaseError(f"gate environment changed during execution; log: {raw}")
    print(f"✅ gate {check} · {commit[:12]} · {elapsed:.1f}s", file=sys.stderr, flush=True)
    return GateReceipt(commit, check, before, time.monotonic(), round(elapsed, 3), raw)
