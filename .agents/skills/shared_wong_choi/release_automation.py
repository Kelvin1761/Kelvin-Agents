"""User-delegated release approval, retaining immutable checks and rollback."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from .runtime_launchd import DOMAIN_LABELS, _load_plist


CONFIG_PATH = Path(".agents/skills/central_wong_choi/resources/release_automation.json")


def release_automation_config(repo: Path) -> dict:
    from .release_manager import ReleaseError

    path = repo / CONFIG_PATH
    if not path.exists():
        return {"enabled": False}
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReleaseError(f"invalid release automation configuration: {path}") from exc
    if not isinstance(config, dict) or type(config.get("enabled")) is not bool:
        raise ReleaseError("release automation requires a boolean enabled setting")
    if config["enabled"] and not str(config.get("authorization") or "").strip():
        raise ReleaseError("automatic approval requires recorded user authorization")
    if "single_clean_gate" in config and type(config["single_clean_gate"]) is not bool:
        raise ReleaseError("single_clean_gate requires a boolean setting")
    return config


def production_roots() -> dict[str, Path]:
    """Use explicit environment or consistent installed launchd script paths."""
    roots = {}
    agents = Path.home() / "Library" / "LaunchAgents"
    for domain, labels in DOMAIN_LABELS.items():
        configured = os.environ.get(f"WC_{domain.upper()}_PRODUCTION_ROOT")
        if configured:
            roots[domain] = Path(configured).expanduser().resolve()
            continue
        found = set()
        for label, scripts in labels.items():
            path = agents / f"{label}.plist"
            # Root discovery is separate from runtime health verification.
            # A newly introduced/optional job may not be installed yet.
            if not path.exists():
                continue
            plist, _error = _load_plist(path)
            if plist is None:
                break
            arguments = plist.get("ProgramArguments") or []
            matches = {
                Path(str(argument)[:-len(script)].rstrip("/")).resolve()
                for script in scripts for argument in arguments
                if str(argument).endswith("/" + script) and Path(str(argument)).is_absolute()
            }
            if len(matches) != 1:
                break
            found.update(matches)
        else:
            if len(found) == 1:
                roots[domain] = found.pop()
    return roots


# A busy approval lock is queued for, not failed on (plan §4 D). The holder can run a
# full gate plus replays, so the wait must outlast one gate (`_run_gate_in_clean_clone`
# allows 7200 s); otherwise a waiter just recreates the old "retry by hand" failure.
LOCK_WAIT_SECONDS = float(os.environ.get("WC_RELEASE_LOCK_WAIT_SECONDS", "10800"))
LOCK_POLL_SECONDS = 5.0


def _holder_text(record: Path) -> str:
    try:
        holder = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "holder unknown"
    return (f"holder {str(holder.get('commit') or '?')[:12]} "
            f"「{str(holder.get('message') or '').splitlines()[0] if holder.get('message') else ''}」 "
            f"pid {holder.get('pid', '?')} since {holder.get('acquired_at', '?')}")


@contextmanager
def _queued_release_lock(state_root: Path, *, manifest: dict):
    """Exclusive approval lock that waits (bounded) instead of failing at once.

    Yields the seconds spent waiting. Raises ReleaseError on timeout, naming the holder and
    the exact resume command. The holder record is advisory: flock is released when its
    process dies, so a left-over record never blocks anyone.
    """
    from .release_manager import ReleaseError

    path = state_root / "auto-release.lock"
    record = state_root / "auto-release.lock.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        started = time.monotonic()
        announced = False
        next_update = 0.0
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                waited = time.monotonic() - started
                if waited >= LOCK_WAIT_SECONDS:
                    raise ReleaseError(
                        f"another automatic release is running ({_holder_text(record)}); "
                        f"waited {waited / 60:.0f} min; resume with: python3 "
                        f".agents/skills/central_wong_choi/scripts/auto_approve_release.py "
                        f"--commit {manifest['commit']}"
                    ) from None
                if not announced or waited >= next_update:
                    print(f"⏳ approval lock busy — queued {waited:.0f}s ({_holder_text(record)})", file=sys.stderr, flush=True)
                    announced = True
                    next_update = waited + 30
                time.sleep(LOCK_POLL_SECONDS)
        waited = time.monotonic() - started
        token = {"commit": manifest["commit"], "release_id": manifest.get("release_id"),
                 "message": manifest.get("message"), "pid": os.getpid(),
                 "acquired_at": datetime.now(timezone.utc).isoformat()}
        record.write_text(json.dumps(token, ensure_ascii=False), encoding="utf-8")
        try:
            yield waited
        finally:
            try:
                if json.loads(record.read_text(encoding="utf-8")).get("pid") == os.getpid():
                    record.unlink()
            except (OSError, ValueError):
                pass
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


# Delegated approval may replay an expired release onto the new main at most this many
# times in one run (docs/plans/2026-10-21-release-expiry-fast-path.md §4 B).
MAX_REPLAYS = 3
_EXPIRY_MARKERS = ("approval expired", "changed while approval gate was running")


# 換生產版係直接 fast-forward 排程行緊嘅 checkout；長班中途先開嘅子程式會食到新 code（I190）。
# 啟用前等共用 checkout 嘅正式班放鎖；逾時延後，唔可以中途換碼。
SCHEDULE_WAIT_SECONDS = float(os.environ.get("WC_RELEASE_SCHEDULE_WAIT_SECONDS", "3600"))
SCHEDULE_POLL_SECONDS = 20.0
# 網球兩個抓價班各自有鎖，同主排程放喺同一個 log 資料夾
_TENNIS_LOCKS = {"tennis": "tennis_daily_schedule.lock", "tennis_preclose": "tennis_preclose_refresh.lock",
                 "tennis_betfair": "tennis_betfair_tick.lock"}
_FLOCK = "qqihh"  # macOS struct flock：start, len, pid, type, whence


def _data_root(platform: str, root: Path) -> Path | None:
    """同 wongchoi_paths 一樣次序：平台環境變數、平台標記檔，再退返總資料根（SETUP.md 平台標記係可選）。"""
    for name, tail in ((f"{platform}_DATA_ROOT", ""),
                       ("DATA_ROOT", f"Wong Choi Horse Race Analysis/{platform}_Racing")):
        text = os.environ.get(f"WONGCHOI_{name}", "").strip()
        try:
            text = text or (root / f".wongchoi_{name.lower()}").read_text(encoding="utf-8").strip()
        except OSError:     # 冇標記或者讀唔到，同 wongchoi_paths 一樣退返下一層
            pass
        if text:
            return Path(text).expanduser() / tail
    return None


def _schedule_lock(domain: str, root: Path) -> Path | None:
    """嗰個旺財排程自己用緊嘅 run 鎖；搵唔到就 None。"""
    skills = root / ".agents" / "skills"
    if domain == "hkjc":
        return skills / "hkjc_racing/hkjc_daily_auto/state/hkjc_daily_state.lock"
    if domain in ("hkjc_weekly_forward", "hkjc_l200c_forward"):     # 回放計數喺排程鎖外面跑，各自有鎖
        name = domain[5:].replace("_", "-")
        return skills / f"hkjc_racing/hkjc_daily_auto/state/hkjc_daily_state.{name}.lock"
    if domain == "hkjc_live":           # 即場賽果班有自己把鎖，揸住嗰陣會重出 dashboard
        root_dir = _data_root("HK", root)
        return root_dir / "HKJC_Race_Results_Database/_live/.lock" if root_dir else None
    if domain == "nba":
        return skills / "nba/nba_daily_auto/state/nba_daily_schedule.lock"
    if domain in ("nba_bet_return", "nba_bet_return_deploy"):   # 抓價同上板各自有鎖，唔用主排程嗰把
        return skills / f"nba/nba_daily_auto/state/{domain}.lock"
    if domain == "au":
        root_dir = _data_root("AU", root)
        return root_dir / ".au_daily_schedule.lock" if root_dir else None
    if domain in _TENNIS_LOCKS:
        for label in DOMAIN_LABELS["tennis"]:
            path = Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"
            plist, _error = _load_plist(path) if path.exists() else (None, None)
            if plist and any(str(arg).startswith(f"{root}/") for arg in plist.get("ProgramArguments") or []):
                logs = (plist.get("EnvironmentVariables") or {}).get("TENNIS_LOG_DIR")
                if logs:
                    return Path(logs) / _TENNIS_LOCKS[domain]
        return root / "tennis-wong-choi/data/logs" / _TENNIS_LOCKS[domain]
    return None


def _lock_is_held(path: Path) -> bool:
    """有冇人揸住把鎖。只係問系統（F_GETLK），唔會真係攞鎖：試攞一下都會令啱啱開工嘅排程當有人跑緊而跳過一班。

    macOS 嘅 F_GETLK 睇得到 `flock`；淨係開住個檔唔算揸鎖。讀唔到就拋錯，由呼叫嗰邊決定。
    其他系統（雲端測試嘅 Linux）睇唔到，只可以試攞即放；嗰邊冇生產排程，唔會阻到人。
    """
    try:
        with path.open("rb") as handle:
            if sys.platform != "darwin":
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
                fcntl.flock(handle, fcntl.LOCK_UN)
                return False
            query = struct.pack(_FLOCK, 0, 0, 0, fcntl.F_WRLCK, 0)
            return struct.unpack(_FLOCK, fcntl.fcntl(handle, fcntl.F_GETLK, query))[3] != fcntl.F_UNLCK
    except FileNotFoundError:
        return False


def _wait_for_schedules(domains, roots) -> dict:
    """等共用 checkout 嘅所有正式班放鎖（同自動更新用同一張清單）；逾時會返回，由 `_require_idle` 決定延後。"""
    from .release_activation import self_update

    targets = {Path(roots[domain]).expanduser().resolve() for domain in domains}
    locks = {(domain, root): _schedule_lock(domain, root)
             for root in targets for domain in self_update.DOMAINS}
    started = time.monotonic()
    next_update = 0.0
    while True:
        busy = [domain for (domain, _root), path in locks.items() if path and _lock_is_held(path)]
        waited = time.monotonic() - started
        if not busy or not waited < SCHEDULE_WAIT_SECONDS:
            return {"waited_seconds": round(waited, 1), "still_running": busy,
                    "unknown_locks": [domain for (domain, _root), path in locks.items() if path is None]}
        if waited >= next_update:       # 定時出聲：看門狗見冇輸出冇 CPU 會當死咗
            print(f"⏳ 已等 {waited:.0f} 秒：{', '.join(busy)} 排程跑完先換生產版（最多 {SCHEDULE_WAIT_SECONDS / 60:.0f} 分鐘）",
                  file=sys.stderr, flush=True)
            next_update = waited + 60
        time.sleep(min(SCHEDULE_POLL_SECONDS, SCHEDULE_WAIT_SECONDS - waited))


def _require_idle(domains, roots) -> dict:
    from .release_manager import ReleaseError

    missing = {"au", "hkjc", "nba", "tennis"} - roots.keys() if domains else set()
    if missing:
        raise ReleaseError(f"activation deferred: unknown production roots: {sorted(missing)}")
    result = _wait_for_schedules(domains, roots)
    unknown = result["still_running"] + result["unknown_locks"]
    if unknown:
        raise ReleaseError("activation deferred: schedules still running or locks unknown: " + ", ".join(unknown))
    return result


def _git_out(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True, check=True).stdout


def _replay_conflicts(repo: Path, manifest: dict) -> list[str]:
    """Scoped paths that main also changed since the release was gated.

    Paths marked `merge=union` on origin/main (docs/experiments/INDEX.md) are left to the
    cherry-pick: both sides' added lines are kept, and the replayed commit is gated again.
    """
    scope = set(manifest.get("scope") or manifest.get("selected_scope") or [])
    moved = set(filter(None, _git_out(repo, "diff", "--name-only", "-z",
                                      manifest["rollback_target"], "origin/main").split("\0")))
    overlap = sorted(scope & moved)
    if not overlap:
        return []
    attrs = _git_out(repo, "check-attr", "--source", "origin/main", "-z", "merge", "--", *overlap).split("\0")
    union = {attrs[i] for i in range(0, len(attrs) - 2, 3) if attrs[i + 2] == "union"}
    return [path for path in overlap if path not in union]


def _replay_release(repo: Path, state_root: Path, selector: str, *, actor: str,
                    gate_receipts: list | None = None) -> str:
    """Replay one expired release onto origin/main in a throwaway worktree; return the new SHA.

    Uses the existing `refresh_release` (cherry-pick, full prepare gate, push a never-reused
    branch, supersede the old manifest). It runs in its own worktree so the caller's checkout —
    possibly the main checkout — never changes branch.
    """
    from .release_refresh import refresh_release

    with tempfile.TemporaryDirectory(prefix="wc-release-replay-") as raw:
        checkout = Path(raw) / "checkout"
        _git_out(repo, "worktree", "add", "-q", "--detach", str(checkout), "origin/main")
        branch = None
        try:
            for marker in repo.glob(".wongchoi_*root"):
                shutil.copy2(marker, checkout / marker.name)
            refreshed = refresh_release(checkout, state_root, selector=selector, actor=actor,
                                        notify=False, auto_approve=False,
                                        _gate_receipts=gate_receipts)
            branch = refreshed.get("branch")
            return str(refreshed["release"]["commit"])
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(checkout)], cwd=repo,
                           capture_output=True, check=False)
            if branch:
                subprocess.run(["git", "branch", "-D", branch], cwd=repo, capture_output=True, check=False)


def auto_approve_release(
    repo: Path, state_root: Path, *, selector: str, notify: bool = True,
    expected_results: tuple[str, ...] = (),
    gate_receipt=None,
) -> dict:
    """Acquire the gate slot before the approval lock, including for replay.

    Slot queue time precedes and is excluded from the bounded approval-lock wait.
    Nested gates in this process reuse the held slot.
    """
    from .release_activation import activate_release
    from .release_approval import _load_release, approve_release
    from .release_manager import ReleaseError, _notify
    from .release_events import ReleaseEventStore, effective_status
    from .release_gate import full_gate_slot

    config = release_automation_config(repo)
    if not config["enabled"]:
        raise ReleaseError("automatic approval is disabled")
    _path, manifest = _load_release(state_root / "releases", selector)
    effective = effective_status(manifest, ReleaseEventStore(state_root / "release-events").list(manifest["release_id"]))
    if effective["status"] in {"rejected", "superseded"}:
        raise ReleaseError(f"automatic approval cannot reopen a {effective['status']} release")
    actor = "user-delegated:auto-release"
    result = {"commit": manifest["commit"], "status": "blocked", "activation": "not_started"}
    expected = expected_results or manifest.get("expected_results") or [
        "Expected impact was not supplied; no measured improvement is claimed."
    ]
    try:
        with full_gate_slot(), _queued_release_lock(state_root, manifest=manifest) as waited:
            result["lock_waited_seconds"] = round(waited, 1)
            roots = production_roots()
            plan = manifest.get("activation_plan") or {}
            missing = set(plan.get("production_sync_domains") or []).difference(roots)
            if missing or plan.get("manual_required"):
                raise ReleaseError(
                    f"activation preflight blocked: missing roots={sorted(missing)}; "
                    f"installer requirements={plan.get('manual_reasons') or []}"
                )
            if manifest["policy"]["risk"] != "docs_tests":
                _require_idle(plan.get("production_sync_domains") or [], roots)
            if notify:
                _notify(repo, "▶️ 自動發佈，毋須 Telegram 批准\n"
                        f"{manifest.get('message') or manifest['commit'][:12]}\n"
                        "預期結果（未來效果並非保證）：\n" + "\n".join(expected), dry_run=False)
            replayed = []
            while True:
                try:
                    merged = approve_release(repo, state_root, selector=selector, actor=actor,
                                             authorization=config["authorization"], notify=False,
                                             gate_receipt=gate_receipt)
                    break
                except ReleaseError as exc:
                    if not any(marker in str(exc) for marker in _EXPIRY_MARKERS):
                        raise
                    if len(replayed) >= MAX_REPLAYS:
                        raise ReleaseError(f"{exc}; replay limit ({MAX_REPLAYS}) reached") from exc
                    _run_fetch = subprocess.run(["git", "fetch", "-q", "origin"], cwd=repo,
                                                capture_output=True, check=False)
                    if _run_fetch.returncode != 0:
                        raise ReleaseError(f"{exc}; cannot refresh origin to replay") from exc
                    conflicts = _replay_conflicts(repo, manifest)
                    if conflicts:
                        raise ReleaseError(f"{exc}; main also changed {conflicts} — needs a human") from exc
                    replayed.append(selector)
                    replay_receipts = []
                    selector = _replay_release(repo, state_root, selector, actor=actor,
                                               gate_receipts=replay_receipts)
                    gate_receipt = replay_receipts[-1] if replay_receipts else None
                    _path, manifest = _load_release(state_root / "releases", selector)
            result.update(merged)
            if replayed:
                result["replayed_from"] = replayed
            # Docs/tests still have no production activation side effects.
            sync_domains = (manifest.get("activation_plan") or {}).get("production_sync_domains") or []
            if manifest["policy"]["risk"] != "docs_tests" and not sync_domains:
                # 冇同步目標：merge 照做，生產靠排程開工前自動更新追上；冇驗證過，唔可以報已啟用。
                result["activation"] = "awaiting_self_update"
                result["activation_note"] = "已 merge，等自動更新；未經 activation 驗證"
            elif manifest["policy"]["risk"] != "docs_tests":
                try:
                    # 長等已經喺 merge 之前做咗；呢度係補查 merge 期間先開工嘅班，上限一樣。
                    result["schedule_wait"] = _require_idle(
                        manifest.get("activation_plan", {}).get("production_sync_domains") or [], roots)
                except ReleaseError as exc:
                    # 已 merge 就唔好當失敗，亦唔硬換：生產 checkout 未郁，排程空咗自動更新會追上
                    # origin/main；再跑同一句（approve 會當已 merge）就補做 activation 同記錄。
                    result.update(
                        status="merged", activation="deferred", automation_status="deferred",
                        error=f"{exc}; 已 merge、未換生產版。排程空咗自動更新會追上；補記啟用：python3 "
                              ".agents/skills/central_wong_choi/scripts/auto_approve_release.py "
                              f"--commit {manifest['commit']}")
                else:
                    activation = activate_release(
                        repo, state_root, selector=selector, actor=actor,
                        production_roots=roots, notify=False,
                    )
                    result["activation_result"] = activation
                    result["activation"] = "succeeded"
    except (ReleaseError, OSError) as exc:
        effective = effective_status(manifest, ReleaseEventStore(state_root / "release-events").list(manifest["release_id"]))
        result["status"] = effective["status"]
        result["activation"] = effective["activation"]
        result["error"] = str(exc)
        result["automation_status"] = "blocked"
    else:
        result.setdefault("automation_status", "completed")
    if notify:
        done = result["automation_status"] == "completed"
        result["telegram"] = _notify(
            repo,
            ("✅ 已 merge，等自動更新（未啟用驗證）" if result["activation"] == "awaiting_self_update" else
             "✅ 自動發佈完成" if done else
             "⏸ 已 merge，換生產版延後（有班跑緊）" if result["automation_status"] == "deferred" else
             "⚠️ 自動發佈未完成")
            + f"\n{manifest.get('message') or ''}\ncommit：{manifest['commit'][:12]}"
            + f"\nmerge：{result['status']} · activation：{result['activation']}"
            + "\n預期結果（非已量度改善）：\n" + "\n".join(expected)
            + (f"\n原因：{result['error']}" if result.get("error") else ""),
            dry_run=False,
        )
    return result
