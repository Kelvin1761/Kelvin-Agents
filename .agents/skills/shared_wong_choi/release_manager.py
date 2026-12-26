"""Scoped git release automation with immutable status manifests."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from pathlib import PurePosixPath
from typing import Sequence
from urllib.parse import quote
from uuid import uuid4

from .release_policy import ReleasePolicy, activation_plan, classify_release
from .release_events import ReleaseEventStore, effective_status
from .release_automation import release_automation_config


RELEASE_SCHEMA = "wong-choi-release/v1"
DEFAULT_STATE_ROOT = Path(os.environ.get(
    "WONGCHOI_CONTROL_STATE_ROOT", Path.home() / "WongChoiData" / "WongChoiControl"
)) / "releases"


class ReleaseError(RuntimeError):
    """Raised when a scoped release cannot safely continue."""


class StaleReleaseBase(ReleaseError):
    """The release was stopped before any release-side mutation."""


@dataclass(frozen=True)
class GitStatus:
    repo: str
    branch: str
    head: str
    upstream: str | None
    origin_main: str | None
    ahead: int | None
    behind: int | None
    dirty_paths: tuple[str, ...]
    staged_paths: tuple[str, ...]
    pushed: bool
    merged_to_main: bool


def _run(
    repo: Path,
    *args: str,
    check: bool = True,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        list(args),
        cwd=repo,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if check and completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise ReleaseError(f"command failed ({' '.join(args)}): {detail}")
    return completed


PUSH_RETRY_SECONDS = (30, 60, 120, 240)      # 斷網嗰陣等一等再推，唔使成個檢查重跑（I360）
_NETWORK_ERROR = re.compile(r"could not resolve|failed to connect|couldn't connect|timed out|connection (?:reset|refused|closed)"
                            r"|network is (?:down|unreachable)|unexpected disconnect|early eof|returned error: 5\d\d", re.I)


def push(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """`git push`，只喺網絡錯誤先重試同一句；被拒（main 郁咗、冇權限）即刻返。"""
    for delay in (*PUSH_RETRY_SECONDS, None):
        try:
            done = _run(repo, "git", "push", *args, check=False, timeout=300)
        except subprocess.TimeoutExpired:
            done = subprocess.CompletedProcess(["git", "push", *args], 124, "", "push timed out")
        if done.returncode == 0 or delay is None or not _NETWORK_ERROR.search(done.stderr or ""):
            return done
        print(f"⏳ 推送斷網，{delay} 秒後再試：{(done.stderr or '').strip()[-160:]}", file=sys.stderr, flush=True)
        time.sleep(delay)


def _git(repo: Path, *args: str, check: bool = True) -> str:
    return _run(repo, "git", *args, check=check).stdout.strip()


def _nul_paths(value: str) -> tuple[str, ...]:
    return tuple(item for item in value.split("\0") if item)


def changed_paths(repo: Path) -> tuple[str, ...]:
    tracked = _nul_paths(_git(repo, "diff", "--name-only", "-z", "HEAD"))
    untracked = _nul_paths(
        _git(repo, "ls-files", "--others", "--exclude-standard", "-z")
    )
    return tuple(dict.fromkeys((*tracked, *untracked)))


def staged_paths(repo: Path) -> tuple[str, ...]:
    return _nul_paths(_git(repo, "diff", "--cached", "--name-only", "-z"))


def git_status(repo: Path) -> GitStatus:
    repo = repo.resolve()
    branch = _git(repo, "branch", "--show-current")
    head = _git(repo, "rev-parse", "HEAD")
    upstream_result = _run(
        repo,
        "git",
        "rev-parse",
        "--abbrev-ref",
        "--symbolic-full-name",
        "@{upstream}",
        check=False,
    )
    upstream = upstream_result.stdout.strip() if upstream_result.returncode == 0 else None
    origin_result = _run(repo, "git", "rev-parse", "origin/main", check=False)
    origin_main = origin_result.stdout.strip() if origin_result.returncode == 0 else None
    ahead = behind = None
    if upstream:
        counts = _git(repo, "rev-list", "--left-right", "--count", f"{upstream}...HEAD")
        behind, ahead = (int(item) for item in counts.split())
    remote_contains = _git(repo, "branch", "-r", "--contains", head, check=False)
    pushed = bool(remote_contains.strip())
    merged = False
    if origin_main:
        merged = (
            _run(
                repo,
                "git",
                "merge-base",
                "--is-ancestor",
                head,
                "origin/main",
                check=False,
            ).returncode
            == 0
        )
    return GitStatus(
        repo=str(repo),
        branch=branch,
        head=head,
        upstream=upstream,
        origin_main=origin_main,
        ahead=ahead,
        behind=behind,
        dirty_paths=changed_paths(repo),
        staged_paths=staged_paths(repo),
        pushed=pushed,
        merged_to_main=merged,
    )


def _scope_paths(repo: Path, requested: Sequence[str]) -> tuple[str, ...]:
    available = changed_paths(repo)
    selected: list[str] = []
    for raw in requested:
        candidate = PurePosixPath(raw.replace("\\", "/").strip())
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ReleaseError(f"invalid scoped path: {raw!r}")
        clean = candidate.as_posix()
        if clean.startswith("./"):
            clean = clean[2:]
        if not clean or clean == ".":
            raise ReleaseError(f"invalid scoped path: {raw!r}")
        matches = [
            path for path in available if path == clean or path.startswith(clean.rstrip("/") + "/")
        ]
        if not matches:
            raise ReleaseError(f"scoped path has no changes: {raw}")
        selected.extend(matches)
    return tuple(dict.fromkeys(selected))


def _write_manifest(state_root: Path, payload: dict) -> Path:
    state_root.mkdir(parents=True, exist_ok=True)
    path = state_root / (quote(payload["release_id"], safe="._-") + ".json")
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
        if existing == payload:
            return path
        raise ReleaseError(f"release manifest conflict: {path}")
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    try:
        os.link(temporary, path)
    except FileExistsError as exc:
        raise ReleaseError(f"release manifest already exists: {path}") from exc
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _supersede_ancestor_releases(
    repo: Path,
    state_root: Path,
    *,
    release_id: str,
    branch: str,
    commit: str,
) -> list[str]:
    """Append status events for older pending candidates on the same history."""
    events = ReleaseEventStore(state_root.parent / "release-events")
    superseded: list[str] = []
    for path in sorted(state_root.glob("*.json")) if state_root.exists() else ():
        try:
            prior = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        prior_id = str(prior.get("release_id") or "")
        prior_commit = str(prior.get("commit") or "")
        if (
            prior.get("schema_version") != RELEASE_SCHEMA
            or prior_id == release_id
            or prior.get("branch") != branch
            or effective_status(prior, events.list(prior_id))["status"] != "pushed"
            or not prior_commit
        ):
            continue
        ancestor = _run(
            repo,
            "git",
            "merge-base",
            "--is-ancestor",
            prior_commit,
            commit,
            check=False,
        )
        if ancestor.returncode != 0:
            continue
        events.append(
            release_id=prior_id,
            commit=prior_commit,
            event_type="release_superseded",
            actor="central-release-manager",
            detail={"superseded_by_release_id": release_id, "superseded_by_commit": commit},
        )
        superseded.append(prior_id)
    return superseded


def _notify(repo: Path, message: str, *, dry_run: bool) -> dict:
    script = repo / ".agents/skills/shared_racing/scripts/racing_telegram.py"
    if not script.is_file():
        return {"ok": False, "status": "telegram_script_missing"}
    try:
        completed = _run(
            repo,
            sys.executable,
            str(script),
            "--message",
            message,
            "--json",
            "--sender", "release_manager",      # 發佈通知唔入自動維修隊（標題有「錯誤」都唔係故障）
            *(["--dry-run"] if dry_run else []),
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "status": "telegram_failed", "error": str(exc)}
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {
            "ok": False,
            "status": "telegram_invalid_response",
            "exit_code": completed.returncode,
        }


def _release_message(payload: dict) -> str:
    icon = "✅" if payload["status"] == "merged" else "🟡" if payload["status"] == "pushed" else "❌"
    lines = [
        f"{icon} 中央旺財 Release {payload['release_id']}",
        f"風險：{payload['policy']['risk']} · gate：{payload['policy']['check']}",
        f"commit：{payload['commit'][:12]} · branch：{payload['branch']}",
        f"狀態：{payload['status']} · deploy：{payload['activation']}",
        f"改動：{payload.get('message') or '未提供'}",
        "預期結果（非已量度改善）：\n" + "\n".join(payload.get("expected_results") or [
            "Expected impact was not supplied; no measured improvement is claimed."
        ]),
    ]
    if payload["status"] == "pushed":
        lines.append(
            "需要人手批准先merge／activate。\n"
            "覆 /approve 批准，或 /notapprove 拒絕；淨得一個等緊就唔使打 SHA。"
        )
    return "\n".join(lines)


def prepare_release(
    repo: Path,
    *,
    paths: Sequence[str],
    message: str,
    state_root: Path = DEFAULT_STATE_ROOT,
    dry_run: bool = False,
    notify: bool = True,
    allow_unrelated: bool = False,
    activation_base: str | None = None,
    expected_results: Sequence[str] = (),
    auto_approve: bool = True,
    _gate_receipts: list | None = None,
) -> dict:
    """`auto_approve=False` is only for the delegated replay, which already holds the
    approval lock and approves the replayed commit itself (release_automation)."""
    repo = repo.resolve()
    selected = _scope_paths(repo, paths)
    unrelated = sorted(set(changed_paths(repo)).difference(selected))
    pre_staged = staged_paths(repo)
    if pre_staged and not set(pre_staged).issubset(selected):
        raise ReleaseError(f"staged paths outside release scope: {pre_staged}")
    if unrelated and not allow_unrelated:
        raise ReleaseError(
            "working tree has unrelated changes; use an isolated worktree or explicitly "
            f"allow them: {unrelated}"
        )

    fetched = _run(repo, "git", "fetch", "origin", check=False, timeout=300)
    if fetched.returncode != 0:
        raise ReleaseError("cannot refresh origin before preparing release")
    rollback_target = _git(repo, "rev-parse", "origin/main")
    head = _git(repo, "rev-parse", "HEAD")
    if (
        _run(
            repo,
            "git",
            "merge-base",
            "--is-ancestor",
            rollback_target,
            head,
            check=False,
        ).returncode
        != 0
    ):
        raise StaleReleaseBase("release branch does not descend from fresh origin/main")
    stacked = _nul_paths(
        _git(repo, "diff", "--name-only", "-z", f"{rollback_target}...HEAD")
    )
    release_scope = tuple(dict.fromkeys((*stacked, *selected)))
    policy = classify_release(release_scope)
    automation = release_automation_config(repo)
    automatic = automation["enabled"] and policy.risk.value != "docs_tests"
    if automatic:
        policy = replace(policy, auto_merge=True, auto_activate=True)
    activation_target = _git(repo, "rev-parse", activation_base or rollback_target)
    if (
        _run(
            repo,
            "git",
            "merge-base",
            "--is-ancestor",
            activation_target,
            head,
            check=False,
        ).returncode
        != 0
    ):
        raise ReleaseError("activation base is not an ancestor of the release branch")
    activation_stacked = _nul_paths(
        _git(repo, "diff", "--name-only", "-z", f"{activation_target}...HEAD")
    )
    activation_scope = tuple(dict.fromkeys((*activation_stacked, *selected)))
    plan = {
        "schema_version": RELEASE_SCHEMA,
        "status": "dry_run",
        "scope": list(release_scope),
        "selected_scope": list(selected),
        "activation_base": activation_target,
        "activation_scope": list(activation_scope),
        "unrelated_dirty": unrelated,
        "message": message,
        "expected_results": [value.strip() for value in expected_results if value.strip()],
        "approval_mode": "automatic" if automation["enabled"] else "telegram",
        "authorization": automation.get("authorization"),
        "policy": {
            "risk": policy.risk.value,
            "check": policy.check,
            "auto_push": policy.auto_push,
            "auto_merge": policy.auto_merge,
            "auto_activate": policy.auto_activate,
            "reasons": list(policy.reasons),
        },
        "activation_plan": activation_plan(activation_scope),
    }
    if dry_run:
        return plan

    branch = _git(repo, "branch", "--show-current")
    if branch and branch != "main":
        # A remote `codex` ref blocks every `codex/...` branch, but Git's
        # push --dry-run misses that conflict. Detect it before an expensive gate.
        remote = _run(repo, "git", "ls-remote", "--heads", "origin", check=False, timeout=300)
        if remote.returncode != 0:
            raise ReleaseError("cannot verify remote branch namespace before gate")
        names = [line.split("\t", 1)[1].removeprefix("refs/heads/")
                 for line in remote.stdout.splitlines() if "\t" in line]
        conflicts = [name for name in names
                     if branch.startswith(name + "/") or name.startswith(branch + "/")]
        if conflicts:
            raise ReleaseError(f"remote branch namespace conflict: {branch} vs {conflicts}; "
                               "rename this worktree branch before running the gate")
        # 同名遠端分支已經有 commit，而而家個 HEAD 唔係由佢落嚟（典型：收工時 `git push -u` 保存過，
        # 之後 `reset --soft origin/main` 再交 ./保存.sh）。publish 嗰步只做普通 push，冇 force，
        # 所以會喺 ~14 分鐘 gate 之後先 non-fast-forward 失敗（2026-11-13 中咗三次）。
        # 喺 gate 之前轉去一個新分支名：唔郁遠端、唔郁舊本地分支，成個 release 照常行。
        if branch in names and _run(repo, "git", "merge-base", "--is-ancestor",
                                    f"origin/{branch}", head, check=False).returncode != 0:
            renamed = f"{branch}-release-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            _git(repo, "checkout", "-b", renamed)
            print(f"ℹ️ origin/{branch} 同而家歷史分叉（之前 push 過嘅工作分支）—— 改用新分支 {renamed} 發佈",
                  file=sys.stderr)
            branch = renamed

    from .release_candidate import freeze_candidate, publish_candidate, supported
    from .release_gate import run_gate
    candidate = None
    gate_receipt = None
    single_gate = (automatic and automation.get("single_clean_gate", False)
                   and supported(repo))
    if single_gate:
        candidate, gate_receipt = freeze_candidate(repo, head, selected, message)
        checked = gate_receipt
        if _gate_receipts is not None:
            _gate_receipts.append(gate_receipt)
    else:
        checked = run_gate(repo, policy.check, attest=False)

    branch = _git(repo, "branch", "--show-current")
    if not branch or branch == "main":
        # 用連字號，唔用斜線。git ref 唔可以同時存在 `refs/heads/codex` 同
        # `refs/heads/codex/release-…` —— 2026-09-04 呢個 repo 就係咁：
        # 一個已完全 merge 入 main 嘅 `codex` 分支封住咗成個 `codex/` 命名空間，
        # 本地報 "fatal: 'refs/heads/codex' exists"，remote 報
        # "remote rejected (directory file conflict)"。而 `git push --dry-run`
        # **捉唔到** remote 邊 —— D/F 檢查喺 receive 嗰刻才做，所以 dry-run 報
        # "[new branch]" 然後真 push 失敗。
        #
        # 呢個 repo 其餘 25 個分支全部用 `codex-…` 連字號，所以斜線本身就係
        # 唯一嘅例外。改用連字號之後，任何一個叫 `codex` 嘅分支都封唔到我哋。
        branch = "codex-release-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        _git(repo, "checkout", "-b", branch)

    if candidate:
        publish_candidate(repo, candidate, head, selected)
    else:
        _git(repo, "add", "--", *selected)
        staged = staged_paths(repo)
        if set(staged) != set(selected):
            raise ReleaseError(f"staged scope mismatch: expected {selected}, got {staged}")
        diff_check = _run(repo, "git", "diff", "--cached", "--check", check=False)
        if diff_check.returncode != 0:
            raise ReleaseError(f"staged diff check failed: {diff_check.stdout.strip()}")
        _git(repo, "commit", "-m", message)
    commit = _git(repo, "rev-parse", "HEAD")
    pushed = push(repo, "-u", "origin", branch)
    push_ok = pushed.returncode == 0

    merged = False
    if push_ok and policy.auto_merge and not automatic:
        diff_paths = _nul_paths(
            _git(repo, "diff", "--name-only", "-z", "origin/main...HEAD")
        )
        history_policy: ReleasePolicy = classify_release(diff_paths)
        if history_policy.auto_merge:
            merged = (
                push(repo, "origin", "HEAD:main").returncode
                == 0
            )

    created_at = datetime.now(timezone.utc).isoformat()
    release_id = f"wc-release:{commit[:12]}:{created_at.replace(':', '').replace('+', '_')}"
    payload = {
        **plan,
        "release_id": release_id,
        "created_at": created_at,
        "status": "merged" if merged else "pushed" if push_ok else "push_failed",
        "branch": branch,
        "commit": commit,
        "rollback_target": rollback_target,
        "check_exit_code": 0,
        "gate": {"commit": checked.commit, "check": checked.check,
                 "elapsed_seconds": checked.elapsed_seconds, "log": checked.log,
                 "environment_hash": checked.environment,
                 "single_clean_gate": single_gate},
        "push_exit_code": pushed.returncode,
        "activation": "not_started",
    }
    telegram = _notify(repo, _release_message(payload), dry_run=False) if notify and not automatic else {
        "ok": True,
        "status": "skipped",
    }
    payload["telegram"] = telegram
    manifest = _write_manifest(state_root.expanduser().resolve(), payload)
    payload["manifest"] = str(manifest)
    payload["superseded_releases"] = _supersede_ancestor_releases(
        repo,
        state_root.expanduser().resolve(),
        release_id=release_id,
        branch=branch,
        commit=commit,
    )
    if push_ok and automatic and auto_approve:
        from .release_automation import auto_approve_release

        result = auto_approve_release(
            repo, state_root.expanduser().resolve().parent, selector=commit, notify=notify,
            gate_receipt=gate_receipt,
        )
        if result.get("commit", commit) != commit:
            from .release_approval import _load_release

            actual_path, actual_manifest = _load_release(
                state_root.expanduser().resolve(), result["commit"]
            )
            # Replay creates a new immutable release. Its metadata and gate
            # proof must accompany the returned SHA, not the superseded one.
            payload.update(actual_manifest)
            payload["manifest"] = str(actual_path)
        payload.update(result)
    return payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status")
    status.add_argument("--json", action="store_true")
    release = sub.add_parser("release")
    release.add_argument("--path", action="append", required=True)
    release.add_argument("--message", required=True)
    release.add_argument("--expected-result", action="append", default=[])
    release.add_argument("--state-root", type=Path, default=DEFAULT_STATE_ROOT)
    release.add_argument("--dry-run", action="store_true")
    release.add_argument("--no-notify", action="store_true")
    release.add_argument("--allow-unrelated", action="store_true")
    release.add_argument(
        "--activation-base",
        help="Already-deployed commit used only to derive the production activation delta",
    )
    release.add_argument("--json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "status":
            result = asdict(git_status(args.repo))
        else:
            result = prepare_release(
                args.repo,
                paths=args.path,
                message=args.message,
                state_root=args.state_root,
                dry_run=args.dry_run,
                notify=not args.no_notify,
                allow_unrelated=args.allow_unrelated,
                activation_base=args.activation_base,
                expected_results=args.expected_result,
            )
    except ReleaseError as exc:
        result = {"status": "blocked", "error": str(exc)}
        if isinstance(exc, StaleReleaseBase):
            result["error_code"] = "stale_release_base"
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") not in {"blocked", "push_failed"} and result.get("automation_status") != "blocked" else 1


if __name__ == "__main__":
    raise SystemExit(main())
