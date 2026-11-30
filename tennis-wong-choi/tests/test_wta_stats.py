"""Official WTA per-match serve stats, serve profile wiring, CLI, and daily pipeline."""
from __future__ import annotations

from datetime import date

import pytest

# Real shape, trimmed: api.wtatennis.com Adana 125 2026, match RS010.
MATCH = {
    "DrawLevelType": "Q", "DrawMatchType": "S", "EventID": "1179", "EventYear": 2026,
    "MatchID": "RS010", "MatchState": "F", "MatchTimeStamp": "2026-09-26T07:17:43.26+00:00",
    "PlayerIDA": "322277", "PlayerIDB": "322016",
    "PlayerNameFirstA": "Viktoria", "PlayerNameLastA": "Hruncakova",
    "PlayerNameFirstB": "Jaeda", "PlayerNameLastB": "Daniel",
    "ResultString": "[2]V. Hruncakova d J. Daniel 6-4,6-3", "RoundID": "1",
    "ScoreSet1A": "6", "ScoreSet1B": "4", "ScoreSet2A": "6", "ScoreSet2B": "3",
    "ScoreString": "6-4,6-3", "Winner": "2",
}
TOTAL = {
    "setnum": 0, "acesa": 4, "acesb": 2, "dblflta": 6, "dblfltb": 3,
    "ptswon1stserva": 26, "ptswon1stservb": 21, "ptsplayed1stserva": 39,
    "ptsplayed1stservb": 34, "ptstotwonserva": 46, "ptstotwonservb": 30,
    "totservplayeda": 72, "totservplayedb": 49, "breakptsconva": 3, "breakptsconvb": 1,
    "breakptsplayeda": 3, "breakptsplayedb": 7, "servgamesplayeda": 10, "servgamesplayedb": 9,
}
TOURNAMENTS = {"content": [
    {"tournamentGroup": {"id": 1179, "level": "WTA 125"}, "year": 2026,
     "title": "Adana Open", "startDate": "2026-09-28", "surface": "Hard"},
    {"tournamentGroup": {"id": 4498, "level": "ITF"}, "year": 2026,
     "title": "W15 Monastir", "startDate": "2026-09-28", "surface": "Hard"},
]}


class FakeGetter:
    def __init__(self, with_stats=True):
        self.calls: list[str] = []
        self.with_stats = with_stats

    def __call__(self, url, params=None):
        self.calls.append(url)
        if url.endswith("/tournaments/"):
            return TOURNAMENTS
        if url.endswith("/stats"):
            return [TOTAL, {**TOTAL, "setnum": 1}] if self.with_stats else []
        if url.endswith("/matches"):
            doubles = {**MATCH, "MatchID": "RD001", "DrawMatchType": "D"}
            live = {**MATCH, "MatchID": "RS020", "MatchState": "P"}
            return {"matches": [MATCH, doubles, live]}
        raise AssertionError(url)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from conftest import configure_test_db

    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db

    init_db()
    conn = get_connection()
    conn.execute(
        """INSERT INTO players (id, name, tour, source_provider, created_at, updated_at)
           VALUES (11,'Viktoria Hruncakova','WTA','test','now','now')"""
    )
    conn.commit()
    return conn


def _ingest(getter):
    from tennis_wc.sources.ingest_wta_stats import ingest_wta_match_stats
    from tennis_wc.sources.providers.wta_stats_provider import WtaStatsProvider

    return ingest_wta_match_stats(
        "2026-09-20", "2026-10-14", provider=WtaStatsProvider(getter), sleeper=lambda s: None)


def test_ingests_singles_with_sackmann_equivalent_columns(db):
    from tennis_wc.store.db import get_connection

    getter = FakeGetter()
    summary = _ingest(getter)
    assert summary["tournaments"] == 1 and summary["tournaments_skipped_itf"] == 1
    assert not any("/4498/" in url for url in getter.calls), "ITF match feeds are empty; skip"
    assert summary["matches_with_stats"] == 1, "doubles and unfinished matches excluded"
    rows = {r["side"]: r for r in get_connection().execute("SELECT * FROM wta_match_stats")}
    a, b = rows["A"], rows["B"]
    assert a["player_id"] == 11 and b["player_id"] is None   # resolution is exact-name only
    assert a["won"] == 1 and b["won"] == 0, "the Winner field ('2') is not a side flag"
    assert a["match_date"] == "2026-09-26"
    assert (a["ace_count"], a["double_fault_count"], a["serve_points"]) == (4, 6, 72)
    assert a["second_serve_points_won"] == 20          # 46 won on serve - 26 on first
    assert a["first_serve_points_won_pct"] == pytest.approx(26 / 39)
    # A faced 7 break points on serve and lost 1 -> held 9 of 10.
    assert (a["break_points_faced"], a["break_points_saved"]) == (7, 6)
    assert a["hold_rate"] == pytest.approx(0.9)
    # Games reconcile: A won 12 = 9 holds + 3 breaks; B won 7 = 6 holds + 1 break.
    assert b["hold_rate"] == pytest.approx(6 / 9)
    assert a["break_rate"] == pytest.approx(3 / 9)
    assert a["return_points_won_pct"] == pytest.approx((49 - 30) / 49)
    assert a["stats_status"] == "OK" and a["raw_response_id"] > 0


def test_rerun_skips_stored_matches_and_no_stats_is_retried(db):
    from tennis_wc.store.db import get_connection

    empty = FakeGetter(with_stats=False)
    first = _ingest(empty)
    assert first["matches_without_stats"] == 1
    status = get_connection().execute(
        "SELECT DISTINCT stats_status FROM wta_match_stats").fetchall()
    assert [r[0] for r in status] == ["NO_STATS"]

    full = FakeGetter()
    second = _ingest(full)
    assert second["matches_with_stats"] == 1, "a NO_STATS row is fetched again"
    third_getter = FakeGetter()
    third = _ingest(third_getter)
    assert third["already_stored"] == 1
    assert not any(url.endswith("/stats") for url in third_getter.calls)
    assert get_connection().execute("SELECT COUNT(*) FROM wta_match_stats").fetchone()[0] == 2


def test_health_separates_what_models_read_from_what_feed_holds(db):
    from tennis_wc.store.db import get_connection
    from tennis_wc.sources.ingest_wta_stats import wta_serve_stats_health

    _ingest(FakeGetter())
    conn = get_connection()
    # Player 11 is resolved, so serve models read her row.
    health = wta_serve_stats_health(conn, "2026-10-14")
    assert health["model_serve_latest"] == "2026-09-26" and health["model_serve_age_days"] == 18
    assert health["feed_latest"] == "2026-09-26" and health["feed_age_days"] == 18

    # Unresolved rows are held by the feed, not read by the models.
    conn.execute("UPDATE wta_match_stats SET player_id = NULL")
    conn.commit()
    unresolved_health = wta_serve_stats_health(conn, "2026-10-14")
    assert unresolved_health["model_serve_latest"] is None
    assert unresolved_health["feed_latest"] == "2026-09-26"


def test_list_failure_is_reported_not_raised(db):
    def broken(url, params=None):
        raise RuntimeError("HTTP 503")

    summary = _ingest(broken)
    assert summary["errors"][0]["stage"] == "list_tournaments"


@pytest.mark.parametrize("changes,reason", [
    ({"servgamesplayeda": 5, "servgamesplayedb": 4}, "inconsistent_service_exposure"),
    ({"ptswon1stserva": 99}, "invalid_count"),
    ({"ptsplayed1stserva": 99}, "invalid_point_counts"),
    ({"acesa": 100}, "invalid_point_counts"),
])
def test_invalid_totals_are_preserved_but_not_marked_usable(db, changes, reason):
    from tennis_wc.sources.ingest_wta_stats import wta_serve_stats_health

    class InvalidGetter(FakeGetter):
        def __call__(self, url, params=None):
            if url.endswith("/stats"):
                return [{**TOTAL, **changes}]
            return super().__call__(url, params)

    result = _ingest(InvalidGetter())
    assert result["matches_with_stats"] == 1, "availability is distinct from validity"
    assert result["matches_invalid_stats"] == 1
    assert result["matches_with_valid_stats"] == 0
    assert result["quality_issues"][reason] == 1
    assert [r[0] for r in db.execute("SELECT DISTINCT stats_status FROM wta_match_stats")] == ["INVALID_STATS"]
    assert db.execute("SELECT MIN(raw_response_id) FROM wta_match_stats").fetchone()[0] > 0
    health = wta_serve_stats_health(db, "2026-10-14")
    assert health["feed_latest"] is None
    assert health["feed_status_counts"] == {"INVALID_STATS": 2}
    retried = _ingest(FakeGetter())
    assert retried["matches_with_valid_stats"] == 1, "invalid totals must be retried, not cached forever"
    assert [r[0] for r in db.execute("SELECT DISTINCT stats_status FROM wta_match_stats")] == ["OK"]


def test_legacy_ok_label_with_invalid_raw_is_revalidated_and_retried(db):
    class LegacyGetter(FakeGetter):
        def __call__(self, url, params=None):
            if url.endswith("/stats"):
                return [{**TOTAL, "servgamesplayeda": 5, "servgamesplayedb": 4}]
            return super().__call__(url, params)

    _ingest(LegacyGetter())
    db.execute("UPDATE wta_match_stats SET stats_status='OK'")
    db.commit()
    getter = FakeGetter()
    result = _ingest(getter)
    assert result["cached_invalid_retried"] == 1
    assert result["matches_with_valid_stats"] == 1
    assert any(url.endswith("/stats") for url in getter.calls)


def test_complete_historical_advantage_set_is_valid(db):
    class AdvantageGetter(FakeGetter):
        def __call__(self, url, params=None):
            body = super().__call__(url, params)
            if url.endswith("/stats"):
                return [{**TOTAL, "servgamesplayeda": 13, "servgamesplayedb": 13, "totservplayedb": 70}]
            if url.endswith("/matches"):
                body["matches"][0] = {**MATCH, "ScoreSet2A": "9", "ScoreSet2B": "7", "ScoreString": "6-4,9-7"}
            return body

    result = _ingest(AdvantageGetter())
    assert result["matches_with_valid_stats"] == 1
    assert not result["quality_issues"]


def test_failed_refresh_preserves_values_when_old_raw_evidence_is_missing(db):
    _ingest(FakeGetter())
    db.execute("UPDATE wta_match_stats SET raw_response_id=0")
    db.commit()
    before = {r["side"]: dict(r) for r in db.execute("SELECT * FROM wta_match_stats")}
    result = _ingest(FakeGetter(with_stats=False))
    assert result["existing_values_preserved"] == 1
    after = {r["side"]: dict(r) for r in db.execute("SELECT * FROM wta_match_stats")}
    for side, old in before.items():
        assert after[side] == {**old, "stats_status": "UNVERIFIED_STATS"}
    recovered = _ingest(FakeGetter())
    assert recovered["matches_with_valid_stats"] == 1
    assert [r[0] for r in db.execute("SELECT DISTINCT stats_status FROM wta_match_stats")] == ["OK"]


def test_retired_match_is_partial_even_when_statistics_are_available(db):
    class RetiredGetter(FakeGetter):
        def __call__(self, url, params=None):
            body = super().__call__(url, params)
            if url.endswith("/matches"):
                body["matches"][0] = {**MATCH, "ScoreString": "6-4,1-0 Ret'd"}
            return body

    result = _ingest(RetiredGetter())
    assert result["matches_partial_stats"] == 1
    assert result["matches_with_valid_stats"] == 0
    assert [r[0] for r in db.execute("SELECT DISTINCT stats_status FROM wta_match_stats")] == ["PARTIAL_MATCH"]


def _insert_wta_stat(
    conn,
    match_id: str,
    player_id: int,
    match_date: str,
    *,
    opponent_id: int = 99,
    surface: str = "Hard",
    hold_rate: float = 0.72,
    first_won_pct: float = 0.68,
    status: str = "OK",
    fetched_at: str = "2026-10-01T00:00:00Z",
) -> None:
    conn.execute(
        """INSERT INTO wta_match_stats (
               tournament_id, year, wta_match_id, side, player_name, opponent_name,
               player_id, opponent_id, match_date, surface, stats_status,
               ace_count, double_fault_count, serve_points, first_serves_in,
               first_serve_points_won, second_serve_points_won, service_games_played,
               break_points_saved, break_points_faced, break_points_converted,
               break_points_chances, hold_rate, break_rate, first_serve_points_won_pct,
               second_serve_points_won_pct, return_points_won_pct,
               source_provider, raw_response_id, fetched_at
           )
           VALUES ('T1', 2026, ?, 'A', 'P1', 'P2', ?, ?, ?, ?, ?,
                   4, 2, 60, 40, 27, 10, 10, 3, 5, 2, 6, ?, 0.3, ?, 0.5, 0.4,
                   'wta_official_stats', 1, ?)""",
        (match_id, player_id, opponent_id, match_date, surface, status,
         hold_rate, first_won_pct, fetched_at),
    )


def test_serve_profile_and_combined_hold_read_wta_match_stats(db):
    from tennis_wc import monitor
    from tennis_wc.model.serve import combined_hold, serve_return_profile

    db.execute(
        """INSERT INTO players (id, name, tour, source_provider, created_at, updated_at)
           VALUES (12,'Jaeda Daniel','WTA','test','now','now')"""
    )
    for idx, day in enumerate(("2026-10-01", "2026-10-03", "2026-10-05", "2026-10-07", "2026-10-09")):
        # Only M11-0 faces opponent 99 (the one the Sackmann row below also
        # covers); real players do not meet the same opponent 5 times in 9 days,
        # and the dedup rule (same pair within 7 days = same match) would
        # correctly drop all of them if they did.
        opp = 99 if idx == 0 else 100 + idx
        _insert_wta_stat(db, f"M11-{idx}", 11, day, opponent_id=opp, hold_rate=0.70, first_won_pct=0.66)
        _insert_wta_stat(db, f"M12-{idx}", 12, day, opponent_id=opp, hold_rate=0.60, first_won_pct=0.62)
    # Non-OK rows and same-day/future rows must be ignored.
    _insert_wta_stat(db, "M11-bad", 11, "2026-10-10", hold_rate=0.99, status="INVALID_STATS")
    _insert_wta_stat(db, "M11-future", 11, "2026-10-20", hold_rate=0.99, status="OK")
    # Overlapping Jeff Sackmann row within 7 days of M11-0 (same opponent 99) is not double-counted.
    db.execute(
        """INSERT INTO player_match_history (
               provider_match_id, player_id, opponent_id, tour, match_date,
               tournament_external_id, tournament_level, round, format, won,
               hold_rate, source_provider, raw_response_id, created_at
           )
           VALUES ('SK-1', 11, 99, 'WTA', '2026-10-02', 'T1', 'WTA_250', 'R1', 'BO3', 1,
                   0.80, 'jeff_sackmann', 1, '2026-10-02T00:00:00Z')"""
    )
    db.commit()

    profile = serve_return_profile(db, 11, "2026-10-20", surface="Hard")
    assert profile.is_usable
    assert profile.matches == 5  # SK-1 (0.80) + M11-2,3,4 (0.70) + M11-1 (0.70); M11-0 deduped
    assert profile.serve["first_serve_points_won_pct"] == pytest.approx(0.66)
    assert combined_hold(db, 11, 12, "2026-10-20") is not None
    assert monitor.stale_serve_history(db, "2026-10-20") == []
    # no double counting: M11-0 (0.70) is covered by SK-1 (0.80) -> mean over 5 rows
    assert profile.serve["hold_rate"] == pytest.approx((0.80 + 4 * 0.70) / 5)


def test_wta_stats_point_in_time_and_no_double_count(db):
    from tennis_wc.model.serve import combined_hold, serve_return_profile

    for idx, day in enumerate(("2026-09-01", "2026-09-03", "2026-09-05", "2026-09-07", "2026-09-09")):
        _insert_wta_stat(db, f"P-{idx}", 11, day, opponent_id=200 + idx, hold_rate=0.70)
    # on / after as_of must never be read
    _insert_wta_stat(db, "P-same", 11, "2026-10-01", opponent_id=300, hold_rate=0.10)
    _insert_wta_stat(db, "P-after", 11, "2026-10-05", opponent_id=301, hold_rate=0.10)
    db.commit()
    prof = serve_return_profile(db, 11, "2026-10-01")
    assert prof.matches == 5 and prof.serve["hold_rate"] == pytest.approx(0.70)
    # a Sackmann row for the same match (same opponent, within 7 days) replaces, not adds
    db.execute(
        """INSERT INTO player_match_history (
               provider_match_id, player_id, opponent_id, tour, match_date,
               tournament_external_id, tournament_level, round, format, won,
               hold_rate, source_provider, raw_response_id, created_at)
           VALUES ('SK-9', 11, 200, 'WTA', '2026-09-02', 'T1', 'WTA_250', 'R1', 'BO3', 1,
                   0.90, 'jeff_sackmann', 1, '2026-09-02T00:00:00Z')"""
    )
    db.commit()
    prof = serve_return_profile(db, 11, "2026-10-01")
    assert prof.matches == 5
    assert prof.serve["hold_rate"] == pytest.approx((0.90 + 4 * 0.70) / 5)
    _insert_wta_stat(db, "Q-0", 12, "2026-09-01", opponent_id=400, hold_rate=0.6)
    assert combined_hold(db, 11, 12, "2026-10-01") is None  # 12 has <5 samples


def test_daily_refresh_sources_calls_wta_stats_and_survives_failure(db, monkeypatch):
    from tennis_wc import run
    from tennis_wc.model import elo_builder
    from tennis_wc.sources import (
        confirmed_metadata,
        ingest_matches,
        ingest_odds,
        ingest_rankings,
        ingest_sackmann,
        ingest_tournaments,
        ingest_wta_stats,
    )

    monkeypatch.setattr(ingest_tournaments, "ingest_tournaments", lambda s, e: 0)
    monkeypatch.setattr(ingest_rankings, "ingest_rankings", lambda t, d: 0)
    monkeypatch.setattr(ingest_matches, "ingest_default_history", lambda d: 0)
    monkeypatch.setattr(ingest_matches, "ingest_upcoming_matches", lambda d: 0)
    monkeypatch.setattr(ingest_sackmann, "ingest_tml_low_tier_history", lambda a, b: {"errors": []})
    monkeypatch.setattr(elo_builder, "build_sackmann_elo", lambda: {})
    monkeypatch.setattr(ingest_odds, "ingest_odds", lambda d, rejected=None: 0)
    monkeypatch.setattr(ingest_odds, "enrich_sportsbet_event_markets", lambda d: 0)
    monkeypatch.setattr(confirmed_metadata, "backfill_confirmed_metadata_for_date", lambda d: {})

    called = []

    def boom(start_date, end_date, **kwargs):
        called.append((start_date, end_date))
        raise RuntimeError("wta api down")

    monkeypatch.setattr(ingest_wta_stats, "ingest_wta_match_stats", boom)
    stages = run.Stages()
    run.refresh_sources("2026-11-30", stages)

    assert called == [("2026-11-16", "2026-11-30")]
    assert any(e["source"] == "wta_stats" and "wta api down" in e["error"] for e in stages.errors)
    assert "wta_stats" not in run.CRITICAL_SOURCES
    verdict = run.readiness(
        {
            "matches_analysed": 5,
            "valid_feature_snapshots": 5,
            "odds_coverage": {"fixtures": 5, "priced_matches": 5, "book_fixtures": 5},
            "source_errors": stages.errors,
        },
        horizon="same_day",
    )
    assert verdict["severity"] == "ok"

    # Returned per-stage errors are surfaced as degraded-source warnings.
    monkeypatch.setattr(
        ingest_wta_stats,
        "ingest_wta_match_stats",
        lambda start_date, end_date, **kwargs: {"errors": [{"stage": "list_tournaments", "error": "HTTP 503"}]},
    )
    stages2 = run.Stages()
    run.refresh_sources("2026-11-30", stages2)
    assert stages2.errors == []
    assert any(w["source"] == "wta_stats" and w["warning"] == "HTTP 503" for w in stages2.warnings)


def test_cli_ingest_wta_stats_since(monkeypatch, capsys):
    from tennis_wc import cli
    from tennis_wc.sources import ingest_wta_stats

    calls = []

    def fake_ingest(start_date, end_date, *, pause_seconds=0.5, max_matches=None):
        calls.append((start_date, end_date, pause_seconds, max_matches))
        return {"start": start_date, "end": end_date, "matches_with_valid_stats": 3}

    monkeypatch.setattr(ingest_wta_stats, "ingest_wta_match_stats", fake_ingest)
    cli.main(["ingest-wta-stats", "--since", "2026-11-05"])

    assert calls == [("2026-11-05", date.today().isoformat(), 0.5, None)]
    assert '"matches_with_valid_stats": 3' in capsys.readouterr().out
