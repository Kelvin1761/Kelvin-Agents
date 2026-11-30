"""精選 shadow arms: paper-only variants of the 精選 rule, frozen like the real thing.

Pre-registered 2026-11-16 (EXP-20261116-14) before any pick was written:

  cap3   the 精選 rule unchanged, except a candidate's odds must be < 3.0.
         Why: on the odds >= 3 rows the model put ~0.5 where the de-vigged
         market put ~0.2 and the result matched the market (EXP-20261116-08),
         and ranking by raw edge lifts exactly those rows to the top.

Pre-registered 2026-11-20 (EXP-20261120-51) before any pick was written:

  no_game_hcp  the 精選 rule unchanged, except full-match game handicap
         (player_game_handicap) is never a candidate. First-set game handicap
         stays in. Why: the one family negative both before launch (349 value
         bets, -15.8% [-31.6, +0.6], EXP-20261105-10) and in the forward test
         (29 settled, -37.9% [-68.9, -6.6], EXP-20261120-50). The forward number
         was seen before this arm was registered, so this arm is the test of it.

Pre-registered 2026-11-25 (EXP-20261125-10) before any pick was written:

  max_disagree20  the 精選 rule unchanged, except a candidate's edge (model
         probability minus de-vigged fair market probability, prop_tracker.edge,
         the same number 精選 ranks by) must be <= 0.20. Why: read-only diagnosis
         2026-11-25 found 精選 suffers winner's curse -- the biggest edges are
         mostly model noise, and edge >= 0.20 buckets ran ROI ~ -20%. Expected
         to cut losses, not to create an edge.

Pre-registered 2026-12-01 (EXP-20261201-09) before any pick was written:

  shrunk_edge  select with the SHRUNK probability. Same candidate pool and
         the same live data-completeness gate (featured.data_complete) as the
         CURRENT live 精選, but a candidate's value flag, edge and EV are
         re-computed from ``blended_prob`` (market.blend of raw model and the
         de-vigged fair price) instead of ``model_prob_raw``, with exactly the
         pricing formulas: edge = blended - fair, ev = blended * odds - 1
         (both rounded to 4 dp), ``families.is_value_selection`` (min edge,
         EV > 0, odds band) and ``featured.meets_formal_profile`` (probability
         floor on the blended probability). Ranked by the blended edge
         (edge, ev, odds), one per match, 10 a day. NOTE: unlike the other arms
         (old no-gate pool), this arm is gate + shrunk edge, so it compares to
         live (gate + raw edge), not to the old rule. Why: the raw model
         overestimates when above the market (EXP-20261201-04).

A shadow arm is never sent, never shown on the dashboard and never accepts a
live bet; its picks are written to ``featured_shadow_picks`` at the same
moment the real 精選 runs (21:00 / 23:00 / 09:00), with the same freeze and
top-up rules, so both arms see the same candidates at the same prices.

Verdict: the same pre-registered rule as the real arm (featured.forward_verdict,
250 then 600 settled). Secondary, descriptive only: the real arm's ROI over the
same match dates. Changing the arm after looking = a new arm with a new name.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone

from tennis_wc.select import featured


@dataclass(frozen=True)
class ShadowArm:
    name: str
    max_odds_exclusive: float
    experiment: str
    excluded_families: frozenset = frozenset()
    label: str = ""  # one line for the dashboard; the rule itself is the fields above
    max_disagreement: float | None = None  # keep only edge <= this (None = no limit)
    shrunk_edge: bool = False  # re-evaluate edge/EV on blended_prob and require the data gate


ARM_LABELS = {
    "cap3": "唔揀賠率 3.0 或以上",
    "no_game_hcp": "唔揀全場讓局",
    "max_disagree20": "唔揀模型同市場差距 >20pp",
    "shrunk_edge": "用收縮後機率揀注（edge／EV 用 blended_prob 計）",
    "no_data_gate": "冇數據完整度門檻（舊規則；12-01 起 live 要兩位球員發球數據齊）",
}


ARMS: dict[str, ShadowArm] = {
    "cap3": ShadowArm("cap3", 3.0, "EXP-20261116-14", label=ARM_LABELS["cap3"]),
    "no_game_hcp": ShadowArm("no_game_hcp", float("inf"), "EXP-20261120-51",
                             frozenset({"player_game_handicap"}), label=ARM_LABELS["no_game_hcp"]),
    "max_disagree20": ShadowArm("max_disagree20", float("inf"), "EXP-20261125-10",
                                label=ARM_LABELS["max_disagree20"], max_disagreement=0.20),
    # 2026-11-30：live 加數據完整度門檻之後，紙上追蹤「冇門檻會揀咩」。
    "no_data_gate": ShadowArm("no_data_gate", float("inf"), "EXP-20261130-01", label=ARM_LABELS["no_data_gate"]),
    # 2026-12-01：同現行 live（數據門檻＋raw edge）比，只換做 blended edge。
    "shrunk_edge": ShadowArm("shrunk_edge", float("inf"), "EXP-20261201-09", label=ARM_LABELS["shrunk_edge"],
                             shrunk_edge=True),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS featured_shadow_picks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    arm TEXT NOT NULL,
    prop_id INTEGER NOT NULL,
    match_id INTEGER NOT NULL,
    match_date TEXT NOT NULL,
    rank INTEGER NOT NULL,
    run_label TEXT NOT NULL,
    market_key TEXT NOT NULL,
    selection TEXT NOT NULL,
    match_label TEXT,
    start_time_utc TEXT NOT NULL,
    odds REAL NOT NULL,
    edge REAL,
    ev REAL,
    model_prob REAL,
    featured_at TEXT NOT NULL,
    UNIQUE(arm, match_id),
    UNIQUE(arm, prop_id)
)
"""


def ensure_schema(conn) -> None:
    conn.execute(SCHEMA)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_featured_shadow_arm_date "
        "ON featured_shadow_picks(arm, match_date)"
    )


def shrunk_candidates(candidates: list[featured.Candidate]) -> list[featured.Candidate]:
    """Re-evaluate the pool on blended_prob with the same formulas as pricing/props.py."""
    from tennis_wc.pricing.families import family_for_market, is_value_selection, value_profile_for_family

    out = []
    for c in candidates:
        if c.data_ok is not True or c.blended_prob is None or c.fair_prob is None:
            continue
        profile = value_profile_for_family(family_for_market(c.market_key or ""))
        edge = round(c.blended_prob - c.fair_prob, 4)
        ev = round(c.blended_prob * c.odds - 1.0, 4)
        if not is_value_selection(c.blended_prob, c.fair_prob, c.odds, profile):
            continue
        # data quality 已經喺候選池過咗同一條線，呢度傳 1.0 避免重複扣。
        if not featured.meets_formal_profile(c.market_key, c.blended_prob, c.blended_prob, c.odds, 1.0, edge, ev):
            continue
        out.append(replace(c, edge=edge, ev=ev, model_prob=c.blended_prob))
    return out


def arm_candidates(arm: ShadowArm, candidates: list[featured.Candidate]) -> list[featured.Candidate]:
    from tennis_wc.pricing.families import family_for_market

    if arm.shrunk_edge:
        candidates = shrunk_candidates(candidates)
    return [c for c in candidates if c.odds < arm.max_odds_exclusive
            and family_for_market(c.market_key, c.feed_market_name) not in arm.excluded_families
            and (arm.max_disagreement is None or c.edge <= arm.max_disagreement)]


def record(conn, match_date: str, run_label: str, now: datetime | None = None,
           *, candidates: list[featured.Candidate] | None = None) -> dict[str, list[dict]]:
    """Freeze new shadow picks for every arm; return the newly added rows per arm."""
    now = now or datetime.now(timezone.utc)
    ensure_schema(conn)
    # shadow arm 一律用冇數據門檻嘅候選池：現有 arm 嘅預先登記規則係「舊規則＋自己嘅篩選」，唔隨 live 改變。
    pool = candidates if candidates is not None else featured.candidates(conn, match_date, now, require_complete=False)
    added: dict[str, list[dict]] = {}
    for arm in ARMS.values():
        existing = conn.execute(
            "SELECT match_id, rank FROM featured_shadow_picks WHERE arm = ? AND match_date = ?",
            (arm.name, match_date),
        ).fetchall()
        taken = {int(r["match_id"]) for r in existing}
        next_rank = max((int(r["rank"]) for r in existing), default=0) + 1
        picks = featured.choose(arm_candidates(arm, pool), taken, featured.MAX_PER_DAY - len(existing))
        rows = []
        for offset, c in enumerate(picks):
            row = {
                "arm": arm.name, "prop_id": c.prop_id, "match_id": c.match_id,
                "match_date": match_date, "rank": next_rank + offset, "run_label": run_label,
                "market_key": c.market_key, "selection": c.selection, "match_label": c.match_label,
                "start_time_utc": c.start_time_utc, "odds": c.odds, "edge": c.edge, "ev": c.ev,
                "model_prob": c.model_prob, "featured_at": featured._iso(now),
            }
            conn.execute(
                f"INSERT OR IGNORE INTO featured_shadow_picks ({', '.join(row)}) "
                f"VALUES ({', '.join('?' for _ in row)})",
                tuple(row.values()),
            )
            rows.append(row)
        added[arm.name] = rows
    conn.commit()
    return added


def picks_with_results(conn, arm: str) -> list[dict]:
    ensure_schema(conn)
    rows = []
    for r in conn.execute(
        "SELECT s.*, p.result_status FROM featured_shadow_picks s "
        "LEFT JOIN prop_tracker p ON p.id = s.prop_id WHERE s.arm = ? "
        "ORDER BY s.match_date, s.rank", (arm,),
    ).fetchall():
        row = dict(r)
        row["unit_profit"] = featured.unit_profit(row.get("result_status"), float(row["odds"]))
        rows.append(row)
    return rows


def real_arm_same_dates(conn, shadow_rows: list[dict]) -> dict:
    """Descriptive comparison: the real 精選 over the match dates the shadow arm covers."""
    dates = sorted({r["match_date"] for r in shadow_rows})
    if not dates:
        return featured.performance([])
    real = [r for r in featured.picks_with_results(conn, since=dates[0], until=dates[-1])
            if r["match_date"] in set(dates)]
    return featured.performance(real)
