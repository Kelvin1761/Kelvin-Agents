"""Read-only health summary for NBA shadow reconciliation reports."""
from __future__ import annotations

import json
import time
from pathlib import Path


def summary(root: Path, *, now: float | None = None) -> list[str]:
    try:
        reports = list((root / "slips" / "v1" / "reports").glob("????-??-??.json"))
        if not reports:
            return ["➖ NBA 注單 shadow：未有對帳報告"]
        latest = max(reports, key=lambda path: path.stat().st_mtime)
        age = ((time.time() if now is None else now) - latest.stat().st_mtime) / 86400
        report = json.loads(latest.read_text(encoding="utf-8"))
        if report.get("status") not in ("matched", "different", "incomplete"):
            raise ValueError("unknown report status")
        lines = []
        if report.get("difference_count", 0) or report["status"] == "different":
            lines.append(f"⚠️ NBA 注單 shadow：{report.get('difference_count', 0)} 個差異（{latest.stem}）")
        if report.get("status") == "incomplete":
            lines.append(f"ℹ️ NBA 注單 shadow：資料未齊，{len(report.get('incomplete', []))} 個原因（{latest.stem}）")
        if age > 2:
            lines.append(f"⚠️ NBA 注單 shadow：報告 {age:.1f} 日未更新")
        if not lines:
            lines.append(f"✅ NBA 注單 shadow：{latest.stem} 對帳一致")
        return lines
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return [f"⚠️ NBA 注單 shadow：報告讀唔到（{type(exc).__name__}）"]
