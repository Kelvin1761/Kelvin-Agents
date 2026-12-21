"""Frozen forward evaluation for EXP-20261221-07 (NBA featured morning supplement).

Checkpoint: 100 settled non-void morning supplement bets (from 2026-12-22).
Completeness rule: every game day through the checkpoint day must have all morning
supplement and contemporaneous 21:00 v2 picks settled (or explicitly void), with no
invalid frozen supplement file and a non-empty baseline. Otherwise ``not_ready``
(never freezes a verdict).
Rollback rule: recommend_rollback iff 95% day-cluster bootstrap ROI lower bound < 0
AND morning supplement flat ROI < contemporaneous 21:00 v2 flat ROI.
"""
from __future__ import annotations

import json
import math
import random
import sys
from pathlib import Path
from typing import Any

TEST = "FEATURED_MORNING_SUPPLEMENT"
EXPERIMENT = "EXP-20261221-07"
START = "2026-12-22"
NEED = 100
MORNING_RULE = "nba-featured-ou-v2-morning"
MORNING_SLOT = "morning_supplement"
V2_RULE = "nba-featured-ou-v2"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _load_tracking(records=None, warnings=None) -> tuple[list[dict[str, Any]], list[str]]:
    if records is not None:
        return list(records), list(warnings or [])
    backend = str(_repo_root() / "Horse_Racing_Dashboard" / "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)
    from services.nba_tracking import export_tracking
    data = export_tracking(_repo_root(), cards_only=True)
    return list(data.get("featured_records") or []), list(data.get("warnings") or [])


def _is_morning(row: dict[str, Any]) -> bool:
    return row.get("slot") == MORNING_SLOT or row.get("rule") == MORNING_RULE


def _is_v2_evening(row: dict[str, Any]) -> bool:
    return row.get("rule") == V2_RULE and not _is_morning(row)


def _valid_profit(row: dict[str, Any]) -> float | None:
    profit = row.get("profit")
    if isinstance(profit, bool) or not isinstance(profit, (int, float)):
        return None
    val = float(profit)
    return val if math.isfinite(val) else None


def _invalid_days_from_warnings(warnings: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    prefix = "morning_supplement_invalid:"
    for raw in warnings:
        if not isinstance(raw, str) or not raw.startswith(prefix):
            continue
        rest = raw[len(prefix):]
        day, _, reason = rest.partition(":")
        if day >= START:
            out.setdefault(day, []).append(reason or "invalid")
    return out


def _collect_complete_days(
    records: list[dict[str, Any]],
    warnings: list[str],
) -> tuple[list[str], dict[str, list[dict[str, Any]]], list[dict[str, Any]], dict[str, Any] | None, list[dict[str, Any]], int]:
    """Walk game days chronologically and require full settlement on both arms.

    Returns ``(selected_days, morning_by_day, evening_rows, missing, invalid_days, pending_bets)``.
    """
    invalid_map = _invalid_days_from_warnings(warnings)
    invalid_days = [{"day": d, "reasons": sorted(set(rs))} for d, rs in sorted(invalid_map.items())]

    morning_raw: dict[str, list[dict[str, Any]]] = {}
    evening_raw: dict[str, list[dict[str, Any]]] = {}
    all_days: set[str] = set(invalid_map)
    pending_bets = 0

    for row in records:
        if not isinstance(row, dict):
            continue
        day = str(row.get("day") or "")
        if day < START or row.get("tracking_kind") != "featured":
            continue
        is_m = _is_morning(row)
        is_e = _is_v2_evening(row)
        if not is_m and not is_e:
            continue
        all_days.add(day)
        if row.get("state") not in ("won", "lost", "void"):
            pending_bets += 1
        elif row.get("state") in ("won", "lost") and _valid_profit(row) is None:
            pending_bets += 1
        if is_m:
            morning_raw.setdefault(day, []).append(row)
        else:
            evening_raw.setdefault(day, []).append(row)

    selected_days: list[str] = []
    morning_by_day: dict[str, list[dict[str, Any]]] = {}
    evening_rows: list[dict[str, Any]] = []
    total_morning = 0
    missing: dict[str, Any] | None = None

    for day in sorted(all_days):
        if day in invalid_map:
            missing = {"date": day, "reason": "invalid_morning_supplement", "errors": sorted(set(invalid_map[day]))}
            break
        day_m = morning_raw.get(day, [])
        day_e = evening_raw.get(day, [])
        day_rows = day_m + day_e
        if any(r.get("state") not in ("won", "lost", "void") for r in day_rows):
            missing = {"date": day, "reason": "pending_settlement"}
            break
        if any(r.get("state") in ("won", "lost") and _valid_profit(r) is None for r in day_rows):
            missing = {"date": day, "reason": "missing_settlement_profit"}
            break
        settled_m = [r for r in day_m if r.get("state") in ("won", "lost")]
        settled_e = [r for r in day_e if r.get("state") in ("won", "lost")]
        selected_days.append(day)
        if settled_m:
            morning_by_day[day] = settled_m
            total_morning += len(settled_m)
        evening_rows.extend(settled_e)
        if total_morning >= NEED:
            break

    return selected_days, morning_by_day, evening_rows, missing, invalid_days, pending_bets


def status(ledger=None, analysis=None, *, records=None, warnings=None) -> dict[str, Any]:
    rows, warns = _load_tracking(records, warnings)
    selected_days, morning_by_day, evening_rows, missing, invalid_days, pending_bets = _collect_complete_days(rows, warns)
    n = sum(len(v) for v in morning_by_day.values())
    ready = n >= NEED and len(evening_rows) > 0 and not invalid_days
    out: dict[str, Any] = {
        "bets": n,
        "baseline_bets": len(evening_rows),
        "days": len(selected_days),
        "pending_bets": pending_bets,
        "checkpoint": {"bets": NEED},
        "ready": ready,
    }
    if missing is not None:
        out["missing"] = missing
    if invalid_days:
        out["invalid_days"] = invalid_days
    return {TEST: out}


def _flat_roi(rows: list[dict[str, Any]]) -> float | None:
    if not rows:
        return None
    return sum(float(r["profit"]) for r in rows) / len(rows)


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None, records=None, warnings=None) -> dict[str, Any]:
    if only not in (None, TEST):
        return {}
    path = Path(out_dir) / f"{EXPERIMENT}-{TEST}-result.json" if out_dir is not None else None
    if path is not None and path.is_file():
        return {TEST: json.loads(path.read_text(encoding="utf-8"))}

    rows, warns = _load_tracking(records, warnings)
    selected_days, morning_by_day, evening, missing, invalid_days, pending_bets = _collect_complete_days(rows, warns)
    morning = [r for d in sorted(morning_by_day) for r in morning_by_day[d]]
    n = len(morning)

    if invalid_days:
        return {TEST: {
            "status": "not_ready",
            "reason": "invalid_morning_supplement",
            "invalid_days": invalid_days,
            "bets": n,
            "pending_bets": pending_bets,
        }}
    if n < NEED:
        res: dict[str, Any] = {"status": "not_ready", "bets": n, "pending_bets": pending_bets}
        if missing is not None:
            res["missing"] = missing
        return {TEST: res}
    if not evening:
        return {TEST: {
            "status": "not_ready",
            "reason": "missing_baseline",
            "bets": n,
            "pending_bets": pending_bets,
        }}

    through = selected_days[-1]
    morning_roi = _flat_roi(morning)
    evening_roi = _flat_roi(evening)
    if morning_roi is None or evening_roi is None:
        return {TEST: {"status": "not_ready", "reason": "missing_roi", "bets": n}}
    hit_rate = sum(r.get("state") == "won" for r in morning) / n if n else None

    active_days = sorted(morning_by_day)
    if len(active_days) < 2:
        rng = random.Random(20261221)
        profits = [float(r["profit"]) for r in morning]
        samples = sorted(sum(rng.choices(profits, k=n)) / n for _ in range(10000))
    else:
        rng = random.Random(20261221)
        day_groups = [morning_by_day[d] for d in active_days]
        samples = []
        for _ in range(10000):
            drawn = [r for g in rng.choices(day_groups, k=len(day_groups)) for r in g]
            if drawn:
                samples.append(sum(float(r["profit"]) for r in drawn) / len(drawn))
        samples.sort()

    lo = samples[int(0.025 * len(samples))]
    hi = samples[int(0.975 * len(samples))]
    worse_than_v2 = morning_roi < evening_roi
    verdict = "recommend_rollback" if (lo < 0 and worse_than_v2) else "continue"

    result = {
        "test": TEST,
        "experiment": EXPERIMENT,
        "n_bets": n,
        "baseline_bets": len(evening),
        "days": len(selected_days),
        "through": through,
        "hit_rate": hit_rate,
        "roi": morning_roi,
        "baseline_roi": evening_roi,
        "primary_delta": morning_roi - evening_roi,
        "ci95": [lo, hi],
        "verdict": verdict,
    }
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8") as fh:
                json.dump(result, fh, ensure_ascii=False, indent=2)
        except FileExistsError:
            result = json.loads(path.read_text(encoding="utf-8"))
    return {TEST: result}
