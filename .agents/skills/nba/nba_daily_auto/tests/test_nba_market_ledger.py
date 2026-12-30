"""Synthetic fixtures only: every ledger write goes to a pytest tmp_path."""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest

AUTO_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AUTO_DIR))
import nba_market_ledger as ledger  # noqa: E402

SYDNEY = ledger.SYDNEY
DAY = "2026-10-22"  # EARLY_REGULAR, not preseason
TAG = "BOS_LAL"
TIP = datetime(2026, 10, 22, 13, 0, tzinfo=SYDNEY)


@pytest.fixture
def root(tmp_path, monkeypatch):
    target = tmp_path / "ledger_root"
    monkeypatch.setenv(ledger.ENV_ROOT, str(target))
    return target


def _odds(folder: Path, extraction: str, prices: dict[str, str], *, tip: datetime = TIP) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Sportsbet_Odds_{TAG}.json"
    path.write_text(json.dumps({
        "source": "Sportsbet_Extractor",
        "extraction_time": extraction,
        "target_analysis_date": DAY,
        "event_start_time": tip.isoformat(),
        "player_props": {
            "points": {"Jayson Tatum": {"lines": prices}},
            "rebounds": {"Jayson Tatum": {"lines": {"8": "1.9", "8.5": "1.8"}}},
        },
    }), encoding="utf-8")
    return path


def _snapshot(folder: Path, *, role: str, created: datetime, extraction: str,
              legs: list[dict], combos: list[dict] | None = None, sidecar: bool = True,
              tamper: bool = False, prices: dict[str, str] | None = None) -> Path:
    snap = folder / "_prediction_snapshots" / created.strftime("%Y%m%d-%H%M%S-%f")
    snap.mkdir(parents=True)
    _odds(snap, extraction, prices or {"20": "1.8", "25": "3.2"})
    report = snap / f"Game_{TAG}_Full_Analysis.md"
    report.write_text("synthetic report " + role, encoding="utf-8")
    (snap / "manifest.json").write_text(json.dumps({
        "snapshot_role": role, "created_at": created.isoformat(), "model_commit": "fixture",
        "season_context": {"season_phase": "EARLY_REGULAR"},
    }), encoding="utf-8")
    if sidecar:
        sha = hashlib.sha256(report.read_bytes()).hexdigest()
        (snap / f"Game_{TAG}_Full_Analysis.md{ledger.SIDECAR_SUFFIX}").write_text(json.dumps({
            "schema_version": "nba-market-eval-legs/v1",
            "report_sha256": "tampered" if tamper else sha,
            "odds_extraction_time": extraction,
            "legs": legs, "combos": combos or [],
        }), encoding="utf-8")
    return snap


LEGS = [
    {"player": "Jayson Tatum", "team": "BOS", "market": "pts", "line": 20.0, "side": "over",
     "price": 1.8, "p_final": 0.62, "p_hit_rate_10f": 0.6, "p_ml": 0.55, "p_monte_carlo": 0.58,
     "picked": True, "picked_in": ["2"]},
    {"player": "Jayson Tatum", "team": "BOS", "market": "pts", "line": 25.0, "side": "over",
     "price": 3.2, "p_final": 0.30, "p_hit_rate_10f": 0.3, "p_ml": None, "p_monte_carlo": 0.33,
     "picked": False, "picked_in": []},
    {"player": "Bench Guy", "team": "LAL", "market": "reb", "line": 4.0, "side": "over",
     "price": 2.0, "p_final": 0.5, "p_hit_rate_10f": 0.5, "p_ml": 0.5, "p_monte_carlo": 0.5,
     "picked": False, "picked_in": []},
]
COMBO = [{
    "combo_id": "2", "product_of_leg_prices": 5.76, "naive_joint_prob": 0.186,
    "adjusted_joint_prob": 0.17, "correlation_penalty": 0.08,
    "sportsbet_sgm_price": None, "sportsbet_sgm_status": "not_scraped",
    "sim_status": "ok", "sim_model_version": "sgm-joint-sim/v1", "sim_seed": 7, "sim_n": 10000,
    "sim_joint_prob": 0.21, "sim_independent_prob": 0.2, "sim_correlation_lift": 1.05,
    "sim_scaled_joint_prob": 0.1953,
    "legs": [
        {"player": "Jayson Tatum", "market": "pts", "line": 20.0, "side": "over", "price": 1.8},
        {"player": "Jayson Tatum", "market": "pts", "line": 25.0, "side": "over", "price": 3.2},
    ],
}]


def _brief(path: Path) -> Path:
    path.write_text(json.dumps({
        "_version": "RESULTS_BRIEF_V1", "date": "2026-10-21", "total_games": 1,
        "games": [{
            "status": "Final", "away": {"team": "BOS"}, "home": {"team": "LAL"},
            "players": [
                {"name": "Jayson Tatum", "minutes": "PT36M", "pts": 27, "reb": 9, "ast": 5, "fg3m": 3},
                {"name": "Bench Guy", "minutes": "PT00M00.00S", "comment": "DNP", "pts": 0, "reb": 0, "ast": 0, "fg3m": 0},
            ],
        }],
    }), encoding="utf-8")
    return path


def test_two_way_sidecar_snapshot_and_actual_settlement(root, tmp_path):
    sys.path.insert(0, str(AUTO_DIR.parent / "nba_engine" / "tests"))
    from test_featured import _leg
    from nba_engine import report

    odds = {"away_team": "BOS", "home_team": "LAL", "extraction_time": "2026-10-22 00:30:00",
            "player_props_two_way": {"assists": {"Jayson Tatum": {"5.5": {"over": 1.9, "under": 1.9}}}}}
    payload = report.sidecar("synthetic report production", odds, {}, [_leg(stat="AST", line=6, p=.4)], [], None, {})
    snap = _snapshot(tmp_path / "live", role="production", created=TIP - timedelta(hours=10),
                     extraction=odds["extraction_time"], legs=[])
    (snap / f"Game_{TAG}_Full_Analysis.md{ledger.SIDECAR_SUFFIX}").write_text(json.dumps(payload))
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=9))
    models = [r for r in ledger.read_rows(root, DAY) if r["row_type"] == "ou_model_obs"]
    assert {(r["side"], r["line"], r["p_final"]) for r in models} == {("over", 5.5, .4), ("under", 5.5, .6)}
    brief = _brief(tmp_path / "brief.json")
    data = json.loads(brief.read_text())
    data["games"][0]["players"][0]["ast"] = 4
    brief.write_text(json.dumps(data))
    ledger.settle(DAY, brief, root=root)
    settlements = [r for r in ledger.read_rows(root, DAY) if r["row_type"] == "settlement" and r["line"] == 5.5]
    assert {r["side"]: r["y"] for r in settlements} == {"over": 0, "under": 1}
    assert {r["side"]: r["verify_status"] for r in settlements} == {"over": "❌ MISS", "under": "✅ HIT"}


def test_tests_cannot_reach_the_production_ledger(monkeypatch):
    monkeypatch.delenv(ledger.ENV_ROOT, raising=False)
    with pytest.raises(ledger.LedgerIsolationError):
        ledger.ledger_root()


def test_price_observations_flag_post_tip_and_dedupe(root, tmp_path):
    folder = tmp_path / "live"
    before = TIP - timedelta(hours=6)
    _odds(folder, "2026-10-21 21:00:00", {"20": "1.9"})
    assert ledger.record_prices(folder, DAY, context="t", now=before) == 2
    assert ledger.record_prices(folder, DAY, context="t", now=before) == 0  # idempotent
    _odds(folder, "2026-10-22 13:05:00", {"20": "1.5"})
    ledger.record_prices(folder, DAY, context="t", now=TIP + timedelta(minutes=6))
    rows = [r for r in ledger.read_rows(root, DAY) if r["market"] == "pts"]
    assert [(r["price"], r["post_tip"], r["late_write"]) for r in rows] == [
        (1.9, False, False), (1.5, True, True),
    ]
    # Non-milestone (x.5) lines are never evaluated, hence never recorded.
    assert all(float(r["line"]).is_integer() for r in ledger.read_rows(root, DAY))


def test_late_snapshot_write_is_flagged_and_never_counts(root, tmp_path):
    snap = _snapshot(tmp_path / "live", role="production", created=TIP - timedelta(hours=10),
                     extraction="2026-10-22 00:30:00", legs=LEGS)
    counts = ledger.record_snapshot(snap, DAY, now=TIP + timedelta(hours=1))
    assert counts["model_obs"] == 3
    rows = ledger.read_rows(root, DAY)
    assert rows and all(r["late_write"] for r in rows)
    report = ledger.evaluate(root=root)
    assert report["counts"]["legs_without_pretip_model"] == 3
    assert report["overall"]["legs"] == 0


def test_missing_or_mismatched_sidecar_is_recorded_as_missed(root, tmp_path):
    for index, kwargs in enumerate(({"sidecar": False}, {"tamper": True})):
        snap = _snapshot(tmp_path / f"live{index}", role="production",
                         created=TIP - timedelta(hours=10 - index), extraction="2026-10-22 00:30:00",
                         legs=LEGS, **kwargs)
        ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=9))
    reasons = sorted(r["reason"] for r in ledger.read_rows(root, DAY) if r["row_type"] == "model_missing")
    assert reasons == ["sidecar_absent", "sidecar_report_mismatch"]
    assert not [r for r in ledger.read_rows(root, DAY) if r["row_type"] == "model_obs"]


def _full_day(root: Path, tmp_path: Path) -> None:
    live = tmp_path / "live"
    _odds(live, "2026-10-21 21:00:00", {"20": "2.0", "25": "3.5"})
    ledger.record_prices(live, DAY, context="warmup", now=TIP - timedelta(hours=16))
    warm = _snapshot(live, role="warmup", created=TIP - timedelta(hours=15),
                     extraction="2026-10-21 21:00:00", prices={"20": "2.0", "25": "3.5"},
                     legs=[{**leg, "p_final": 0.99} for leg in LEGS])
    ledger.record_snapshot(warm, DAY, now=TIP - timedelta(hours=15))
    prod = _snapshot(live, role="production", created=TIP - timedelta(hours=12),
                     extraction="2026-10-22 00:30:00", legs=LEGS, combos=COMBO)
    ledger.record_snapshot(prod, DAY, now=TIP - timedelta(hours=12))
    brief = _brief(tmp_path / "Results_Brief_2026-10-21.json")
    ledger.settle(DAY, brief, now=TIP + timedelta(hours=5))


def test_settlement_from_box_scores_first_write_wins(root, tmp_path):
    _full_day(root, tmp_path)
    settled = {(r["player"], r["market"], r["line"]): r["outcome"]
               for r in ledger.read_rows(root, DAY) if r["row_type"] == "settlement"}
    assert settled == {
        ("Jayson Tatum", "pts", 20.0): "hit",
        ("Jayson Tatum", "pts", 25.0): "hit",
        ("Bench Guy", "reb", 4.0): "void",
    }
    again = ledger.settle(DAY, tmp_path / "Results_Brief_2026-10-21.json")
    assert again == {"candidates": 0, "appended": 0}


def test_unmatched_player_remains_retryable_until_box_score_is_complete(root, tmp_path):
    snap = _snapshot(tmp_path / "live", role="production", created=TIP - timedelta(hours=12),
                     extraction="2026-10-22 00:30:00", legs=LEGS)
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=12))
    brief = _brief(tmp_path / "Results_Brief_2026-10-21.json")
    complete = brief.read_text()
    partial = json.loads(complete)
    partial["games"][0]["players"] = []
    brief.write_text(json.dumps(partial))
    assert ledger.settle(DAY, brief)["appended"] == 0
    assert not [r for r in ledger.read_rows(root, DAY) if r["row_type"] == "settlement"]
    brief.write_text(complete)
    assert ledger.settle(DAY, brief)["appended"] == 3
    assert ledger.settle(DAY, brief)["appended"] == 0


@pytest.mark.parametrize("status", [None, "", "In Progress", "Not Final", "Final pending"])
def test_missing_or_nonfinal_status_never_settles(root, tmp_path, status):
    snap = _snapshot(tmp_path / "live", role="production", created=TIP - timedelta(hours=12),
                     extraction="2026-10-22 00:30:00", legs=LEGS)
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=12))
    brief = _brief(tmp_path / "Results_Brief_2026-10-21.json")
    payload = json.loads(brief.read_text())
    payload["games"][0]["status"] = status
    brief.write_text(json.dumps(payload))
    assert ledger.settle(DAY, brief)["appended"] == 0


@pytest.mark.parametrize("status", ["Final", "Final/OT", "Final/2OT", "Final (boxscore)", "Final (legacy_age)"])
def test_verified_final_status_variants_settle(root, tmp_path, status):
    snap = _snapshot(tmp_path / "live", role="production", created=TIP - timedelta(hours=12),
                     extraction="2026-10-22 00:30:00", legs=LEGS)
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=12))
    brief = _brief(tmp_path / "Results_Brief_2026-10-21.json")
    payload = json.loads(brief.read_text())
    payload["games"][0]["status"] = status
    brief.write_text(json.dumps(payload))
    assert ledger.settle(DAY, brief)["appended"] == 3


def test_evaluation_metrics_clv_splits_and_sgm(root, tmp_path):
    _full_day(root, tmp_path)
    report = ledger.evaluate(root=root)
    overall = report["overall"]
    assert overall["legs"] == 3 and overall["settled"] == 2  # void excluded
    final = overall["variants"]["p_final"]
    raw = final["market_raw_close"]
    # Production snapshot (not the unpublished warm-up p=0.99) is the model of record.
    expected_model = ((0.62 - 1) ** 2 + (0.30 - 1) ** 2) / 2
    expected_market = ((1 / 1.8 - 1) ** 2 + (1 / 3.2 - 1) ** 2) / 2
    assert raw["n"] == 2
    assert math.isclose(raw["brier_model"], round(expected_model, 5))
    assert math.isclose(raw["brier_market"], round(expected_market, 5))
    assert raw["n_required_basis"]["sd_source"] == "assumed"
    assert raw["n_required"] == ledger.required_n(ledger.ASSUMED_PAIRED_SD, ledger.ASSUMED_BRIER_IMPROVEMENT)
    assert final["market_devig_close"] == {"n": 0}
    assert report["verdict_status"] == "market_not_devigged"
    clv = overall["clv_earliest_vs_close"]
    assert clv["n"] == 2
    assert math.isclose(clv["mean"], round(((2.0 / 1.8 - 1) + (3.5 / 3.2 - 1)) / 2, 5))
    assert report["by_picked"]["picked"]["legs"] == 1
    assert report["by_picked"]["not_picked"]["legs"] == 2
    assert set(report["by_market"]) == {"pts", "reb"}
    # Retired variants are no longer written to new model_obs rows.
    for retired_variant in ("p_hit_rate_10f", "p_ml", "p_monte_carlo"):
        assert overall["variants"][retired_variant]["market_raw_close"] == {"n": 0}
    sgm = report["sgm"]
    assert sgm["counts"] == {"combos": 1, "settled": 1}
    assert sgm["model_adjusted"] == {"n": 1, "brier": round((0.17 - 1) ** 2, 5), "mean_p": 0.17, "realised_rate": 1.0}
    assert sgm["sportsbet_sgm_implied"]["n"] == 0
    # N1 shadow joint probabilities are logged side by side, never picked from.
    assert sgm["model_sim_joint"] == {"n": 1, "brier": round((0.21 - 1) ** 2, 5), "mean_p": 0.21, "realised_rate": 1.0}
    assert sgm["model_sim_scaled"]["mean_p"] == 0.1953
    row = next(r for r in ledger.read_rows(root, DAY)
               if r["row_type"] == "sgm_obs" and r["snapshot_role"] == "production")
    assert (row["sim_status"], row["sim_seed"], row["sim_correlation_lift"]) == ("ok", 7, 1.05)


def test_preseason_rows_are_excluded_by_default(root, tmp_path):
    _full_day(root, tmp_path)
    path = ledger.ledger_path(root, DAY)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    path.write_text("".join(json.dumps({**r, "season_phase": "PRESEASON"}) + "\n" for r in rows))
    assert ledger.evaluate(root=root)["overall"]["legs"] == 0
    assert ledger.evaluate(root=root, include_preseason=True)["overall"]["legs"] == 3


def test_devig_and_power_math():
    assert math.isclose(ledger.devig_two_way_proportional(1.9, 1.9), 0.5)
    assert math.isclose(ledger.devig_two_way_proportional(1.5, 2.5), (1 / 1.5) / (1 / 1.5 + 1 / 2.5))
    assert ledger.required_n(0.05, 0.002) == math.ceil((1.96 * 0.05 / 0.002) ** 2) == 2401
    with pytest.raises(ValueError):
        ledger.required_n(0.05, 0.0)


# ── scheduler wiring ────────────────────────────────────────────────────────

import nba_daily_schedule as schedule  # noqa: E402


class _Log:
    def __init__(self) -> None:
        self.steps = []

    def step(self, name, status, **detail):
        self.steps.append((name, status, detail))


def test_odds_refresh_records_price_observations(root, tmp_path):
    folder = tmp_path / f"{DAY} NBA Analysis"

    def fake_scrape(command, **_kwargs):
        _odds(folder, "2026-10-22 00:30:00", {"20": "1.85"})
        return subprocess.CompletedProcess(command, 0, "", "")

    log = _Log()
    with mock.patch.object(schedule, "_run", side_effect=fake_scrape):
        schedule.refresh_sportsbet_odds(folder, DAY, protected_tags=set(), log=log,
                                        event_starts={TAG: TIP})
    assert ("market_ledger", "ok") in [(n, s) for n, s, _ in log.steps]
    rows = ledger.read_rows(root, DAY)
    assert {r["tip_source"] for r in rows} == {"official_schedule"}
    assert any(r["price"] == 1.85 for r in rows)


def test_ledger_failures_never_fail_the_run(tmp_path):
    log = _Log()
    schedule._market_ledger(log, "boom", lambda: 1 / 0)
    assert log.steps[-1][1] == "failed"
    schedule._settle_market_ledger(tmp_path, DAY, log)  # env unset under pytest
    assert log.steps[-1][:2] == ("market_ledger", "skipped")


def test_postgame_settlement_reports_missing_brief(root, tmp_path):
    log = _Log()
    schedule._settle_market_ledger(tmp_path, DAY, log)
    assert log.steps[-1][1] == "ok"
    assert log.steps[-1][2]["detail"]["status"] == "results_brief_missing"


def test_snapshot_copies_optional_market_sidecar(tmp_path):
    folder = tmp_path / f"{DAY} NBA Analysis"
    folder.mkdir()
    (folder / f"Sportsbet_Odds_{TAG}.json").write_text(json.dumps({"target_analysis_date": DAY}))
    (folder / f"nba_game_data_{TAG}.json").write_text("{}\n")
    (folder / f"Game_{TAG}_Full_Analysis.md").write_text("A" * 2500)
    (folder / f"Game_{TAG}_Full_Analysis.md{ledger.SIDECAR_SUFFIX}").write_text("{}")
    (folder / "NBA_All_SGM_Report.txt").write_text("SGM\n")
    (folder / "NBA_Banker_Report.txt").write_text("BANKER\n")
    snapshot = schedule.create_prediction_snapshot(folder, DAY, [TAG])
    assert (snapshot / f"Game_{TAG}_Full_Analysis.md{ledger.SIDECAR_SUFFIX}").is_file()


# ── generator sidecar ───────────────────────────────────────────────────────

def test_engine_sidecar_carries_the_fields_the_ledger_records():
    sys.path.insert(0, str(AUTO_DIR.parent))
    from nba_engine import report
    from nba_engine.legs import Leg

    def leg(line, price, p_ms):
        return Leg(player="Jayson Tatum", team="BOS", opponent="LAL", stat="PTS", line=line, price=price,
                   l10=[25.0] * 10, minutes_l10=36.0, hit_l10=0.7, hit_l5=0.8, hit_l3=1.0, avg=25.0,
                   median=25.0, l3_avg=25.0, cov=0.2, market=1 / price, p_c=0.61, p_s=0.66, p_ms=p_ms,
                   availability="ok", flags=[])
    legs = [leg(20.0, 1.8, 0.63), leg(25.0, 3.2, None)]
    odds = {"away_team": "BOS", "home_team": "LAL", "extraction_time": "x"}
    payload = report.sidecar("report", odds, {}, legs, [], None, {})
    by_line = {row["line"]: row for row in payload["legs"]}
    assert by_line[20.0]["p_final"] == 0.63 and by_line[25.0]["p_final"] == 0.61   # MS, else C
    assert by_line[20.0]["p_l10_base_rate"] == 0.7 and by_line[20.0]["side"] == "over"
    assert by_line[20.0]["market"] == "pts" and by_line[20.0]["picked"] is False
    assert by_line[20.0]["probability_model_id"].startswith("nba_engine:ms:")
    assert by_line[25.0]["probability_model_id"].startswith("nba_engine:c:")
    assert payload["combos"] == [] and payload["report_sha256"] == hashlib.sha256(b"report").hexdigest()


# ── two-way (Over/Under) de-vig ─────────────────────────────────────────────

def test_extractor_keeps_under_only_in_the_two_way_block():
    sys.path.insert(0, str(AUTO_DIR.parent / "nba_data_extractor" / "scripts"))
    import claw_sportsbet_odds as claw

    extractor = claw.SportsbetNBAExtractor(target_date=DAY)
    cleaned = {"Points": {
        "Jayson Tatum - Points": {"Jayson Tatum Over +24.5": "1.96", "Jayson Tatum Under +24.5": "1.8"},
        "To Score 25+ Points": {"Jayson Tatum": "1.93", "Cade Cunningham": "2.4"},
    }}
    data = extractor._format_as_sportsbet("Boston Celtics At Los Angeles Lakers", "BOS", "LAL", cleaned)
    # Picks read player_props: exactly what the Over-only extractor produced.
    assert data["player_props"]["points"] == {
        "Jayson Tatum": {"lines": {"24.5": "1.96", "25": "1.93"}},
        "Cade Cunningham": {"lines": {"25": "2.4"}},
    }
    assert data["player_props_two_way"] == {
        "points": {"Jayson Tatum": {"24.5": {"over": "1.96", "under": "1.8"}}},
    }
    assert data["two_way_capture"]["ou_pairs"] == 1
    assert data["two_way_capture"]["milestone_ladders"] == "one_sided_no_devig"


def test_two_way_ou_price_devigs_the_equivalent_milestone_leg(root, tmp_path):
    _full_day(root, tmp_path)
    live = tmp_path / "ou"
    path = _odds(live, "2026-10-22 06:30:00", {"20": "1.7"})
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["player_props_two_way"] = {
        "points": {"Jayson Tatum": {"24.5": {"over": "1.96", "under": "1.8"}}},
        "rebounds": {"Jayson Tatum": {"8.5": {"over": "1.9"}}},  # one side only: ignored
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    ledger.record_prices(live, DAY, context="t", now=TIP - timedelta(hours=7))
    ou = [r for r in ledger.read_rows(root, DAY) if r.get("price_source") == "ou_two_way"]
    assert [(r["line"], r["ou_line"], r["price"], r["complement_price"]) for r in ou] == [
        (25.0, 24.5, 1.96, 1.8),
    ]
    # Idempotent, including the two-way row.
    assert ledger.record_prices(live, DAY, context="t", now=TIP - timedelta(hours=7)) == 0

    report = ledger.evaluate(root=root)
    final = report["overall"]["variants"]["p_final"]
    devig = final["market_devig_close"]
    expected = ledger.devig_two_way_proportional(1.96, 1.8)
    assert devig["n"] == 1
    assert math.isclose(devig["brier_market"], round((expected - 1) ** 2, 5))
    # Raw close / CLV still use the milestone price only (20+ moved to 1.7).
    assert final["market_raw_close"]["n"] == 2
    assert math.isclose(final["market_raw_close"]["brier_market"],
                        round(((1 / 1.7 - 1) ** 2 + (1 / 3.2 - 1) ** 2) / 2, 5))
    assert report["overall"]["devig_coverage"] == {
        "legs_with_two_way_price": 1, "settled_with_two_way_price": 1,
        "settled_clusters_with_two_way_price": 1,
    }
    assert report["verdict_status"] == "insufficient_n"


# ── Sportsbet SGM price capture ─────────────────────────────────────────────

def _sportsbook():
    return {
        "events": {"10809360": {"id": 10809360, "externalId": 16299472, "competitionId": 6927}},
        "competitions": {"6927": {"classId": 16, "externalId": 19476}},
        "classes": {"16": {"externalId": 16}},
        "markets": {
            "1": {"eventId": 10809360, "name": "To Score 20+ Points", "externalId": 600424697,
                  "outcomeIds": [11], "sameGameMultiEnabled": True},
            "2": {"eventId": 10809360, "name": "To Score 25+ Points", "externalId": 600424699,
                  "outcomeIds": [12]},
        },
        "outcomes": {
            "11": {"name": "Jayson Tatum", "externalId": 2862294785, "winPrice": {"num": 800, "den": 1000}},
            "12": {"name": "Jayson Tatum", "externalId": 2862294790, "winPrice": {"num": 2200, "den": 1000}},
        },
    }


def test_extractor_records_sgm_pricing_ids_without_touching_props():
    sys.path.insert(0, str(AUTO_DIR.parent / "nba_data_extractor" / "scripts"))
    import claw_sportsbet_odds as claw

    extractor = claw.SportsbetNBAExtractor(target_date=DAY)
    sportsbook = _sportsbook()
    extracted = extractor._parse_normalized_markets(sportsbook)
    plain = extractor._format_as_sportsbet("Boston Celtics At Los Angeles Lakers", "BOS", "LAL",
                                           extractor._clean_markets(extracted))
    extractor._sgm_context = extractor._sgm_pricing_context(sportsbook, 10809360)
    data = extractor._format_as_sportsbet("Boston Celtics At Los Angeles Lakers", "BOS", "LAL",
                                          extractor._clean_markets(extracted))
    assert data["player_props"] == plain["player_props"]
    assert data["sgm_pricing"]["event_external_id"] == 16299472
    assert data["sgm_pricing"]["outcomes"]["points"]["Jayson Tatum"] == {
        "20": {"market_external_id": 600424697, "outcome_external_id": 2862294785},
        "25": {"market_external_id": 600424699, "outcome_external_id": 2862294790},
    }


def test_sgm_prices_are_quoted_for_published_combos_and_used_as_reference(root, tmp_path):
    _full_day(root, tmp_path)
    prod = sorted((tmp_path / "live" / "_prediction_snapshots").iterdir())[-1]
    odds_path = prod / f"Sportsbet_Odds_{TAG}.json"
    odds = json.loads(odds_path.read_text(encoding="utf-8"))
    odds["sgm_pricing"] = {
        "class_external_id": 16, "competition_external_id": 19476, "event_external_id": 16299472,
        "outcomes": {"points": {"Jayson Tatum": {
            "20": {"market_external_id": 1, "outcome_external_id": 11},
            "25": {"market_external_id": 2, "outcome_external_id": 12},
        }}},
    }
    odds_path.write_text(json.dumps(odds), encoding="utf-8")
    bodies = []

    def fake_post(body):
        bodies.append(body)
        return 200, {"price": {"quoteId": "q1", "numerator": 9, "denominator": 2}}

    counts = ledger.record_sgm_prices(prod, DAY, now=TIP - timedelta(hours=11), post=fake_post)
    assert counts == {"ok": 1, "appended": 1}
    assert bodies == [{
        "classExternalId": 16, "competitionExternalId": 19476, "eventExternalId": 16299472,
        "outcomesExternalIds": [{"marketExternalId": 1, "outcomeExternalId": 11},
                                {"marketExternalId": 2, "outcomeExternalId": 12}],
    }]
    quote = next(r for r in ledger.read_rows(root, DAY) if r["row_type"] == "sgm_price_obs")
    assert (quote["sportsbet_sgm_price"], quote["quote_id"], quote["post_tip"]) == (5.5, "q1", False)
    sgm = ledger.evaluate(root=root)["sgm"]
    assert sgm["sportsbet_sgm_implied"]["mean_p"] == round(1 / 5.5, 4)
    assert sgm["counts"]["settled_with_sportsbet_price"] == 1


def test_sgm_price_capture_records_why_a_quote_is_missing(root, tmp_path):
    _full_day(root, tmp_path)
    prod = sorted((tmp_path / "live" / "_prediction_snapshots").iterdir())[-1]
    counts = ledger.record_sgm_prices(prod, DAY, now=TIP - timedelta(hours=11),
                                      post=lambda body: pytest.fail("no ids, no request"))
    assert counts == {"event_ids_missing": 1, "appended": 1}


def test_sgm_price_capture_never_hits_the_network_under_tests(root, tmp_path):
    with pytest.raises(ledger.LedgerIsolationError):
        ledger.record_sgm_prices(tmp_path, DAY)


def test_engine_components_are_recorded_from_the_sidecar(root, tmp_path):
    """2026-11-10: the ledger copied only old-engine S names, so nba_engine's p_s was lost."""
    legs = [{**LEGS[0], "p_market": 0.5556, "p_c": 0.61, "p_s": 0.66, "p_ms": 0.62}, LEGS[1]]
    snap = _snapshot(tmp_path / "live", role="production", created=TIP - timedelta(hours=10),
                     extraction="2026-10-21 21:00:00", legs=legs)
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=9))
    rows = {r["line"]: r for r in ledger.read_rows(root, DAY) if r["row_type"] == "model_obs"}
    assert (rows[20.0]["p_market"], rows[20.0]["p_c"], rows[20.0]["p_s"], rows[20.0]["p_ms"]) == \
        (0.5556, 0.61, 0.66, 0.62)
    assert rows[25.0]["p_s"] is None          # absent in the sidecar -> null, never invented
    assert "p_s" not in ledger.MODEL_VARIANTS  # recorded only; evaluate() unchanged


def test_new_base_columns_are_recorded_and_old_snapshots_stay_unchanged(root, tmp_path, monkeypatch):
    """EXP-20261224-47：舊正式 p_final、新底 p_new_base、換底正式 p_official 同原因每隻腳照抄；舊快照冇呢組欄就唔寫。"""
    monkeypatch.setenv("WC_NBA_NEW_BASE", "1")
    new = {"p_s4": 0.6, "p_ms4": 0.58, "p_new_base": 0.64, "p_official": 0.6,
           "official_source": "new_base", "official_reason": None}
    snap = _snapshot(tmp_path / "live", role="production", created=TIP - timedelta(hours=10),
                     extraction="2026-10-21 21:00:00", legs=[{**LEGS[0], **new}, LEGS[1]])
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=9))
    rows = {r["line"]: r for r in ledger.read_rows(root, DAY) if r["row_type"] == "model_obs"}
    assert {k: rows[20.0][k] for k in new} == new
    assert not {"p_new_base", "p_official", "official_source", "official_reason"} & set(rows[25.0])
    monkeypatch.setenv("WC_NBA_NEW_BASE", "0")
    other = tmp_path / "ledger-off"
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=9), root=other)
    assert not any("p_official" in row for row in ledger.read_rows(other, DAY))
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=9), root=root)
    assert [r for r in ledger.read_rows(root, DAY) if r["row_type"] == "model_obs"] == list(rows.values())


RETIRED_MODEL_OBS_KEYS = {
    "early_season_guard", "mc_model_version", "p_hit_rate_10f", "p_ml", "p_monte_carlo",
    "shadow_fit_inputs", "shadow_fit_prob_A", "shadow_fit_status", "shadow_fit_version",
    *(f"season_rate{ver}_{suffix}"
      for ver in ("", "_v2", "_v3", "_v4")
      for suffix in ("inputs", "prob_S", "status", "version")),
}
RETIRED_AVAILABILITY_KEYS = {
    "official_level", "official_status", "official_reason",
    "official_report_status", "official_report_time", "official_submitted",
}


def test_record_snapshot_omits_retired_fields(root, tmp_path):
    """2026-11-30: retired fields must no longer be written to new ledger rows."""
    leg_with_retired = {
        **LEGS[0],
        "p_l10_base_rate": 0.7,
        "mc_model_version": "legacy-mc",
        "early_season_guard": True,
        "shadow_fit_prob_A": 0.5, "shadow_fit_version": "v1", "shadow_fit_status": "ok", "shadow_fit_inputs": {"mu": 1},
        "season_rate_prob_S": 0.5, "season_rate_version": "v1", "season_rate_status": "ok", "season_rate_inputs": {"mu": 1},
        "season_rate_v2_prob_S": 0.5, "season_rate_v2_version": "v2", "season_rate_v2_status": "ok", "season_rate_v2_inputs": {"mu": 1},
        "season_rate_v3_prob_S": 0.5, "season_rate_v3_version": "v3", "season_rate_v3_status": "ok", "season_rate_v3_inputs": {"mu": 1},
        "season_rate_v4_prob_S": 0.5, "season_rate_v4_version": "v4", "season_rate_v4_status": "ok", "season_rate_v4_inputs": {"mu": 1},
    }
    snap = _snapshot(tmp_path / "live", role="production", created=TIP - timedelta(hours=10),
                     extraction="2026-10-21 21:00:00", legs=[leg_with_retired, LEGS[1]])
    sidecar_path = snap / f"Game_{TAG}_Full_Analysis.md{ledger.SIDECAR_SUFFIX}"
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    sidecar["availability"] = {
        "injuries": {"BOS": {"Jayson Tatum": "Questionable"}},
        "official": {"BOS": {"status": "submitted", "report_time": "17:00", "submitted": True,
                             "players": {"jaysontatum": {"player": "Jayson Tatum", "status": "Questionable",
                                                         "level": "dtd", "reason": "ankle"}}}},
    }
    sidecar_path.write_text(json.dumps(sidecar), encoding="utf-8")

    counts = ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=9))
    assert counts["model_obs"] == 2
    rows = ledger.read_rows(root, DAY)
    model_rows = [r for r in rows if r["row_type"] == "model_obs"]
    avail_rows = [r for r in rows if r["row_type"] == "availability_obs"]
    assert len(model_rows) == 2
    assert len(avail_rows) == 1
    for row in model_rows:
        assert RETIRED_MODEL_OBS_KEYS.isdisjoint(row.keys())
        assert "p_final" in row and "p_l10_base_rate" in row
    assert RETIRED_AVAILABILITY_KEYS.isdisjoint(avail_rows[0].keys())
    assert avail_rows[0]["espn_level"] == "dtd" and avail_rows[0]["espn_status"] == "Questionable"
    report = ledger.evaluate(root=root)
    assert report["overall"]["legs"] == 2


def test_evaluate_keeps_backward_compat_for_legacy_model_obs_rows(root):
    """Old ledger rows with retired variant columns still evaluate without error."""
    base = {
        "schema": ledger.SCHEMA, "target_date": DAY, "game_tag": TAG,
        "snapshot_id": "20261022-003000", "snapshot_role": "production",
        "snapshot_created_at": (TIP - timedelta(hours=12)).isoformat(),
        "tip_off": ledger._iso(TIP), "tip_unknown": False, "post_tip": False, "late_write": False,
        "season_phase": "EARLY_REGULAR",
    }
    ledger.append_rows(root, DAY, [
        {"row_type": "price_obs", **base, "player": "Jayson Tatum", "market": "pts", "line": 20.0,
         "side": "over", "price": 1.8, "complement_price": None, "price_source": "milestone_one_sided",
         "captured_at": ledger._iso(TIP - timedelta(hours=12))},
        {"row_type": "price_obs", **base, "player": "Jayson Tatum", "market": "pts", "line": 25.0,
         "side": "over", "price": 3.2, "complement_price": None, "price_source": "milestone_one_sided",
         "captured_at": ledger._iso(TIP - timedelta(hours=12))},
        {"row_type": "model_obs", **base, "player": "Jayson Tatum", "team": "BOS", "market": "pts", "line": 20.0,
         "side": "over", "price_at_model": 1.8, "p_final": 0.62, "p_hit_rate_10f": 0.6,
         "p_ml": 0.55, "p_monte_carlo": 0.58},
        {"row_type": "model_obs", **base, "player": "Jayson Tatum", "team": "BOS", "market": "pts", "line": 25.0,
         "side": "over", "price_at_model": 3.2, "p_final": 0.30, "p_hit_rate_10f": 0.3,
         "p_ml": None, "p_monte_carlo": 0.33},
        {"row_type": "settlement", **base, "player": "Jayson Tatum", "market": "pts", "line": 20.0,
         "side": "over", "outcome": "hit", "y": 1},
        {"row_type": "settlement", **base, "player": "Jayson Tatum", "market": "pts", "line": 25.0,
         "side": "over", "outcome": "hit", "y": 1},
    ])
    overall = ledger.evaluate(root=root)["overall"]
    assert overall["variants"]["p_ml"]["market_raw_close"]["n"] == 1

@pytest.mark.parametrize('old_date', ['2026-10-21', None])
def test_partial_index_does_not_settle_old_cross_day_game(root, tmp_path, monkeypatch, old_date):
    from nba_reflector.scripts import fetch_nba_results as fetch
    event = json.loads((AUTO_DIR.parent / 'nba_reflector/tests/fixtures/espn_scoreboard_20261020.json').read_text())['events'][0]
    event['date'] = '2026-10-21T19:00Z'
    snap = _snapshot(tmp_path / 'live', role='production', created=TIP - timedelta(hours=12),
                     extraction='2026-10-22 00:30:00', legs=LEGS)
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=12))
    brief = _brief(tmp_path / 'Results_Brief_2026-10-21.json')
    previous = json.loads(brief.read_text())
    if old_date:
        previous['games'][0]['sydney_date'] = old_date
    brief.write_text(json.dumps(previous))
    monkeypatch.setattr(fetch, 'fetch_espn_events', lambda day: ([event], True) if day == '2026-10-21' else ([], False))
    monkeypatch.setattr(fetch, 'process_game', lambda game, **kw: {'game_id': game['gameId'], 'status': 'Final', 'final_score': 'ok', 'blowout': False, 'away': {'team': 'BOS'}, 'home': {'team': 'DET'}})
    monkeypatch.setattr(sys, 'argv', ['fetch', '--date', '2026-10-21', '--sydney-date', DAY, '--dir', str(tmp_path), '--games', 'BOS_DET'])
    with pytest.raises(SystemExit):
        fetch.main()
    data = json.loads(brief.read_text())
    assert len(data['games']) == 1 and data['index_partial'] is True
    # Exercise the ledger's independent guard even if an old brief contains a stale row.
    data['games'].append(previous['games'][0])
    brief.write_text(json.dumps(data))
    assert ledger.settle(DAY, brief, root=root)['appended'] == 0
    # The failed archive can leave the old final bytes as the primary file.
    from nba_results_brief import partial_index_marker
    partial_index_marker(brief).touch()
    brief.write_text(json.dumps(previous))
    assert ledger.settle(DAY, brief, root=root)['appended'] == 0
    assert not [row for row in ledger.read_rows(root, DAY) if row['row_type'] == 'settlement']


def test_postponed_void_is_immutable_on_later_final(root, tmp_path):
    snap = _snapshot(tmp_path / 'live', role='production', created=TIP - timedelta(hours=12),
                     extraction='2026-10-22 00:30:00', legs=LEGS)
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=12))
    brief = _brief(tmp_path / 'Results_Brief_2026-10-21.json')
    final = brief.read_text()
    payload = json.loads(final)
    payload['games'][0]['status'] = 'Postponed'
    brief.write_text(json.dumps(payload))
    assert ledger.settle(DAY, brief, now=TIP + timedelta(hours=2))['appended'] == 3
    rows = [r for r in ledger.read_rows(root, DAY) if r['row_type'] == 'settlement']
    assert all(r['outcome'] == 'void' and r['void_reason'] == 'game_postponed' for r in rows)
    brief.write_text(final)
    assert ledger.settle(DAY, brief, now=TIP + timedelta(days=5))['appended'] == 0


def test_suspended_partial_sgm_tracking_matches_dashboard_proposal(root, tmp_path, monkeypatch):
    snap = _snapshot(tmp_path / 'live', role='production', created=TIP - timedelta(hours=12),
                     extraction='2026-10-22 00:30:00', legs=LEGS)
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=12))
    folder = tmp_path / f'{DAY} NBA Analysis'
    folder.mkdir()
    brief = _brief(folder / 'Results_Brief_2026-10-21.json')
    data = json.loads(brief.read_text())
    data['games'][0]['status'] = 'Suspended'
    brief.write_text(json.dumps(data))
    ledger.settle(DAY, brief, now=TIP + timedelta(hours=2), root=root)
    rows = [r for r in ledger.read_rows(root, DAY) if r['row_type'] == 'settlement']
    sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'Horse_Racing_Dashboard' / 'backend'))
    from services import settlement_exporter, nba_tracking
    game = data['games'][0]
    tag = f"{game['away']['team']} @ {game['home']['team']}"
    monkeypatch.setattr(settlement_exporter, 'export_nba_snapshot', lambda *a, **kw: {
        'recommendations': [{'id': 'sgm', 'event_name': tag, 'bet_type': 'combo', 'legs': LEGS}]})
    proposal = settlement_exporter.export_nba_settlements(folder)['settlements'][0]
    assert rows and nba_tracking.settle_sgm(2.0, [r['outcome'] for r in rows])[0] == proposal['status'] == 'void'


@pytest.mark.parametrize("raises", [False, True])
def test_settlement_timing_records_status_and_preserves_exception(raises):
    import nba_daily_schedule as schedule

    class Log:
        def __init__(self):
            self.steps = []

        def step(self, name, status, **details):
            self.steps.append((name, status, details))

    log = Log()
    if raises:
        with pytest.raises(ValueError, match="synthetic"):
            with schedule._timed_settlement(log, "synthetic"):
                raise ValueError("synthetic")
    else:
        with schedule._timed_settlement(log, "synthetic"):
            pass
    name, status, details = log.steps[0]
    assert name == "synthetic"
    assert status == ("failed" if raises else "ok")
    assert details["elapsed_s"] >= 0


@pytest.mark.parametrize("raises", [False, True])
def test_deploy_timing_logs_failure_without_changing_exception(raises, capsys):
    import nba_daily_schedule  # adds the hook directory to sys.path
    import cloudflare_deploy_hook as hook

    if raises:
        with pytest.raises(ValueError, match="synthetic"):
            with hook._timed_stage("synthetic"):
                raise ValueError("synthetic")
    else:
        with hook._timed_stage("synthetic"):
            pass
    record = json.loads(capsys.readouterr().out)
    assert record["stage"] == "synthetic"
    assert record["status"] == ("failed" if raises else "ok")
    assert record["elapsed_s"] >= 0


@pytest.mark.parametrize("raises", [False, True])
def test_settlement_timing_write_failure_is_best_effort(raises, capsys):
    import nba_daily_schedule as schedule

    class BrokenLog:
        def step(self, *args, **kwargs):
            raise OSError("disk full")

    def work():
        with schedule._timed_settlement(BrokenLog(), "synthetic"):
            if raises:
                raise ValueError("original")

    if raises:
        with pytest.raises(ValueError, match="original"):
            work()
    else:
        work()
    assert "Warning" in capsys.readouterr().err


def test_sgm_value_first_snapshot_and_no_requote(root, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from nba_engine import legs as engine_legs
    import nba_sgm_value

    fake_legs = [SimpleNamespace(player=p, team='BOS', stat='REB', line=5., p_final=.7,
                                 probability_model_id='fixture') for p in ('A', 'B', 'C')]
    monkeypatch.setattr(engine_legs, 'build_legs', lambda odds, package: (fake_legs, {}))
    monkeypatch.setattr(nba_sgm_value, 'c_selection_and_pool', lambda legs, phase: (fake_legs, 'test', fake_legs))
    future = datetime.now(timezone.utc) + timedelta(days=1)
    snapshot_legs = [{'player': l.player, 'market': 'reb', 'line': l.line, 'side': 'over'} for l in fake_legs]
    snap = _snapshot(tmp_path, role='production', created=future, extraction=future.isoformat(), legs=snapshot_legs)
    path = snap / f'Sportsbet_Odds_{TAG}.json'
    odds = json.loads(path.read_text())
    odds.update(event_start_time=future.isoformat(), sgm_pricing={'event_external_id': 'event'})
    path.write_text(json.dumps(odds))
    (snap / f'nba_game_data_{TAG}.json').write_text('{}')
    calls = []
    def quote(odds, legs):
        calls.append(legs)
        if len(calls) == 2:
            raise ValueError('fixture')
        return SimpleNamespace(quote={'status': 'ok', 'decimal_odds': 2.5})
    assert ledger.record_sgm_value(snap, DAY, root=root, quote=quote)['appended'] == 4
    assert ledger.record_sgm_value(snap, DAY, root=root, quote=quote)['appended'] == 0
    rows = [r for r in ledger.read_rows(root, DAY) if r.get('pair_id') != 'snapshot']
    assert len(calls) == len(rows) == 3
    assert sum(r['failure_reason'] == 'quote_error:ValueError' for r in rows) == 1
    other = _snapshot(tmp_path, role='final_refresh', created=future + timedelta(seconds=1), extraction=future.isoformat(), legs=[])
    (other / path.name).write_text(path.read_text())
    assert ledger.record_sgm_value(other, DAY, root=root, quote=quote)['appended'] == 0
    assert len(calls) == 3


def test_sgm_value_settlement_reuses_legs_and_retries(root, tmp_path):
    def leg(player, line):
        return {'player': player, 'market': 'pts', 'line': line, 'side': 'over'}
    base = {'row_type': 'sgm_value_obs', 'target_date': DAY, 'game_tag': TAG,
            'event_id': 'e', 'snapshot_id': 's'}
    ledger.append_rows(root, DAY, [
        {**base, 'pair_id': 'hit', 'legs': [leg('Jayson Tatum', 20), leg('Jayson Tatum', 25)]},
        {**base, 'pair_id': 'miss', 'legs': [leg('Jayson Tatum', 20), leg('Jayson Tatum', 30)]},
        {**base, 'pair_id': 'void', 'legs': [leg('Jayson Tatum', 30),
          {'player': 'Bench Guy', 'market': 'reb', 'line': 4, 'side': 'over'}]},
        {**base, 'pair_id': 'pending', 'legs': [leg('Jayson Tatum', 20), leg('Missing', 10)]},
        {**base, 'pair_id': 'snapshot', 'legs': []},
    ])
    brief = _brief(tmp_path / 'brief.json')
    ledger.settle(DAY, brief, root=root)
    pairs = {r['pair_id']: r for r in ledger.read_rows(root, DAY)
             if r['row_type'] == 'sgm_value_settlement'}
    assert {k: v['outcome'] for k, v in pairs.items()} == {'hit': 'hit', 'miss': 'miss', 'void': 'void'}
    assert [pairs[k]['y'] for k in ('hit', 'miss', 'void')] == [1, 0, None]
    assert ledger.settle(DAY, brief, root=root)['appended'] == 0


def test_sgm_value_budget_stops_new_quotes(monkeypatch):
    from types import SimpleNamespace
    import nba_sgm_value
    legs = [SimpleNamespace(player=p, team='BOS', stat='REB', line=5., p_final=.7,
                            probability_model_id='fixture') for p in ('A', 'B', 'C')]
    monkeypatch.setattr(nba_sgm_value, 'c_selection_and_pool', lambda *_: (legs, 'test', legs))
    ticks = iter([59.0, 60.0, 61.0])
    monkeypatch.setattr(nba_sgm_value.time, 'monotonic', lambda: next(ticks))
    calls = []
    def quote(*args):
        calls.append(args)
        return SimpleNamespace(quote={'status': 'ok', 'decimal_odds': 2})
    rows = nba_sgm_value.pair_rows({'sgm_pricing': {'event_external_id': 'e'}}, legs,
        target_date=DAY, game_tag=TAG, snapshot_id='s', model_commit='m', quote=quote, deadline=60)
    assert len(calls) == 1
    assert [r['failure_reason'] for r in rows] == [None, 'budget_exhausted', 'budget_exhausted']


def test_sgm_value_deduplicates_pairs_within_request(monkeypatch):
    from types import SimpleNamespace
    import nba_sgm_value
    legs = [SimpleNamespace(player=p, team='BOS', stat='REB', line=5., p_final=.7,
                            probability_model_id='fixture') for p in ('A', 'B', 'C', 'D', 'A')]
    monkeypatch.setattr(nba_sgm_value, 'c_selection_and_pool', lambda *_: (legs, 'test', legs))
    calls = []
    def quote(*args):
        calls.append(args)
        return SimpleNamespace(quote={'status': 'ok'})
    nba_sgm_value.pair_rows({'sgm_pricing': {'event_external_id': 'e'}}, legs,
        target_date=DAY, game_tag=TAG, snapshot_id='s', model_commit='m', quote=quote)
    assert len(calls) == 6


def test_sgm_value_waits_for_complete_leg_pool(root, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from nba_engine import legs as engine_legs
    import nba_sgm_value
    legs = [SimpleNamespace(player=p, team='BOS', stat='REB', line=5., p_final=.7,
                            probability_model_id='fixture') for p in ('A', 'B', 'C')]
    monkeypatch.setattr(engine_legs, 'build_legs', lambda *_: (legs, {}))
    monkeypatch.setattr(nba_sgm_value, 'c_selection_and_pool', lambda *_: (legs, 'test', legs))
    future = datetime.now(timezone.utc) + timedelta(days=1)
    calls = []
    def quote(*args):
        calls.append(args)
        return SimpleNamespace(quote={'status': 'ok'})
    for offset, complete in [(0, False), (1, True)]:
        snap = _snapshot(tmp_path, role='production', created=future + timedelta(seconds=offset),
                         extraction=future.isoformat(), legs=[])
        path = snap / f'Sportsbet_Odds_{TAG}.json'
        odds = json.loads(path.read_text())
        odds.update(event_start_time=future.isoformat(), sgm_pricing={'event_external_id': 'event'})
        path.write_text(json.dumps(odds))
        (snap / f'nba_game_data_{TAG}.json').write_text('{}')
        side = snap / f'Game_{TAG}_Full_Analysis.md{ledger.SIDECAR_SUFFIX}'
        data = json.loads(side.read_text())
        data['legs'] = [{'player': l.player, 'market': 'reb', 'line': l.line, 'side': 'over'}
                        for l in (legs if complete else legs[:1])]
        side.write_text(json.dumps(data))
        ledger.record_sgm_value(snap, DAY, root=root, quote=quote)
        assert len(calls) == (3 if complete else 0)


def test_sgm_value_step_is_last_and_swallows_logging_failures(monkeypatch):
    import inspect
    import nba_daily_schedule as schedule
    source = inspect.getsource(schedule.run_pregame)
    assert source.index('_send_featured_card(target_date, snapshot, log,') < source.rindex('_sgm_value_step(')
    class BadLog:
        def step(self, *args, **kwargs):
            raise RuntimeError('logging failed')
    monkeypatch.setattr(schedule.market_ledger, 'record_sgm_value', lambda *a, **kw: {})
    schedule._sgm_value_step(BadLog(), None, DAY, None)


def test_3pm_shadow_is_recorded_in_ledger(root, tmp_path):
    legs = [{"player": "Jayson Tatum", "team": "BOS", "market": "fg3m", "line": 2,
             "side": "over", "price": 1.8, "p_final": .6, "p_3pm_bb": .55,
             "p_3pm_bb_reason": None}]
    snap = _snapshot(tmp_path / "live", role="production", created=TIP - timedelta(hours=10),
                     extraction="2026-10-22 00:30:00", legs=legs)
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=9))
    row = next(r for r in ledger.read_rows(root, DAY) if r["row_type"] == "model_obs")
    assert (row["p_final"], row["p_3pm_bb"], row["p_3pm_bb_reason"]) == (.6, .55, None)


def test_stopped_3pm_shadow_is_not_written_for_new_snapshots(root, tmp_path):
    legs = [{"player": "Jayson Tatum", "team": "BOS", "market": "fg3m", "line": 2,
             "side": "over", "price": 1.8, "p_final": .6}]
    snap = _snapshot(tmp_path / "live", role="production", created=TIP - timedelta(hours=10),
                     extraction="2026-10-22 00:30:00", legs=legs)
    ledger.record_snapshot(snap, DAY, now=TIP - timedelta(hours=9))
    row = next(r for r in ledger.read_rows(root, DAY) if r["row_type"] == "model_obs")
    assert row["p_final"] == .6 and not any(k.startswith("p_3pm_bb") for k in row)


def test_evaluation_compaction_preserves_full_report(root, tmp_path, monkeypatch):
    _full_day(root, tmp_path)
    rows = ledger.read_rows(root, DAY)
    rows.extend([
        {'row_type': 'no_prediction', 'target_date': DAY, 'game_tag': 'OTHER'},
        {'row_type': 'model_missing', 'target_date': DAY, 'game_tag': 'OTHER', 'unused': 'x' * 200},
        {'row_type': 'selection_obs', 'target_date': DAY, 'game_tag': TAG, 'unused': 'x' * 200},
    ])
    path = ledger.ledger_path(root, DAY)
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
    compact = ledger.evaluate(root=root, return_legs=True)
    monkeypatch.setattr(ledger, '_evaluation_row', lambda row: row)
    reference = ledger.evaluate(root=root, return_legs=True)
    compact.pop('generated_at')
    reference.pop('generated_at')
    assert compact == reference


def test_compacted_evaluation_matches_sports_review_for_rich_rows(root, tmp_path, monkeypatch):
    _full_day(root, tmp_path)
    path = ledger.ledger_path(root, DAY)
    rows = ledger.read_rows(root, DAY)
    for row in rows:
        row['diagnostics'] = {'source_reason': 'synthetic rich record', 'values': list(range(20))}
        if row.get('row_type') == 'model_obs':
            row['probability_model_id'] = 'fixture_model'
            row['tip_source'] = 'official_schedule'
            row['prop_training'] = {'contract': 'example', 'status': 'not_recorded'}
    rows.extend([
        {'row_type': 'no_prediction', 'target_date': DAY, 'game_tag': 'SKIP', 'reason': 'no report'},
        {'row_type': 'model_obs', 'target_date': DAY, 'game_tag': 'SKIP', 'player': 'x',
         'market': 'pts', 'line': 5, 'snapshot_id': 's', 'snapshot_role': 'production', 'p_final': 0.6},
        {'row_type': 'model_missing', 'target_date': DAY, 'game_tag': TAG, 'reason': 'missing'},
        {'row_type': 'selection_obs', 'target_date': DAY, 'game_tag': TAG,
         'diagnostics': {'selection_reason': 'synthetic'}},
    ])
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
    shared = AUTO_DIR.parents[1] / 'shared_wong_choi'
    monkeypatch.syspath_prepend(str(shared))
    import post_review_sports
    compact = ledger.evaluate(root=root, return_legs=True)
    compact_rows, compact_meta = post_review_sports.nba_rows(DAY, 1, root=root)
    monkeypatch.setattr(ledger, '_evaluation_row', lambda row: row)
    reference = ledger.evaluate(root=root, return_legs=True)
    reference_rows, reference_meta = post_review_sports.nba_rows(DAY, 1, root=root)
    compact.pop('generated_at')
    reference.pop('generated_at')
    assert compact == reference
    assert compact_rows == reference_rows
    assert compact_meta == reference_meta
    assert compact['no_prediction_exclusions'] == [{'target_date': DAY, 'game_tag': 'SKIP'}]
    assert compact['counts']['excluded_no_prediction_rows'] == 1


def test_day_partitions_preserve_exclusions_first_labels_and_all_evidence(root, tmp_path):
    import nba_prop_training
    _full_day(root, tmp_path)
    first = ledger.read_rows(root, DAY)
    def remap(day):
        records = [dict(r, target_date=day) for r in first]
        for row in records:
            if row.get("snapshot_id"):
                row["snapshot_id"] = day + row["snapshot_id"]
        return records
    tomorrow = (datetime.fromisoformat(DAY) + timedelta(days=1)).date().isoformat()
    later = (datetime.fromisoformat(DAY) + timedelta(days=2)).date().isoformat()
    second = remap(tomorrow)
    for row in list(second):
        if row.get("row_type") == "settlement" and row.get("y") is not None:
            second.append(dict(row, y=1-row["y"]))
    skipped = remap(later) + [{"row_type": "no_prediction", "target_date": later, "game_tag": None}]
    for day, rows in ((tomorrow, second), (later, skipped)):
        ledger.ledger_path(root, day).write_text("".join(json.dumps(r) + "\n" for r in rows))
    merged = ledger.evaluate(root=root, return_legs=True)
    ref = ledger.evaluate(root=root, until=DAY, return_legs=True)
    assert merged["legs"] == ref["legs"] + [
        dict(r, key=(tomorrow, *r["key"][1:])) for r in ref["legs"]]
    assert merged["counts"]["excluded_no_prediction_rows"] == len(skipped)-1
    assert merged["no_prediction_exclusions"] == [{"target_date": later, "game_tag": None}]
    assert merged["prop_training_evidence"] == nba_prop_training.summary(first + second + skipped)
    assert merged["sgm"]["counts"]["combos"] == 2 * ref["sgm"]["counts"]["combos"]


def test_refuse_cross_date_ledger_row(root, tmp_path):
    _full_day(root, tmp_path)
    with ledger.ledger_path(root, DAY).open("a") as output:
        output.write(json.dumps({"target_date": "2000-01-01", "row_type": "no_prediction"}) + "\n")
    with pytest.raises(ValueError, match="ledger date mismatch"):
        ledger.evaluate(root=root)


@pytest.mark.parametrize("fragment", ["{", "[]", '{"row_type":" "}', '{}'])
def test_strict_health_scan_rejects_missing_rows_without_changing_default_reader(root, fragment):
    path = ledger.ledger_path(root, DAY)
    path.parent.mkdir(parents=True)
    path.write_text('{"row_type":"model_obs"}\n' + fragment + '\n{"row_type":"settlement"}\n')
    with pytest.raises(ValueError):
        list(ledger._iter_rows(root, DAY, strict=True))
    default = ledger.read_rows(root, DAY)
    assert default[0]["row_type"] == "model_obs"
    assert default[-1]["row_type"] == "settlement"


@pytest.mark.parametrize("mutation", ["append", "replace", "delete"])
def test_strict_health_scan_is_invalid_if_ledger_changes(root, mutation):
    path = ledger.ledger_path(root, DAY)
    path.parent.mkdir(parents=True)
    source = '{"row_type":"model_obs"}\n'
    path.write_text(source)
    scan = ledger._iter_rows(root, DAY, strict=True)
    assert next(scan)["row_type"] == "model_obs"
    if mutation == "append":
        with path.open("a") as handle:
            handle.write(source)
    elif mutation == "replace":
        other = path.with_name("tmp")
        other.write_text(source)
        other.replace(path)
    else:
        path.unlink()
    with pytest.raises(OSError):
        list(scan)


@pytest.mark.parametrize("missing", [False, True])
def test_strict_health_scan_never_treats_symlink_as_empty_or_verified(root, missing):
    p = ledger.ledger_path(root, DAY)
    p.parent.mkdir(parents=True, exist_ok=True)
    other = p.with_suffix(".other")
    if not missing:
        other.write_text('{"row_type":"model_obs"}\n')
    p.symlink_to(other)
    with pytest.raises(OSError, match="symlink"):
        list(ledger._iter_rows(root, DAY, strict=True))
    assert len(ledger.read_rows(root, DAY)) == int(not missing)


def _settlement(player: str, **extra) -> dict:
    return {"row_type": "settlement", "game_tag": TAG, "player": player, "market": "points",
            "line": 20, "side": "over", **extra}


def _players(root: Path) -> list[str]:
    return [row["player"] for row in ledger.read_rows(root, DAY)]


def test_append_after_a_torn_line_keeps_the_new_row_readable(root):
    """上次寫到一半死機：半截行自成一行照當壞行，新行要讀得返，舊內容一個 byte 都唔准郁。"""
    ledger.append_rows(root, DAY, [_settlement("Old")])
    path = ledger.ledger_path(root, DAY)
    with path.open("ab") as handle:
        handle.write(b'{"row_type": "settlement", "pla')
    before = path.read_bytes()
    assert ledger.append_rows(root, DAY, [_settlement("New")]) == 1
    assert path.read_bytes().startswith(before + b"\n")
    assert _players(root) == ["Old", "New"]
    with pytest.raises(json.JSONDecodeError):            # 健康檢查照樣報壞行
        list(ledger._iter_rows(root, DAY, strict=True))
    after = path.read_bytes()
    assert ledger.append_rows(root, DAY, [_settlement("New")]) == 0 and path.read_bytes() == after


def test_append_after_a_complete_row_without_newline_keeps_both(root):
    ledger.append_rows(root, DAY, [_settlement("Old")])
    path = ledger.ledger_path(root, DAY)
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    assert ledger.append_rows(root, DAY, [_settlement("New")]) == 1
    assert _players(root) == ["Old", "New"]
    assert len(list(ledger._iter_rows(root, DAY, strict=True))) == 2


def test_normal_and_empty_files_get_no_blank_line(root):
    path = ledger.ledger_path(root, DAY)
    path.parent.mkdir(parents=True)
    path.touch()
    ledger.append_rows(root, DAY, [_settlement("A")])
    ledger.append_rows(root, DAY, [_settlement("B")])
    assert path.read_bytes().count(b"\n") == 2 and b"\n\n" not in path.read_bytes()


def test_a_write_cut_at_any_byte_never_blocks_later_rows(root):
    """名有特別字母都一樣：斷喺邊個位，之後照寫照讀得返。"""
    path = ledger.ledger_path(root, DAY)
    ledger.append_rows(root, DAY, [_settlement("Nikola Jokić", note="測試")])
    whole = path.read_bytes()
    for cut in range(1, len(whole)):
        path.write_bytes(whole[:cut])
        assert ledger.append_rows(root, DAY, [_settlement("Luka Dončić")]) == 1
        assert _players(root)[-1] == "Luka Dončić"
@pytest.mark.parametrize('reverse', [False, True])
def test_alias_identity_survives_duplicate_research_rows(root, tmp_path, reverse):
    leg = {'player': 'Jabari Smith', 'team': 'BOS', 'roster_name': 'Jabari Smith Jr.',
           'player_id': '4432639', 'market': 'pts', 'line': 10, 'side': 'over'}
    incomplete = {k: v for k, v in leg.items() if k not in ('roster_name', 'player_id')}
    base = {'target_date': DAY, 'game_tag': TAG}
    rows = [{**base, **leg, 'row_type': 'model_obs'},
            {**base, 'row_type': 'sgm_value_obs', 'pair_id': 'p', 'legs': [incomplete]}]
    ledger.append_rows(root, DAY, rows[::-1] if reverse else rows)
    path = _brief(tmp_path / 'brief.json')
    brief = json.loads(path.read_text())
    brief['games'][0]['players'] = [{'name': 'Jabari Smith Jr.', 'team': 'BOS', 'minutes': '30', 'pts': 20}]
    path.write_text(json.dumps(brief))
    assert ledger.settle(DAY, path, root=root)['appended'] >= 1
    assert any(r.get('player') == 'Jabari Smith' and r.get('outcome') == 'hit'
               for r in ledger.read_rows(root, DAY) if r['row_type'] == 'settlement')
    assert ledger.settle(DAY, path, root=root)['appended'] == 0


def test_sgm_value_preserves_player_identity(monkeypatch):
    from types import SimpleNamespace
    import nba_sgm_value
    legs = [SimpleNamespace(player=p, team='HOU', stat='PTS', line=10, p_final=.7,
             probability_model_id='test', roster_name=n, player_id=i)
            for p, n, i in [('Jabari Smith', 'Jabari Smith Jr.', '4432639'), ('Other Player', 'Other Player', '2')]]
    monkeypatch.setattr(nba_sgm_value, 'c_selection_and_pool', lambda *_: (legs, 'test', legs))
    rows = nba_sgm_value.pair_rows({}, legs, target_date=DAY, game_tag=TAG, snapshot_id='s',
                                   model_commit='m', quote=lambda *_: SimpleNamespace(quote={'status': 'ok'}))
    assert rows[0]['legs'][0]['roster_name'] == 'Jabari Smith Jr.'
    assert rows[0]['legs'][0]['player_id'] == '4432639'


def test_conflicting_verified_alias_teams_stay_unsettled(root, tmp_path):
    leg = {'player': 'Jabari Smith', 'team': 'BOS', 'roster_name': 'Jabari Smith Jr.',
           'player_id': '4432639', 'market': 'pts', 'line': 10, 'side': 'over'}
    base = {'target_date': DAY, 'game_tag': TAG}
    ledger.append_rows(root, DAY, [{**base, **leg, 'row_type': 'model_obs'},
        {**base, 'row_type': 'sgm_value_obs', 'pair_id': 'p', 'legs': [{**leg, 'team': 'LAL'}]}])
    path = _brief(tmp_path / 'brief.json')
    brief = json.loads(path.read_text())
    brief['games'][0]['players'] = [{'name': 'Jabari Smith Jr.', 'team': 'BOS', 'minutes': '30', 'pts': 20}]
    path.write_text(json.dumps(brief))
    assert ledger.settle(DAY, path, root=root)['appended'] == 0


@pytest.mark.parametrize("mode", ["0", "1"])
def test_record_snapshot_standalone(tmp_path, root, monkeypatch, mode):
    monkeypatch.setenv("WC_NBA_NEW_BASE", mode)
    folder = _snapshot(tmp_path, role="production", created=TIP - timedelta(hours=2),
                       extraction=(TIP - timedelta(hours=3)).isoformat(), legs=[])
    cmd = [sys.executable, str(AUTO_DIR / "nba_market_ledger.py"), "record-snapshot",
           "--date", DAY, "--snapshot", str(folder)]
    monkeypatch.delenv("PYTHONPATH", raising=False)
    for _ in range(2):
        assert "model_obs" in json.loads(subprocess.check_output(cmd, cwd=tmp_path))


def test_player_estimates_leave_sealed_ledger_bytes_and_report_binding_intact(tmp_path):
    snap = _snapshot(tmp_path, role="production", created=TIP - timedelta(hours=10),
                     extraction="2026-10-22 00:30:00", legs=LEGS, combos=COMBO)
    old, new = tmp_path / "before", tmp_path / "after"
    now = TIP - timedelta(hours=9)
    ledger.record_snapshot(snap, DAY, now=now, root=old)
    report = snap / f"Game_{TAG}_Full_Analysis.md"
    side = Path(str(report) + ledger.SIDECAR_SUFFIX)
    payload = json.loads(side.read_text())
    payload["new_base_estimates"] = {"1": {"player": "Jayson Tatum", "team": "BOS",
                                          "model_id": "fixture", "pts": 25., "reb": 7., "ast": 5., "fg3m": 3.}}
    side.write_text(json.dumps(payload))
    counts = ledger.record_snapshot(snap, DAY, now=now, root=new)
    assert counts["model_obs"] == len(LEGS) and counts["sgm_obs"] == len(COMBO)
    assert ledger.record_snapshot(snap, DAY, now=now, root=new)["appended"] == 0
    assert ledger.ledger_path(new, DAY).read_bytes() == ledger.ledger_path(old, DAY).read_bytes()
    report.write_text(report.read_text() + "!")
    counts = ledger.record_snapshot(snap, DAY, now=now, root=tmp_path / "tampered")
    assert counts["model_missing"] == 1 and counts["model_obs"] == counts["sgm_obs"] == 0


def test_marker_precedes_even_a_missing_current_brief(root, tmp_path):
    from nba_results_brief import partial_index_marker
    brief = tmp_path / 'Results_Brief_2026-10-21.json'
    ledger.record_snapshot(_snapshot(tmp_path / 'live', role='production', created=TIP - timedelta(hours=12),
                           extraction='2026-10-22 00:30:00', legs=LEGS), DAY, now=TIP - timedelta(hours=12))
    marker = partial_index_marker(brief)
    marker.touch()
    for _ in range(2):
        check = ledger.settle(DAY, brief, root=root, dry_run=True)
        assert check['candidates'] == check['pending'] > 0 and check['appended'] == 0
    _brief(brief)
    marker.unlink()
    assert ledger.settle(DAY, brief, root=root)['appended'] > 0
