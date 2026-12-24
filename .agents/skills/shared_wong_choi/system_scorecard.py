#!/usr/bin/env python3
"""每週系統成績表（Kelvin 2026-12-23）：排程、發佈閘、自動維修、碟，今個星期對上個星期。

只讀現有紀錄；讀唔到就寫「未有紀錄」，唔估數。`health_sweep` 每週一嗰條訊息會夾埋。
"""
from __future__ import annotations

import json
import shutil
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.append(str(Path(__file__).resolve().parents[3]))  # wongchoi_paths（直接執行都搵得到）
from shared_wong_choi.contracts import Domain  # noqa: E402
from shared_wong_choi.reliability import _aware, _domain_reliability, _read  # noqa: E402

SYDNEY = ZoneInfo("Australia/Sydney")

DOMAINS = {"au": "澳洲", "hkjc": "香港", "nba": "NBA", "tennis": "網球"}


def _runs(control: Path, start: datetime, end: datetime) -> dict:
    """同現行 SLO 同一把尺（reliability）：撞鎖但之後補返嘅唔當失敗，次數另列。"""
    result = {}
    for domain in DOMAINS:
        row = _domain_reliability(control, Domain(domain), start, end)
        result[domain] = {"runs": row["slots"], "ok": row["healthy"], "locked": row["superseded_locked"]}
    return result


def _jsonl(path: Path) -> list[dict]:
    rows = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    except OSError:
        pass
    return rows


def _gates(control: Path, start: datetime, end: datetime) -> dict:
    minutes, failed = [], 0
    for row in _jsonl(control / "gate_times.jsonl"):
        at = _aware(str(row.get("at") or ""))
        if at is None or not start <= at < end or row.get("check") != "full":
            continue
        minutes.append(float(row["seconds"]) / 60)
        failed += not row.get("ok")
    return {"count": len(minutes), "failed": failed, "median_minutes": round(statistics.median(minutes), 1)
            if minutes else None, "total_hours": round(sum(minutes) / 60, 1)}


def _repairs(control: Path, start: datetime, end: datetime) -> dict:
    """按事故去重；窗用悉尼日期，相鄰兩週唔重疊。同一事故喺幾個資料夾就以最差狀態為準。"""
    first, last = (d.astimezone(SYDNEY).date() for d in (start, end))
    status: dict[str, str] = {}
    for folder, label in (("no_fix", "no_fix"), ("ready", "fixed"), ("needs_kelvin", "kelvin"), ("needs_opus", "open")):
        for path in (control / "self_repair" / folder).glob("*.json"):
            try:
                day = datetime.fromisoformat(path.name[:10]).date()
            except ValueError:
                continue
            if not first < day <= last:
                continue
            row = _read(path) or {}
            if folder == "ready" and row.get("status") not in ("saved", "verified"):
                label_now = "waiting"
            else:
                label_now = label
            status[path.stem] = label_now
    return {name: sum(v == name for v in status.values()) for name in ("fixed", "waiting", "no_fix", "kelvin", "open")}


def collect(control: Path, now: datetime | None = None, *, days: int = 7) -> dict:
    now = now or datetime.now(timezone.utc)
    windows = {"this": (now - timedelta(days=days), now), "last": (now - timedelta(days=2 * days), now - timedelta(days=days))}
    report = {name: {"runs": _runs(control, *w), "gates": _gates(control, *w), "repairs": _repairs(control, *w)}
              for name, w in windows.items()}
    report["disk_free_gb"] = round(shutil.disk_usage(control).free / 1e9, 1)
    return report


def text(report: dict) -> str:
    this, last = report["this"], report["last"]

    def rate(row: dict) -> str:
        return f"{100 * row['ok'] / row['runs']:.0f}%" if row["runs"] else "未有紀錄"
    lines = ["🧭 系統成績表（近 7 日，括號係之前 7 日）"]
    lines.append("・排程成功率：" + "、".join(
        f"{label} {rate(this['runs'][d])}（{rate(last['runs'][d])}）" for d, label in DOMAINS.items()))
    lines.append(f"・撞鎖但之後補返：{sum(r['locked'] for r in this['runs'].values())} 次"
                 f"（{sum(r['locked'] for r in last['runs'].values())} 次）")
    def gate(row: dict) -> str:
        return (f"{row['count']} 次，中位 {row['median_minutes']:g} 分鐘，共 {row['total_hours']:g} 個鐘，紅燈 {row['failed']} 次"
                if row["count"] else "未有紀錄")
    lines.append(f"・發佈檢查：{gate(this['gates'])}（之前：{gate(last['gates'])}）")
    r = this["repairs"]
    lines.append(f"・自動維修：修好上線 {r['fixed']}、等上線 {r['waiting']}、唔使處理 {r['no_fix']}、未修到 {r['open']}、等你決定 {r['kelvin']}")
    lines.append(f"・內置碟剩 {report['disk_free_gb']:g} GB")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from wongchoi_paths import control_state_root
    print(text(collect(control_state_root())))
