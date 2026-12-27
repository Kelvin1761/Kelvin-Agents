"""精選 vs Betfair: a diagnostic benchmark (EXP-20261130-01). Never used to tune anything.

No 精選 family maps to Betfair MATCH_ODDS (game / set handicaps, win-a-set, first-set
winner, total games), so a per-pick "our odds vs Betfair closing" CLV cannot be
computed honestly. What Betfair can give for the match underlying each pick:

* its implied P(player A wins) at pick time (newest non-in-play price at/before
  `featured_at`, still seen within 30 min) and at close (last non-in-play price before
  the earlier of our start time and Betfair's market start, seen within 30 min of it);
* `move_subject` = close - pick for the player the pick backs (`subject_player_id`):
  positive = the sharp market moved towards our pick's player (a directional CLV proxy);
* `model_minus_close_subject` = our match-win model (latest `predictions` row made at/before
  `featured_at`) minus Betfair close, for the same player;
* once the match is settled, `winner_a` so model and Betfair close can be scored on the
  same matches (log loss).

Prices strictly after the start never enter. Rows are written once per pick (idempotent),
only for matches whose start has passed.
"""
from __future__ import annotations

import math
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from tennis_wc.select import sharp_forward as sf
from tennis_wc.sources import betfair_prices as bf
from tennis_wc.pricing.families import family_for_market
from tennis_wc.store.results import conflicting_result_matches, result_agreement_clause

MAX_AGE = timedelta(minutes=30)

SCHEMA = """
CREATE TABLE IF NOT EXISTS betfair_clv (
    featured_id INTEGER PRIMARY KEY,
    match_id INTEGER NOT NULL UNIQUE,
    match_date TEXT NOT NULL,
    market_key TEXT,
    start_time_utc TEXT NOT NULL,
    featured_at TEXT NOT NULL,
    betfair_market_id TEXT NOT NULL,
    orientation TEXT NOT NULL,
    pick_snapshot_id INTEGER,
    close_snapshot_id INTEGER,
    bf_pick_p_a REAL,
    bf_close_p_a REAL,
    model_p_a REAL,
    subject_side TEXT,
    bf_pick_p_subject REAL,
    bf_close_p_subject REAL,
    move_subject REAL,
    model_minus_close_subject REAL,
    winner_a INTEGER,
    computed_at TEXT NOT NULL
)
"""


def ensure_schema(conn) -> None:
    bf.ensure_schema(conn)
    conn.execute(SCHEMA)


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _p_a(row: dict | None, orientation: str) -> float | None:
    p = bf.fair_a(row)
    if p is None:
        return None
    return p if orientation == "direct" else 1 - p


def pick_price(conn, market_id: str, featured_at: datetime, start: datetime) -> dict | None:
    """Nearest price at/before the pick time, and never at/after the start."""
    return bf.price_before(conn, market_id, min(featured_at, start - timedelta(seconds=1)), MAX_AGE)


def close_price(conn, market_id: str, start: datetime, market_start: datetime | None) -> dict | None:
    """Last pre-start, non-in-play price (closing proxy), fresh within MAX_AGE of the start."""
    cutoff = min(start, market_start) if market_start else start
    return bf.price_before(conn, market_id, cutoff - timedelta(seconds=1), MAX_AGE - timedelta(seconds=1))


def model_p_a(conn, match_id: int, player_a_id: int, featured_at: str) -> float | None:
    r = conn.execute(
        "SELECT selection_player_id, model_probability FROM predictions WHERE match_id = ? AND created_at <= ? "
        "AND model_probability IS NOT NULL ORDER BY id DESC LIMIT 1", (match_id, featured_at)).fetchone()
    if not r or r["selection_player_id"] is None:
        return None
    p = float(r["model_probability"])
    if abs(p - 0.5) <= 1e-12:  # exactly 0.5 = no model (same rule as pricing)
        return None
    return p if r["selection_player_id"] == player_a_id else 1 - p


def clv_math(bf_pick_a: float | None, bf_close_a: float | None, model_a: float | None,
             subject_side: str | None) -> dict:
    """Subject-oriented probabilities and the two differences."""
    def side(p):
        if p is None or subject_side is None:
            return None
        return p if subject_side == "a" else 1 - p
    pick, close, model = side(bf_pick_a), side(bf_close_a), side(model_a)
    return {"bf_pick_p_subject": pick, "bf_close_p_subject": close,
            "move_subject": None if pick is None or close is None else close - pick,
            "model_minus_close_subject": None if model is None or close is None else model - close}


def _winner_a(conn, match_id: int, player_a_id: int) -> int | None:
    if not conn.execute(
        f"SELECT 1 FROM matches p WHERE p.id=? AND {result_agreement_clause('p', 'id')}",
        (match_id,),
    ).fetchone():
        return None
    winners = {r[0] for r in conn.execute(
        "SELECT winner_player_id FROM match_results WHERE match_id = ?", (match_id,)).fetchall()}
    if len(winners) != 1:
        return None
    w = winners.pop()
    return None if w is None else int(w == player_a_id)


def record(conn, now: datetime | None = None) -> dict:
    """Compute rows for started matches with a Betfair close; fill in winners once known."""
    now = now or datetime.now(timezone.utc)
    ensure_schema(conn)
    counts = {"new": 0, "no_market": 0, "no_close": 0, "winners": 0}
    picks = conn.execute(
        """SELECT f.id, f.match_id, f.match_date, f.market_key, f.featured_at, m.start_time_utc,
                  m.player_a_id, pa.name AS a_name, pb.name AS b_name, p.subject_player_id, p.side
           FROM featured_picks f
           JOIN matches m ON m.id = f.match_id
           JOIN players pa ON pa.id = m.player_a_id
           JOIN players pb ON pb.id = m.player_b_id
           LEFT JOIN prop_tracker p ON p.id = f.prop_id
           WHERE m.start_time_utc IS NOT NULL
             AND NOT EXISTS (SELECT 1 FROM betfair_clv c WHERE c.featured_id = f.id)""").fetchall()
    for r in picks:
        start = _utc(r["start_time_utc"])
        if start > now:
            continue
        found = sf.find_market(conn, {"start_time_utc": r["start_time_utc"],
                                      "a_name": r["a_name"], "b_name": r["b_name"]})
        if not found:
            counts["no_market"] += 1
            continue
        market_id, orientation = found
        mrow = conn.execute("SELECT market_start_utc FROM betfair_markets WHERE market_id = ?",
                            (market_id,)).fetchone()
        market_start = _utc(mrow["market_start_utc"]) if mrow and mrow["market_start_utc"] else None
        cutoff = min(start, market_start) if market_start else start
        close = close_price(conn, market_id, start, market_start)
        bf_close = _p_a(close, orientation)
        if bf_close is None:
            counts["no_close"] += 1
            continue
        pick = pick_price(conn, market_id, _utc(r["featured_at"]), cutoff)
        bf_pick = _p_a(pick, orientation)
        model = model_p_a(conn, r["match_id"], r["player_a_id"], r["featured_at"])
        side = None
        family = family_for_market(r["market_key"] or "")
        if family in {"player_game_handicap", "player_first_set_game_handicap", "player_set_handicap"}:
            side = {"over": "a", "under": "b"}.get(r["side"])
        elif family != "player_total_games" and r["subject_player_id"] is not None:
            m = conn.execute("SELECT player_a_id, player_b_id FROM matches WHERE id = ?", (r["match_id"],)).fetchone()
            side = "a" if r["subject_player_id"] == m["player_a_id"] else "b" if r["subject_player_id"] == m["player_b_id"] else None
        d = clv_math(bf_pick, bf_close, model, side)
        conn.execute(
            "INSERT OR IGNORE INTO betfair_clv (featured_id, match_id, match_date, market_key, start_time_utc, "
            "featured_at, betfair_market_id, orientation, pick_snapshot_id, close_snapshot_id, bf_pick_p_a, "
            "bf_close_p_a, model_p_a, subject_side, bf_pick_p_subject, bf_close_p_subject, move_subject, "
            "model_minus_close_subject, winner_a, computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r["id"], r["match_id"], r["match_date"], r["market_key"], r["start_time_utc"], r["featured_at"],
             market_id, orientation, pick["id"] if pick else None, close["id"], bf_pick, bf_close, model, side,
             d["bf_pick_p_subject"], d["bf_close_p_subject"], d["move_subject"], d["model_minus_close_subject"],
             None, bf.iso(now)))
        counts["new"] += 1
    for r in conn.execute("SELECT c.featured_id, c.match_id, m.player_a_id FROM betfair_clv c "
                          "JOIN matches m ON m.id = c.match_id WHERE c.winner_a IS NULL").fetchall():
        w = _winner_a(conn, r["match_id"], r["player_a_id"])
        if w is not None:
            conn.execute("UPDATE betfair_clv SET winner_a = ? WHERE featured_id = ?", (w, r["featured_id"]))
            counts["winners"] += 1
    conn.commit()
    return counts


def _logloss(p: float, won: int) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return -math.log(p if won else 1 - p)


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def summary(conn, since: str = "2000-01-01") -> dict:
    ensure_schema(conn)
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM betfair_clv WHERE match_date >= ? ORDER BY match_date, featured_id", (since,)).fetchall()]
    moves = [r["move_subject"] for r in rows if r["move_subject"] is not None]
    gaps = [r["model_minus_close_subject"] for r in rows if r["model_minus_close_subject"] is not None]
    # Re-evaluate result status even for previously recorded winners: a retirement
    # may arrive after the CLV row was written. Unknown status is not assumed normal.
    result_columns = {r[1] for r in conn.execute("PRAGMA table_info(match_results)")}
    def result_kind(match_id):
        if "score_json" not in result_columns:
            return "unknown"
        scores = conn.execute("SELECT score_json FROM match_results WHERE match_id = ?", (match_id,)).fetchall()
        if not scores:
            return "unknown"
        try:
            parsed = [json.loads(r[0]) for r in scores]
            if any(not isinstance(x, dict) for x in parsed):
                return "unknown"
            if any(x.get("retired") or x.get("walkover") or x.get("incomplete_scoreline") for x in parsed):
                return "incomplete"
            if any(
                x.get("player_a_sets") is not None
                and x.get("player_b_sets") is not None
                and int(x["player_a_sets"]) == int(x["player_b_sets"])
                for x in parsed
            ):
                return "incomplete"
            return "complete"
        except (TypeError, ValueError):
            return "unknown"
    kinds = {r["match_id"]: result_kind(r["match_id"]) for r in rows}
    # winner_a 只喺第一次見到單一勝方時寫入；之後第二個來源報相反勝方（或比分對唔上），
    # 呢場就變咗有爭議。同 store.results 嘅規矩一致：有爭議嘅賽果唔入分，當「結果狀態未知」。
    from tennis_wc.store.results import conflicting_result_matches
    disputed = conflicting_result_matches(conn) if "score_json" in result_columns else set()  # 冇 score_json 已經全部 unknown
    for match_id in kinds:
        if match_id in disputed:
            kinds[match_id] = "unknown"
    for r in rows:
        r["recorded_winner_a"] = r["winner_a"]
        match = conn.execute("SELECT player_a_id, player_b_id FROM matches WHERE id = ?", (r["match_id"],)).fetchone()
        if match and kinds[r["match_id"]] == "complete":
            winners = {w[0] for w in conn.execute("SELECT winner_player_id FROM match_results WHERE match_id = ?", (r["match_id"],))}
            r["winner_a"] = int(match[0] in winners) if len(winners) == 1 and next(iter(winners)) in (match[0], match[1]) else None
        else:
            r["winner_a"] = None
    both = [r for r in rows if r["winner_a"] is not None and r["model_p_a"] is not None
            and kinds[r["match_id"]] == "complete"]
    prediction_columns = {r[1] for r in conn.execute("PRAGMA table_info(predictions)")}
    raw_gaps = []
    raw_scored = []
    if "pricing_json" in prediction_columns:
        for r in rows:
            pred = conn.execute("SELECT pricing_json FROM predictions WHERE match_id = ? AND created_at <= ? "
                                "AND model_probability IS NOT NULL ORDER BY id DESC LIMIT 1",
                                (r["match_id"], r["featured_at"])).fetchone()
            try:
                raw = float(json.loads(pred[0])["pricing"]["model"]["player_a_probability"])
                if not 0 <= raw <= 1:
                    continue
            except (TypeError, ValueError, KeyError):
                continue
            if r["subject_side"] in ("a", "b") and r["bf_close_p_subject"] is not None:
                raw_gaps.append((raw if r["subject_side"] == "a" else 1 - raw) - r["bf_close_p_subject"])
            if r in both:
                raw_scored.append(_logloss(raw, r["winner_a"]))
    delayed = [conn.execute("SELECT delayed FROM betfair_price_snapshots WHERE id = ?", (r["close_snapshot_id"],)).fetchone() for r in rows]
    ll_model = [_logloss(r["model_p_a"], r["winner_a"]) for r in both]
    ll_bf = [_logloss(r["bf_close_p_a"], r["winner_a"]) for r in both]
    weeks: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        if r["move_subject"] is not None:
            y, w, _ = datetime.fromisoformat(r["match_date"]).isocalendar()
            weeks[f"{y}-W{w:02d}"].append(r["move_subject"])
    return {
        "since": since, "n": len(rows), "n_move": len(moves),
        "mean_move": _mean(moves), "pct_positive": (sum(m > 0 for m in moves) / len(moves)) if moves else None,
        "mean_model_minus_close": _mean(gaps), "mean_raw_model_minus_close": _mean(raw_gaps), "n_raw_model": len(raw_gaps), "logloss_raw_model": _mean(raw_scored), "n_raw_scored": len(raw_scored), "n_scored": len(both),
        "n_incomplete": sum(kinds[r["match_id"]] == "incomplete" for r in rows),
        "n_result_unknown": sum(r["recorded_winner_a"] is not None and kinds[r["match_id"]] == "unknown" for r in rows),
        "n_close_delayed": sum(x is not None and x[0] == 1 for x in delayed),
        "n_close_delay_known": sum(x is not None and x[0] is not None for x in delayed),
        "logloss_model": _mean(ll_model), "logloss_betfair_close": _mean(ll_bf),
        "by_week": {w: {"n": len(v), "mean_move": _mean(v), "pct_positive": sum(x > 0 for x in v) / len(v)}
                    for w, v in sorted(weeks.items())},
    }


def format_summary(s: dict) -> str:
    def pct(x, signed=True):
        return "—" if x is None else (f"{x:+.2%}" if signed else f"{x:.1%}")

    def f4(x):
        return "—" if x is None else f"{x:.4f}"
    lines = [f"精選 vs Betfair 收市價診斷（只診斷，唔用嚟調模型）｜自 {s['since']}",
             f"配到 Betfair 收市價嘅精選：{s['n']}（有所押球員方向：{s['n_move']}）",
             f"Betfair 由落注到收市向我哋所押球員移動：平均 {pct(s['mean_move'])}｜正數 {pct(s['pct_positive'], False)}",
             f"原始模型減 Betfair 收市（所押球員）：平均 {pct(s['mean_raw_model_minus_close'])}（{s['n_raw_model']} 場）",
             f"定價用機率減 Betfair 收市（所押球員）：平均 {pct(s['mean_model_minus_close'])}",
             f"原始模型 log loss：{f4(s['logloss_raw_model'])}（{s['n_raw_scored']} 場）",
             f"收市價延遲：{s['n_close_delayed']}／{s['n_close_delay_known']}（已知狀態）；退賽／未完成 {s['n_incomplete']}，結果狀態未知 {s['n_result_unknown']}",
             f"已結算同場比較 log loss（{s['n_scored']} 場）：定價用機率 {f4(s['logloss_model'])} 對 Betfair 收市 {f4(s['logloss_betfair_close'])}",
             "每週："]
    for w, v in s["by_week"].items():
        lines.append(f"  {w}  n={v['n']}  平均移動 {pct(v['mean_move'])}  正數 {pct(v['pct_positive'], False)}")
    return "\n".join(lines)
