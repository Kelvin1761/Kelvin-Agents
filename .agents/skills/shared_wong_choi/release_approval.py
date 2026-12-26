"""Revalidate and merge one immutable Wong Choi release after human approval."""

from __future__ import annotations

import fcntl
import json
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .release_events import ReleaseEventStore, effective_status
from .release_manager import ReleaseError, _notify, _run


COMMIT_SELECTOR = re.compile(r"^[0-9a-f]{12,64}$")


@contextmanager
def _decision_lock(state_root: Path):
    """批准（最後核實→push→記 merged）同拒絕共用嘅短鎖；唔包住跑閘，所以拒絕最多等一次 push。"""
    state_root.mkdir(parents=True, exist_ok=True)
    with (state_root / "release-decision.lock").open("a", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _load_release(releases_root: Path, selector: str) -> tuple[Path, dict[str, Any]]:
    if not COMMIT_SELECTOR.fullmatch(selector):
        raise ReleaseError("approval selector must be a 12-64 character lowercase git SHA")
    matches = []
    for path in releases_root.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if str(payload.get("commit") or "").startswith(selector):
            matches.append((path, payload))
    if len(matches) != 1:
        raise ReleaseError(f"approval selector matched {len(matches)} releases")
    return matches[0]


def _remote_sha(repo: Path, ref: str) -> str | None:
    result = _run(repo, "git", "rev-parse", ref, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def _run_gate_in_clean_clone(repo: Path, commit: str, check_name: str):
    from .release_gate import run_gate
    from .release_automation import release_automation_config
    import shutil
    with tempfile.TemporaryDirectory(prefix="wc-release-approval-") as raw:
        clone = Path(raw) / "checkout"
        cloned = _run(
            repo,
            "git",
            "clone",
            "--shared",
            "--no-checkout",
            str(repo),
            str(clone),
            check=False,
            timeout=300,
        )
        if cloned.returncode != 0:
            raise ReleaseError("approval recheck could not create clean checkout")
        checked_out = _run(
            clone, "git", "checkout", "--detach", commit, check=False, timeout=120
        )
        if checked_out.returncode != 0:
            raise ReleaseError("approval commit is not available in clean checkout")
        # clone 嘅 origin/main 係來源嘅**本機** main，可以落後好多日；對返真 origin/main，
        # 閘先知今次實際改咗咩（heavy_test_scope）。對唔到就停，唔可以憑錯嘅範圍跳過測試。
        upstream = _run(repo, "git", "rev-parse", "--verify", "-q", "refs/remotes/origin/main", check=False)
        if upstream.returncode != 0 or _run(clone, "git", "update-ref", "refs/remotes/origin/main",
                                            upstream.stdout.strip(), check=False).returncode != 0:
            raise ReleaseError("clean checkout could not align origin/main")
        for marker in repo.glob(".wongchoi_*root"):
            shutil.copy2(marker, clone / marker.name)
        receipt = run_gate(clone, check_name, commit=commit,
                           attest=release_automation_config(repo).get("single_clean_gate") is True)
        if (_remote_sha(clone, "HEAD") != commit
                or _run(clone, "git", "status", "--porcelain", "--untracked-files=no").stdout.strip()):
            raise ReleaseError("clean gate changed its candidate checkout; refusing receipt")
        return receipt


def approve_release(
    repo: Path,
    state_root: Path,
    *,
    selector: str,
    actor: str,
    notify: bool = True,
    dry_run: bool = False,
    authorization: str | None = None,
    gate_receipt=None,
) -> dict[str, Any]:
    """Approve and fast-forward main; activation remains a separate recorded step."""
    repo = repo.expanduser().resolve()
    state_root = state_root.expanduser().resolve()
    releases_root = state_root / "releases"
    _path, manifest = _load_release(releases_root, selector)
    events = ReleaseEventStore(state_root / "release-events")
    prior = events.list(manifest["release_id"])
    effective = effective_status(manifest, prior)
    if effective["status"] == "merged":
        return {
            "status": "already_merged",
            "release_id": manifest["release_id"],
            "commit": manifest["commit"],
        }
    if effective["status"] in {"rejected", "superseded"}:
        raise ReleaseError(f"release is {effective['status']}")
    if manifest.get("status") != "pushed":
        raise ReleaseError(f"release is not approval-ready: {manifest.get('status')}")
    plan = {
        "status": "dry_run",
        "release_id": manifest["release_id"],
        "commit": manifest["commit"],
        "branch": manifest["branch"],
        "risk": manifest["policy"]["risk"],
        "check": manifest["policy"]["check"],
        "rollback_target": manifest["rollback_target"],
    }
    if dry_run:
        return plan

    fetch = _run(repo, "git", "fetch", "origin", check=False, timeout=300)
    if fetch.returncode != 0:
        raise ReleaseError("cannot refresh origin before approval")
    branch_ref = f"origin/{manifest['branch']}"
    if _remote_sha(repo, branch_ref) != manifest["commit"]:
        raise ReleaseError("remote release branch no longer matches immutable commit")
    if _remote_sha(repo, "origin/main") != manifest["rollback_target"]:
        raise ReleaseError("origin/main changed after release; approval expired")

    from .release_gate import GateReceipt
    reused = (isinstance(gate_receipt, GateReceipt)
              and gate_receipt.reusable(repo, manifest["commit"], manifest["policy"]["check"]))
    # Refresh dynamic data contracts and cheap code checks even on receipt reuse.
    checked = _run_gate_in_clean_clone(repo, manifest["commit"],
                                     "quick" if reused else manifest["policy"]["check"])
    if reused and checked.environment != gate_receipt.environment:
        # Dependencies/markers may change between the reuse probe and quick
        # checkout creation. A quick pass cannot bless that new environment.
        reused = False
        checked = _run_gate_in_clean_clone(repo, manifest["commit"], manifest["policy"]["check"])
    fetch = _run(repo, "git", "fetch", "origin", check=False, timeout=300)
    if fetch.returncode != 0 or _remote_sha(repo, "origin/main") != manifest["rollback_target"]:
        raise ReleaseError("origin/main changed while approval gate was running")

    # 揸住決定鎖先最後核實：拒絕要等呢段做完，核實到 push 之間冇得插入（覆核乙項）。
    with _decision_lock(state_root):
        current = effective_status(manifest, events.list(manifest["release_id"]))
        if current["status"] != "pushed":
            raise ReleaseError(f"release is {current['status']}")

        approval = events.append(
            release_id=manifest["release_id"],
            commit=manifest["commit"],
            event_type="approval_granted",
            actor=actor,
            detail={"selector": selector, "rollback_target": manifest["rollback_target"],
                    "full_gate_reused": reused,
                    "gate_seconds": getattr(checked, "elapsed_seconds", None),
                    "gate_log": getattr(checked, "log", None),
                    **({"authorization": authorization} if authorization else {})},
        )
        pushed = _run(
            repo,
            "git",
            "push",
            "origin",
            f"{manifest['commit']}:main",
            check=False,
            timeout=300,
        )
        if pushed.returncode != 0:
            raise ReleaseError("approved commit could not fast-forward main")
        merged = events.append(
            release_id=manifest["release_id"],
            commit=manifest["commit"],
            event_type="merged",
            actor="central-wong-choi",
            detail={"approval_event": approval["content_hash"]},
        )
    result = {
        "status": "merged",
        "release_id": manifest["release_id"],
        "commit": manifest["commit"],
        "activation": "not_started",
        "full_gate_reused": reused,
        "approval_event": approval["path"],
        "merge_event": merged["path"],
    }
    if notify:
        result["telegram"] = _notify(
            repo,
            "✅ 中央旺財已批准並merge\n"
            f"commit：{manifest['commit'][:12]}\n"
            "activation：未開始（會獨立驗證及記錄）",
            dry_run=False,
        )
    return result


def _already_in_main(repo: Path, commit: str) -> bool:
    """True when the commit is reachable from origin/main.

    A release can reach main without its own approval event — a later release
    branch that already contained it, or a manual merge. Its manifest then sits
    at ``pushed`` for ever, keeps ``release_pending_approval`` lit, and makes a
    bare ``/approve`` ambiguous. Reachability is the ground truth; the missing
    event is a bookkeeping gap, not an undelivered change. Never reject such a
    release: the code is live, so "rejected" would be a false record.
    """
    if not commit:
        return False
    result = _run(
        repo, "git", "merge-base", "--is-ancestor", commit, "origin/main", check=False
    )
    return result.returncode == 0


def pending_releases(
    state_root: Path, repo: Path | None = None
) -> list[dict[str, Any]]:
    """Releases that are pushed and still awaiting a human decision.

    Reads the same immutable manifests plus append-only events that
    ``central_status`` reads, so a bare ``/approve`` can never resolve to a
    release that was already merged, rejected or superseded. With ``repo``
    given, releases already reachable from origin/main are dropped too.
    """
    state_root = state_root.expanduser().resolve()
    releases_root = state_root / "releases"
    events = ReleaseEventStore(state_root / "release-events")
    pending: list[dict[str, Any]] = []
    if not releases_root.exists():
        return pending
    for path in sorted(releases_root.glob("*.json")):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if manifest.get("schema_version") != "wong-choi-release/v1":
            continue
        effective = effective_status(
            manifest, events.list(str(manifest.get("release_id") or ""))
        )
        if effective["status"] != "pushed":
            continue
        if repo is not None and _already_in_main(repo, str(manifest.get("commit") or "")):
            continue
        pending.append(
            {
                "release_id": manifest.get("release_id"),
                "commit": manifest.get("commit"),
                "branch": manifest.get("branch"),
                "created_at": manifest.get("created_at"),
                "risk": (manifest.get("policy") or {}).get("risk"),
            }
        )
    pending.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    return pending


def resolve_pending_selector(
    state_root: Path, selector: str = "", repo: Path | None = None
) -> str:
    """Turn an empty selector into the one pending commit, or refuse.

    An explicit selector is always honoured verbatim. With nothing pending, or
    with more than one pending release, this refuses rather than guessing —
    approving the wrong release is not recoverable by re-sending a command.
    """
    selector = (selector or "").strip().lower()
    if selector:
        if not COMMIT_SELECTOR.fullmatch(selector):
            raise ReleaseError(
                "approval selector must be a 12-64 character lowercase git SHA"
            )
        return selector
    pending = pending_releases(state_root, repo)
    if not pending:
        raise ReleaseError("no release is waiting for approval")
    if len(pending) > 1:
        listed = ", ".join(str(item["commit"])[:12] for item in pending[:8])
        raise ReleaseError(
            f"{len(pending)} releases are waiting; name one explicitly: {listed}"
        )
    return str(pending[0]["commit"])


def reject_release(
    repo: Path,
    state_root: Path,
    *,
    selector: str,
    actor: str,
    reason: str = "",
    notify: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Record an explicit rejection so a release stops showing as pending.

    Rejection is a recorded decision, not a deletion: the immutable manifest,
    the pushed branch and the commit all stay exactly where they are, so the
    same release can be re-examined or superseded later. Nothing is reverted
    here because nothing was merged.
    """
    repo = repo.expanduser().resolve()
    state_root = state_root.expanduser().resolve()
    releases_root = state_root / "releases"
    _path, manifest = _load_release(releases_root, selector)
    events = ReleaseEventStore(state_root / "release-events")
    prior = events.list(manifest["release_id"])
    effective = effective_status(manifest, prior)
    if effective["status"] == "merged":
        raise ReleaseError("release is already merged; rejection would be misleading")
    if effective["status"] == "rejected":
        return {
            "status": "already_rejected",
            "release_id": manifest["release_id"],
            "commit": manifest["commit"],
        }
    if manifest.get("status") != "pushed":
        raise ReleaseError(f"release is not pending: {manifest.get('status')}")
    plan = {
        "status": "dry_run",
        "release_id": manifest["release_id"],
        "commit": manifest["commit"],
        "branch": manifest["branch"],
        "risk": manifest["policy"]["risk"],
    }
    if dry_run:
        return plan
    with _decision_lock(state_root):
        # 等緊鎖期間可能已經批准並 push 咗；揸鎖後重睇，唔好喺已 merge 嘅版本記拒絕。
        current = effective_status(manifest, events.list(manifest["release_id"]))
        if current["status"] == "merged":
            raise ReleaseError("release is already merged; rejection would be misleading")
        if current["status"] == "rejected":
            return {"status": "already_rejected", "release_id": manifest["release_id"],
                    "commit": manifest["commit"]}
        rejection = events.append(
            release_id=manifest["release_id"],
            commit=manifest["commit"],
            event_type="approval_rejected",
            actor=actor,
            detail={"selector": selector, "reason": reason.strip()},
        )
    result = {
        "status": "rejected",
        "release_id": manifest["release_id"],
        "commit": manifest["commit"],
        "branch": manifest["branch"],
        "rejection_event": rejection["path"],
    }
    if notify:
        result["telegram"] = _notify(
            repo,
            "🚫 中央旺財 release 已拒絕\n"
            f"commit：{manifest['commit'][:12]} · branch：{manifest['branch']}\n"
            f"{('原因：' + reason.strip()) if reason.strip() else '未寫原因'}\n"
            "分支同 commit 冇刪，main 冇郁；要重開就再發佈一次。",
            dry_run=False,
        )
    return result
