"""Import lower-tier results (ITF / UTR / Challenger) into ``match_results``.

The props board is dominated by tiers no wired-up result source covers, so
their props never settled and never became evidence.  See
:mod:`tennis_wc.sources.providers.tennisexplorer_provider` for the measurements.

Matching is strict on purpose.  A scoreboard row is only accepted when exactly
one stored fixture on that date clears the pair-name threshold; a tie between
two fixtures is counted as ``ambiguous`` and skipped rather than resolved by
"best score wins", because the loser of that comparison would be settled
against somebody else's match.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
import json
import logging
from zoneinfo import ZoneInfo

from tennis_wc.store.db import get_connection
from tennis_wc.model.features.common import utc_now
from tennis_wc.sources.name_matching import match_pair_score
from tennis_wc.sources.providers.tennisexplorer_provider import (
    ParsedResult,
    TennisExplorerResultsProvider,
)

PROVIDER_NAME = "tennisexplorer"
# Both names must be a strong match; `match_pair_score` sums two 0-1 scores.
MIN_PAIR_SCORE = 1.84
# A second candidate this close to the best one makes the choice a coin flip.
AMBIGUITY_MARGIN = 0.02
# I439：TennisExplorer 結果頁按中歐時間分日（十五日真頁重播：吻合嘅場次全部喺 0–18 點開波）。原定開波時間只係估計：
# 雨延／排後可以遲成 12 個鐘先開（原定前一日夜場），提早開好少，預 3 個鐘。
SOURCE_TZ = ZoneInfo("Europe/Prague")
LATE_START_SLACK = timedelta(hours=12)
EARLY_START_SLACK = timedelta(hours=3)
POSTPONED_SLACK = timedelta(days=3)   # 改期：日期窗（前後一日）本身已經限死，呢度唔再收窄


def ingest_tennisexplorer_results(
    start_date: str, end_date: str | None = None, provider=None
) -> dict:
    """Fetch and store completed results for each date in the range."""
    provider = provider or TennisExplorerResultsProvider()
    summary = {
        "dates": 0,
        "rows_parsed": 0,
        "rows_skipped": 0,
        "imported": 0,
        "unmatched": 0,
        "ambiguous": 0,
        "errors": [],
        "warnings": [],
    }
    for match_date in _date_range(start_date, end_date or start_date):
        summary["dates"] += 1
        try:
            results, skipped = provider.fetch_results_for_date(match_date)
        except Exception as exc:  # noqa: BLE001 - one bad day must not stop the rest
            summary["errors"].append({"date": match_date, "error": f"{type(exc).__name__}: {exc}"})
            continue
        summary["rows_parsed"] += len(results)
        summary["rows_skipped"] += skipped
        stored = _store_results(match_date, results)
        for key in ("imported", "unmatched", "ambiguous"):
            summary[key] += stored[key]
        summary["warnings"].extend(stored["warnings"])
    return summary


def _store_results(match_date: str, results: list[ParsedResult]) -> dict:
    counts = {"imported": 0, "unmatched": 0, "ambiguous": 0, "warnings": []}
    if not results:
        return counts
    now = utc_now()
    # The board is dated in AEST and the scoreboard in European time, so a
    # match routinely sits on either side of midnight between the two.  Widen
    # the candidate pool by a day each way; the ambiguity guard below is what
    # keeps the wider pool safe.
    window = _date_range(
        (date.fromisoformat(match_date) - timedelta(days=1)).isoformat(),
        (date.fromisoformat(match_date) + timedelta(days=1)).isoformat(),
    )
    with get_connection() as conn:
        fixtures = conn.execute(
            f"""
            SELECT m.id, m.player_a_id, m.player_b_id, m.start_time_utc,
                   pa.name AS player_a_name, pb.name AS player_b_name,
                   t.name AS tournament_name
            FROM matches m
            JOIN players pa ON pa.id = m.player_a_id
            JOIN players pb ON pb.id = m.player_b_id
            LEFT JOIN tournaments t ON t.id = m.tournament_id
            WHERE m.match_date IN ({",".join("?" for _ in window)})
            """,
            tuple(window),
        ).fetchall()
        if not fixtures:
            counts["unmatched"] += len(results)
            return counts
        # 後備只准用已經過咗開波時間嘅場次：未打嘅波唔會有賽果。
        fixtures = [f for f in fixtures if _start_fits_source_day(f["start_time_utc"], match_date, POSTPONED_SLACK)]
        for result in results:
            # I526 最源頭：賽果 draw_kind 同場次類型明確唔符就唔入候選；draw_kind 不明照舊
            pool = [f for f in fixtures if _draw_fits(result, f)]
            same_day = [f for f in pool if _start_fits_source_day(f["start_time_utc"], match_date)]
            fixture, direction, verdict = _pick_fixture(result, pool, same_day)
            if verdict == "clash":
                line = (f"tennisexplorer {match_date}: {result.player_a_name} v {result.player_b_name} "
                        f"同日場次 {fixture[0]} 同較早場次 {fixture[1]} 都夾，唔揀，留待下次")
                counts["warnings"].append(line)
                logging.getLogger(__name__).warning(line)
                verdict = "ambiguous"
            if verdict != "ok":
                counts[verdict] += 1
                continue
            payload = _oriented_payload(result, direction)
            winner_is_a = (
                result.player_a_sets > result.player_b_sets
            ) == (direction == "direct")
            winner_player_id = (
                fixture["player_a_id"] if winner_is_a else fixture["player_b_id"]
            )
            conn.execute(
                """
                INSERT INTO match_results
                    (match_id, winner_player_id, score_json, source_provider,
                     raw_response_id, created_at)
                VALUES (?, ?, ?, ?, NULL, ?)
                ON CONFLICT(match_id, source_provider) DO UPDATE SET
                    winner_player_id = excluded.winner_player_id,
                    score_json = excluded.score_json,
                    created_at = excluded.created_at
                """,
                (
                    fixture["id"],
                    winner_player_id,
                    json.dumps(payload, sort_keys=True),
                    PROVIDER_NAME,
                    now,
                ),
            )
            counts["imported"] += 1
    return counts


def _start_time(start_time_utc):
    """有時區嘅開波時間；冇、讀唔到或者冇時區 = None（未知）。"""
    try:
        start = datetime.fromisoformat(str(start_time_utc or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return start if start.tzinfo else None


def _start_fits_source_day(start_time_utc, match_date: str, late_slack=LATE_START_SLACK) -> bool:
    """I439：TennisExplorer 個頁 = 來源時區（SOURCE_TZ）嗰日開波嘅比賽。場次開波時間（UTC）換做來源時區，
    要喺嗰日之內（前面預 LATE_START_SLACK 俾延遲開波、後面預 EARLY_START_SLACK 俾提早開波）先算同日。
    澳洲日子同歐洲日子跨午夜係正常；冇開波時間（或者讀唔到）= 唔知，照舊靠名同歧義檢查。"""
    start = _start_time(start_time_utc)
    if start is None:
        return True
    day_start = datetime.combine(date.fromisoformat(match_date), time(0), SOURCE_TZ)
    day_end = day_start + timedelta(days=1)
    return day_start - late_slack <= start < day_end + EARLY_START_SLACK


def _fixture_draw_kind(fixture) -> str:
    """場次類型：同 daily_view._is_doubles 一樣（賽事名有 Doubles 或球員名係 A/B 組合）。"""
    if ("doubles" in str(fixture["tournament_name"] or "").lower()
            or "/" in str(fixture["player_a_name"] or "") or "/" in str(fixture["player_b_name"] or "")):
        return "DOUBLES"
    return "SINGLES"


def _draw_fits(result: ParsedResult, fixture) -> bool:
    """I526：賽果 draw_kind 明確（SINGLES／DOUBLES）先比；不明 = 照舊唔當錯。"""
    if result.draw_kind not in ("SINGLES", "DOUBLES"):
        return True
    return _fixture_draw_kind(fixture) == result.draw_kind


def _pick_fixture(result: ParsedResult, fixtures, same_day) -> tuple:
    """先喺開波時間吻合嘅場次搵；完全冇先用返原定較早、之後先打嘅場次。

    12-03→12-17 十五日真頁重播 1,016 場：硬性拒收會漏 12 場（多數似雨延改期，有第二來源嗰 2 場都證實配啱），
    所以遲開只用嚟揀先後，唔用嚟拒。"""
    picked = _best_fixture(result, same_day)
    # 未知開波時間 ≠ 確認同日：揀中呢種就要同改期候選一齊過歧義檢查，唔准反超有時間嘅場次。
    if picked[2] == "unmatched" or (picked[2] == "ok" and _start_time(picked[0]["start_time_utc"]) is None):
        return _best_fixture(result, fixtures)
    if picked[2] == "ok":
        # I526 撞期：較早場次（改期候選）都過門檻兼同類型 = 兩日都可能，唔理分差，唔揀
        same_ids = {f["id"] for f in same_day}
        kind = _fixture_draw_kind(picked[0])
        for rival in fixtures:
            if (rival["id"] not in same_ids and _fixture_draw_kind(rival) == kind
                    and _pair_score(result, rival)[0] >= MIN_PAIR_SCORE):
                return (picked[0]["id"], rival["id"]), None, "clash"
    return picked


def _pair_score(result: ParsedResult, fixture) -> tuple:
    return match_pair_score(
        result.player_a_name,
        result.player_b_name,
        fixture["player_a_name"],
        fixture["player_b_name"],
        preserve_ambiguous_score=True,
    )


def _best_fixture(result: ParsedResult, fixtures) -> tuple:
    best = None
    best_score = 0.0
    best_direction = None
    runner_up = 0.0
    for fixture in fixtures:
        score, direction = _pair_score(result, fixture)
        if score > best_score:
            runner_up = best_score
            best, best_score, best_direction = fixture, score, direction
        elif score > runner_up:
            runner_up = score
    if best is None or best_score < MIN_PAIR_SCORE:
        return None, None, "unmatched"
    if best_direction is None or best_score - runner_up < AMBIGUITY_MARGIN:
        return None, None, "ambiguous"
    return best, best_direction, "ok"


def _oriented_payload(result: ParsedResult, direction: str) -> dict:
    """Return the scoreline in the stored fixture's player_a/player_b order."""
    payload = result.score_payload()
    if direction != "swapped":
        return payload
    flipped = dict(payload)
    flipped["player_a_sets"], flipped["player_b_sets"] = (
        payload["player_b_sets"],
        payload["player_a_sets"],
    )
    flipped["player_a_games"], flipped["player_b_games"] = (
        payload["player_b_games"],
        payload["player_a_games"],
    )
    flipped["sets"] = [
        {
            "player_a_games": item["player_b_games"],
            "player_b_games": item["player_a_games"],
        }
        for item in payload["sets"]
    ]
    return flipped


def _date_range(start_date: str, end_date: str) -> list[str]:
    current = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)
    values = []
    while current <= end:
        values.append(current.isoformat())
        current += timedelta(days=1)
    return values
