"""Shrink-to-market paper forward test (EXP-20261201-04, pre-registered 2026-11-30/12-01, designed by Astra).

Question: does pulling the model almost entirely onto the de-vigged market price
predict props better than the raw model, and better than the market alone?

Rule (frozen; changing any part = a new experiment):
  candidate = 0.9 * market_prob_fair + 0.1 * model_prob_raw
  inputs    = ``shrink_forward_obs``: the FIRST pre-match pricing of each prop (model, quote and
              de-vig from one row, one instant; see ``store/shrink_obs.py``). Never later or in-play.
  universe  = every formally priced prop with scorecard = 1, match_date >= 2026-12-01, settled WON/LOST
              (VOID dropped). Outcome y = 1 for WON.
  metric    = per sample-day mean Brier. A sample-day is a match_date with >= 1 settled obs and no
              PENDING obs left (or older than ``STALE_DAYS``, then leftovers are dropped).
  compare   = d_model  = candidate - current model (model_prob_raw)
              d_market = candidate - pure market (market_prob_fair)
  judge     = ONCE, the first time there are >= 40 sample-days, on the FIRST 40 days by date
              (later days never enter). Day-cluster bootstrap of the mean daily difference,
              4000 draws, seed 20261201, 95% percentile CI.
              SUPPORTED  both upper bounds < 0
              REJECTED   d_model lower bound > 0 (candidate worse than the current model)
              UNDECIDED  otherwise
              If today > 2027-01-31 with fewer than 40 days: UNDECIDED (insufficient days), judged on what exists.
  blind     = until judged only counts are available; Brier is never computed or shown. The verdict is
              locked in ``shrink_forward_verdict`` (single row, INSERT OR IGNORE).
Descriptive only, never part of the verdict: the blended ``model_prob`` Brier.
The test never changes the model; going live is Kelvin's decision.
"""
from __future__ import annotations

import json
import random
import sqlite3
from datetime import date, datetime, timedelta, timezone

from tennis_wc.store import shrink_obs

EXPERIMENT = "EXP-20261201-04"
START_DATE = "2026-12-01"          # match_date >= this (earlier days excluded)
MIN_DAYS = 40
LATEST_JUDGE_DATE = "2027-01-31"
STALE_DAYS = 7
SHRINK_MARKET_WEIGHT = 0.9
BOOTSTRAP_DRAWS = 4000
BOOTSTRAP_SEED = 20261201

VERDICT_SCHEMA = """
CREATE TABLE IF NOT EXISTS shrink_forward_verdict (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    judged_at TEXT NOT NULL,
    verdict TEXT NOT NULL,
    reason TEXT NOT NULL,
    n_days INTEGER NOT NULL,
    n_obs INTEGER NOT NULL,
    first_day TEXT,
    last_day TEXT,
    detail_json TEXT NOT NULL
)
"""


def ensure_schema(conn) -> None:
    """Create tables; on a read-only connection (status CLI) quietly skip."""
    try:
        shrink_obs.ensure_schema(conn)
        conn.execute(VERDICT_SCHEMA)
    except sqlite3.OperationalError:
        pass


def _has(conn, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def candidate_prob(market_fair: float, model_raw: float) -> float:
    return SHRINK_MARKET_WEIGHT * market_fair + (1.0 - SHRINK_MARKET_WEIGHT) * model_raw


def _settled_rows(conn, today: str) -> list[dict]:
    """Settled scorecard obs on/after START_DATE, only for complete days."""
    ensure_schema(conn)
    if not (_has(conn, "shrink_forward_obs") and _has(conn, "prop_tracker")):
        return []
    stale_before = (date.fromisoformat(today) - timedelta(days=STALE_DAYS)).isoformat()
    try:
        rows = _query_obs(conn)
    except sqlite3.OperationalError:  # prop_tracker not in the expected shape (e.g. minimal test fixtures)
        return []
    pending_days = {r["match_date"] for r in rows if r["status"] == "PENDING" and r["match_date"] >= stale_before}
    return [dict(r) for r in rows if r["status"] in ("WON", "LOST") and r["match_date"] not in pending_days]


def _query_obs(conn):
    return conn.execute(
        "SELECT o.match_date, o.model_prob_raw AS raw, o.market_prob_fair AS fair, o.model_prob_blended AS blended, "
        "p.result_status AS status FROM shrink_forward_obs o JOIN prop_tracker p ON p.prop_key = o.prop_key "
        "WHERE o.scorecard = 1 AND o.match_date >= ? ORDER BY o.match_date", (START_DATE,)).fetchall()


def counts(conn, today: str) -> dict:
    """The only numbers visible before judgement."""
    ensure_schema(conn)
    settled = _settled_rows(conn, today)
    if not _has(conn, "shrink_forward_obs"):
        return {"obs_frozen": 0, "obs_settled": 0, "sample_days": 0}
    total = conn.execute("SELECT COUNT(*) FROM shrink_forward_obs WHERE scorecard=1 AND match_date >= ?",
                         (START_DATE,)).fetchone()[0]
    return {"obs_frozen": int(total), "obs_settled": len(settled), "sample_days": len({r["match_date"] for r in settled})}


def _daily_diffs(rows: list[dict], days: list[str]) -> tuple[list[float], list[float], dict]:
    by_day: dict[str, list[dict]] = {d: [] for d in days}
    for r in rows:
        if r["match_date"] in by_day:
            by_day[r["match_date"]].append(r)
    d_model, d_market = [], []
    acc = {"cand": 0.0, "model": 0.0, "market": 0.0}
    for d in days:
        rs = by_day[d]
        n = len(rs)
        brier = {"cand": 0.0, "model": 0.0, "market": 0.0}
        for r in rs:
            y = 1.0 if r["status"] == "WON" else 0.0
            brier["cand"] += (candidate_prob(r["fair"], r["raw"]) - y) ** 2 / n
            brier["model"] += (r["raw"] - y) ** 2 / n
            brier["market"] += (r["fair"] - y) ** 2 / n
        d_model.append(brier["cand"] - brier["model"])
        d_market.append(brier["cand"] - brier["market"])
        for k in acc:
            acc[k] += brier[k] / len(days)
    return d_model, d_market, acc


def _bootstrap(diffs: list[float]) -> tuple[float, float]:
    rng = random.Random(BOOTSTRAP_SEED)
    n = len(diffs)
    draws = sorted(sum(rng.choice(diffs) for _ in range(n)) / n for _ in range(BOOTSTRAP_DRAWS))
    return draws[int(0.025 * BOOTSTRAP_DRAWS)], draws[int(0.975 * BOOTSTRAP_DRAWS) - 1]


def decide(rows: list[dict], days: list[str]) -> dict:
    """Pure verdict function on the given sample-days (used for the locked judgement)."""
    d_model, d_market, acc = _daily_diffs(rows, days)
    if not days:
        return {"verdict": "UNDECIDED", "n_days": 0}
    m_lo, m_hi = _bootstrap(d_model)
    k_lo, k_hi = _bootstrap(d_market)
    if m_hi < 0 and k_hi < 0:
        verdict = "SUPPORTED"
    elif m_lo > 0:
        verdict = "REJECTED"
    else:
        verdict = "UNDECIDED"
    n_obs = sum(1 for r in rows if r["match_date"] in set(days))
    return {"verdict": verdict, "n_days": len(days), "n_obs": n_obs,
            "mean_brier": {k: round(v, 6) for k, v in acc.items()},
            "d_model": {"mean": sum(d_model) / len(d_model), "ci": [m_lo, m_hi]},
            "d_market": {"mean": sum(d_market) / len(d_market), "ci": [k_lo, k_hi]}}


def locked_verdict(conn) -> dict | None:
    ensure_schema(conn)
    if not _has(conn, "shrink_forward_verdict"):
        return None
    r = conn.execute("SELECT * FROM shrink_forward_verdict WHERE id = 1").fetchone()
    if r is None:
        return None
    out = dict(r)
    out["detail"] = json.loads(out.pop("detail_json"))
    return out


def judge_if_due(conn, today: str, now: datetime | None = None) -> dict | None:
    """Judge once (>= 40 days, or the deadline passed); returns the locked row only when THIS call judged."""
    ensure_schema(conn)
    if locked_verdict(conn) is not None:
        return None
    rows = _settled_rows(conn, today)
    days = sorted({r["match_date"] for r in rows})
    if len(days) >= MIN_DAYS:
        days = days[:MIN_DAYS]
        reason = "reached_min_days"
    elif today > LATEST_JUDGE_DATE:
        reason = "insufficient_days_at_deadline"
    else:
        return None
    detail = decide(rows, days)
    if reason != "reached_min_days":
        detail["verdict"] = "UNDECIDED"
    detail["reason"] = reason
    now = now or datetime.now(timezone.utc)
    blended = [r for r in rows if r["match_date"] in set(days) and r["blended"] is not None]
    if blended:
        detail["descriptive_blended_brier"] = round(sum(
            (r["blended"] - (1.0 if r["status"] == "WON" else 0.0)) ** 2 for r in blended) / len(blended), 6)
    cur = conn.execute(
        "INSERT OR IGNORE INTO shrink_forward_verdict (id, judged_at, verdict, reason, n_days, n_obs, first_day, "
        "last_day, detail_json) VALUES (1,?,?,?,?,?,?,?,?)",
        (now.isoformat(), detail["verdict"], reason, len(days), detail.get("n_obs", 0),
         days[0] if days else None, days[-1] if days else None, json.dumps(detail, ensure_ascii=False)))
    conn.commit()
    return locked_verdict(conn) if cur.rowcount == 1 else None


def status(conn, today: str) -> dict:
    """Blind status: counts only until the verdict is locked."""
    out = {"experiment": EXPERIMENT, "start_date": START_DATE, "min_days": MIN_DAYS,
           "latest_judge_date": LATEST_JUDGE_DATE, **counts(conn, today)}
    locked = locked_verdict(conn)
    if locked is None:
        out["state"] = "blind"
        return out
    out["state"] = "judged"
    out["verdict"] = locked["verdict"]
    out["detail"] = locked["detail"]
    return out
