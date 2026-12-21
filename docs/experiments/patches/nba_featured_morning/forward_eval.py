"""Frozen forward evaluation for EXP-20261221-07 (NBA featured morning supplement).

Checkpoint: 100 settled non-void morning supplement bets (from 2026-12-22).
Rollback rule: recommend_rollback iff 95% day-cluster bootstrap ROI lower bound < 0
AND morning supplement flat ROI < contemporaneous 21:00 v2 flat ROI.
"""
from __future__ import annotations

import json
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


def _load_records(records=None) -> list[dict[str, Any]]:
    if records is not None:
        return list(records)
    backend = str(_repo_root() / "Horse_Racing_Dashboard" / "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)
    from services.nba_tracking import export_tracking
    data = export_tracking(_repo_root(), cards_only=True)
    return list(data.get("featured_records") or [])


def _is_morning(row: dict[str, Any]) -> bool:
    return row.get("slot") == MORNING_SLOT or row.get("rule") == MORNING_RULE


def _is_v2_evening(row: dict[str, Any]) -> bool:
    return row.get("rule") == V2_RULE and not _is_morning(row)


def _settled_rows(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    morning, evening = [], []
    for row in records:
        if not isinstance(row, dict):
            continue
        day = str(row.get("day") or "")
        if day < START or row.get("tracking_kind") != "featured":
            continue
        if row.get("state") not in ("won", "lost"):
            continue
        profit = row.get("profit")
        if not isinstance(profit, (int, float)) or isinstance(profit, bool):
            continue
        if _is_morning(row):
            morning.append(row)
        elif _is_v2_evening(row):
            evening.append(row)
    return morning, evening


def status(ledger=None, analysis=None, *, records=None) -> dict[str, Any]:
    morning, evening = _settled_rows(_load_records(records))
    days = len({r.get("day") for r in morning})
    n = len(morning)
    return {
        TEST: {
            "bets": n,
            "baseline_bets": len(evening),
            "days": days,
            "checkpoint": {"bets": NEED},
            "ready": n >= NEED,
        }
    }


def _flat_roi(rows: list[dict[str, Any]]) -> float | None:
    if not rows:
        return None
    return sum(float(r["profit"]) for r in rows) / len(rows)


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None, records=None) -> dict[str, Any]:
    if only not in (None, TEST):
        return {}
    path = Path(out_dir) / f"{EXPERIMENT}-{TEST}-result.json" if out_dir is not None else None
    if path is not None and path.is_file():
        return {TEST: json.loads(path.read_text(encoding="utf-8"))}

    morning_all, evening_all = _settled_rows(_load_records(records))
    by_day: dict[str, list[dict[str, Any]]] = {}
    for row in morning_all:
        by_day.setdefault(str(row["day"]), []).append(row)

    selected_days: list[str] = []
    morning: list[dict[str, Any]] = []
    for day in sorted(by_day):
        selected_days.append(day)
        morning.extend(by_day[day])
        if len(morning) >= NEED:
            break

    n = len(morning)
    if n < NEED:
        return {TEST: {"status": "not_ready", "bets": n}}

    through = selected_days[-1]
    evening = [r for r in evening_all if START <= str(r.get("day") or "") <= through]
    morning_roi = _flat_roi(morning)
    evening_roi = _flat_roi(evening)
    hit_rate = sum(r.get("state") == "won" for r in morning) / n if n else None

    if len(selected_days) < 2:
        rng = random.Random(20261221)
        profits = [float(r["profit"]) for r in morning]
        samples = sorted(sum(rng.choices(profits, k=n)) / n for _ in range(10000))
    else:
        rng = random.Random(20261221)
        day_groups = [by_day[d] for d in selected_days]
        samples = []
        for _ in range(10000):
            drawn = [r for g in rng.choices(day_groups, k=len(day_groups)) for r in g]
            if drawn:
                samples.append(sum(float(r["profit"]) for r in drawn) / len(drawn))
        samples.sort()

    lo = samples[int(0.025 * len(samples))]
    hi = samples[int(0.975 * len(samples))]
    worse_than_v2 = evening_roi is not None and morning_roi is not None and morning_roi < evening_roi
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
        "primary_delta": (morning_roi - evening_roi) if (morning_roi is not None and evening_roi is not None) else None,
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
