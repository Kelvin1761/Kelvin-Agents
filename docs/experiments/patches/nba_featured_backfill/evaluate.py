"""EXP-20261222-42：大細盤精選「補位」嗰批嘅撤回監察。首 100 注已結算後判一次；只建議，由 Kelvin 決定。"""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
EXPERIMENT, TEST, START, NEED, WITHDRAW_ROI = "EXP-20261222-42", "FEATURED_BACKFILL", "2026-12-23", 100, -0.05
_spec = importlib.util.spec_from_file_location("nba_featured_evaluate_base", REPO / "docs/experiments/patches/nba_featured/evaluate.py")
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)


def records(repo: Path = REPO) -> list[dict]:
    import sys
    backend = repo / "Horse_Racing_Dashboard" / "backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    from services.nba_tracking import export_tracking
    tracking = export_tracking(repo)
    if tracking.get("status") not in ("valid", "stale"):
        raise RuntimeError(f"tracking_{tracking.get('status')}")
    return [r for r in tracking.get("featured_records") or []
            if r.get("day", "") >= START and r.get("tracking_kind") == "featured_backfill"]


def status(ledger=None, analysis=None, *, rows=None) -> dict:
    n = len(base.settled(records() if rows is None else rows))
    return {TEST: {"bets": n, "checkpoint": {"bets": NEED}, "ready": n >= NEED}}


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None, rows=None) -> dict:
    if only not in (None, TEST):
        return {}
    path = Path(out_dir or Path.home() / "WongChoiData/NBA_Market_Eval/reports") / f"{EXPERIMENT}-{TEST}-result.json"
    if path.is_file():
        return {TEST: json.loads(path.read_text(encoding="utf-8"))}
    done = sorted(base.settled(records() if rows is None else rows), key=lambda r: (r["day"], r["id"]))
    if len(done) < NEED:
        return {TEST: {"status": "not_ready", "bets": len(done)}}
    done = done[:NEED]
    roi, (lo, hi) = base.roi(done), base.boot(done)
    result = {"experiment": EXPERIMENT, "test": TEST, "evaluated_at": datetime.now(timezone.utc).isoformat(),
              "n_bets": len(done), "days": len({r["day"] for r in done}),
              "hit_rate": sum(r["state"] == "won" for r in done) / len(done), "roi": roi, "ci95": [lo, hi], "pass": lo > 0, "withdraw": round(roi, 9) < WITHDRAW_ROI}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return {TEST: result}
