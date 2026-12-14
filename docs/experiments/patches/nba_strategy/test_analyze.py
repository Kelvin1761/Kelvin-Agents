"""Fixture unit tests for docs/experiments/patches/nba_strategy/analyze.py."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import analyze  # noqa: E402


FROZEN_NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
VALID_SHA = "a" * 64


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_season_log(team: str, *, pts: float = 20.0, reb: float = 8.0, ast: float = 5.0, fg3m: float = 2.0) -> dict:
    n = 6
    dates = [f"2026-11-{10 - i:02d}" for i in range(n)]  # strictly newest-first
    return {
        "dates": dates,
        "season_types": ["REG"] * n,
        "seasons": ["2026-27"] * n,
        "teams": [team] * n,
        "MIN": [32.0] * n,
        "PTS": [pts] * n,
        "REB": [reb] * n,
        "AST": [ast] * n,
        "FG3M": [fg3m] * n,
        "FG3A": [max(fg3m * 2.0, 4.0)] * n,
        "FGM": [max(fg3m + 4.0, 6.0)] * n,
        "FGA": [max(fg3m * 2.0 + 10.0, 14.0)] * n,
        "FTM": [3.0] * n,
        "FTA": [4.0] * n,
    }


def _make_game_package(away: str, home: str, players_spec: list[tuple[str, str, dict]]) -> dict:
    players: dict[str, list[dict]] = {away: [], home: []}
    for team, name, log in players_spec:
        players.setdefault(team, []).append({"name": name, "gamelog": {"season_log": log}})
    neutral_opp = {
        "status": "available",
        "allowed": {"PTS": [110.0], "REB": [44.0], "AST": [26.0], "FG3M": [13.0]},
        "league_avg": {"PTS": 110.0, "REB": 44.0, "AST": 26.0, "FG3M": 13.0},
    }
    return {
        "meta": {"roster_season": "2026-27", "season_phase": "REGULAR_SEASON"},
        "players": players,
        "opponent_context": {away: neutral_opp, home: neutral_opp},
    }


def _write_verified_snapshot(
    analysis_root: Path,
    *,
    day: str,
    snap_id: str,
    created_at: str,
    games: list[dict],
    withdrawn: dict | None = None,
) -> Path:
    day_dir = analysis_root / f"{day} NBA Analysis"
    snap_dir = day_dir / "_prediction_snapshots" / snap_id
    snap_dir.mkdir(parents=True, exist_ok=True)

    manifest_files = []
    game_tags = []
    for g in games:
        tag = g["game_tag"]
        away, home = tag.split("_")
        game_tags.append(tag)

        report_name = f"Game_{tag}_Full_Analysis.md"
        report_text = f"# {away} @ {home} ({day})\n"
        report_bytes = report_text.encode("utf-8")
        (snap_dir / report_name).write_bytes(report_bytes)

        odds_name = f"Sportsbet_Odds_{tag}.json"
        odds_payload = {
            "away_team": away,
            "home_team": home,
            "target_analysis_date": day,
            "event_start_time": g["tip_off"],
            "sportsbet_event_id": g.get("event_id", f"ev-{day}-{tag}"),
            "player_props": {},
            "player_props_two_way": {},
        }
        odds_bytes = json.dumps(odds_payload, sort_keys=True).encode("utf-8")
        (snap_dir / odds_name).write_bytes(odds_bytes)

        sidecar_name = f"{report_name}.market_legs.json"
        sidecar_payload = {
            "schema_version": "nba-market-eval-legs/v1",
            "report_sha256": _sha256_bytes(report_bytes),
            "event_start_time": g["tip_off"],
            "away": away,
            "home": home,
            "season_phase": "REGULAR_SEASON",
            "combos": [],  # NO BET SGM passes real firewall once report_sha256 matches
            "legs": g.get("sidecar_legs", []),
            "featured": g.get("featured", []),
        }
        sidecar_bytes = json.dumps(sidecar_payload, sort_keys=True).encode("utf-8")
        (snap_dir / sidecar_name).write_bytes(sidecar_bytes)

        pkg_name = f"nba_game_data_{tag}.json"
        pkg_payload = g.get("package") or _make_game_package(away, home, [])
        pkg_bytes = json.dumps(pkg_payload, sort_keys=True).encode("utf-8")
        (snap_dir / pkg_name).write_bytes(pkg_bytes)

        for fname, raw in (
            (report_name, report_bytes),
            (odds_name, odds_bytes),
            (sidecar_name, sidecar_bytes),
            (pkg_name, pkg_bytes),
        ):
            manifest_files.append({"name": fname, "sha256": _sha256_bytes(raw), "bytes": len(raw)})

    manifest = {
        "sport": "nba",
        "target_date": day,
        "append_only": True,
        "snapshot_role": "production",
        "created_at": created_at,
        "game_tags": game_tags,
        "blocked_game_tags": [],
        "files": manifest_files,
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")

    if withdrawn is not None:
        (day_dir / "Featured_Availability.json").write_text(json.dumps(withdrawn, sort_keys=True), encoding="utf-8")
    return snap_dir


def _write_ledger_day(ledger_root: Path, day: str, rows: list[dict]) -> Path:
    path = ledger_root / "ledger" / f"{day}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    return path


def _settlement_row(day: str, tag: str, player: str, market: str, line: float, actual: float | None,
                    *, outcome: str | None = None, side: str = "over") -> dict:
    if outcome is None:
        assert actual is not None
        hit = (actual >= line) if side == "over" else (actual < line)
        outcome = "hit" if hit else "miss"
    y = None if outcome == "void" else (1 if outcome == "hit" else 0)
    return {
        "row_type": "settlement",
        "target_date": day,
        "game_tag": tag,
        "player": player,
        "market": market,
        "line": line,
        "side": side,
        "actual": actual,
        "outcome": outcome,
        "y": y,
        "results_sha256": VALID_SHA,
        "settled_at": f"{day}T15:00:00+00:00",
    }


def _model_obs_row(
    day: str, tag: str, player: str, market: str, line: float, price: float, p_final: float,
    *,
    role: str = "production",
    snapshot_id: str = "snap1",
    recorded_at: str | None = None,
    odds_captured_at: str | None = None,
    tip_off: str | None = None,
    post_tip: bool = False,
    late_write: bool = False,
    season_phase: str = "REGULAR_SEASON",
) -> dict:
    return {
        "row_type": "model_obs",
        "target_date": day,
        "game_tag": tag,
        "snapshot_id": snapshot_id,
        "snapshot_role": role,
        "snapshot_created_at": recorded_at or f"{day}T00:00:00+00:00",
        "recorded_at": recorded_at or f"{day}T00:00:00+00:00",
        "odds_captured_at": odds_captured_at or f"{day}T00:00:00+00:00",
        "tip_off": tip_off or f"{day}T02:00:00+00:00",
        "tip_unknown": False,
        "post_tip": post_tip,
        "late_write": late_write,
        "season_phase": season_phase,
        "player": player,
        "market": market,
        "line": line,
        "side": "over",
        "price_at_model": price,
        "p_final": p_final,
    }


def _ou_price_row(
    day: str, tag: str, player: str, market: str, ou_line: float, over: float, under: float,
    *,
    captured_at: str | None = None,
    post_tip: bool = False,
    late_write: bool = False,
) -> dict:
    return {
        "row_type": "price_obs",
        "price_source": "ou_two_way",
        "target_date": day,
        "game_tag": tag,
        "player": player,
        "market": market,
        "line": ou_line + 0.5,
        "ou_line": ou_line,
        "side": "over",
        "price": over,
        "complement_price": under,
        "captured_at": captured_at or f"{day}T00:00:00+00:00",
        "tip_off": f"{day}T02:00:00+00:00",
        "tip_unknown": False,
        "post_tip": post_tip,
        "late_write": late_write,
        "season_phase": "REGULAR_SEASON",
    }


def _build_fixture(root: Path, *, flip_holdout: bool = False) -> tuple[Path, Path]:
    """Create a realistic synthetic WongChoiData fixture covering dev + holdout + edge cases."""
    analysis_root = root / "Wong Choi NBA Analysis"
    ledger_root = root / "NBA_Market_Eval"

    # ── Day 1 (dev: 2026-11-20): 3 games (2 settled featured + 1 withdrawn void), plus rich ledger legs
    d1 = "2026-11-20"
    _write_verified_snapshot(
        analysis_root,
        day=d1,
        snap_id="20261120_prod",
        created_at=f"{d1}T00:00:00+00:00",
        games=[
            {
                "game_tag": "BOS_NYK",
                "tip_off": f"{d1}T02:00:00+00:00",
                # Over 19.5, sidecar_expect mu=20.0 * minutes_ratio_m3=1.1 -> proj=22.0 -> buffer=+2.5 (bucket 2–3)
                # actual=22 -> WON, profit=+1.0
                "sidecar_legs": [{
                    "player": "Alpha", "team": "BOS", "market": "pts", "line": 20.0, "price": 2.0,
                    "p_final": 0.60, "probability_model_id": "nba_engine:ms2m3:deadbeef:1234",
                    "minutes_ratio": 1.0, "minutes_ratio_m2": 1.05, "minutes_ratio_m3": 1.1,
                    "explain": {"expect": {"mu": 20.0}},
                }],
                "featured": [{
                    "rule": "nba-featured-ou-v1", "player": "Alpha", "team": "BOS", "market": "pts", "stat": "PTS",
                    "ou_line": 19.5, "side": "over", "price": 2.0, "other_price": 1.85,
                    "p_model": 0.60, "p_fair": 0.48, "edge": 0.12, "milestone_line": 20.0,
                }],
            },
            {
                "game_tag": "LAL_GSW",
                "tip_off": f"{d1}T03:00:00+00:00",
                # Under 9.5, NO explain.expect -> reconstructed from nba_game_data (REB=8.0/game -> mu=8.0)
                # legacy ms -> no minutes_ratio scaling -> proj=8.0 -> directional buffer = 9.5 - 8.0 = +1.5 (bucket 1–2)
                # actual=10 -> LOST by exactly 1 unit!
                "sidecar_legs": [{
                    "player": "Beta", "team": "LAL", "market": "reb", "line": 10.0, "price": 1.9,
                    "p_final": 0.40, "probability_model_id": "nba_engine:ms:legacy",
                    "minutes_ratio": 1.2,  # must be ignored for legacy ms
                }],
                "featured": [{
                    "rule": "nba-featured-ou-v1", "player": "Beta", "team": "LAL", "market": "reb", "stat": "REB",
                    "ou_line": 9.5, "side": "under", "price": 1.9, "other_price": 1.9,
                    "p_model": 0.60, "p_fair": 0.50, "edge": 0.10, "milestone_line": 10.0,
                }],
                "package": _make_game_package("LAL", "GSW", [("LAL", "Beta", _make_season_log("LAL", reb=8.0))]),
            },
            {
                "game_tag": "MIA_PHI",
                "tip_off": f"{d1}T04:00:00+00:00",
                # Withdrawn before tip-off -> must become void and NOT enter dev settled!
                "sidecar_legs": [{
                    "player": "Gamma", "team": "MIA", "market": "ast", "line": 6.0, "price": 1.95,
                    "p_final": 0.60, "probability_model_id": "nba_engine:ms2:abc",
                    "explain": {"expect": {"mu": 7.0}},
                }],
                "featured": [{
                    "rule": "nba-featured-ou-v1", "player": "Gamma", "team": "MIA", "market": "ast", "stat": "AST",
                    "ou_line": 5.5, "side": "over", "price": 1.95, "other_price": 1.85,
                    "p_model": 0.60, "p_fair": 0.49, "edge": 0.11, "milestone_line": 6.0,
                }],
            },
        ],
        withdrawn={
            "MIA_PHI": {
                "pick": ["Gamma", "ast", 5.5, "over"],
                "withdrawn_at": f"{d1}T01:00:00+00:00",
            },
        },
    )

    _write_ledger_day(ledger_root, d1, [
        # BOS_NYK: production + duplicate final_refresh + warmup + post_tip (only production must survive!)
        _model_obs_row(d1, "BOS_NYK", "Alpha", "pts", 20.0, 2.0, 0.60, role="production", snapshot_id="s_prod"),
        _model_obs_row(d1, "BOS_NYK", "Alpha", "pts", 20.0, 2.5, 0.90, role="final_refresh", snapshot_id="s_ref"),
        _model_obs_row(d1, "BOS_NYK", "Alpha", "pts", 20.0, 2.5, 0.95, role="warmup", snapshot_id="s_warm"),
        _model_obs_row(d1, "BOS_NYK", "Alpha", "pts", 20.0, 2.5, 0.99, role="production", snapshot_id="s_late", post_tip=True),
        # Also a low-odds banker milestone (<1.5) and a high-odds longshot (>3.0)
        _model_obs_row(d1, "BOS_NYK", "Alpha", "pts", 10.0, 1.25, 0.88),
        _model_obs_row(d1, "BOS_NYK", "Alpha", "pts", 35.0, 4.00, 0.20),
        # O/U two-way quote at bet time + a later post-model quote that must be ignored
        _ou_price_row(d1, "BOS_NYK", "Alpha", "pts", 19.5, 2.00, 1.85, captured_at=f"{d1}T00:00:00+00:00"),
        _ou_price_row(d1, "BOS_NYK", "Alpha", "pts", 19.5, 1.50, 2.60, captured_at=f"{d1}T01:30:00+00:00"),
        _settlement_row(d1, "BOS_NYK", "Alpha", "pts", 20.0, 22.0),
        _settlement_row(d1, "BOS_NYK", "Alpha", "pts", 10.0, 22.0),
        _settlement_row(d1, "BOS_NYK", "Alpha", "pts", 35.0, 22.0),

        # LAL_GSW
        _model_obs_row(d1, "LAL_GSW", "Beta", "reb", 10.0, 1.90, 0.40),
        _ou_price_row(d1, "LAL_GSW", "Beta", "reb", 9.5, 1.90, 1.90, captured_at=f"{d1}T00:00:00+00:00"),
        _settlement_row(d1, "LAL_GSW", "Beta", "reb", 10.0, 10.0),

        # MIA_PHI: player settles void in ledger to test Section C pre-tip void handling
        _model_obs_row(d1, "MIA_PHI", "Gamma", "ast", 6.0, 1.95, 0.60),
        _ou_price_row(d1, "MIA_PHI", "Gamma", "ast", 5.5, 1.95, 1.85, captured_at=f"{d1}T00:00:00+00:00"),
        _settlement_row(d1, "MIA_PHI", "Gamma", "ast", 6.0, None, outcome="void"),

        # PRESEASON row that must be ignored
        _model_obs_row(d1, "BOS_NYK", "PreGuy", "pts", 15.0, 2.0, 0.70, season_phase="PRESEASON"),
        _settlement_row(d1, "BOS_NYK", "PreGuy", "pts", 15.0, 20.0),
    ])

    # ── Day 2 (dev: 2026-11-21): 3 settled featured games (enables 2-leg & 3-leg multis!)
    d2 = "2026-11-21"
    _write_verified_snapshot(
        analysis_root,
        day=d2,
        snap_id="20261121_prod",
        created_at=f"{d2}T00:00:00+00:00",
        games=[
            {
                "game_tag": "DEN_DAL",
                "tip_off": f"{d2}T02:00:00+00:00",
                # Over 24.5, proj=28.0 -> buffer=+3.5 (>=3), actual=30 -> WON, price=2.0
                "sidecar_legs": [{
                    "player": "Delta", "team": "DEN", "market": "pts", "line": 25.0, "price": 2.0,
                    "p_final": 0.62, "probability_model_id": "nba_engine:ms2:abc",
                    "minutes_ratio": 1.0, "explain": {"expect": {"mu": 28.0}},
                }],
                "featured": [{
                    "rule": "nba-featured-ou-v1", "player": "Delta", "team": "DEN", "market": "pts", "stat": "PTS",
                    "ou_line": 24.5, "side": "over", "price": 2.0, "other_price": 1.85,
                    "p_model": 0.62, "p_fair": 0.48, "edge": 0.14, "milestone_line": 25.0,
                }],
            },
            {
                "game_tag": "PHX_SAC",
                "tip_off": f"{d2}T03:00:00+00:00",
                # Over 5.5, proj=6.7 -> buffer=+1.2 (1–2), actual=7 -> WON, price=1.8
                "sidecar_legs": [{
                    "player": "Eps", "team": "PHX", "market": "ast", "line": 6.0, "price": 1.8,
                    "p_final": 0.64, "probability_model_id": "nba_engine:ms2:abc",
                    "minutes_ratio": 1.0, "explain": {"expect": {"mu": 6.7}},
                }],
                "featured": [{
                    "rule": "nba-featured-ou-v1", "player": "Eps", "team": "PHX", "market": "ast", "stat": "AST",
                    "ou_line": 5.5, "side": "over", "price": 1.8, "other_price": 2.0,
                    "p_model": 0.64, "p_fair": 0.53, "edge": 0.11, "milestone_line": 6.0,
                }],
            },
            {
                "game_tag": "MIL_CLE",
                "tip_off": f"{d2}T04:00:00+00:00",
                # Over 2.5, proj=2.7 -> buffer=+0.2 (<0.5), actual=1 -> LOST (not by 1), price=2.5
                "sidecar_legs": [{
                    "player": "Zeta", "team": "MIL", "market": "fg3m", "line": 3.0, "price": 2.5,
                    "p_final": 0.50, "probability_model_id": "nba_engine:ms2:abc",
                    "minutes_ratio": 1.0, "explain": {"expect": {"mu": 2.7}},
                }],
                "featured": [{
                    "rule": "nba-featured-ou-v1", "player": "Zeta", "team": "MIL", "market": "fg3m", "stat": "3PM",
                    "ou_line": 2.5, "side": "over", "price": 2.5, "other_price": 1.55,
                    "p_model": 0.50, "p_fair": 0.38, "edge": 0.12, "milestone_line": 3.0,
                }],
            },
        ],
    )
    _write_ledger_day(ledger_root, d2, [
        _model_obs_row(d2, "DEN_DAL", "Delta", "pts", 25.0, 2.0, 0.62),
        _ou_price_row(d2, "DEN_DAL", "Delta", "pts", 24.5, 2.0, 1.85),
        _settlement_row(d2, "DEN_DAL", "Delta", "pts", 25.0, 30.0),

        _model_obs_row(d2, "PHX_SAC", "Eps", "ast", 6.0, 1.8, 0.64),
        _ou_price_row(d2, "PHX_SAC", "Eps", "ast", 5.5, 1.8, 2.0),
        _settlement_row(d2, "PHX_SAC", "Eps", "ast", 6.0, 7.0),

        _model_obs_row(d2, "MIL_CLE", "Zeta", "fg3m", 3.0, 2.5, 0.50),
        _ou_price_row(d2, "MIL_CLE", "Zeta", "fg3m", 2.5, 2.5, 1.55),
        _settlement_row(d2, "MIL_CLE", "Zeta", "fg3m", 3.0, 1.0),

        # Exact 3.0 boundary leg for Section B odds-band check (2.2–3 inclusive, >3 strict)
        _model_obs_row(d2, "MIL_CLE", "Zeta", "fg3m", 4.0, 3.0, 0.30),
        _settlement_row(d2, "MIL_CLE", "Zeta", "fg3m", 4.0, 1.0),
    ])

    # ── Day 3 (dev: 2026-11-22): whole-day no_prediction exclusion! Must be skipped completely.
    d3 = "2026-11-22"
    _write_verified_snapshot(
        analysis_root,
        day=d3,
        snap_id="20261122_prod",
        created_at=f"{d3}T00:00:00+00:00",
        games=[{
            "game_tag": "ATL_CHI",
            "tip_off": f"{d3}T02:00:00+00:00",
            "sidecar_legs": [{"player": "Skip", "team": "ATL", "market": "pts", "line": 15.0, "price": 2.0, "p_final": 0.6}],
            "featured": [{
                "rule": "nba-featured-ou-v1", "player": "Skip", "team": "ATL", "market": "pts", "stat": "PTS",
                "ou_line": 14.5, "side": "over", "price": 2.0, "other_price": 1.85,
                "p_model": 0.60, "p_fair": 0.48, "edge": 0.12, "milestone_line": 15.0,
            }],
        }],
    )
    _write_ledger_day(ledger_root, d3, [
        {"row_type": "no_prediction", "target_date": d3, "game_tag": None, "reason": "test_exclusion"},
        _model_obs_row(d3, "ATL_CHI", "Skip", "pts", 15.0, 2.0, 0.60),
        _settlement_row(d3, "ATL_CHI", "Skip", "pts", 15.0, 25.0),
    ])

    # ── Day 4 (HOLDOUT: 2026-12-08 > dev_until): outcomes flipped when flip_holdout=True!
    d4 = "2026-12-08"
    ho_actual = 5.0 if flip_holdout else 35.0
    _write_verified_snapshot(
        analysis_root,
        day=d4,
        snap_id="20261208_prod",
        created_at=f"{d4}T00:00:00+00:00",
        games=[{
            "game_tag": "OKC_MIN",
            "tip_off": f"{d4}T02:00:00+00:00",
            "sidecar_legs": [{
                "player": "HoldoutStar", "team": "OKC", "market": "pts", "line": 20.0, "price": 2.0,
                "p_final": 0.65, "probability_model_id": "nba_engine:ms2:abc",
                "minutes_ratio": 1.0, "explain": {"expect": {"mu": 24.0}},
            }],
            "featured": [{
                "rule": "nba-featured-ou-v1", "player": "HoldoutStar", "team": "OKC", "market": "pts", "stat": "PTS",
                "ou_line": 19.5, "side": "over", "price": 2.0, "other_price": 1.85,
                "p_model": 0.65, "p_fair": 0.48, "edge": 0.17, "milestone_line": 20.0,
            }],
        }],
    )
    _write_ledger_day(ledger_root, d4, [
        _model_obs_row(d4, "OKC_MIN", "HoldoutStar", "pts", 20.0, 2.0, 0.65),
        _ou_price_row(d4, "OKC_MIN", "HoldoutStar", "pts", 19.5, 2.0, 1.85),
        _settlement_row(d4, "OKC_MIN", "HoldoutStar", "pts", 20.0, ho_actual),
    ])

    return analysis_root, ledger_root


class AnalyzeStrategyTests(unittest.TestCase):
    def test_end_to_end_sections_a_to_e_and_reconstructions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_fixture(root, flip_holdout=False)
            report = analyze.run_analysis(
                data_root=root,
                dev_until="2026-12-07",
                seed=20261214,
                draws=200,
                now=FROZEN_NOW,
            )

            # Meta counts: dev has 5 settled featured (2 on d1 + 3 on d2), 1 void (withdrawn Gamma), d3 excluded
            dev_c = report["meta"]["counts"]["dev"]
            self.assertEqual(dev_c["featured_settled"], 5)
            self.assertEqual(dev_c["featured_void"], 1)
            self.assertEqual(dev_c["featured_days"], 2)
            # 4 sidecar_expect + 1 reconstructed_season_fit (Beta)
            self.assertEqual(dev_c["featured_projection_sources"], {
                "sidecar_expect": 4, "reconstructed_season_fit": 1, "missing": 0,
            })

            # Section A: overall featured (wins: Alpha +1.0, Delta +1.0, Eps +0.8; losses: Beta -1.0, Zeta -1.0)
            sec_a = report["section_a_featured_buffer"]
            self.assertEqual(sec_a["overall"]["n"], 5)
            self.assertEqual(sec_a["overall"]["wins"], 3)
            self.assertAlmostEqual(sec_a["overall"]["hit_rate"], 0.6, places=4)
            self.assertAlmostEqual(sec_a["overall"]["roi"], (1.0 + 1.0 + 0.8 - 1.0 - 1.0) / 5.0, places=4)
            # Only Beta lost by 1 unit (Under 9.5, actual 10); Zeta missed by 2 (Over 2.5, actual 1)
            self.assertEqual(sec_a["overall"]["lost_by_1_n"], 1)
            self.assertAlmostEqual(sec_a["overall"]["lost_by_1_of_all"], 0.2, places=4)
            self.assertAlmostEqual(sec_a["overall"]["lost_by_1_of_losses"], 0.5, places=4)

            # Buffer bucket checks:
            # Zeta +0.2 (<0.5), Eps +1.2 & Beta +1.5 (1–2), Alpha +2.5 (2–3), Delta +3.5 (>=3)
            self.assertEqual(sec_a["by_buffer_bucket"]["<0.5"]["n"], 1)
            self.assertEqual(sec_a["by_buffer_bucket"]["0.5–1"]["n"], 0)
            self.assertEqual(sec_a["by_buffer_bucket"]["1–2"]["n"], 2)
            self.assertEqual(sec_a["by_buffer_bucket"]["2–3"]["n"], 1)
            self.assertEqual(sec_a["by_buffer_bucket"]["≥3"]["n"], 1)

            # Candidate rules & multis:
            # buffer >= 1.0 keeps Alpha(d1,W,2.0), Beta(d1,L,1.9), Delta(d2,W,2.0), Eps(d2,W,1.8) -> 4 bets, 3W/1L
            r_ge1 = sec_a["candidate_rules"]["buffer_ge_1"]
            self.assertEqual(r_ge1["single"]["n"], 4)
            self.assertEqual(r_ge1["single"]["wins"], 3)
            # 2-leg top_k: d1 (Alpha+Beta -> L, -1.0), d2 (Delta+Eps -> W, 2.0*1.8 - 1 = +2.6) -> ROI = +0.80
            self.assertEqual(r_ge1["multi_2_top"]["n"], 2)
            self.assertEqual(r_ge1["multi_2_top"]["wins"], 1)
            self.assertAlmostEqual(r_ge1["multi_2_top"]["roi"], (2.6 - 1.0) / 2.0, places=4)
            # 3-leg top_k under baseline_all: only d2 has 3 games -> Delta(W)+Zeta(L)+Eps(W) -> L
            base_m3 = sec_a["candidate_rules"]["baseline_all"]["multi_3_top"]
            self.assertEqual(base_m3["n"], 1)
            self.assertEqual(base_m3["wins"], 0)
            self.assertAlmostEqual(base_m3["roi"], -1.0, places=4)
            # All 2-leg combos on baseline_all: d1 has C(2,2)=1, d2 has C(3,2)=3 -> total 4 combos
            self.assertEqual(sec_a["candidate_rules"]["baseline_all"]["multi_2_all_combos"]["n"], 4)

            # Section B: two-way O/U devigged (5 settled games × 2 sides = 10 legs; Gamma void excluded)
            sec_b = report["section_b_priced_legs_odds_x_edge"]
            self.assertEqual(sec_b["ou_two_way_devigged"]["overall"]["n"], 10)
            # Post-model O/U quote (1.50/2.60 captured after odds_captured_at) must be ignored:
            # only Zeta under (1.55) sits in 1.5–1.8.
            self.assertEqual(sec_b["ou_two_way_devigged"]["by_odds_band"]["1.5–1.8"]["n"], 1)
            # Milestone raw: 5 featured milestones + Alpha 10+ (1.25) + Alpha 35+ (4.0) + Zeta 4+ (3.0) = 8
            ms_b = sec_b["milestone_raw_implied"]
            self.assertEqual(ms_b["overall"]["n"], 8)
            self.assertEqual(ms_b["by_odds_band"]["<1.5"]["n"], 1)
            self.assertEqual(ms_b["by_odds_band"][">3"]["n"], 1)
            # Exact price == 3.0 belongs to 2.2–3, not >3
            self.assertEqual(ms_b["by_odds_band"]["2.2–3"]["n"], 2)  # Zeta 2.5 and Zeta 3.0

            # Section C: daily N = 2 on d1, 3 on d2 -> total target_n = 5
            sec_c = report["section_c_daily_selection_strategies"]
            self.assertEqual(sec_c["daily_n_summary"]["total_target_n"], 5)
            self.assertEqual(sec_c["daily_n_summary"]["days"], 2)
            # Milestone steady_max_p picks Alpha 10+ (0.88, W) & Gamma 6+ (0.60, void) on d1 + 3 on d2
            ms_steady = sec_c["milestone_raw_implied"]["steady_max_p"]
            self.assertEqual(ms_steady["target_n"], 5)
            self.assertEqual(ms_steady["picked_void_n"], 1)
            self.assertEqual(ms_steady["n"], 4)

            # Section D: calibration
            sec_d = report["section_d_calibration"]
            self.assertEqual(sec_d["ou_two_way"]["overall"]["n"], 10)
            self.assertEqual(sec_d["milestone_all"]["overall"]["n"], 8)
            self.assertTrue(len(sec_d["milestone_all"]["fixed_deciles"]) > 0)
            self.assertTrue(len(sec_d["milestone_all"]["quantile_deciles"]) > 0)

            # Section E: power exists for baseline, buffer rules, multis, and C strategies
            sec_e = report["section_e_power"]
            for key in (
                "baseline_all", "buffer_ge_1", "buffer_ge_1_5", "buffer_ge_2", "z_ge_0_5",
                "baseline_all_multi2_top", "c_ou_steady_max_p", "c_ou_value_max_edge",
                "c_ou_value_mid_odds_1_7_2_3", "c_ou_balanced_edge5_p55_1_7_2_3",
            ):
                self.assertIn(key, sec_e["rules"])
                self.assertGreater(sec_e["rules"][key]["n_req_1sample_two_sided_iid"], 0)

    def test_holdout_outcomes_never_leak_into_dev_or_holdout_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            _build_fixture(Path(tmp1), flip_holdout=False)
            _build_fixture(Path(tmp2), flip_holdout=True)

            r1 = analyze.run_analysis(data_root=Path(tmp1), dev_until="2026-12-07", seed=20261214, draws=100, now=FROZEN_NOW)
            r2 = analyze.run_analysis(data_root=Path(tmp2), dev_until="2026-12-07", seed=20261214, draws=100, now=FROZEN_NOW)

            ho = r1["meta"]["counts"]["holdout_counts_only"]
            self.assertEqual(ho["featured_settled"], 1)
            self.assertEqual(ho["featured_days"], 1)
            self.assertEqual(ho["milestone_settled"], 1)
            self.assertEqual(ho["ou_two_way_settled"], 2)
            # Zero performance keys allowed in holdout_counts_only
            forbidden = {"roi", "hit_rate", "wins", "losses", "profit", "brier", "logloss", "calib_diff"}
            self.assertTrue(forbidden.isdisjoint(ho.keys()))

            # Flipping holdout outcomes changes NOTHING in holdout counts or any dev section!
            self.assertEqual(r1["meta"]["counts"], r2["meta"]["counts"])
            for sec in (
                "section_a_featured_buffer",
                "section_b_priced_legs_odds_x_edge",
                "section_c_daily_selection_strategies",
                "section_d_calibration",
                "section_e_power",
            ):
                self.assertEqual(r1[sec], r2[sec])

    def test_streak_drawdown_and_power_math(self) -> None:
        rows = [
            {"day": "2026-11-11", "won": True, "profit": 1.0},    # cum +1.0, peak 1.0, dd 0
            {"day": "2026-11-11", "won": False, "profit": -1.0},  # cum  0.0, peak 1.0, dd 1.0 (streak 1)
            {"day": "2026-11-12", "won": False, "profit": -1.0},  # cum -1.0, peak 1.0, dd 2.0 (streak 2)
            {"day": "2026-11-12", "won": False, "profit": -1.0},  # cum -2.0, peak 1.0, dd 3.0 (streak 3)
            {"day": "2026-11-13", "won": True, "profit": 1.5},    # cum -0.5, peak 1.0, dd 1.5 (streak 0)
        ]
        streak, max_dd, day_dd = analyze._streak_and_drawdown(rows)
        self.assertEqual(streak, 3)
        self.assertAlmostEqual(max_dd, 3.0)
        # Daily PnL: d1=0.0, d2=-2.0 (dd=2.0), d3=+1.5 (cum=-0.5)
        self.assertAlmostEqual(day_dd, 2.0)

        # Power math check: sd=1.0, delta=0.05, two-sided alpha=0.05, 80% power
        expected_n = math.ceil(((analyze.Z_ALPHA_TWO_SIDED + analyze.Z_BETA_80) * 1.0 / 0.05) ** 2)
        self.assertEqual(analyze._power_n(1.0, 0.05, analyze.Z_ALPHA_TWO_SIDED, analyze.Z_BETA_80), expected_n)
        self.assertEqual(expected_n, 3140)

    def test_cli_outputs_directory_and_file_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            _build_fixture(root, flip_holdout=False)

            out_dir = Path(tmp) / "out_dir"
            report = analyze.run_analysis(data_root=root, dev_until="2026-12-07", seed=20261214, draws=50, now=FROZEN_NOW)
            jp, mp = analyze.write_outputs(report, out_dir)
            self.assertEqual(jp, out_dir / "results.json")
            self.assertEqual(mp, out_dir / "report.md")
            parsed = json.loads(jp.read_text(encoding="utf-8"))
            self.assertEqual(parsed["meta"]["seed"], 20261214)
            md = mp.read_text(encoding="utf-8")
            self.assertIn("## A.", md)
            self.assertIn("## B.", md)
            self.assertIn("## C.", md)
            self.assertIn("## D.", md)
            self.assertIn("## E.", md)

            # Prefix mode (.json)
            jp2, mp2 = analyze.write_outputs(report, Path(tmp) / "custom.json")
            self.assertEqual(jp2, Path(tmp) / "custom.json")
            self.assertEqual(mp2, Path(tmp) / "custom.md")
            self.assertTrue(jp2.is_file() and mp2.is_file())


if __name__ == "__main__":
    unittest.main()
