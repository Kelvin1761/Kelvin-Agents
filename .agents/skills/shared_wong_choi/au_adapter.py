"""Control-plane adapter for the existing AU scheduler and healthcheck."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace

from .command_adapter import ManifestCommandAdapter
from .contracts import Domain, OperationResult, RunRequest
from .control import manifest_path
from .registry import adapter_spec


class AUAdapter(ManifestCommandAdapter):
    spec = adapter_spec(Domain.AU)

    def execute(self, request: RunRequest) -> OperationResult:
        """晚更重試：話畀排程知第幾次、今晚第一次幾時開工，等佢逐個場次決定使唔使重做（I241）。

        讀唔到第一次嘅紀錄就乜都唔傳，排程會照舊全部重做。
        """
        names = ("WC_AU_EVENING_ATTEMPT", "WC_AU_EVENING_FIRST_START")
        for name in names:
            os.environ.pop(name, None)
        identity = request.identity
        if identity.mode == "evening" and identity.attempt > 1:
            first = manifest_path(self.state_root / "runs", replace(identity, attempt=1))
            try:
                started = str(json.loads(first.read_text(encoding="utf-8"))["started_at"])
            except (OSError, ValueError, KeyError, TypeError):
                started = ""
            if started:
                os.environ.update(zip(names, (str(identity.attempt), started)))
        try:
            return super().execute(request)
        finally:
            for name in names:
                os.environ.pop(name, None)

    def command(self, request: RunRequest) -> list[str]:
        identity = request.identity
        entrypoint = self.entrypoint(request)
        if identity.mode == "healthcheck":
            command = [sys.executable, str(entrypoint), identity.target_date.isoformat()]
            command.extend(str(item) for item in request.metadata.get("scheduler_args", ()))
            return command
        command = [
            sys.executable,
            str(entrypoint),
            "--mode",
            identity.mode,
            "--today",
            identity.target_date.isoformat(),
            "--json",
        ]
        command.extend(str(item) for item in request.metadata.get("scheduler_args", ()))
        return command
