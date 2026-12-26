"""Verified production-checkout activation for an approved Wong Choi release."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Mapping

from .deployment_verify import verify_deployment
from .release_approval import _load_release
from .release_events import ReleaseEventStore, effective_status
from .release_manager import ReleaseError, _notify, _run

# 更新鎖只有一份定義，同排程開工前自動更新共用。
_spec = importlib.util.spec_from_file_location(
    "wongchoi_self_update", Path(__file__).resolve().parents[2] / "scripts" / "wongchoi_self_update.py")
self_update = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(self_update)


EXPECTED_MUTABLE_PATHS = frozenset(
    {
        ".agents/skills/au_racing/data/sb_archive_meeting_ids.json",
        # scrape_draw_stats.py refreshes this meeting cache during pre-race.
        ".agents/scripts/hkjc_draw_stats.json",
    }
)


def _run_installer(
    repo: Path, *args: str, timeout: float, state_root: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """Stop the owned process group before rollback; keep bounded diagnostics.

    ``state_root`` is exported only as WC_PAUSED_LAUNCHD_ROOT, so installers
    honour this release's ``paused-launchd`` markers without their own
    control-root handling (research cursor etc.) changing.
    """
    env = None
    if state_root is not None:
        env = dict(os.environ, WC_PAUSED_LAUNCHD_ROOT=str(state_root))
    def output(handle) -> str:
        size = handle.seek(0, os.SEEK_END)
        handle.seek(0)
        if size <= 2000:
            raw = handle.read()
        else:
            raw = handle.read(1000) + b"\n...\n"
            handle.seek(-1000, os.SEEK_END)
            raw += handle.read(1000)
        return raw.decode("utf-8", errors="replace")

    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(list(args), cwd=repo, stdout=stdout, stderr=stderr,
                                   start_new_session=True, env=env)
        expired = False
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            expired = True
        finally:
            # Also remove background descendants of an exited installer. Real
            # launchd jobs belong to launchd, not this isolated process group.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        result = subprocess.CompletedProcess(list(args), 124 if expired else process.returncode,
                                             output(stdout), output(stderr))
        if expired:
            # Keep check=False semantics so a timed-out restore is recorded
            # as failed and does not skip the remaining rollback bookkeeping.
            result.stderr = f"installer timed out after {timeout:g} seconds\n" + result.stderr
        return result


def _command_failure(prefix: str, result) -> ReleaseError:
    details = []
    if result.stdout.strip():
        output = result.stdout.strip()
        bounded = output if len(output) <= 2000 else output[:1000] + "…" + output[-1000:]
        details.append("stdout=" + bounded)
    if result.stderr.strip():
        output = result.stderr.strip()
        bounded = output if len(output) <= 2000 else output[:1000] + "…" + output[-1000:]
        details.append("stderr=" + bounded)
    suffix = "; " + "; ".join(details) if details else ""
    return ReleaseError(f"{prefix} (exit {result.returncode}){suffix}")


def _write_recovery_context(root: Path, payload: Mapping[str, Any]) -> None:
    fd = os.open(root / "recovery-context.json",
                 os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())


def _dirty_paths(root: Path) -> list[str]:
    result = _run(root, "git", "status", "--porcelain", "-z",
                  "--untracked-files=all", "--no-renames", check=False)
    if result.returncode != 0:
        raise ReleaseError("production status probe failed; checkout cleanliness unverified")
    values = []
    for entry in result.stdout.split("\0"):
        if not entry:
            continue
        # NUL porcelain contains raw paths. Whitespace is part of identity,
        # and rename detection is disabled to avoid two-entry ambiguity.
        if entry != f"?? {self_update.LOCK_NAME}":      # 自己把更新鎖唔算雜檔
            values.append(entry[3:])
    return sorted(set(values))


def _is_ancestor(root: Path, older: str, newer: str) -> bool:
    return (
        _run(
            root,
            "git",
            "merge-base",
            "--is-ancestor",
            older,
            newer,
            check=False,
        ).returncode
        == 0
    )


def _backup_mutable_paths(root: Path, backup_root: Path) -> dict[str, Path]:
    backups: dict[str, Path] = {}
    for relative in _dirty_paths(root):
        if relative not in EXPECTED_MUTABLE_PATHS:
            continue
        source = root / relative
        if not source.is_file():
            continue
        backup = backup_root / relative
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, backup)
        backups[relative] = backup
    return backups


def _restore_mutable_paths(root: Path, backups: Mapping[str, Path]) -> None:
    """Union runtime state with the checked-out git version; runtime wins conflicts."""
    for relative, backup in backups.items():
        target = root / relative
        merge_script = root / ".agents/skills/au_racing/au_daily_auto/merge_mapping.py"
        if relative.endswith("sb_archive_meeting_ids.json") and merge_script.is_file():
            # merge_mapping.py defines its first argument as the local/runtime
            # copy and makes it win key conflicts.  Merge into the backup, then
            # publish that union back to the tracked production path.
            combined = _run(
                root,
                "/usr/bin/python3",
                str(merge_script),
                str(backup),
                str(target),
                check=False,
            )
            if combined.returncode != 0:
                shutil.copy2(backup, target)
                raise ReleaseError("production mapping union failed")
            shutil.copy2(backup, target)
        else:
            shutil.copy2(backup, target)


@contextmanager
def _checkout_lock(root: Path):
    """換 code 期間揸住更新鎖，攞唔到就報錯。同步同退版各自攞各自放；唔准一個包住另一個，會自己等自己。"""
    with self_update._update_lock(root) as handle:
        if handle is None:
            raise ReleaseError(
                f"production checkout busy: code update lock still held after "
                f"{self_update.UPDATE_WAIT_SECONDS}s: {root}"
            )
        yield


def _with_index_lock(message: str, root: Path) -> str:
    return "; ".join(filter(None, (message, self_update.index_lock_report(root))))


def _sync_checkout(root: Path, commit: str) -> dict[str, Any]:
    root = root.expanduser().resolve()
    if not (root / ".git").exists():
        raise ReleaseError(f"production checkout missing: {root}")
    with _checkout_lock(root):
        return _sync_locked(root, commit)


def _sync_locked(root: Path, commit: str) -> dict[str, Any]:
    fetched = _run(root, "git", "fetch", "origin", check=False, timeout=300)
    if fetched.returncode != 0:
        raise ReleaseError(f"production fetch failed: {root}")
    current = _run(root, "git", "rev-parse", "HEAD").stdout.strip()
    dirty = _dirty_paths(root)
    unexpected = sorted(set(dirty).difference(EXPECTED_MUTABLE_PATHS))
    if unexpected:
        raise ReleaseError(f"production checkout has unrelated dirty paths: {unexpected}")
    if current == commit:
        return {"root": str(root), "before": current, "after": current, "status": "already"}
    if not _is_ancestor(root, current, commit):
        raise ReleaseError(f"production checkout cannot fast-forward: {root}")

    with tempfile.TemporaryDirectory(prefix="wc-production-sync-") as raw:
        backup_root = Path(raw)
        backups = _backup_mutable_paths(root, backup_root)
        for relative in backups:
            restored = _run(
                root, "git", "restore", "--worktree", "--", relative, check=False
            )
            if restored.returncode != 0:
                raise ReleaseError(_with_index_lock(f"cannot preserve runtime state before sync: {relative}", root))
        merged = _run(
            root, "git", "merge", "--ff-only", commit, check=False, timeout=300
        )
        if merged.returncode != 0:
            for relative, backup in backups.items():
                shutil.copy2(backup, root / relative)
            raise ReleaseError(_with_index_lock(f"production fast-forward failed: {root}", root))
        _restore_mutable_paths(root, backups)

    after = _run(root, "git", "rev-parse", "HEAD").stdout.strip()
    if after != commit:
        raise ReleaseError(f"production checkout ended on wrong commit: {root}")
    self_update._forget_deferral(root)
    return {"root": str(root), "before": current, "after": after, "status": "updated"}


def _rollback_checkout(root: Path, commit: str, *, expected_current: str | None = None) -> dict[str, Any]:
    """Reset one dedicated production checkout to its captured pre-activation SHA."""
    root = root.expanduser().resolve()
    if not (root / ".git").exists():
        raise ReleaseError(f"production checkout missing during rollback: {root}")
    # 未換過就唔使攞鎖：同步攞唔到鎖而失敗嗰陣，冇嘢要退，唔好再等一轉兼報退版失敗。
    if _run(root, "git", "rev-parse", "HEAD").stdout.strip() == commit:
        return {
            "root": str(root),
            "before": commit,
            "after": commit,
            "status": "already_rolled_back",
        }
    with _checkout_lock(root):
        return _rollback_locked(root, commit, expected_current=expected_current)


def _rollback_locked(root: Path, commit: str, *, expected_current: str | None) -> dict[str, Any]:
    current = _run(root, "git", "rev-parse", "HEAD").stdout.strip()
    if expected_current is not None and current != expected_current:
        raise ReleaseError("rollback blocked: production HEAD changed after activation")
    if not _is_ancestor(root, commit, current):
        raise ReleaseError(
            f"rollback target is not an ancestor of production HEAD: {root}"
        )
    dirty = _dirty_paths(root)
    unexpected = sorted(set(dirty).difference(EXPECTED_MUTABLE_PATHS))
    if unexpected:
        raise ReleaseError(
            f"rollback blocked by unrelated production writes: {unexpected}"
        )

    with tempfile.TemporaryDirectory(prefix="wc-production-rollback-") as raw:
        backups = _backup_mutable_paths(root, Path(raw))
        if (expected_current is not None and
                _run(root, "git", "rev-parse", "HEAD").stdout.strip() != expected_current):
            raise ReleaseError("rollback blocked: production HEAD changed before reset")
        reset = _run(
            root,
            "git",
            "reset",
            "--hard",
            commit,
            check=False,
            timeout=300,
        )
        if reset.returncode != 0:
            raise ReleaseError(_with_index_lock(f"production rollback failed: {root}", root))
        _restore_mutable_paths(root, backups)

    after = _run(root, "git", "rev-parse", "HEAD").stdout.strip()
    if after != commit:
        raise ReleaseError(f"production rollback ended on wrong commit: {root}")
    return {
        "root": str(root),
        "before": current,
        "after": after,
        "status": "rolled_back",
    }


def activate_release(
    repo: Path,
    state_root: Path,
    *,
    selector: str,
    actor: str,
    production_roots: Mapping[str, Path],
    notify: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    repo = repo.expanduser().resolve()
    state_root = state_root.expanduser().resolve()
    _path, manifest = _load_release(state_root / "releases", selector)
    events = ReleaseEventStore(state_root / "release-events")
    existing = events.list(manifest["release_id"])
    effective = effective_status(manifest, existing)
    if effective["activation"] == "succeeded":
        return {
            "status": "already_active",
            "release_id": manifest["release_id"],
            "commit": manifest["commit"],
        }
    if effective["activation"] == "running":
        # This is unresolved outcome, not proof a process is still alive.
        raise ReleaseError("activation outcome unresolved; inspect retained recovery evidence before retry")
    if effective["status"] != "merged":
        raise ReleaseError("release must be merged before activation")
    plan = manifest.get("activation_plan") or {}
    if plan.get("manual_required"):
        raise ReleaseError(
            "activation requires explicit launchd installer: "
            + ", ".join(plan.get("manual_reasons") or [])
        )
    domains = list(plan.get("production_sync_domains") or [])
    if not domains:
        raise ReleaseError("activation has no production sync targets")
    missing = [domain for domain in domains if domain not in production_roots]
    if missing:
        raise ReleaseError(f"production roots not configured for: {missing}")
    unique_targets = {
        str(Path(production_roots[domain]).expanduser().resolve()): Path(
            production_roots[domain]
        )
        for domain in domains
    }
    result = {
        "status": "dry_run",
        "release_id": manifest["release_id"],
        "commit": manifest["commit"],
        "domains": domains,
        "targets": sorted(unique_targets),
        "dashboard_deploy": bool(plan.get("dashboard_deploy")),
        "installers": list(plan.get("installers") or []),
    }
    if dry_run:
        return result

    checkpoints = {
        str(target.expanduser().resolve()): _run(
            target.expanduser().resolve(), "git", "rev-parse", "HEAD"
        ).stdout.strip()
        for target in unique_targets.values()
    }
    sync_results: list[dict[str, Any]] = []
    installer_snapshots: list[dict[str, Any]] = []
    recovery_parent = state_root / "activation-recovery"
    if recovery_parent.is_symlink() or (recovery_parent.exists() and not recovery_parent.is_dir()):
        raise ReleaseError("unsafe activation recovery directory")
    recovery_parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # New attempt backups live in control state, not OS-purgeable temp. No
    # finalizer may remove them while recovery/event recording is incomplete.
    snapshot_root = Path(tempfile.mkdtemp(prefix="wc-installer-snapshots-", dir=recovery_parent))

    events.append(
        release_id=manifest["release_id"],
        commit=manifest["commit"],
        event_type="activation_started",
        actor=actor,
        detail={
            "domains": domains,
            "targets": sorted(unique_targets),
            "checkpoints": checkpoints,
            "recovery_snapshot_root": str(snapshot_root),
        },
    )
    try:
        for target in unique_targets.values():
            sync_results.append(_sync_checkout(target, manifest["commit"]))
        verification = []
        # The Telegram bot can itself run from the production checkout.  A
        # verifier comparing that checkout to itself proves nothing, and a
        # dirty primary workspace may contain files newer than the approved
        # commit.  Always verify against a detached, clean tree at the exact
        # immutable release SHA.
        with tempfile.TemporaryDirectory(prefix="wc-activation-verify-") as raw:
            clean_source = Path(raw) / "source"
            cloned = _run(
                repo,
                "git",
                "clone",
                "--shared",
                "--no-checkout",
                str(repo),
                str(clean_source),
                check=False,
                timeout=300,
            )
            if cloned.returncode != 0:
                raise ReleaseError("cannot create clean activation verifier checkout")
            checked_out = _run(
                clean_source,
                "git",
                "checkout",
                "--detach",
                manifest["commit"],
                check=False,
                timeout=300,
            )
            if checked_out.returncode != 0:
                raise ReleaseError("cannot checkout approved activation commit")
            for domain in domains:
                target = Path(production_roots[domain]).expanduser().resolve()
                check = verify_deployment(clean_source, target, domain)
                if not check["safe_to_activate"]:
                    raise ReleaseError(f"deployment verifier failed for {domain}")
                verification.append(
                    {
                        "domain": domain,
                        "status": check["status"],
                        "target_commit": check["target_commit"],
                    }
                )
        installer_results = []
        for index, relative in enumerate(plan.get("installers") or []):
            installer_root = next(iter(unique_targets.values()), repo).expanduser().resolve()
            installer = installer_root / relative
            if not installer.is_file():
                raise ReleaseError(f"approved activation installer missing: {relative}")
            snapshot = snapshot_root / f"installer-{index}"
            snapshotted = _run_installer(
                installer_root,
                "/bin/zsh",
                str(installer),
                "--snapshot",
                str(snapshot),
                state_root=state_root,
                timeout=120,
            )
            if snapshotted.returncode != 0:
                raise _command_failure(
                    f"activation installer snapshot failed: {relative}", snapshotted
                )
            installer_snapshots.append(
                {
                    "path": relative,
                    "root": str(installer_root),
                    "snapshot": str(snapshot),
                }
            )
            installed = _run_installer(
                installer_root,
                "/bin/zsh",
                str(installer),
                state_root=state_root,
                timeout=300,
            )
            if installed.returncode != 0:
                raise _command_failure(
                    f"approved activation installer failed: {relative}", installed
                )
            checked = _run_installer(
                installer_root,
                "/bin/zsh",
                str(installer),
                "--status",
                state_root=state_root,
                timeout=60,
            )
            if checked.returncode != 0:
                raise _command_failure(
                    f"activation installer status failed: {relative}", checked
                )
            installer_results.append(
                {
                    "path": relative,
                    "status": "installed_verified",
                    "status_output": checked.stdout.strip()[-2000:],
                }
            )
        deploy = None
        if plan.get("dashboard_deploy"):
            deploy_root = next(iter(unique_targets.values()), repo)
            deployed = _run(
                deploy_root,
                str(deploy_root / "deploy.sh"),
                check=False,
                timeout=1800,
            )
            if deployed.returncode != 0:
                raise _command_failure("dashboard deployment failed", deployed)
            deploy = {"status": "succeeded", "exit_code": deployed.returncode}
    except Exception as exc:  # rollback must also cover unexpected verifier/installer errors
        external_rollback_results: list[dict[str, Any]] = []
        external_rollback_errors: list[str] = []
        # Restore launchd/external installer state while the candidate installer
        # still exists in the production checkout. The git rollback below may
        # return to a commit from before that installer was introduced.
        for item in reversed(installer_snapshots):
            installer = Path(item["root"]) / item["path"]
            try:
                restored = _run_installer(
                    Path(item["root"]),
                    "/bin/zsh",
                    str(installer),
                    "--restore",
                    item["snapshot"],
                    state_root=state_root,
                    timeout=300,
                )
                if restored.returncode == 0:
                    external_rollback_results.append(
                        {"path": item["path"], "status": "restored"}
                    )
                else:
                    external_rollback_errors.append(
                        str(_command_failure(f"{item['path']}: installer state restore failed", restored))
                    )
            except Exception as restore_exc:
                external_rollback_errors.append(
                    f"{item['path']}: {type(restore_exc).__name__}: {restore_exc}"
                )
        rollback_results: list[dict[str, Any]] = []
        rollback_errors: list[str] = []
        for raw_target, before in reversed(list(checkpoints.items())):
            target = Path(raw_target)
            try:
                rollback_results.append(_rollback_checkout(
                    target, before, expected_current=manifest["commit"]))
            except Exception as rollback_exc:  # preserve and report concurrent writes
                rollback_errors.append(
                    f"{target}: {type(rollback_exc).__name__}: {rollback_exc}"
                )
        all_rollback_errors = [*external_rollback_errors, *rollback_errors]
        context = {"schema_version": "wong-choi-activation-recovery/v1",
                   "release_id": manifest["release_id"], "commit": manifest["commit"],
                   "checkpoints": checkpoints, "installers": installer_snapshots,
                   "failure": f"{type(exc).__name__}: {exc}",
                   "rollback_status": "blocked" if all_rollback_errors else "succeeded",
                   "external_rollback": external_rollback_results,
                   "external_rollback_errors": external_rollback_errors,
                   "rollback": rollback_results, "rollback_errors": rollback_errors}
        recovery_context_error = None
        try:
            _write_recovery_context(snapshot_root, context)
        except (OSError, ValueError) as context_exc:
            recovery_context_error = f"recovery context unavailable: {type(context_exc).__name__}"
            all_rollback_errors.append(recovery_context_error)
        rollback_status = "succeeded" if not all_rollback_errors else "blocked"
        try:
            failed = events.append(
                release_id=manifest["release_id"],
                commit=manifest["commit"],
                event_type="activation_failed",
                actor="central-wong-choi",
                detail={
                    "error": f"{type(exc).__name__}: {exc}",
                    "rollback_status": rollback_status,
                    "rollback": rollback_results,
                    "rollback_errors": rollback_errors,
                    "external_rollback": external_rollback_results,
                    "external_rollback_errors": external_rollback_errors,
                    "recovery_snapshots": {"root": str(snapshot_root),
                                           "retained": bool(all_rollback_errors),
                                           "context_error": recovery_context_error},
                },
            )
        except Exception as event_exc:
            raise ReleaseError(
                f"activation failure event unavailable; rollback {rollback_status}; "
                f"recovery snapshots retained at {snapshot_root}"
            ) from event_exc
        if notify:
            _notify(
                repo,
                f"❌ 中央旺財 activation 失敗\n{manifest['commit'][:12]}\n{exc}\n"
                + (
                    "✅ production 已退回 activation 前版本"
                    if not all_rollback_errors
                    else "⛔ rollback 被保護閘攔住："
                    + "；".join(all_rollback_errors)[:700]
                ),
                dry_run=False,
            )
        rollback_note = (
            "rollback complete"
            if not all_rollback_errors
            else "rollback incomplete: " + "; ".join(all_rollback_errors)
        )
        if not all_rollback_errors:
            shutil.rmtree(snapshot_root)
        raise ReleaseError(
            f"activation failed; {rollback_note}; event={failed['path']}: {exc}"
        ) from exc

    try:
        completed = events.append(
            release_id=manifest["release_id"],
            commit=manifest["commit"],
            event_type="activation_succeeded",
            actor="central-wong-choi",
            detail={
                "sync": sync_results,
                "verification": verification,
                "installers": installer_results,
                "deploy": deploy,
            },
        )
    except Exception as event_exc:
        context_error = None
        try:
            _write_recovery_context(snapshot_root, {
                "schema_version": "wong-choi-activation-recovery/v1",
                "release_id": manifest["release_id"], "commit": manifest["commit"],
                "phase": "runtime_actions_completed_unrecorded", "success_recorded": False,
                "checkpoints": checkpoints, "installers": installer_snapshots,
                "sync": sync_results, "verification": verification,
                "installer_results": installer_results, "deploy": deploy,
            })
        except (OSError, ValueError) as context_exc:
            context_error = type(context_exc).__name__
        raise ReleaseError(
            "runtime actions completed; success recording unavailable; no automatic retry; "
            f"recovery snapshots retained at {snapshot_root}"
            + (f"; context unavailable: {context_error}" if context_error else "")
        ) from event_exc
    result.update(
        {
            "status": "activated",
            "sync": sync_results,
            "verification": verification,
            "installers": installer_results,
            "deploy": deploy,
            "activation_event": completed["path"],
        }
    )
    if notify:
        result["telegram"] = _notify(
            repo,
            f"✅ 中央旺財已部署 {manifest['commit'][:12]}\n"
            + "domains："
            + ", ".join(domains or ["control-only"]),
            dry_run=False,
        )
    shutil.rmtree(snapshot_root)
    return result
