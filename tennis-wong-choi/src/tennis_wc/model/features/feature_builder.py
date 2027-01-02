from __future__ import annotations

import json
from contextlib import closing
from datetime import date, datetime
from typing import Any

from tennis_wc.store.markets import current_market_clause, book_listing_clause
from tennis_wc.sources.fixture_versions import active_fixture_clause
from tennis_wc.sources.confirmed_metadata import curated_row_applies, historical_fixture_surface, is_doubles_competition
from tennis_wc.store.db import get_connection
from tennis_wc.model.history import active_clause
from tennis_wc.store.ranking_reads import PUBLISHED_RANKING_SOURCES, RankingReader
from tennis_wc.model.features.big_match import calculate_big_match_stats
from tennis_wc.model.features.bo_format import calculate_bo_format_stats, detect_match_format
from tennis_wc.model.features.common import datapoint, provenance, utc_now
from tennis_wc.model.history import as_of_clause, as_of_params
from tennis_wc.model.features.data_quality import validate_data_freshness
from tennis_wc.model.features.rank_reference import canonical_rank_references
from tennis_wc.model.features.head_to_head import calculate_head_to_head_stats
from tennis_wc.model.features.opponent_elo_buckets import calculate_player_elo_bucket_stats
from tennis_wc.model.features.opponent_rank_buckets import calculate_player_rank_bucket_stats
from tennis_wc.model.features.pressure import calculate_pressure_stats
from tennis_wc.model.features.round_performance import calculate_round_stats, normalise_round
from tennis_wc.model.features.surface_elo import get_surface_elo
from tennis_wc.model.features.tournament_level import calculate_tournament_level_stats


FEATURE_SET_VERSION = "stage3.v1"
RELIABLE_TOURNAMENT_METADATA_SOURCES = {
    "curated_tournament_metadata",
    "tennisdata_tournament_index",
    # Level/tour parsed from unambiguous circuit markers in Sportsbet's own
    # competition names ("... Challenger", "ITF ...", "UTR", "125K"). Level is
    # trustworthy; it never claims a surface (stored as NULL).
    "competition_name_heuristic",
    "bsd_tennis",
    "espn",
    "statsperform",
    "jeff_sackmann",
    "mock",
}


def _raw_meta(raw_response_id: int | None) -> dict:
    if raw_response_id is None:
        return {
            "source_provider": "missing",
            "source_endpoint": "missing",
            "source_timestamp": utc_now(),
            "raw_response_id": None,
            "warnings": ["missing_raw_response_id"],
        }
    with get_connection() as conn:
        row = conn.execute(
            "SELECT provider_name, endpoint, fetched_at FROM raw_api_responses WHERE id = ?",
            (raw_response_id,),
        ).fetchone()
    if not row:
        return {
            "source_provider": "missing",
            "source_endpoint": "missing",
            "source_timestamp": utc_now(),
            "raw_response_id": raw_response_id,
            "warnings": ["missing_raw_response"],
        }
    return provenance(row["provider_name"], row["endpoint"], row["fetched_at"], raw_response_id)


def _latest_history_prov(player_id: int) -> dict:
    with get_connection() as conn:
        row = conn.execute(
            f"""
            SELECT r.provider_name, r.endpoint, r.fetched_at, r.id
            FROM player_match_history h
            JOIN raw_api_responses r ON r.id = h.raw_response_id
            WHERE h.player_id = ? AND {active_clause("h")}
            ORDER BY r.fetched_at DESC
            LIMIT 1
            """,
            (player_id,),
        ).fetchone()
    if not row:
        return provenance("missing", "player_match_history", utc_now(), None, ["missing_player_history"])
    return provenance(row["provider_name"], row["endpoint"], row["fetched_at"], row["id"])


def _wrap_numeric_tree(value: Any, prov: dict) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return datapoint(value, prov)
    if isinstance(value, dict):
        warnings = value.get("warnings", [])
        wrapped = {}
        for key, val in value.items():
            if key == "warnings":
                continue
            next_prov = prov
            if warnings and key in {"matches", "sample_size"}:
                next_prov = prov | {"warnings": sorted(set([*prov.get("warnings", []), *warnings]))}
            wrapped[key] = _wrap_numeric_tree(val, next_prov)
        return wrapped
    if isinstance(value, list):
        return [_wrap_numeric_tree(item, prov) for item in value]
    return value


def _player_payload(player_id: int, opponent_id: int, match_context: dict, as_of_date: date, *,
                    persist_derived: bool = True, ranking_reader: RankingReader | None = None) -> dict:
    # One connection for the whole payload, closed on the way out: the as-of
    # lookups below run per player per match, so a connection each would be
    # both slow and a handle leak.
    conn = get_connection()
    try:
        return _build_player_payload(
            conn, player_id, opponent_id, match_context, as_of_date,
            persist_derived=persist_derived, ranking_reader=ranking_reader,
        )
    finally:
        conn.close()


def _build_player_payload(conn, player_id: int, opponent_id: int,
                          match_context: dict, as_of_date: date, *, persist_derived: bool = True,
                          ranking_reader: RankingReader | None = None, history_prov: dict | None = None,
                          history_level=None) -> dict:
    player = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
    if player is None:
        raise ValueError(f"Player not found: {player_id}")

    player_prov = _raw_meta(player["raw_response_id"])
    if history_prov is None:
        history_prov = _latest_history_prov(player_id)
    reader = ranking_reader if ranking_reader is not None else RankingReader(conn)
    rank_info = _rank_details(conn, player_id, as_of_date, player, reader=reader)
    rank_prov = _raw_meta(rank_info.get("raw_response_id"))
    rank_prov = {**rank_prov, "ranking_date": rank_info.get("ranking_date"),
                 "ranking_source_origin": rank_info.get("source_provider"),
                 "ranking_date_kind": ("publication" if rank_info.get("source_provider") in PUBLISHED_RANKING_SOURCES
                                       else "historical_or_unverified_reference"),
                 "warnings": sorted(set([*rank_prov.get("warnings", []), *rank_info.get("warnings", [])]))}
    if rank_info.get("selection_diagnostics"):
        rank_prov["ranking_selection_diagnostics"] = rank_info["selection_diagnostics"]
    surface = match_context["surface"]["value"]
    level = match_context["level"]["value"]
    round_name = match_context["round"]["value"]
    match_format = match_context["format"]["value"]

    start_time = (match_context.get("start_time_utc") or {}).get("value")
    rank_at = reader.historical_rank if ranking_reader is not None else None
    rank_buckets = calculate_player_rank_bucket_stats(player_id, surface, as_of_date, "LAST_52_WEEKS", persist=persist_derived,
                                                     start_time=start_time, ranking_reader=ranking_reader)
    elo_buckets = calculate_player_elo_bucket_stats(player_id, surface, as_of_date, "LAST_52_WEEKS", start_time=start_time)
    tournament_level = calculate_tournament_level_stats(player_id, level, surface, as_of_date, "LAST_52_WEEKS",
                                                        persist=persist_derived, start_time=start_time, rank_at=rank_at, history_level=history_level)
    round_stats = calculate_round_stats(player_id, round_name, level, surface, as_of_date, "LAST_52_WEEKS",
                                       persist=persist_derived, start_time=start_time, rank_at=rank_at, history_level=history_level)
    big_match = calculate_big_match_stats(player_id, surface, as_of_date, "LAST_52_WEEKS",
                                          persist=persist_derived, start_time=start_time, rank_at=rank_at)
    bo_format = calculate_bo_format_stats(player_id, match_format, surface, as_of_date, "LAST_52_WEEKS",
                                          persist=persist_derived, start_time=start_time, rank_at=rank_at)
    pressure = calculate_pressure_stats(player_id, surface, as_of_date, "LAST_52_WEEKS", start_time=start_time)
    h2h = calculate_head_to_head_stats(player_id, opponent_id, surface, as_of_date, start_time=start_time)
    rest_days = _rest_days(player_id, as_of_date, start_time=start_time)

    # As-of, not latest. players.overall_elo is one mutable number rewritten on
    # every rebuild with the rating computed over the WHOLE record, so reading
    # it while building a feature for a past match embeds that match's own
    # result. player_elo_history holds the rating as it stood before each date;
    # fall back to the mutable column only when no history exists for the
    # player, and mark the datapoint so the fallback is visible downstream.
    overall_elo, surface_elo, elo_as_of = _elo_as_of(conn, player_id, as_of_date, surface)
    if overall_elo is None:
        overall_elo = player["overall_elo"]
        surface_elo = get_surface_elo(player["surface_elo_json"], surface, overall_elo)
    elo_prov = _elo_provenance(player_prov, dict(player))
    if not elo_as_of and _unverified_rank_seed(conn, player_id, player, reader=reader):
        overall_elo = surface_elo = None
        elo_prov = {**elo_prov, "warnings": [*elo_prov.get("warnings", []), "rank_seed_source_date_unverified"]}
    if not elo_as_of and overall_elo is not None:
        elo_prov = {**elo_prov, "warnings": [*elo_prov.get("warnings", []), "elo_not_as_of"]}
    return {
        "id": datapoint(player_id, player_prov),
        "name": player["name"],
        "current_rank": datapoint(rank_info["rank"], rank_prov),
        "overall_elo": datapoint(overall_elo, elo_prov),
        "surface_elo": datapoint(surface_elo, elo_prov),
        "serve_return": {
            "note": "Stage 3 placeholder until serve-return provider mapping is confirmed.",
            "provenance": history_prov,
        },
        "recent_form": {
            "note": "Stage 3 placeholder until form model is implemented.",
            "provenance": history_prov,
        },
        "opponent_rank_buckets": _wrap_numeric_tree(rank_buckets, history_prov),
        "opponent_elo_buckets": _wrap_numeric_tree(elo_buckets, history_prov),
        "tournament_level_stats": _wrap_numeric_tree(tournament_level, history_prov),
        "round_stats": _wrap_numeric_tree(round_stats, history_prov),
        "big_match_stats": _wrap_numeric_tree(big_match, history_prov),
        "bo_format_stats": _wrap_numeric_tree(bo_format, history_prov),
        "pressure_stats": _wrap_numeric_tree(pressure, history_prov),
        "head_to_head": _wrap_numeric_tree(h2h, history_prov),
        "fatigue": {"status": "KNOWN" if rest_days is not None else "UNKNOWN", "rest_days": datapoint(rest_days, history_prov), "provenance": history_prov},
        "injury": {"risk": "UNKNOWN", "provenance": history_prov},
    }


def _unverified_rank_seed(conn, player_id, player, *, reader=None):
    from tennis_wc.sources.ingest_rankings import _rank_seed_elo
    reader = reader or RankingReader(conn)
    return reader.unverified_seed(player, _rank_seed_elo)


def _elo_provenance(player_prov: dict, player: dict) -> dict:
    has_rank_seed_shape = (
        player.get("overall_elo") is not None
        and player.get("current_rank") is not None
        and not player.get("surface_elo_json")
    )
    if player_prov.get("source_endpoint") != "/rankings" and not has_rank_seed_shape:
        return player_prov
    warnings = sorted(set([*player_prov.get("warnings", []), "rank_seed_elo"]))
    return player_prov | {"warnings": warnings}


def _elo_as_of(conn, player_id: int, as_of_date, surface: str | None):
    """(overall, surface, is_as_of) ratings recorded before ``as_of_date``."""
    from tennis_wc.model import elo_history

    stamp = as_of_date.isoformat() if hasattr(as_of_date, "isoformat") else str(as_of_date)
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='player_elo_history'"
    ).fetchone()
    if not exists:
        return None, None, False
    overall = elo_history.rating_as_of(conn, player_id, stamp)
    if overall is None:
        return None, None, False
    on_surface = elo_history.rating_as_of(
        conn, player_id, stamp, surface=(surface or "").strip().lower() or None
    )
    return overall, (on_surface if on_surface is not None else overall), True


# How stale a match may be and still accept `players.current_rank` as its
# as-of rank. Two days covers a card built the night before, plus the timezone
# spread between a tournament's local match date and a UTC ranking stamp.
CURRENT_RANK_FALLBACK_DAYS = 2


def _rank_as_of(conn, player_id: int, as_of_date, player) -> int | None:
    """Ranking published before the match, not the player's rank today.

    players.current_rank carries no as-of date at all, so every historical
    feature built from it used whatever the rank happened to be at build time.
    rankings_history has been populated all along (103,002 rows).

    2026-08-27: the unconditional fallback to `players.current_rank` was a
    look-ahead path, and lifting the ranking feed's 500-cap made it fire more
    often rather than less. Measured over the 5,748 player-sides on priced
    fixtures: 51.1% have a genuine as-of row, 29.9% have nothing, and **19.0%
    were being handed today's rank for a match already played** -- and that
    share grows with every improvement to `current_rank` coverage, which is the
    opposite of what a coverage fix should do.

    So the fallback now only applies to a match that has not meaningfully
    happened yet. A live card still gets a rank when the morning ranking
    refresh has not landed; a rebuilt historical snapshot gets None and says so,
    which is the honest input and the one the model should be graded on.
    """
    return _rank_details(conn, player_id, as_of_date, player)["rank"]


def _rank_details(conn, player_id, as_of_date, player, *, reader=None):
    stamp = as_of_date.isoformat() if hasattr(as_of_date, "isoformat") else str(as_of_date)
    reader = reader or RankingReader(conn)
    result = reader.select(player_id, stamp)
    if result["rank"] is not None:
        return result
    if _is_effectively_now(stamp) and reader.current_fallback_allowed(player_id, player):
        return {"rank": player["current_rank"], "raw_response_id": player["raw_response_id"],
                "warnings": [*result["warnings"], "ranking_current_fallback_unverified"]}
    return result


def _is_effectively_now(stamp: str) -> bool:
    """Is this as-of date close enough to today that today's rank IS the as-of
    rank? Anything older is history, and history must not read a mutable
    column."""
    try:
        as_of = date.fromisoformat(str(stamp)[:10])
    except ValueError:
        return False
    return 0 <= (as_of-date.today()).days <= CURRENT_RANK_FALLBACK_DAYS


def _rest_days(player_id: int, as_of_date: date, *, start_time: str | None = None) -> int | None:
    with get_connection() as conn:
        row = conn.execute(
            f"""
            SELECT MAX(match_date) AS last_match_date
            FROM player_match_history
            WHERE player_id = ?
              AND match_date < ?
              {as_of_clause()}
              AND {active_clause()}
            """,
            (player_id, as_of_date.isoformat(), *as_of_params(as_of_date.isoformat(), start_time)),
        ).fetchone()
    if not row or not row["last_match_date"]:
        return None
    return max(0, (as_of_date - date.fromisoformat(row["last_match_date"])).days)


def _match_context(match: dict, tournament: dict, tournament_level: dict, conn=None, as_of: str | None = None) -> dict:
    match_prov = _raw_meta(match["raw_response_id"])
    tournament_prov = _raw_meta(tournament_level["raw_response_id"])
    metadata_source = str(tournament_level.get("source_provider") or "")
    level = tournament_level["level"]
    surface = tournament_level["surface"]
    indoor_outdoor = tournament_level["indoor_outdoor"]
    outside_dates = metadata_source == "curated_tournament_metadata" and not curated_row_applies(
        conn, tournament_level, tournament["name"], match["tour"], match["match_date"], as_of
    )
    if outside_dates:
        tournament_prov = tournament_prov | {"warnings": sorted(set([
            *tournament_prov.get("warnings", []), "tournament_metadata_outside_confirmed_dates",
        ]))}
    if metadata_source not in RELIABLE_TOURNAMENT_METADATA_SOURCES or outside_dates:
        level = "UNKNOWN"
        surface = None
        indoor_outdoor = None
    base = {
        "tournament": datapoint(tournament["name"], tournament_prov),
        "tour": datapoint(match["tour"], match_prov),
        "level": datapoint(level, tournament_prov),
        "round": datapoint(normalise_round(match["round"]), match_prov),
        "surface": datapoint(surface, tournament_prov),
        "indoor_outdoor": datapoint(indoor_outdoor, tournament_prov),
        "match_date": datapoint(match["match_date"], match_prov),
        "start_time_utc": datapoint(match.get("start_time_utc"), match_prov),
    }
    base["format"] = datapoint(detect_match_format({
        "tour": match["tour"], "level": level, "round": match["round"],
    }), tournament_prov)
    return base


def _normalise_name(value: str | None) -> str:
    return " ".join(str(value or "").lower().strip().split())


def _market(match_id: int) -> dict:
    with get_connection() as conn:
        match = conn.execute(
            """
            SELECT p1.name AS player_a_name, p2.name AS player_b_name
            FROM matches m
            JOIN players p1 ON p1.id = m.player_a_id
            JOIN players p2 ON p2.id = m.player_b_id
            WHERE m.id = ?
            """,
            (match_id,),
        ).fetchone()
        odds_rows = conn.execute(
            f"""SELECT mo.* FROM market_odds_snapshots mo
            WHERE mo.match_id=? AND mo.market_key='match_winner'
              AND {current_market_clause()} ORDER BY mo.id DESC""",(match_id,)).fetchall()
    if not odds_rows:
        return _legacy_positional_market(match_id)
    if match is None:
        prov = _raw_meta(odds_rows[0]["raw_response_id"])
        return {"errors": ["odds_selection_mapping_failed"], "timestamp": datapoint(odds_rows[0]["fetched_at"], prov)}

    batches={(r['source_provider'],str(r['bookmaker']).strip().lower(),r['raw_response_id'],r['fetched_at']) for r in odds_rows}
    if len(batches)!=1 or len(odds_rows)!=2:
        return {'errors':['odds_snapshot_pair_unverified'],'mapping_status':datapoint('failed',_raw_meta(odds_rows[0]['raw_response_id']))}
    player_a_name = match["player_a_name"]
    player_b_name = match["player_b_name"]
    from tennis_wc.sources.ingest_odds import selection_side_for

    player_a_row=player_b_row=None
    for row in odds_rows:
        side=selection_side_for(player_a_name,player_b_name,row['selection_name'])
        if side=='player_a':
            player_a_row=row
        elif side=='player_b':
            player_b_row=row

    prov = _raw_meta(odds_rows[0]["raw_response_id"])
    if player_a_row is None or player_b_row is None:
        return {
            "bookmaker": datapoint(odds_rows[0]["bookmaker"], prov),
            "market": datapoint("match_winner", prov),
            "timestamp": datapoint(odds_rows[0]["fetched_at"], prov),
            "mapping_status": datapoint("failed", prov),
            "errors": ["odds_selection_mapping_failed"],
            "available_selections": [row["selection_name"] for row in odds_rows],
        }

    return {
        "bookmaker": datapoint(player_a_row["bookmaker"], prov),
        "market": datapoint("match_winner", prov),
        "player_a_odds": datapoint(player_a_row["odds"], prov),
        "player_b_odds": datapoint(player_b_row["odds"], prov),
        "player_a_open_odds": datapoint(None, prov),
        "player_b_open_odds": datapoint(None, prov),
        "player_a_selection_name": datapoint(player_a_row["selection_name"], prov),
        "player_b_selection_name": datapoint(player_b_row["selection_name"], prov),
        "timestamp": datapoint(max(player_a_row["fetched_at"], player_b_row["fetched_at"]), prov),
        "mapping_status": datapoint("verified", prov),
        "errors": [],
    }


def _legacy_positional_market(match_id: int) -> dict:
    with get_connection() as conn:
        row = conn.execute(
            f"""
            SELECT o.*
            FROM odds_snapshots o
            WHERE match_id = ? AND {current_market_clause('o','odds_snapshots')}
            ORDER BY fetched_at DESC
            LIMIT 1
            """,
            (match_id,),
        ).fetchone()
    if not row:
        return {}
    prov = _raw_meta(row["raw_response_id"])
    return {
        "bookmaker": datapoint(row["bookmaker"], prov),
        "market": datapoint(row["market"], prov),
        "player_a_odds": datapoint(row["player_a_odds"], prov),
        "player_b_odds": datapoint(row["player_b_odds"], prov),
        "player_a_open_odds": datapoint(row["player_a_open_odds"], prov),
        "player_b_open_odds": datapoint(row["player_b_open_odds"], prov),
        "timestamp": datapoint(row["fetched_at"], prov),
        "mapping_status": datapoint("legacy_positional_fallback", prov),
        "errors": [],
    }


def _market_at_decision(conn, match_id, price, as_of: str) -> dict:
    from tennis_wc.select.clean_price import _dt
    from tennis_wc.sources.fixture_versions import fixture_status_at

    if price is None:
        return {"errors": ["no_verified_prematch_price"]}
    decision = _dt(as_of)
    if decision is None or decision >= _dt(price["start"]):
        return {"errors": ["invalid_prematch_decision_time"]}
    # The provider timestamp alone does not establish when a backfill became visible.
    receipt = conn.execute("""
        SELECT o.created_at, r.fetched_at, r.created_at AS received_at,
               r.id, r.provider_name, r.endpoint, o.bookmaker, m.fixture_status
        FROM odds_snapshots o JOIN raw_api_responses r ON r.id=o.raw_response_id JOIN matches m ON m.id=?
        WHERE o.id=?""", (match_id, price["odds_id"])).fetchone()
    if receipt is None or any(t is None or t >= decision for t in map(_dt, (
        price["fetched_at"], receipt["created_at"], receipt["fetched_at"], receipt["received_at"]
    ))):
        return {"errors": ["price_not_known_before_decision"]}
    if fixture_status_at(conn, match_id, decision, receipt["fixture_status"]) != "ACTIVE":
        return {"errors": ["fixture_not_active_at_decision"]}
    # An archived opening quote does not undo a later empty/withdrawn book
    # that the decision already knew about. Captures after the decision are irrelevant.
    capture = conn.execute("""
        SELECT c.listed, c.raw_response_id FROM market_captures c
        WHERE c.match_id=? AND c.source_provider=? AND lower(trim(c.bookmaker))=lower(trim(?))
          AND c.target_table='market_odds_snapshots' AND julianday(c.captured_at)<=julianday(?)
        ORDER BY c.id DESC LIMIT 1""", (match_id, receipt["provider_name"], receipt["bookmaker"], as_of)).fetchone()
    if capture and (not capture["listed"] or not conn.execute("""
        SELECT 1 FROM odds_snapshots WHERE match_id=? AND raw_response_id=? AND market='match_winner'
        UNION ALL SELECT 1 FROM market_odds_snapshots WHERE match_id=? AND raw_response_id=?
          AND market_key='match_winner' LIMIT 1""",
        (match_id, capture["raw_response_id"], match_id, capture["raw_response_id"])).fetchone()):
        return {"errors": ["market_absent_at_decision"]}
    prov = provenance(receipt["provider_name"], receipt["endpoint"], receipt["fetched_at"], receipt["id"])
    return {"bookmaker": datapoint(receipt["bookmaker"], prov), "market": datapoint("match_winner", prov),
            "player_a_odds": datapoint(price["a"], prov), "player_b_odds": datapoint(price["b"], prov),
            "timestamp": datapoint(price["fetched_at"], prov), "mapping_status": datapoint("verified", prov),
            "errors": []}


def _replay_market(conn, match_id: int, match_date: str, as_of: str) -> dict:
    from tennis_wc.select.clean_price import clean_prematch_prices
    prices, _ = clean_prematch_prices(conn, match_date, match_date)
    return _market_at_decision(conn, match_id, prices.get(match_id), as_of)


def assemble_match_feature_snapshot(match_id: int, *, persist_derived: bool = False,
                                    as_of: str | None = None) -> tuple[dict, dict]:
    """Return (snapshot, tournament_level_row) without writing to feature_snapshots.

    今日資料重砌嘅快照只可核對程式，唔可當歷史賽前資料或者重播證據。
    """
    # Same decision cut-off as props: metadata first known after it is not visible.
    replay_as_of = as_of
    as_of = as_of or utc_now()
    with closing(get_connection()) as conn:
        match = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
        if not match:
            raise ValueError(f"Match not found: {match_id}")
        if 'fixture_status' in match.keys() and match['fixture_status']=='DISPUTED':
            raise ValueError(f"Fixture identity disputed: {match_id}")
        tournament = conn.execute("SELECT * FROM tournaments WHERE id = ?", (match["tournament_id"],)).fetchone()
        tournament_level = conn.execute(
            """
            SELECT * FROM tournament_levels
            WHERE tournament_id = ? AND tour = ? AND source_provider != 'historical_challenger_surface'
            ORDER BY
                (source_provider = 'curated_tournament_metadata') DESC,
                (level != 'UNKNOWN' AND level != '未確認') DESC,
                (surface IS NOT NULL) DESC,
                id DESC
            LIMIT 1
            """,
            (match["tournament_id"], match["tour"]),
        ).fetchone()
        if tournament is None or tournament_level is None:
            raise ValueError(f"Tournament metadata missing for match {match_id}")

        match_dict = dict(match)
        context = _match_context(match_dict, dict(tournament), dict(tournament_level), conn, as_of)
        as_of_date = date.fromisoformat(match["match_date"])
        ranking_reader = RankingReader(conn)
        snapshot = {
            "match_id": datapoint(match_id, _raw_meta(match["raw_response_id"])),
            "feature_set_version": FEATURE_SET_VERSION,
            "match_context": context,
            "player_a": _player_payload(match["player_a_id"], match["player_b_id"], context, as_of_date,
                                        persist_derived=persist_derived, ranking_reader=ranking_reader),
            "player_b": _player_payload(match["player_b_id"], match["player_a_id"], context, as_of_date,
                                        persist_derived=persist_derived, ranking_reader=ranking_reader),
            "market": (_market(match_id) if replay_as_of is None else
                       _replay_market(conn, match_id, match["match_date"], replay_as_of)),
            "entity_mapping_complete": True,
        }
        snapshot = canonical_rank_references(snapshot)
        snapshot["data_quality"] = validate_data_freshness(snapshot)
        # 先驗舊快照嘅資料質素，額外模型輸入唔會影響警告同檢查閘。
        snapshot["shadow_backbone"] = _shadow_backbone(
            match["player_a_id"], match["player_b_id"], context, as_of_date)
        snapshot["ml_alone_inputs"] = _ml_alone_inputs(match_dict, context, as_of_date, as_of=as_of,
                                                      snapshot=snapshot, ranking_reader=ranking_reader)
        snapshot["past_odds_inputs"] = _past_odds_inputs(conn, match_dict, context, snapshot, as_of)
    snapshot["provenance"] = {
        "match_raw_response_id": match["raw_response_id"],
        "tournament_raw_response_id": tournament_level["raw_response_id"],
    }
    return snapshot, dict(tournament_level)


def _shadow_backbone(player_a_id: int, player_b_id: int, context: dict, as_of_date) -> dict | None:
    """Start-of-day Elo from `player_elo_history_v2`, for the SHADOW backbone only.

    EXP-20261009-01: production reads every rating one match late. This is the
    corrected read, priced beside production so the two can be compared on the
    same matches going forward. Any failure returns None -- a shadow must never
    stop a card.
    """
    try:
        from tennis_wc.model import elo_history

        surface = context.get("surface", {})
        if isinstance(surface, dict):
            surface = surface.get("value")
        surface = (str(surface or "").strip().lower()) or None
        stamp = as_of_date.isoformat()
        with get_connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='player_elo_history_v2'"
            ).fetchone()
            if not exists:
                return None
            ratings = {}
            for side, pid in (("player_a", player_a_id), ("player_b", player_b_id)):
                overall = elo_history.start_of_day_rating(conn, pid, stamp)
                on_surface = (elo_history.start_of_day_rating(conn, pid, stamp, surface)
                              if surface else overall)
                ratings[side] = {"overall": overall, "surface": on_surface}
        return {"surface": surface, **ratings}
    except Exception:
        return None


def _ml_alone_inputs(match: dict, context: dict, as_of_date, *, as_of: str | None = None,
                     snapshot: dict | None = None, ranking_reader: RankingReader | None = None) -> dict | None:
    """機器學習勝率（EXP-20261227-02 A）嘅輸入：同訓練表同一份 code（`ml_inputs.table_row`）。
    開關閂咗 = None（唔砌）；任何失敗 = {"missing": 原因}，只影響呢場（退返舊公式），唔會停 card。
    用今日資料重砌唔能夠證明歷史賽前時點，唔可當歷史重播證據。"""
    from tennis_wc.model import ml_alone
    if not ml_alone.active():
        return None
    try:
        from tennis_wc.model.features import ml_inputs

        def value(key):
            item = context.get(key)
            return item.get("value") if isinstance(item, dict) else item
        names = [str((snapshot or {}).get(k, {}).get("name") or "") for k in ("player_a", "player_b")]
        if is_doubles_competition(value("tournament")) or any("/" in n for n in names):
            return {"missing": "雙打唔用新模型"}
        surface = value("surface")
        tour = match.get("tour") or value("tour")
        source = "match_context"
        if not str(surface or "").strip() and not (as_of and match.get("tournament_id")):
            return {"missing": "缺場地"}
        with closing(get_connection()) as conn:
            day = as_of_date.isoformat()
            if not str(surface or "").strip():
                surface = historical_fixture_surface(conn, match["tournament_id"], value("tournament"), tour, day,
                                                     as_of, start_time=value("start_time_utc"))
                if not surface:
                    return {"missing": "缺場地"}
                source = "historical_fixture_surfaces"
            row = ml_inputs.table_row(conn, match["player_a_id"], match["player_b_id"], day,
                                      surface, value("level"), match.get("round", value("round")), value("format"), tour,
                                      snapshot=snapshot, ranking_reader=ranking_reader)
            if row is not None:
                row = ml_alone.with_fatigue(conn, row, match, value("tournament"), value("level"),
                                            day, as_of, value("start_time_utc"))
        return {**(row if row is not None else {"missing": "冇開波前 v2 評分"}), "surface_source": source}
    except Exception as exc:  # noqa: BLE001 - 一場砌唔到唔可以影響其他場同正式 card
        return {"missing": f"{type(exc).__name__}: {exc}"}


def _past_odds_inputs(conn, match: dict, context: dict, snapshot: dict, as_of: str) -> dict | None:
    """過往賠率實力（EXP-20270102-17）輸入：同 ml_alone_inputs 同一個 as_of。停用 = None；
    出錯寫原因（past_odds.inputs 自己接住），只影響呢場（照用 A）。"""
    from tennis_wc.model import past_odds
    if not past_odds.active():
        return None
    tournament = context.get("tournament")
    tournament = tournament.get("value") if isinstance(tournament, dict) else tournament
    names = [str((snapshot or {}).get(k, {}).get("name") or "") for k in ("player_a", "player_b")]
    if is_doubles_competition(tournament) or any("/" in n for n in names):
        return {"x": None, "n_a": 0, "n_b": 0, "reason": "雙打唔用"}
    level = context.get("level")
    raw_round = match.get("round")      # 原始輪次：大滿貫／1000 資格賽靠佢擋（A 嘅 tier 分唔到）
    why = past_odds.scope((snapshot or {}).get("ml_alone_inputs"), level.get("value") if isinstance(level, dict) else level, raw_round)
    if why:                             # 範圍外（女子、挑戰賽、資格賽…）唔使掃庫
        return {"x": None, "n_a": 0, "n_b": 0, "reason": why, "round": raw_round}
    return {**past_odds.inputs(conn, match, match["match_date"], as_of), "round": raw_round}


def build_match_feature_snapshot(match_id: int) -> dict:
    """
    Build complete feature set for both players.
    Store feature snapshots in database and return structured JSON.
    """
    snapshot, _tournament_level = assemble_match_feature_snapshot(match_id,persist_derived=True)
    quality = snapshot["data_quality"]

    now = utc_now()
    with get_connection() as conn:
        for player_key in ("player_a", "player_b"):
            player_payload = snapshot[player_key]
            player_id = player_payload["id"]["value"]
            conn.execute(
                """
                INSERT INTO feature_snapshots (
                    match_id, player_id, feature_set_version, features_json,
                    provenance_json, data_quality_score, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    match_id,
                    player_id,
                    FEATURE_SET_VERSION,
                    json.dumps(player_payload, sort_keys=True),
                    json.dumps(snapshot["provenance"], sort_keys=True),
                    quality["score"],
                    now,
                ),
            )
    return snapshot


def _sportsbet_priced_matches(conn, match_date: str) -> list[dict]:
    return [
        dict(row)
        for row in conn.execute(
            f"""
            SELECT DISTINCT m.id, m.start_time_utc, t.name AS tournament_name
            FROM matches m
            JOIN tournaments t ON t.id = m.tournament_id
            JOIN odds_snapshots o ON o.match_id = m.id
            WHERE m.match_date = ?
              AND o.source_provider = 'sportsbet'
              AND {current_market_clause('o','odds_snapshots')}
              AND {active_fixture_clause(conn)}
            ORDER BY m.id
            """,
            (match_date,),
        ).fetchall()
    ]


def build_sportsbet_feature_snapshots_for_date(
    match_date: str, skipped: list[dict] | None = None
) -> list[dict]:
    """Build snapshots for every Sportsbet-priced SINGLES match on a date.

    Each match is isolated: a match that cannot be assembled is recorded and
    skipped, never allowed to end the loop. This used to be a bare list
    comprehension, so the FIRST match whose tournament metadata was missing
    raised out of the whole call and silently dropped every remaining match for
    that date -- with no error surfaced anywhere, the report just showed a
    smaller "已分析" count. Pass `skipped` to collect the per-match reasons.
    """
    from tennis_wc.sources.confirmed_metadata import is_doubles_competition

    with get_connection() as conn:
        rows = _sportsbet_priced_matches(conn, match_date)

    log = skipped if skipped is not None else []
    snapshots: list[dict] = []
    for row in rows:
        match_id = int(row["id"])
        # Doubles events must never enter the singles pipeline: the "players" are
        # pair labels with no Elo/history, so every downstream read is junk (130
        # doubles matches had produced 257 junk predictions before this filter).
        if is_doubles_competition(row["tournament_name"]):
            log.append({"match_id": match_id, "tournament": row["tournament_name"],
                        "reason": "doubles_competition"})
            continue
        try:
            start = row['start_time_utc']
            if start:
                parsed_start = datetime.fromisoformat(str(start).replace('Z', '+00:00'))
                if parsed_start.utcoffset() is None:
                    raise ValueError('match start requires a timezone')
                if parsed_start <= datetime.fromisoformat(utc_now().replace('Z', '+00:00')):
                    log.append({'match_id': match_id, 'tournament': row['tournament_name'],
                                'reason': 'match_already_started'})
                    continue
            snapshot = build_match_feature_snapshot(match_id)
            if start and parsed_start <= datetime.fromisoformat(utc_now().replace('Z', '+00:00')):
                log.append({'match_id': match_id, 'tournament': row['tournament_name'],
                            'reason': 'match_started_during_feature_build'})
                continue
            snapshots.append(snapshot)
        except Exception as exc:  # one bad match must not blind us to the rest
            log.append({"match_id": match_id, "tournament": row["tournament_name"],
                        "reason": f"{type(exc).__name__}: {exc}"})
    return snapshots


# The two populations, and why the readiness gate may only see one of them.
#
# Fixtures arrive from two places that do not overlap. `matches.source_provider
# = 'sportsbet'` is a row Sportsbet itself listed -- it is in the book by
# definition. `'composite'` is the ESPN fixture feed, which publishes full draws
# days ahead and covers tournaments Sportsbet never opens a market on at all
# (ITF qualifying, UTR, college events).
#
# Dividing sportsbet-priced matches by the UNION of the two answers a question
# nobody asked: "what share of every fixture on earth does Sportsbet price?"
# On 2026-08-24 that number was 34% and blocked the card, twice, through both
# recovery attempts -- because ESPN had loaded 64 US Open QUALIFYING fixtures
# that Sportsbet had no market for. Sportsbet's own book that morning was
# 53/81 = 65%, a perfectly ordinary day. Measured over 2026-07-28..08-25 the
# union ratio dips under the 35% gate on four dates, three of which had a
# healthy book; the book-scoped ratio is 52-100% on every date that had one.
#
# So `fixtures` stays the full calendar count -- the health line reports it and
# it is the honest answer to "how much tennis is on today" -- and the gate
# reads `book_fixtures`, which counts only what Sportsbet listed. A day where
# Sportsbet lists nothing at all still lands on the zero-fixtures branch, which
# is the outage the gate exists to catch.
_BOOK_SCOPE_SQL = """
                  AND (
                        m.source_provider = 'sportsbet'
                        OR EXISTS (
                            SELECT 1 FROM odds_snapshots o
                            WHERE o.match_id = m.id AND o.source_provider = 'sportsbet'
                        )
                  )
"""


def _distinct_fixture_count(conn, match_date: str, extra_where: str = "") -> int:
    """Fixtures on a date, deduplicated the one way the whole module dedupes.

    Two providers describing the same match are one fixture, and a row whose
    "players" are placeholders is not a fixture at all. Counting the numerator
    with `COUNT(DISTINCT match_id)` while the denominator deduped by player pair
    could put the ratio above 1.0; both go through here now.
    """
    return int(conn.execute(
        f"""
            SELECT COUNT(*) FROM (
                SELECT DISTINCT
                    m.tour,
                    CASE
                        WHEN lower(pa.name) <= lower(pb.name)
                        THEN lower(pa.name) || '|' || lower(pb.name)
                        ELSE lower(pb.name) || '|' || lower(pa.name)
                    END AS player_pair
                FROM matches m
                JOIN players pa ON pa.id = m.player_a_id
                JOIN players pb ON pb.id = m.player_b_id
                WHERE m.match_date = ? AND {active_fixture_clause(conn)}
                  AND m.player_a_id != m.player_b_id
                  AND lower(trim(pa.name)) NOT IN ('unknown player', 'unknown', 'tbd', 'none', 'null', '')
                  AND lower(trim(pb.name)) NOT IN ('unknown player', 'unknown', 'tbd', 'none', 'null', '')
                  {extra_where}
            )
        """,
        (match_date,),
    ).fetchone()[0] or 0)


def odds_coverage_for_date(match_date: str) -> dict:
    """How much of the day's fixture list Sportsbet has actually priced.

    A run can look healthy while pricing almost nothing. The 20:00 scheduled job
    analyses TOMORROW, and Sportsbet has not opened most of tomorrow's book at
    that hour, so on 2026-07-29 the report was built from 2 priced matches out of
    102 fixtures (2%) and still counted as a successful run -- the retry gate only
    fired on "zero matches" or "all snapshots invalid". Exposing the ratio lets
    the scheduler tell "quiet betting day" apart from "the book was not open yet".

    Returns both scopes: `fixtures`/`priced_ratio` over the whole calendar for
    display, and `book_fixtures`/`book_priced_ratio` over Sportsbet's own book
    for the gate. See `_BOOK_SCOPE_SQL` for why they must not be the same number.
    """
    with get_connection() as conn:
        fixtures = _distinct_fixture_count(conn, match_date)
        book_fixtures = _distinct_fixture_count(conn, match_date, _BOOK_SCOPE_SQL + f" AND {book_listing_clause()}")
        priced_scope = (" AND EXISTS(SELECT 1 FROM odds_snapshots o WHERE o.match_id=m.id "
                        "AND o.source_provider='sportsbet' AND "
                        + current_market_clause('o','odds_snapshots') + ")")
        priced = _distinct_fixture_count(conn, match_date, priced_scope)
        latest = conn.execute(
            f"""
            SELECT MAX(o.fetched_at) FROM odds_snapshots o
            JOIN matches m ON m.id = o.match_id
            WHERE m.match_date = ? AND o.source_provider = 'sportsbet'
              AND {current_market_clause('o','odds_snapshots')}
            """,
            (match_date,),
        ).fetchone()[0]
    return {
        "fixtures": int(fixtures or 0),
        "priced_matches": int(priced or 0),
        "priced_ratio": round((priced or 0) / fixtures, 4) if fixtures else None,
        "book_fixtures": int(book_fixtures or 0),
        "book_priced_ratio": (
            round((priced or 0) / book_fixtures, 4) if book_fixtures else None
        ),
        "latest_scrape": latest,
    }
