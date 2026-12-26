"""Reference control-plane adapter for the existing NBA scheduler."""

from __future__ import annotations

import sys

from .contracts import (
    Domain,
    RunRequest,
)
from .command_adapter import ManifestCommandAdapter
from .registry import adapter_spec


class NBAAdapter(ManifestCommandAdapter):
    """Wrap NBA lifecycle execution without importing its scoring engine."""

    spec = adapter_spec(Domain.NBA)

    def command(self, request: RunRequest) -> list[str]:
        identity = request.identity
        scheduler = self.entrypoint(request)
        command = [sys.executable, str(scheduler), "--mode", identity.mode]
        if identity.mode != "startup":
            command.extend(("--date", identity.target_date.isoformat()))
        if identity.mode == "pregame":
            role_by_slot = {
                "19:00": "warmup",
                "21:00": "production",
                "21:45": "production",
                "06:30": "final_refresh",
                "08:30": "final_refresh",
                "10:00": "final_refresh",
                "11:30": "final_refresh",
                "13:00": "final_refresh",
            }
            # 有明示角色就跟佢：手動補跑用自訂時段唔會喺表入面，以前會靜靜當咗臨場更新、唔出投注卡（I250）。
            explicit, by_slot = request.metadata.get("freshness_role"), role_by_slot.get(identity.scheduled_slot)
            if isinstance(explicit, str):   # 前後空格當冇打錯；純空白／空字串當冇指定（I269）
                explicit = explicit.strip() or None
            if explicit and explicit not in role_by_slot.values():
                raise ValueError(f"unknown NBA freshness role: {explicit}")
            if explicit and by_slot and explicit != by_slot:   # 唔准霸住另一班嘅時段：真嗰班會當已跑而跳過
                raise ValueError(f"NBA slot {identity.scheduled_slot} is {by_slot}, not {explicit}")
            role = explicit or by_slot
            if role:
                command.extend(("--freshness-role", role))
        command.extend(str(item) for item in request.metadata.get("scheduler_args", ()))
        return command
