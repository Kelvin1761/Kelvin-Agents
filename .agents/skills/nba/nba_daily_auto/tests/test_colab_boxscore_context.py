"""Tests for NBA ESPN public box-score context builder (research / display only)."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import subprocess
import sys

import pytest

NBA_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(NBA_ROOT / "research"))
import colab_boxscore_context as C  # noqa: E402

FIXTURE_DAILY = (
    Path(__file__).parent / "fixtures" / "espn_summary_mia_atl_20261028.json"
)
FIXTURE_REFLECTOR = (
    NBA_ROOT / "nba_reflector" / "tests" / "fixtures" / "espn_summary_mia_atl.json"
)


def _make_summary(
    *,
    event_id: str,
    game_date_iso: str,
    home: str = "MIA",
    away: str = "ATL",
    home_score: int = 110,
    away_score: int = 100,
    home_players: list[dict] | None = None,
    away_players: list[dict] | None = None,
    injuries: list[dict] | None = None,
) -> dict:
    def _athlete_entry(p: dict) -> dict:
        if p.get("dnp"):
            return {
                "athlete": {"id": p["id"], "displayName": p["name"], "position": {"abbreviation": p.get("pos", "G")}},
                "starter": False,
                "didNotPlay": True,
                "reason": p.get("reason", "COACH'S DECISION"),
                "stats": [],
            }
        return {
            "athlete": {"id": p["id"], "displayName": p["name"], "position": {"abbreviation": p.get("pos", "G")}},
            "starter": p.get("starter", True),
            "didNotPlay": False,
            "reason": "COACH'S DECISION",  # ESPN populates this even for active players
            "stats": [
                str(p.get("min", 30)),
                str(p.get("pts", 15)),
                "6-12",
                "1-3",
                "2-2",
                "5",
                "4",
                "2",
                "1",
                "0",
                "1",
                "4",
                str(p.get("pf", 2)),
                str(p.get("pm", "+4")),
            ],
        }

    headers = ["MIN", "PTS", "FG", "3PT", "FT", "REB", "AST", "TO", "STL", "BLK", "OREB", "DREB", "PF", "+/-"]
    payload = {
        "header": {
            "id": event_id,
            "competitions": [
                {
                    "date": f"{game_date_iso}T23:30Z",
                    "status": {"type": {"completed": True}},
                    "competitors": [
                        {"homeAway": "home", "score": str(home_score), "team": {"id": "14", "abbreviation": home}},
                        {"homeAway": "away", "score": str(away_score), "team": {"id": "1", "abbreviation": away}},
                    ],
                }
            ],
        },
        "boxscore": {
            "players": [
                {
                    "team": {"id": "14", "abbreviation": home},
                    "statistics": [{"names": headers, "athletes": [_athlete_entry(p) for p in (home_players or [])]}],
                },
                {
                    "team": {"id": "1", "abbreviation": away},
                    "statistics": [{"names": headers, "athletes": [_athlete_entry(p) for p in (away_players or [])]}],
                },
            ]
        },
    }
    if injuries is not None:
        payload["injuries"] = injuries
    return payload


def test_default_seasons_and_bounds():
    assert C.default_seasons(date(2026, 12, 14)) == ["2025-26", "2026-27"]
    assert C.default_seasons(date(2026, 5, 1)) == ["2024-25", "2025-26"]
    assert C.season_date_bounds("2025-26", as_of=date(2026, 12, 14)) == (date(2025, 10, 1), date(2026, 7, 1))
    assert C.season_date_bounds("2026-27", as_of=date(2026, 12, 14)) == (date(2026, 10, 1), date(2026, 12, 14))


def test_parse_daily_fixture_names_format_and_fouls_plus_minus():
    payload = json.loads(FIXTURE_DAILY.read_text(encoding="utf-8"))
    game = C.parse_boxscore_summary(
        payload,
        event_id="401909881",
        game_date="2026-10-28",
        season="2026-27",
        season_type="regular",
    )
    assert game is not None
    assert game["teams"]["MIA"]["score"] == 129
    assert game["teams"]["ATL"]["score"] == 117
    assert game["teams"]["MIA"]["q3_margin"] == (34 + 35 + 28) - (25 + 31 + 29)
    assert game["periods"] == 4 and game["is_overtime"] is False

    by_id = {p["player_id"]: p for p in game["players"]}
    giannis = by_id["3032977"]
    assert giannis["minutes"] == 31.0
    assert giannis["fouls"] == 2
    assert giannis["plus_minus"] == -6
    assert giannis["starter"] is None  # minimal fixture omits starter flag

    okongwu = by_id["4431680"]
    assert okongwu["fouls"] == 5
    assert okongwu["plus_minus"] == -1
    assert all(p["minutes"] > 0 for p in game["players"])
    assert len(game["dnp_players"]) == 8  # 4 MIA DNPs + 4 ATL DNPs

    rows = C.build_player_game_context([game])
    ok_row = next(r for r in rows if r["player_id"] == "4431680")
    assert ok_row["foul_trouble_ge5"] is True
    assert ok_row["fouled_out"] is False
    assert ok_row["blowout_ge20"] is False
    assert ok_row["scoring_status"] == C.SCORING_STATUS
    assert "犯規≥5" in ok_row["context_summary_zh"]


def test_parse_reflector_fixture_keys_format_starters_and_illness_dnp():
    payload = json.loads(FIXTURE_REFLECTOR.read_text(encoding="utf-8"))
    game = C.parse_boxscore_summary(
        payload,
        game_date="2026-10-28",
        season="2026-27",
        season_type="regular",
    )
    assert game is not None
    assert game["event_id"] == "401909881"

    starters_mia = [p["player_name"] for p in game["players"] if p["team"] == "MIA" and p["starter"] is True]
    bench_mia = [p["player_name"] for p in game["players"] if p["team"] == "MIA" and p["starter"] is False]
    assert len(starters_mia) == 5
    assert len(bench_mia) == 5

    simone = next(d for d in game["dnp_players"] if d["player_name"] == "Simone Fontecchio")
    assert simone["reason"] == "ILLNESS"
    assert simone["reason_category"] == "injury_illness"

    richards = next(d for d in game["dnp_players"] if d["player_name"] == "Nick Richards")
    assert richards["reason_category"] == "coach_decision"


def test_minutes_vs_l10_rolling_strictly_point_in_time_and_season_reset():
    # 12 games in 2025-26: games 1-10 at 32 min, game 11 at 24 min (-25%), game 12 at 40 min
    games = []
    for i in range(1, 13):
        mins = 32 if i <= 10 else (24 if i == 11 else 40)
        summary = _make_summary(
            event_id=f"g{i:02d}",
            game_date_iso=f"2025-11-{i:02d}",
            home_score=110,
            away_score=105,
            home_players=[{"id": "101", "name": "Star A", "min": mins, "pf": 2, "starter": True}],
            away_players=[{"id": "201", "name": "Opp B", "min": 30, "pf": 2, "starter": True}],
        )
        games.append(C.parse_boxscore_summary(summary, season="2025-26"))

    # Game 1 of next season (2026-27) must reset L10 history
    next_season_summary = _make_summary(
        event_id="g201",
        game_date_iso="2026-10-25",
        home_players=[{"id": "101", "name": "Star A", "min": 15, "pf": 1, "starter": True}],
        away_players=[{"id": "201", "name": "Opp B", "min": 30, "pf": 1, "starter": True}],
    )
    games.append(C.parse_boxscore_summary(next_season_summary, season="2026-27"))

    rows = [r for r in C.build_player_game_context(games) if r["player_id"] == "101"]
    assert len(rows) == 13

    # Game 1: no prior history
    assert rows[0]["prior_l10_games"] == 0
    assert rows[0]["prior_l10_min_avg"] is None
    assert rows[0]["min_vs_l10_status"] == "insufficient_history"

    # Game 11: prior 10 games all 32.0 -> 24.0 is exactly -25%
    g11 = rows[10]
    assert g11["prior_l10_games"] == 10
    assert g11["prior_l10_min_avg"] == 32.0
    assert g11["min_pct_vs_l10"] == -0.25
    assert g11["min_drop_le_25pct"] is True
    assert g11["min_spike_ge_25pct"] is False
    assert g11["min_vs_l10_status"] == "low_25pct"

    # Game 12: prior L10 is games 2..11 = (9*32 + 24)/10 = 31.2 -> 40.0 is +28.21%
    g12 = rows[11]
    assert g12["prior_l10_games"] == 10
    assert g12["prior_l10_min_avg"] == 31.2
    assert g12["min_spike_ge_25pct"] is True
    assert g12["min_vs_l10_status"] == "high_25pct"

    # Season reset for 2026-27 game 1
    g_next = rows[12]
    assert g_next["season"] == "2026-27"
    assert g_next["prior_l10_games"] == 0
    assert g_next["prior_l10_min_avg"] is None
    assert g_next["min_outlier_25pct"] is False


def test_blowout_foul_trouble_injury_return_and_role_switch():
    games = [
        # Game 1: P1 starts, P2 bench, P3 starts, P4 starts, P5 starts
        C.parse_boxscore_summary(
            _make_summary(
                event_id="e1",
                game_date_iso="2026-11-01",
                home_score=105,
                away_score=100,
                home_players=[
                    {"id": "p1", "name": "Injured Guard", "min": 32, "starter": True},
                    {"id": "p2", "name": "Sixth Man", "min": 22, "starter": False},
                    {"id": "p3", "name": "CD Bench", "min": 12, "starter": False},
                    {"id": "p4", "name": "Silent Absent", "min": 30, "starter": True},
                    {"id": "p5", "name": "Rest Vet", "min": 30, "starter": True},
                ],
                away_players=[{"id": "a1", "name": "Opp", "min": 30, "starter": True}],
            ),
            season="2026-27",
        ),
        # Game 2: P1 listed in top-level injuries Out; P3 DNP CD; P4 absent completely; P5 DNP REST
        C.parse_boxscore_summary(
            _make_summary(
                event_id="e2",
                game_date_iso="2026-11-03",
                home_score=108,
                away_score=102,
                home_players=[
                    {"id": "p2", "name": "Sixth Man", "min": 34, "starter": True},
                    {"id": "p3", "name": "CD Bench", "dnp": True, "reason": "COACH'S DECISION"},
                    {"id": "p5", "name": "Rest Vet", "dnp": True, "reason": "REST"},
                ],
                away_players=[{"id": "a1", "name": "Opp", "min": 30, "starter": True}],
                injuries=[
                    {
                        "team": {"id": "14", "abbreviation": "MIA"},
                        "injuries": [
                            {
                                "status": "Out",
                                "athlete": {"id": "p1", "displayName": "Injured Guard"},
                                "details": {"side": "Left", "location": "Ankle", "type": "Sprain"},
                            }
                        ],
                    }
                ],
            ),
            season="2026-27",
        ),
        # Game 3: P3 DNP CD again; P4 still absent completely
        C.parse_boxscore_summary(
            _make_summary(
                event_id="e3",
                game_date_iso="2026-11-05",
                home_score=95,
                away_score=120,  # -25 blowout loss for MIA
                home_players=[
                    {"id": "p2", "name": "Sixth Man", "min": 28, "starter": True, "pf": 6},
                    {"id": "p3", "name": "CD Bench", "dnp": True, "reason": "COACH'S DECISION"},
                    {"id": "p5", "name": "Rest Vet", "min": 28, "starter": True},
                ],
                away_players=[{"id": "a1", "name": "Opp", "min": 26, "starter": True}],
                injuries=[
                    {
                        "team": {"id": "14", "abbreviation": "MIA"},
                        "injuries": [
                            {
                                "status": "Out",
                                "athlete": {"id": "p1", "displayName": "Injured Guard"},
                                "details": {"side": "Left", "location": "Ankle", "type": "Sprain"},
                            }
                        ],
                    }
                ],
            ),
            season="2026-27",
        ),
        # Game 4: P1 returns from confirmed injury (bench role -> starter_to_bench),
        # P2 moves back to bench, P3 returns after 2 CDs (NOT injury!), P4 returns after 2 unexplained absences
        C.parse_boxscore_summary(
            _make_summary(
                event_id="e4",
                game_date_iso="2026-11-07",
                home_score=130,
                away_score=108,  # +22 blowout win for MIA
                home_players=[
                    {"id": "p1", "name": "Injured Guard", "min": 20, "starter": False, "pf": 5},
                    {"id": "p2", "name": "Sixth Man", "min": 24, "starter": False, "pf": 2},
                    {"id": "p3", "name": "CD Bench", "min": 14, "starter": False, "pf": 1},
                    {"id": "p4", "name": "Silent Absent", "min": 26, "starter": True, "pf": 2},
                ],
                away_players=[{"id": "a1", "name": "Opp", "min": 28, "starter": True}],
            ),
            season="2026-27",
        ),
    ]

    rows = C.build_player_game_context(games)
    by_ep = {(r["event_id"], r["player_id"]): r for r in rows}

    # Role switch bench -> starter in e2 for P2
    assert by_ep[("e2", "p2")]["role_switch"] == "bench_to_starter"
    assert by_ep[("e2", "p2")]["role_changed"] is True

    # Blowout loss + fouled out in e3
    e3_p2 = by_ep[("e3", "p2")]
    assert e3_p2["blowout_ge20"] is True
    assert e3_p2["blowout_type"] == "blowout_loss"
    assert e3_p2["foul_trouble_ge5"] is True
    assert e3_p2["fouled_out"] is True

    # Rest vet returning in e3 is NOT flagged as injury return
    assert by_ep[("e3", "p5")]["return_from_injury"] is False

    # P1 returning in e4: confirmed injury return, starter->bench, foul>=5, blowout win, min drop >=25%
    e4_p1 = by_ep[("e4", "p1")]
    assert e4_p1["return_from_injury_confirmed"] is True
    assert e4_p1["return_from_injury"] is True
    assert e4_p1["return_from_injury_source"] == "espn_injury_report"
    assert e4_p1["team_games_missed_before"] == 2
    assert e4_p1["prior_missed_injury_games"] == 2
    assert "Left Ankle Sprain" in e4_p1["prior_injury_reasons"]
    assert e4_p1["role_switch"] == "starter_to_bench"
    assert e4_p1["blowout_type"] == "blowout_win"
    assert e4_p1["foul_trouble_ge5"] is True
    assert e4_p1["min_drop_le_25pct"] is True

    # P3 returning after 2 Coach's Decisions is NOT an injury return
    e4_p3 = by_ep[("e4", "p3")]
    assert e4_p3["team_games_missed_before"] == 2
    assert e4_p3["return_from_injury"] is False

    # P4 returning after 2 completely absent games triggers inferred injury return
    e4_p4 = by_ep[("e4", "p4")]
    assert e4_p4["team_games_missed_before"] == 2
    assert e4_p4["return_from_injury_confirmed"] is False
    assert e4_p4["return_from_injury_inferred"] is True
    assert e4_p4["return_from_injury"] is True
    assert e4_p4["return_from_injury_source"] == "missed_games_inferred"


def test_scoreboard_filtering_and_offline_fetch_pipeline(tmp_path):
    summary_payload = json.loads(FIXTURE_DAILY.read_text(encoding="utf-8"))

    class _Resp:
        def __init__(self, data):
            self._data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self._data

    def fake_get(url, timeout=20):
        if "scoreboard" in url:
            if "dates=20261028" in url:
                return _Resp({
                    "events": [
                        {
                            "id": "401909881",
                            "name": "Miami Heat at Atlanta Hawks",
                            "season": {"year": 2027, "type": 2},
                            "status": {"type": {"completed": True}},
                            "competitions": [{
                                "date": "2026-10-28T23:30Z",
                                "competitors": [
                                    {"team": {"abbreviation": "MIA"}},
                                    {"team": {"abbreviation": "ATL"}},
                                ],
                            }],
                        },
                        {
                            "id": "preseason_1",
                            "name": "Preseason Game",
                            "season": {"year": 2027, "type": 1},
                            "status": {"type": {"completed": True}},
                            "competitions": [{
                                "date": "2026-10-28T23:00Z",
                                "competitors": [
                                    {"team": {"abbreviation": "BOS"}},
                                    {"team": {"abbreviation": "NY"}},
                                ],
                            }],
                        },
                        {
                            "id": "allstar_1",
                            "name": "NBA All-Star Game",
                            "season": {"year": 2027, "type": 3},
                            "status": {"type": {"completed": True}},
                            "competitions": [{
                                "date": "2026-10-28T23:00Z",
                                "competitors": [
                                    {"team": {"abbreviation": "EAST"}},
                                    {"team": {"abbreviation": "WEST"}},
                                ],
                            }],
                        },
                    ]
                })
            return _Resp({"events": []})
        return _Resp(summary_payload)

    games, stats = C.fetch_seasons_boxscores(
        ["2026-27"],
        as_of=date(2026, 10, 29),
        get=fake_get,
    )
    assert len(games) == 1
    assert stats["events_discovered"] == 1
    assert stats["games_parsed"] == 1

    rows = C.build_player_game_context(games)
    summary = C.summarize_context_rows(rows, seasons=["2026-27"], as_of="2026-10-29", fetch_stats=stats)
    assert summary["total_rows"] == len(rows) == 19
    assert summary["unique_games"] == 1
    assert summary["feature_counts"]["foul_trouble_ge5"] == 1
    assert len(summary["sample_rows"]) == 5


def test_write_parquet_roundtrip_if_engine_installed(tmp_path):
    try:
        import pyarrow  # noqa: F401
    except ImportError:
        pytest.skip("pyarrow not installed in local test environment (installed on Colab)")

    import pandas as pd

    payload = json.loads(FIXTURE_DAILY.read_text(encoding="utf-8"))
    game = C.parse_boxscore_summary(payload, event_id="401909881", game_date="2026-10-28", season="2026-27")
    rows = C.build_player_game_context([game])
    pq_path, summary_path, summary = C.write_context_outputs(
        rows,
        tmp_path / "boxscore_context",
        seasons=["2026-27"],
        as_of="2026-10-29",
    )
    assert pq_path.is_file() and pq_path.stat().st_size > 0
    assert summary_path.is_file()
    df = pd.read_parquet(pq_path)
    assert len(df) == len(rows) == summary["total_rows"]
    assert list(df.columns) == C.OUTPUT_COLUMNS


def test_colab_launcher_dry_run_and_always_stops_on_failure(tmp_path):
    plan = C.run_on_colab(
        seasons=["2025-26", "2026-27"],
        as_of="2026-12-14",
        local_output_dir=tmp_path / "out",
        dry_run=True,
    )
    assert plan["dry_run"] is True
    verbs = [cmd.split()[1] for cmd in plan["commands"]]
    assert verbs == ["new", "upload", "exec", "download", "download", "stop"]

    # Verify stop is always called even when exec fails, and CU delta is recorded
    seen: list[list[str]] = []
    usage_calls = {"n": 0}

    def fake_runner(cmd, **kwargs):
        seen.append(cmd)
        if cmd[1] == "usage":
            usage_calls["n"] += 1
            bal = "180.50" if usage_calls["n"] == 1 else "180.42"
            return subprocess.CompletedProcess(cmd, 0, stdout=f"Remaining balance: {bal} compute units\n", stderr="")
        if cmd[1] == "exec":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="simulated timeout")
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    res = C.run_on_colab(
        seasons=["2026-27"],
        as_of="2026-12-14",
        local_output_dir=tmp_path / "out",
        runner=fake_runner,
    )
    assert res["ok"] is False
    assert "exec failed" in (res["error"] or "")
    assert res["stop_error"] is None
    assert res["cu_before"] == 180.5
    assert res["cu_after"] == 180.42
    assert res["cu_used"] == 0.08
    assert any(c[1] == "stop" for c in seen)


def test_repo_output_directory_propagates_resolution_errors(tmp_path, monkeypatch):
    import types
    paths = types.ModuleType("wongchoi_paths")
    monkeypatch.setitem(sys.modules, "wongchoi_paths", paths)
    with pytest.raises(AttributeError, match="NBA_ANALYSIS"):
        C.default_local_output_dir()
    paths.NBA_ANALYSIS = tmp_path
    assert C.default_local_output_dir() == tmp_path / "research" / "boxscore_context"
    monkeypatch.setitem(sys.modules, "wongchoi_paths", None)
    with pytest.raises(ImportError):
        C.default_local_output_dir()
    research = tmp_path / ".agents" / "skills" / "nba" / "research"
    research.mkdir(parents=True)
    monkeypatch.setattr(C, "__file__", str(research / "colab_boxscore_context.py"))
    with pytest.raises(FileNotFoundError, match="wongchoi_paths.py"):
        C.default_local_output_dir()
    monkeypatch.setattr(C, "__file__", "/content/colab_boxscore_context.py")
    assert C.default_local_output_dir().is_relative_to(Path.home())
    monkeypatch.setattr(Path, "is_dir", lambda p: p == Path("/content"))
    assert C.default_compute_output_dir() == Path("/content")
