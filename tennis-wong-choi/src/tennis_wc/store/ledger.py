"""The ledger: one ``prop_tracker`` row per priced prop side.

A row is upserted only while PENDING, and a post-start write never replaces a
pre-match price (``is_point_in_time`` is stamped at write and only downgrades).
"""
from __future__ import annotations

import json
from datetime import datetime

POINT_IN_TIME, POST_START, UNVERIFIABLE = 1, 0, None


def classify_point_in_time(recorded_at: str | None, start_time_utc: str | None) -> int | None:
    """1 if recorded before the start, 0 after, None if either time is unusable."""
    if not start_time_utc or not recorded_at:
        return UNVERIFIABLE
    try:
        captured = datetime.fromisoformat(str(recorded_at).replace("Z", "+00:00"))
        start = datetime.fromisoformat(str(start_time_utc).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return UNVERIFIABLE
    if captured.tzinfo is None or start.tzinfo is None:
        return UNVERIFIABLE
    return POINT_IN_TIME if captured < start else POST_START


_GAME_CONTRACTS = {
    "player_games": "player_total_games",
    "player_game_margin": "player_game_handicap",
    "player_first_set_game_margin": "player_first_set_game_handicap",
}


def _same_fixture_player(conn, original, meta, side):
    from tennis_wc.sources.entity_mapping import proven_merge_target

    current = meta[f"player_{side}_id"]
    return type(original) is int and (
        original == current or
        proven_merge_target(conn, original, meta[f"{side}_name"], meta[f"{side}_tour"]) == current
    )


def _original_game_quote(conn, prop, meta):
    from tennis_wc.model.features.market import decimal_price
    from tennis_wc.store.evidence import read_evidence

    evidence = read_evidence(prop["pricing_evidence_json"]) or {}
    quote = evidence.get("quote")
    price = decimal_price(quote.get("odds")) if isinstance(quote, dict) else None
    if (price is None or quote.get("match_id") != prop["match_id"]
            or evidence.get("quote_status", "OBSERVED") != "OBSERVED"
            or round(price, 3) != decimal_price(prop["decimal_odds"])):
        return None
    if any(prop[key] is None or prop[key] != quote.get(field) for key, field in (
            ("feed_market_key", "market_key"), ("feed_market_name", "market_name"),
            ("feed_selection_name", "selection_name"), ("feed_line", "line"))):
        return None
    fixture = evidence.get("fixture")
    if fixture is not None and (not isinstance(fixture, dict) or fixture.get("id") != prop["match_id"]
            or any(not _same_fixture_player(conn, fixture.get(f"player_{s}_id"), meta, s) for s in ("a", "b"))):
        return None
    return quote


def verified_game_contract(conn, p) -> bool:
    """Verify the original period, player, side and line of an unsettled games prop."""
    from tennis_wc.pricing.families import family_for_market
    from tennis_wc.pricing.quotes import half_line, named_player, quote_side, spread_selection

    family = _GAME_CONTRACTS.get(p["prop_scope"])
    internal = family_for_market(p["market_key"])
    if family is None and internal not in _GAME_CONTRACTS.values():
        return True
    if family != internal or p["side"] not in ("over", "under") or not half_line(p["line"]):
        return False
    meta = conn.execute("""SELECT m.player_a_id,m.player_b_id,a.name AS a_name,b.name AS b_name,
        a.tour AS a_tour,b.tour AS b_tour
        FROM matches m JOIN players a ON a.id=m.player_a_id JOIN players b ON b.id=m.player_b_id
        WHERE m.id=?""", (p["match_id"],)).fetchone()
    quote = _original_game_quote(conn, p, meta) if meta else None
    if quote is None:
        return False
    over = p["side"] == "over"
    # Both handicap sides settle on A's margin. A's feed handicap has the opposite sign.
    line = -p["line"] if over and family != "player_total_games" else p["line"]
    if quote["line"] != line:
        return False
    # A featured pick can retain an earlier label for the same contract.
    labels = [(quote["market_key"], quote["market_name"], quote["selection_name"])]
    for pick in conn.execute("""SELECT feed_market_name, feed_selection_name, frozen_evidence_json
                                FROM featured_picks WHERE prop_id=?""", (p["id"],)):
        labels.append((quote["market_key"], pick["feed_market_name"], pick["feed_selection_name"]))
        if pick["frozen_evidence_json"] is not None:
            try:
                original = json.loads(pick["frozen_evidence_json"])["prop"]
                if any(original[key] != p[key] for key in
                       ("match_id", "market_key", "prop_scope", "line", "side")):
                    return False
                subject = next((s for s in ("a", "b") if meta[f"player_{s}_id"] == p["subject_player_id"]), None)
                if subject is None or not _same_fixture_player(conn, original["subject_player_id"], meta, subject):
                    return False
                frozen = _original_game_quote(conn, original, meta)
            except (KeyError, TypeError, ValueError):
                return False
            if frozen is None or frozen["line"] != line:
                return False
            labels.append((frozen["market_key"], frozen["market_name"], frozen["selection_name"]))
    for key, market_name, selection in labels:
        if not market_name or not selection or family_for_market(key, market_name) != family:
            return False
        if family == "player_total_games":
            player_id, _ = named_player(meta, market_name, family)
            parts = selection.lower().split()
            if player_id is None or player_id != p["subject_player_id"] or not parts or parts[0] != p["side"]:
                return False
            if len(parts) > 1 and (len(parts) != 2 or not half_line(parts[1]) or float(parts[1]) != line):
                return False
        else:
            player, handicap, _ = spread_selection(selection)
            expected = "a" if over else "b"
            if p["subject_player_id"] != meta["player_a_id"] or handicap != line or quote_side(player, meta) != expected:
                return False
    return True


def record_rows(conn, rows: list[dict], now: str) -> int:
    """Upsert priced rows (from ``pricing.props.price_date``); returns rows written."""
    from tennis_wc.pricing.families import family_for_market

    written = 0
    if rows and not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    for row in rows:
        fixture = conn.execute("SELECT player_a_id, player_b_id, fixture_status, start_time_utc "
                               "FROM matches WHERE id=?", (row["match_id"],)).fetchone()
        if fixture is None:
            raise ValueError(f"Prop fixture not found: {row['match_id']}")
        if fixture["player_a_id"] == fixture["player_b_id"]:
            raise ValueError(f"Prop fixture lists the same player twice: {row['match_id']}")
        if row["subject_player_id"] is not None and row["subject_player_id"] not in (
                fixture["player_a_id"], fixture["player_b_id"]):
            raise ValueError(f"Prop subject is outside fixture: {row['match_id']}/{row['subject_player_id']}")
        if fixture["fixture_status"] != "ACTIVE":
            raise ValueError(f"Prop fixture is inactive: {row['match_id']}")
        prop_key = f"{row['match_id']}|{row['market_key']}|{row['selection']}"
        if row["prop_scope"] in _GAME_CONTRACTS or family_for_market(row["market_key"]) in _GAME_CONTRACTS.values():
            original = conn.execute("SELECT * FROM prop_tracker WHERE prop_key=? AND result_status='PENDING'",
                                    (prop_key,)).fetchone()
            if original is not None and (
                    not verified_game_contract(conn, original)
                    or not verified_game_contract(conn, {**row, "id": original["id"]})):
                continue
        point_in_time = classify_point_in_time(now, fixture["start_time_utc"])
        conn.execute("""
            INSERT INTO prop_tracker (
                prop_key, match_id, match_date, match_label, market_key, line, selection,
                side, prop_scope, subject_player_id, decimal_odds, model_prob,
                model_prob_raw, temper_strength,
                market_prob_fair, blended_prob, edge, ev, predicted_mean, stake_units,
                is_value, result_status, profit_loss_units, actual_value,
                recorded_at, updated_at, settled_at,
                feed_market_key, feed_market_name, feed_selection_name, feed_line,
                is_point_in_time, pricing_evidence_json, priced_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'PENDING',NULL,NULL,?,?,NULL,?,?,?,?,?,?,?)
            ON CONFLICT(prop_key) DO UPDATE SET
                pricing_evidence_json=excluded.pricing_evidence_json, priced_at=excluded.priced_at,
                decimal_odds=excluded.decimal_odds, model_prob=excluded.model_prob,
                model_prob_raw=excluded.model_prob_raw, temper_strength=excluded.temper_strength,
                market_prob_fair=excluded.market_prob_fair, blended_prob=excluded.blended_prob,
                edge=excluded.edge, ev=excluded.ev, predicted_mean=excluded.predicted_mean,
                stake_units=excluded.stake_units, is_value=excluded.is_value,
                updated_at=excluded.updated_at,
                feed_market_key=COALESCE(excluded.feed_market_key, prop_tracker.feed_market_key),
                feed_market_name=COALESCE(excluded.feed_market_name, prop_tracker.feed_market_name),
                feed_selection_name=COALESCE(excluded.feed_selection_name, prop_tracker.feed_selection_name),
                feed_line=COALESCE(excluded.feed_line, prop_tracker.feed_line),
                is_point_in_time=CASE
                    WHEN excluded.is_point_in_time IS NULL OR prop_tracker.is_point_in_time IS NULL THEN NULL
                    ELSE MIN(excluded.is_point_in_time, prop_tracker.is_point_in_time) END
            WHERE prop_tracker.result_status = 'PENDING'
              AND NOT (prop_tracker.is_point_in_time = 1 AND excluded.is_point_in_time = 0)
            """, (
            prop_key, row["match_id"],
            row["match_date"], row["match_label"], row["market_key"], row["line"], row["selection"],
            row["side"], row["prop_scope"], row["subject_player_id"], row["decimal_odds"],
            row["model_prob"], row["model_prob_raw"], row["temper_strength"],
            row["market_prob_fair"], row["blended_prob"], row["edge"], row["ev"],
            row["predicted_mean"], row["stake_units"], 1 if row["is_value"] else 0, now, now,
            row["feed_market_key"], row["feed_market_name"], row["feed_selection_name"],
            row["feed_line"], point_in_time, row["pricing_evidence_json"], now))
        written += 1
    conn.commit()
    return written
