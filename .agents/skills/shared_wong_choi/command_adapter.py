"""Reusable manifest-backed subprocess boundary for domain schedulers."""

from __future__ import annotations

import json
import re
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

from .contracts import (
    AdapterSpec,
    OperationResult,
    RunRequest,
    RunState,
    normalize_run_state,
)
from .control import RunManifest, manifest_path, run_lock_path, single_run_lock
from .process_runner import run_bounded
from . import network_readiness, run_log


Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def last_json_object(output: str) -> dict | None:
    """Return the last complete JSON object from mixed log/JSON stdout.

    NBA emits one-line JSON while AU emits an indented object after text logs.
    Searching candidate ``{`` positions from the end supports both without
    accepting a truncated object.
    """
    decoder = json.JSONDecoder()
    starts = [index for index, char in enumerate(output) if char == "{"]
    for index in reversed(starts):
        candidate = output[index:].lstrip()
        try:
            value, end = decoder.raw_decode(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and not candidate[end:].strip():
            return value
    return None


def _payload_error(payload: dict) -> str | None:
    """Extract the most recent structured error message from a run payload."""
    errors = payload.get("errors")
    if isinstance(errors, list):
        for item in reversed(errors):
            if isinstance(item, dict):
                message = str(item.get("message") or item.get("error") or "").strip()
                step = str(item.get("step") or "").strip()
                if message:
                    return (f"[{step}] {message}" if step else message)[:2000]
                if step:
                    return step[:2000]
            elif item is not None and str(item).strip():
                return str(item).strip()[:2000]
    for key in ("error", "reason"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:2000]
    return None


def _partial_reasons(payload: dict) -> list[str]:
    """部分完成嘅人話原因：澳洲馬寫喺 `outcome` step，等鎖或者暫時失敗就寫喺頂層 `reason`／`error`。"""
    found = [str(payload[key]) for key in ("reason", "error") if payload.get(key)]
    steps = payload.get("steps")
    for step in steps if isinstance(steps, list) else []:
        if isinstance(step, dict) and step.get("step") == "outcome":
            for key in ("reasons", "statuses", "retryable", "meetings", "display_issues"):
                values = step.get(key)
                if isinstance(values, list) and values:
                    found.append(f"{key}: " + "; ".join(map(str, values)))
    return [text[:500] for text in dict.fromkeys(found)]


class ManifestCommandAdapter(ABC):
    """Execute one existing scheduler behind the canonical run contract."""

    spec: AdapterSpec

    def __init__(
        self,
        repo_root: Path,
        state_root: Path,
        *,
        runner: Runner | None = None,
    ) -> None:
        self.repo_root = repo_root.resolve()
        self.state_root = state_root.resolve()
        # ⚠️ 唔好寫成 `runner or self._run_subprocess`：真嗰個 runner 要知道
        # timeout，而注入嘅測試 runner 唔使。留返 None 就分得開兩條路。
        self._runner = runner

    def run_timeout_seconds(self, request: RunRequest) -> int:
        """呢個 run 可以跑幾耐先俾斬。同 domain／mode 走，唔係一個全域常數。"""
        return self.spec.run_timeout_seconds(request.identity.mode)

    def _run_subprocess(
        self, command: list[str], timeout: int
    ) -> subprocess.CompletedProcess[str]:
        # ⚠️ 一定要 encoding="utf-8", errors="replace"。`text=True` 係嚴格
        # UTF-8 而且喺 launchd 嘅 POSIX locale 會退去 ASCII；`stderr=STDOUT`
        # 更加會把兩條 stream 交錯切開一個多位元組字元。2026-09-09 實測：
        # `deploy.sh` 一句 `PYTHON_BIN\xef: unbound variable` 入面嗰個孤立
        # 0xef，令 HKJC prerace 同 Tennis card 兩個 run 一齊死喺
        # `UnicodeDecodeError: ... byte 0xef in position 161`，而個訊息
        # 提都冇提過係邊條命令、真正壞咗嘅係咩。AU 個 runner 2026-08-13
        # 已經因為同一件事修好咗 —— 但呢個教訓冇搬過嚟。
        # subprocess 輸出係俾人睇嘅 log，永遠唔應該有能力令 run 死。
        return run_bounded(command, cwd=self.repo_root, timeout=timeout)

    def entrypoint(self, request: RunRequest) -> Path:
        identity = request.identity
        if identity.domain is not self.spec.domain:
            raise ValueError(
                f"{type(self).__name__} only accepts {self.spec.domain.value} run identities"
            )
        binding = self.spec.binding(request.operation)
        if identity.mode not in binding.modes:
            raise ValueError(
                f"{self.spec.domain.value.upper()} {request.operation.value} "
                f"does not support mode {identity.mode!r}"
            )
        resolved = (self.repo_root / binding.entrypoint).resolve()
        if not resolved.is_relative_to(self.repo_root) or not resolved.is_file():
            raise FileNotFoundError(
                f"{self.spec.domain.value.upper()} scheduler entrypoint missing: {resolved}"
            )
        return resolved

    @abstractmethod
    def command(self, request: RunRequest) -> list[str]:
        """Build the existing domain scheduler command for this request."""

    def source_payload(self, completed: subprocess.CompletedProcess[str]) -> dict:
        return last_json_object(completed.stdout) or {}

    def source_status(self, payload: dict) -> str:
        return str(payload.get("status") or payload.get("state") or "missing_status")

    def _lock_path(self, request: RunRequest) -> Path:
        return run_lock_path(self.state_root, request.identity)

    def _code_version(self) -> str | None:
        """生產目錄而家嘅 commit。開工同收工唔同 = 呢班中途換過版（I357：只記錄，唔影響結果）。"""
        try:
            out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.repo_root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 encoding="utf-8", errors="replace", timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
        return out if re.fullmatch(r"[0-9a-f]{40}", out) else None

    def execute(self, request: RunRequest) -> OperationResult:
        command = self.command(request)
        if request.dry_run:
            return OperationResult(
                state=RunState.READY,
                status="dry_run",
                detail={"command": command},
            )

        path = manifest_path(self.state_root / "runs", request.identity)
        if path.exists():
            existing = RunManifest.load(path)
            active = existing.state is RunState.RUNNING
            return OperationResult(
                state=RunState.BLOCKED if active else existing.state,
                status="duplicate_active" if active else "duplicate_skipped",
                artifacts=(str(path),),
                detail={"run_id": existing.payload["run_id"]},
            )

        with single_run_lock(self._lock_path(request)) as acquired:
            if not acquired:
                return OperationResult(state=RunState.BLOCKED, status="locked")
            if path.exists():
                existing = RunManifest.load(path)
                return OperationResult(
                    state=existing.state,
                    status="duplicate_skipped",
                    artifacts=(str(path),),
                    detail={"run_id": existing.payload["run_id"]},
                )

            manifest = RunManifest.create(path, request.identity)
            manifest.transition(RunState.RUNNING)
            timeout = self.run_timeout_seconds(request)
            started_on = self._code_version()
            try:
                if self._runner is not None:
                    completed = self._runner(command)
                else:
                    completed = self._run_subprocess(command, timeout)
            except subprocess.TimeoutExpired as exc:
                # ⚠️ 專門捉 timeout，唔好俾佢混入下面嗰個 generic handler。
                # 2026-08-26 起連續三晚嘅 AU 晚更就係咁死：警報淨係寫住
                # `adapter_exception:TimeoutExpired`，睇落似個網絡問題，冇人
                # 諗到係我哋自己個 timeout 太短、而且已經穩定咁切走一半場次。
                # 個狀態名同 detail 要一眼睇得出「係我哋斬佢，唔係佢自己死」。
                status = "adapter_timeout"
                said = f"timed out after {timeout}s: {run_log.redact_all(command)}"
                detail = {
                    "error": said,
                    "timeout_seconds": timeout,
                    "command": run_log.redact_all(command),
                    "hint": (
                        f"{self.spec.domain.value} {request.identity.mode} 跑夠 "
                        f"{timeout}s 俾 adapter 殺死 —— 手上嘅工作做咗一半就冇咗。"
                        "如果呢個 mode 本身就要跑耐啲，喺 registry.py 個 "
                        "`run_timeouts` 加返，唔好靠重試。"
                    ),
                }
                detail["run_log"] = run_log.save(path, exc.stdout, exc.stderr)
                detail["code_version"] = {"start": started_on, "end": self._code_version()}
                manifest.record_operation(request.operation, status, detail=detail)
                manifest.transition(
                    RunState.FAILED,
                    error=f"TimeoutExpired: {said}",
                )
                return OperationResult(
                    state=RunState.FAILED,
                    status=status,
                    artifacts=(str(path),),
                    detail=detail,
                )
            except Exception as exc:  # durable failure record before returning control
                status = f"adapter_exception:{type(exc).__name__}"
                manifest.record_operation(
                    request.operation,
                    status,
                    detail={"error": run_log.redact(str(exc)),
                            "code_version": {"start": started_on, "end": self._code_version()}},
                )
                manifest.transition(RunState.FAILED, error=run_log.redact(f"{type(exc).__name__}: {exc}"))
                return OperationResult(
                    state=RunState.FAILED,
                    status=status,
                    artifacts=(str(path),),
                    detail={"error": run_log.redact(str(exc))},
                )

            payload = self.source_payload(completed)
            source_status = self.source_status(payload)
            error: str | None = None
            if completed.returncode in (75, 124):
                target = RunState.PARTIAL
            elif completed.returncode != 0:
                target = RunState.FAILED
            else:
                try:
                    target = normalize_run_state(source_status)
                except ValueError as exc:
                    target = RunState.FAILED
                    error = str(exc)

            detail = {
                "exit_code": completed.returncode,
                "source_payload": run_log.redact_all(payload),
                "stderr_tail": run_log.clip(completed.stderr, 2000),
                "code_version": {"start": started_on, "end": self._code_version()},
            }
            if target is RunState.PARTIAL and network_readiness.transport_failure(payload, completed.stderr or ""):
                hosts = network_readiness.ONLINE_HOSTS
                missing = network_readiness.unresolved_hosts(hosts)
                detail["network_failure"] = "outage" if len(missing) == len(hosts) else "connection"
            if target is RunState.FAILED and completed.returncode != 0 and not payload:
                detail["stdout_tail"] = run_log.clip(completed.stdout, 2000)
                pattern = re.compile(r"\b[A-Za-z_][\w.]*(?:Error|Exception)\b|error\s*:|denied|No space left|not found"
                                     r"|No such file|Killed|失敗|出錯|錯誤", re.I)
                error = None
                streams = [run_log.clip(text, run_log.MAX_CHARS) for text in (completed.stderr, completed.stdout)]
                for stream in streams:      # stderr 行先，唔好俾正常 stdout 遮住
                    matches = [line.strip() for line in stream.splitlines() if pattern.search(line)]
                    if matches:
                        error = matches[-1]
                        break
                if error is None:
                    last = next((line.strip() for line in reversed(streams[0].splitlines()) if line.strip()), "")
                    error = f"無明確錯誤訊息，退出碼 {completed.returncode}" + (f"；stderr 最後一行：{last}" if last else "")
                error = detail["error"] = run_log.redact(error)
            elif target is RunState.FAILED and error is None and payload:
                payload_error = _payload_error(run_log.redact_all(payload))
                if payload_error:
                    error = detail["error"] = run_log.redact(payload_error)
            if target in (RunState.FAILED, RunState.PARTIAL):
                detail["run_log"] = run_log.save(path, completed.stdout, completed.stderr)
            manifest.record_operation(request.operation, source_status, detail=detail)
            if self.spec.domain.value == "tennis":
                for analysis in payload.get("source_analyses", []):
                    if analysis.get("error_count") or analysis.get("warning_count"):
                        manifest.payload["warnings"].append(
                            f"tennis {analysis.get('date')}: {analysis.get('error_count', 0)} source errors, "
                            f"{analysis.get('warning_count', 0)} warnings")
            if target is RunState.PARTIAL:      # 部分完成一定要喺帳面見到原因
                reasons = _partial_reasons(run_log.redact_all(payload))
                if not reasons and not payload:     # 逾時或者冇輸出結果：至少留退出碼同最後一行
                    lines = [line for line in run_log.clip(completed.stderr, 2000).splitlines() if line.strip()]
                    reasons = [f"退出碼 {completed.returncode}，冇結果輸出" + (f"；最後一行：{lines[-1].strip()[:300]}" if lines else "")]
                manifest.payload["warnings"].extend(reasons)
            manifest.transition(
                target,
                warning=source_status if target is RunState.PARTIAL else None,
                error=(run_log.redact(error) if error else None)
                or (run_log.clip(completed.stderr, 2000) if target is RunState.FAILED else None),
            )
            return OperationResult(
                state=target,
                status=source_status,
                artifacts=(str(path),),
                detail=detail,
            )
