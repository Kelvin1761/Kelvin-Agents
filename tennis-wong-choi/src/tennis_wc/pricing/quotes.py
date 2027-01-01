"""Read a date's prop quotes and pair them into priceable markets.

Every reader matches a selection to player A or B by normalised name; a name
that matches neither (or both) is dropped rather than guessed, because a guess
mirror-flips the price.
"""
from __future__ import annotations

import logging
import re
from collections import Counter

from tennis_wc.pricing.families import family_for_market
from tennis_wc.sources.name_matching import normalise_player_name
from tennis_wc.store.markets import current_market_clause

_LOGGER = logging.getLogger(__name__)

_BRACKETED_HANDICAP = re.compile(r"\s*\(([+-]?\d+(?:\.\d+)?)\)\s*$")
_TRAILING_HANDICAP = re.compile(r"\s+([+-]\d+(?:\.\d+)?)\s*$")
FIRST_SET_MATCH_KEYS = ("to_win_1st_set_and_win_match", "to_lose_1st_set_and_win_match")


_PLAYER_NAME_IN_MARKET = {
    "player_total_games": r"^(.*?)\s+total games(?:\s+\d|$)",
    "player_win_a_set": r"^(.*?)\s+to win at least (?:one|1) set",
}


def named_player(meta, market_name: str, family: str) -> tuple[int | None, str]:
    from tennis_wc.sources.ingest_odds import selection_side_for

    match = re.search(_PLAYER_NAME_IN_MARKET[family], market_name.strip(), re.I)
    who = match.group(1).strip() if match else ""
    if not who:
        return None, ""
    side = selection_side_for(meta["a_name"], meta["b_name"], who)
    if side == "player_a":
        return meta["player_a_id"], meta["a_name"]
    if side == "player_b":
        return meta["player_b_id"], meta["b_name"]
    return None, ""


def half_line(value) -> bool:
    try:
        return abs(abs(float(value)) % 1.0 - 0.5) <= 1e-9
    except (ValueError, TypeError, OverflowError):
        return False


def rows_for_date(conn, match_date: str) -> list:
    """Current quotes for the priced families, minus any whose event page failed
    its source check (wrong event id, unreadable body)."""
    from tennis_wc.store.odds_source_reads import OddsSourceReader

    selected = conn.execute(f"""
        SELECT mo.match_id, mo.market_key, mo.market_name, mo.selection_name,
               mo.line, mo.odds, mo.id, mo.bookmaker, mo.source_provider,
               mo.raw_response_id, mo.fetched_at, mo.created_at
        FROM market_odds_snapshots mo JOIN matches m ON m.id = mo.match_id
        WHERE m.match_date = ? AND {current_market_clause()} AND m.fixture_status='ACTIVE' AND (
            lower(mo.market_name) LIKE '%total games%'
            OR lower(mo.market_name) LIKE '%win at least %set%'
            OR lower(mo.market_name) IN ('set 1 winner', 'first set winner', '1st set winner')
            OR mo.market_key IN ('game_handicap', 'set_handicap')
            OR mo.market_key IN ('to_win_1st_set_and_win_match', 'to_lose_1st_set_and_win_match')
        )
        ORDER BY mo.id ASC""", (match_date,)).fetchall()
    reader = OddsSourceReader(conn)
    counts: Counter = Counter()
    kept = []
    for row in selected:
        status, blocked = reader.assess(row["raw_response_id"])
        counts[status] += 1
        if not blocked:
            kept.append(row)
    warnings = {k: v for k, v in counts.items()
                if k not in {"matched_event_id", "outside_direct_event_scope"}}
    if warnings:
        _LOGGER.warning("market source identity %s: %s", match_date, warnings)
    return kept


def two_way(rows) -> dict:
    """(market_key, market_name, line) -> {over, under, over_name, under_name, market_name}."""
    out: dict = {}
    for r in rows:
        name = str(r["selection_name"] or "")
        low = name.lower()
        if not half_line(r["line"]):
            continue
        side = "over" if low.startswith("over") else "under" if low.startswith("under") else None
        if side is None:
            continue
        bucket = out.setdefault((r["market_key"], r["market_name"], float(r["line"])),
                                {"market_name": r["market_name"]})
        bucket[side] = float(r["odds"])
        bucket[f"{side}_name"] = name
    return out


def yes_no(rows) -> dict:
    """(market_key, market_name) -> {yes, no, yes_name, no_name, market_name}."""
    out: dict = {}
    for r in rows:
        tokens = str(r["selection_name"] or "").lower().split()
        if not tokens or tokens[-1] not in {"yes", "no"}:
            continue
        bucket = out.setdefault((r["market_key"], r["market_name"]), {"market_name": r["market_name"]})
        bucket[tokens[-1]] = float(r["odds"])
        bucket[f"{tokens[-1]}_name"] = str(r["selection_name"] or "")
    return out


def quote_side(selection: str, meta) -> str | None:
    # Retain the feed's punctuation/spacing variants, including diacritics.
    name = normalise_player_name(selection).replace(" ", "")
    sides = [side for side in ("a", "b")
             if name and name == normalise_player_name(meta[f"{side}_name"]).replace(" ", "")]
    return sides[0] if len(sides) == 1 else None


def first_set_winner(rows, meta) -> dict:
    """(market_key, market_name) -> {a, b, a_name, b_name, market_name}."""
    out: dict = {}
    for row in rows:
        if family_for_market(row["market_key"], row["market_name"]) != "first_set_winner":
            continue
        side = quote_side(row["selection_name"], meta)
        if side is None:
            continue
        bucket = out.setdefault((row["market_key"], row["market_name"]), {"market_name": row["market_name"]})
        bucket[side] = float(row["odds"])
        bucket[f"{side}_name"] = str(row["selection_name"] or "")
    return out


def first_set_match(rows, meta) -> dict | None:
    """{a_win, a_lose, b_win, b_lose} -> quote, only when all four are listed."""
    out: dict = {}
    for row in rows:
        market_key = str(row["market_key"] or "")
        if market_key not in FIRST_SET_MATCH_KEYS:
            continue
        raw_name = str(row["selection_name"] or "")
        side = quote_side(re.sub(r"\s+yes\s*$", "", raw_name, flags=re.I), meta)
        if side is None:
            continue
        result = "win" if market_key.startswith("to_win_") else "lose"
        out[f"{side}_{result}"] = {"odds": float(row["odds"]), "selection_name": raw_name,
                                   "market_key": market_key, "market_name": str(row["market_name"] or "")}
    return out if set(out) == {"a_win", "a_lose", "b_win", "b_lose"} else None


def spread_selection(selection):
    """Player, signed line and whether the bookmaker used its bracketed format."""
    bracket = _BRACKETED_HANDICAP.search(selection)
    match = bracket or _TRAILING_HANDICAP.search(selection)
    if not match:
        return None, None, False
    return selection[:match.start()].strip(), float(match[1]), bracket is not None


def spreads(rows, meta, family: str) -> dict:
    """abs(line) -> {a: {odds, handicap}, b: {...}, a_name, b_name, market_key, market_name}.

    Half-point lines only (no pushes). Bracketed selections ("Name (+2.5)") win;
    otherwise the main market's trailing-handicap pair closest to even money.
    """
    out: dict = {}
    unbracketed: dict = {}
    for row in rows:
        if family_for_market(row["market_key"], row["market_name"]) != family or row["line"] is None:
            continue
        if not half_line(row["line"]):
            continue
        handicap = float(row["line"])
        raw_selection = str(row["selection_name"] or "")
        player, _, bracketed = spread_selection(raw_selection)
        side = quote_side(player, meta) if player else None
        if side is None:
            continue
        if not bracketed:
            a_handicap = handicap if side == "a" else -handicap
            pair = unbracketed.setdefault(abs(handicap), {}).setdefault(
                (str(row["market_name"] or ""), a_handicap),
                {"market_name": row["market_name"], "market_key": row["market_key"]})
            pair[f"{side}_name"] = raw_selection
            pair[side] = {"odds": float(row["odds"]), "handicap": handicap}
            continue
        bucket = out.setdefault(abs(handicap), {"market_name": row["market_name"]})
        bucket["market_name"] = row["market_name"]
        bucket["market_key"] = row["market_key"]
        bucket[f"{side}_name"] = raw_selection
        bucket[side] = {"odds": float(row["odds"]), "handicap": handicap}

    def paired(value):
        return "a" in value and "b" in value and abs(value["a"]["handicap"] + value["b"]["handicap"]) < 1e-9

    result = {line: value for line, value in out.items() if paired(value)}
    for line, pairs in unbracketed.items():
        if line in result:
            continue
        complete = [pair for pair in pairs.values() if paired(pair)]
        if not complete:
            continue
        complete.sort(key=lambda pair: ("alternative" in str(pair["market_name"] or "").lower(),
                                        abs(1.0 / pair["a"]["odds"] - 1.0 / pair["b"]["odds"]),
                                        pair["a"]["handicap"]))
        result[line] = complete[0]
    return result
