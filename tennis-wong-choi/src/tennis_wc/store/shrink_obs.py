"""Frozen first-pricing capture for the shrink-to-market forward test (EXP-20261201-04).

``prop_tracker`` rows are overwritten in place while PENDING, so after the fact the
first model probability and the first quote cannot be recovered. This table keeps
them: one row per ``prop_key``, written ``INSERT OR IGNORE`` at the moment the prop
is first priced (before the match starts), never updated. Later re-pricing, post-start
or in-play prices therefore can never reach it.

Captured from the same pricing row, so the model probability, the quote and the
de-vigged market probability come from one source and one instant:
  model_prob_raw    the model's own probability (before any blend)
  market_prob_fair  proportional de-vig of that same quote (``model.market.devig``)
  decimal_odds      the quote it came from

``scorecard`` = 0 for the second ("b") side that ``pricing.props._Side.rows`` writes
only when the model disagrees with the market; those rows are selected by the model,
so the pre-registered sample uses scorecard = 1 rows only.
"""
from __future__ import annotations

SCHEMA = """
CREATE TABLE IF NOT EXISTS shrink_forward_obs (
    prop_key TEXT PRIMARY KEY,
    match_id INTEGER NOT NULL,
    match_date TEXT NOT NULL,
    market_key TEXT NOT NULL,
    selection TEXT NOT NULL,
    prop_scope TEXT,
    start_time_utc TEXT,
    priced_at TEXT NOT NULL,
    decimal_odds REAL NOT NULL,
    model_prob_raw REAL NOT NULL,
    market_prob_fair REAL NOT NULL,
    model_prob_blended REAL,
    scorecard INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'live',
    captured_at TEXT NOT NULL
)
"""


def ensure_schema(conn) -> None:
    conn.execute(SCHEMA)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_shrink_obs_date ON shrink_forward_obs(match_date)")


def capture(conn, *, prop_key, row: dict, priced_at: str, point_in_time, start_time_utc, captured_at: str,
            source: str = "live") -> bool:
    """Freeze one first pricing. Only pre-match (point_in_time == 1) quotes with all inputs qualify."""
    if point_in_time != 1:
        return False
    try:
        raw, fair, odds = float(row["model_prob_raw"]), float(row["market_prob_fair"]), float(row["decimal_odds"])
    except (TypeError, ValueError, KeyError):
        return False
    if not (0 <= raw <= 1 and 0 < fair < 1 and odds > 1):
        return False
    ensure_schema(conn)
    blended = row.get("model_prob")
    cur = conn.execute(
        "INSERT OR IGNORE INTO shrink_forward_obs (prop_key, match_id, match_date, market_key, selection, "
        "prop_scope, start_time_utc, priced_at, decimal_odds, model_prob_raw, market_prob_fair, "
        "model_prob_blended, scorecard, source, captured_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (prop_key, row["match_id"], row["match_date"], row["market_key"], row["selection"], row.get("prop_scope"),
         start_time_utc, priced_at, odds, raw, fair, None if blended is None else float(blended),
         0 if row.get("scorecard_row") is False else 1, source, captured_at))
    return cur.rowcount == 1


def capture_unrevised_existing(conn, prop_key: str, captured_at: str) -> bool:
    """An existing row nobody has re-priced (updated_at == recorded_at) still holds its first pricing."""
    r = conn.execute(
        "SELECT p.*, m.start_time_utc AS m_start FROM prop_tracker p JOIN matches m ON m.id = p.match_id "
        "WHERE p.prop_key = ?", (prop_key,)).fetchone()
    if r is None or r["result_status"] != "PENDING" or r["recorded_at"] != r["updated_at"] or not r["priced_at"]:
        return False
    row = dict(r)
    row["scorecard_row"] = not _is_second_side(conn, r)
    return capture(conn, prop_key=prop_key, row=row, priced_at=r["priced_at"],
                   point_in_time=r["is_point_in_time"], start_time_utc=r["m_start"],
                   captured_at=captured_at, source="unrevised")


def _is_second_side(conn, r) -> bool:
    """Heuristic for rows written before capture existed: a value row with a non-value sibling quote."""
    if not r["is_value"] or r["prop_scope"] == "player_first_set_match":
        return False
    sibling = conn.execute(
        "SELECT 1 FROM prop_tracker WHERE match_id=? AND prop_scope=? AND feed_market_key IS ? "
        "AND feed_line IS ? AND is_value=0 AND prop_key<>? LIMIT 1",
        (r["match_id"], r["prop_scope"], r["feed_market_key"], r["feed_line"], r["prop_key"])).fetchone()
    return sibling is not None


def backfill_unrevised(conn, since_match_date: str, captured_at: str) -> int:
    """Daily safety net: rows priced before capture shipped and never re-priced since."""
    ensure_schema(conn)
    keys = [r[0] for r in conn.execute(
        "SELECT p.prop_key FROM prop_tracker p LEFT JOIN shrink_forward_obs o ON o.prop_key = p.prop_key "
        "WHERE o.prop_key IS NULL AND p.match_date >= ? AND p.recorded_at = p.updated_at", (since_match_date,))]
    n = sum(capture_unrevised_existing(conn, k, captured_at) for k in keys)
    conn.commit()
    return n
