"""Reproductions from the 2026-12-26 NBA engine audit (inputs and ledger: items 1-4, 7-9).

Synthetic, in-memory data and pytest tmp_path only; no network. Each test was written to fail on
b2bdccfdc and pass with the fix.
"""
from __future__ import annotations

import copy
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

AUTO_DIR = Path(__file__).resolve().parents[1]
NBA_ROOT = AUTO_DIR.parent
sys.path.insert(0, str(NBA_ROOT))
sys.path.insert(0, str(AUTO_DIR))
sys.path.insert(0, str(NBA_ROOT / "nba_data_extractor" / "scripts"))
import nba_espn_league as L  # noqa: E402
import nba_espn_stats as E  # noqa: E402
import nba_market_ledger as ledger  # noqa: E402
import nba_minutes as M  # noqa: E402

SUMMARY = json.loads((Path(__file__).parent / "fixtures" / "espn_summary_mia_atl_20261028.json")
                     .read_text(encoding="utf-8"))


# ── item 1: ESPN game log -> extractor keeps unknown as None ──────────────────
NAMES = ["minutes", "fieldGoalsMade-fieldGoalsAttempted", "threePointFieldGoalsMade-threePointFieldGoalsAttempted",
         "freeThrowsMade-freeThrowsAttempted", "assists", "blocks", "steals", "fouls", "turnovers", "points",
         "totalRebounds"]
FULL = ["30", "5-10", "1-3", "2-2", "3", "0", "1", "2", "1", "13", "7"]


def _gamelog_payload(lines):
    events, rows = {}, []
    for i, stats in enumerate(lines):
        eid = str(100 + i)
        day = date(2026, 11, 1) + timedelta(days=2 * i)
        events[eid] = {"gameDate": f"{day.isoformat()}T23:00:00Z", "team": {"abbreviation": "MIA"},
                       "opponent": {"abbreviation": "ATL"}, "atVs": "vs", "gameResult": "W"}
        rows.append({"eventId": eid, "stats": stats})
    return {"names": NAMES, "events": events,
            "seasonTypes": [{"displayName": "2026-27 Regular Season", "categories": [{"events": rows}]}]}


def _payload_with_two_short_games():
    # oldest three complete (one with a real 0 rebounds), newest two lost their last value
    zero = FULL[:-1] + ["0"]
    return _gamelog_payload([FULL, zero, FULL, FULL[:-1], FULL[:-1]])


def test_item1_short_stats_array_is_unknown_and_real_zero_stays_zero():
    rows = E.gamelog_rows(_payload_with_two_short_games(), "Regular Season")
    assert [r["REB"] for r in rows] == [None, None, 7, 0, 7]
    assert all(r["PTS"] == 13 and r["MIN"] == 30 for r in rows)
    payload = _gamelog_payload([["30", "", "1-3", "2-2", "3", "0", "1", "2", "1", "13", "7"]])
    (row,) = E.gamelog_rows(payload, "Regular Season")
    assert (row["FGM"], row["FGA"], row["FG_PCT"]) == (None, None, None)
    assert (row["FG3M"], row["FG3A"]) == (1, 3)


def test_item1_extractor_record_keeps_unknown_and_writes_strict_json(monkeypatch):
    import pandas as pd
    import nba_extractor as X
    payload = _payload_with_two_short_games()

    def frame(player_id, season, date_to, season_type):
        return pd.DataFrame(E.gamelog_rows(payload, season_type), columns=list(E.GAMELOG_COLUMNS)), "espn"

    monkeypatch.setattr(X, "player_log_frame", frame)
    record = X.fetch_player_gamelog("1", "Test Player", season="2026-27", as_of="2026-11-20T00:00:00Z")
    assert record is not None
    assert record["REB"] == [None, None, 7, 0, 7]
    assert record["season_log"]["REB"] == [None, None, 7.0, 0.0, 7.0]
    assert record["PTS"] == [13] * 5 and record["season_log"]["PTS"] == [13.0] * 5
    assert record["REB_stats"]["avg"] == round(14 / 3, 1), "unknown games are not averaged in as 0"
    json.dumps(record, allow_nan=False)


# ── item 2: playoff games feed the minutes context ────────────────────────────
def _box(day, eid, kind, minutes):
    return {"date": day, "event_id": eid, "season_type": kind, "teams": {"AAA": {}, "BBB": {}},
            "players": [{"espn_id": pid, "team": "AAA", "MIN": m} for pid, m in minutes.items()]}


def test_item2_minutes_context_reads_completed_playoff_games(monkeypatch):
    regular = [_box(f"2027-04-0{1 + 2 * i}", f"r{i}", L.REGULAR_SEASON, {"A": 30.0, "B": 32.0}) for i in range(5)]
    playoffs = [_box(f"2027-04-{21 + 2 * i}", f"p{i}", L.POSTSEASON, {"A": 40.0}) for i in range(3)]
    asked = []

    def season_games(season, date_to, *, get=None, season_types=(L.REGULAR_SEASON,)):
        asked.append(tuple(season_types))
        last = datetime.strptime(date_to, "%m/%d/%Y").date().isoformat()
        return [g for g in regular + playoffs if g["season_type"] in season_types and g["date"] <= last]

    monkeypatch.setattr(L, "season_games", season_games)
    monkeypatch.setattr(M, "starters", lambda event_id, day, get=None: M.StarterSet({"A", "B"}, {"A", "B"}))
    ctx = M.game_context("2026-27", "04/26/2027", date(2027, 4, 27), ("AAA", "BBB"))
    assert asked == [(L.REGULAR_SEASON, L.POSTSEASON)]
    a = ctx["teams"]["AAA"]["A"]
    assert (a["games"], a["gap_last"], a["m_last"]) == (8, 2, 40.0)
    assert ctx["m3_history"]["AAA"]["B"]["missed"] == 3, "B missed three playoff games, not a first absence"


# ── item 3: an empty ESPN box score is never a game ───────────────────────────
@pytest.fixture
def box_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("WC_NBA_ESPN_BOX_DIR", str(tmp_path / "espn_box"))
    return tmp_path / "espn_box"


def _blank_summary():
    blank = copy.deepcopy(SUMMARY)
    for side in blank["boxscore"]["players"]:
        side["statistics"][0]["athletes"] = []
    return blank


def test_item3_summary_without_athletes_is_rejected():
    assert L.parse_summary(SUMMARY, date(2026, 10, 28)) is not None
    assert L.parse_summary(_blank_summary(), date(2026, 10, 28)) is None


def test_item3_blank_box_is_not_cached_and_bad_cache_is_revalidated(box_cache, monkeypatch):
    import nba_espn_lineups
    day = date(2026, 10, 28)
    served = {"summary": _blank_summary()}
    clock = [1000.0]
    monkeypatch.setattr(L.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(nba_espn_lineups, "fetch_summary", lambda *a, **k: served["summary"])
    monkeypatch.setattr(L, "_scoreboard_events", lambda d, get=None: [
        {"id": "401909881", "season_type": L.REGULAR_SEASON, "final": True}] if d == day else [])
    assert L.season_games("2026-27", "10/28/2026") == []
    assert not (box_cache / "games" / "401909881.json").exists()
    # a blank game cached before the check existed is re-read, never served
    bad = {"date": day.isoformat(), "teams": {"MIA": {"MIN": 240.0, "FGA": 0.0, "REB": 0.0, "PTS": 110.0},
                                                "ATL": {"MIN": 240.0, "FGA": 0.0, "REB": 0.0, "PTS": 111.0}},
           "players": []}
    (box_cache / "games").mkdir(parents=True, exist_ok=True)
    (box_cache / "games" / "401909881.json").write_text(json.dumps(bad))
    assert L._game("401909881", day) is None
    served["summary"] = SUMMARY
    clock[0] += L._REPAIR_RETRY_SECONDS - 1
    assert L._game("401909881", day) is None
    clock[0] += 1
    game = L._game("401909881", day)
    assert game is not None and len(game["players"]) > 10 and game["teams"]["MIA"]["REB"] > 0


# ── item 4: M3 start share uses this team's appearances only ──────────────────
def test_item4_m3_start_share_is_same_team_and_m2_share_is_unchanged():
    games = [_box(f"2026-11-0{i}", str(i), None, {}) for i in range(1, 6)]
    for g, team, started in zip(games, ["OLD", "OLD", "OLD", "AAA", "AAA"], [False, False, False, True, True]):
        g["players"] = [{"espn_id": "p", "team": team, "MIN": 26.0}]
        g["teams"] = {team: {}, "ZZZ": {}}
        g["_started"] = {"p"} if started else set()
    f = M.team_features(games, "AAA", date(2026, 11, 6), lambda g: M.StarterSet(g["_started"], {"p"}))["p"]
    assert (f["start_share"], f["start_known"]) == (0.4, 5), "M2 feature: cross-team, as before"
    assert (f["m3_start_share"], f["m3_start_known"]) == (1.0, 2), "M3 role: two AAA games only"


# ── items 7-9: market ledger evaluation ───────────────────────────────────────
DAY, TAG = "2026-12-20", "AAA_BBB"
EARLY, LATE = "2026-12-19T21:00:00+11:00", "2026-12-20T06:30:00+11:00"
PRE = {"post_tip": False, "late_write": False, "tip_unknown": False}


@pytest.fixture
def root(tmp_path, monkeypatch):
    target = tmp_path / "ledger_root"
    monkeypatch.setenv(ledger.ENV_ROOT, str(target))
    return target


def _model(snapshot, role, created, player, picked):
    return {"row_type": "model_obs", "target_date": DAY, "game_tag": TAG, "season_phase": "REGULAR_SEASON",
            "snapshot_id": snapshot, "snapshot_role": role, "snapshot_created_at": created,
            "player": player, "market": "reb", "line": 5.0, "side": "over", "picked": picked,
            "picked_in": ["1"] if picked else [], "p_final": 0.6, "probability_model_id": "m", **PRE}


def _combo(snapshot, price=None):
    return {"row_type": "sgm_obs", "target_date": DAY, "game_tag": TAG, "season_phase": "REGULAR_SEASON",
            "snapshot_id": snapshot, "snapshot_role": "production", "snapshot_created_at": EARLY, "combo_id": "1",
            "legs": [{"player": p, "market": "reb", "line": 5.0, "side": "over"} for p in ("A", "B")],
            "naive_joint_prob": 0.36, "adjusted_joint_prob": 0.36, "product_of_leg_prices": 2.25,
            "sportsbet_sgm_price": price, **PRE}


def _hits():
    return [{"row_type": "settlement", "target_date": DAY, "game_tag": TAG, "season_phase": "REGULAR_SEASON",
             "player": p, "market": "reb", "line": 5.0, "side": "over", "y": 1, "outcome": "hit"} for p in ("A", "B")]


def test_item7_picked_legs_and_sgm_come_from_one_snapshot_per_game(root):
    ledger.append_rows(root, DAY, [
        _model("S1", "production", EARLY, "A", True), _model("S1", "production", EARLY, "B", True), _combo("S1"),
        _model("S2", "final_refresh", LATE, "B", False),          # A gone, B unpicked, no combo
        *_hits()])
    report = ledger.evaluate(root=root)
    assert report["by_picked"]["picked"]["legs"] == 0, "A's 21:00 pick is not official after the refresh"
    assert report["sgm"]["counts"].get("combos", 0) == 0, "zero combos in the official snapshot"
    assert report["overall"]["legs"] == 2                       # single-leg research view unchanged


def test_item8_quote_received_after_tip_is_not_a_pretip_price(root, tmp_path):
    sys.path.insert(0, str(Path(__file__).parent))
    from test_nba_market_ledger import COMBO, LEGS, TAG as LTAG, DAY as LDAY, TIP, _snapshot
    snap = _snapshot(tmp_path / "live", role="production", created=TIP - timedelta(hours=10),
                     extraction="2026-10-22 00:30:00", legs=LEGS, combos=COMBO)
    odds_path = snap / f"Sportsbet_Odds_{LTAG}.json"
    odds = json.loads(odds_path.read_text(encoding="utf-8"))
    odds["sgm_pricing"] = {"class_external_id": 16, "competition_external_id": 19476, "event_external_id": 1,
                           "outcomes": {"points": {"Jayson Tatum": {
                               "20": {"market_external_id": 1, "outcome_external_id": 11},
                               "25": {"market_external_id": 2, "outcome_external_id": 12}}}}}
    odds_path.write_text(json.dumps(odds), encoding="utf-8")
    times = iter([TIP - timedelta(seconds=3), TIP + timedelta(seconds=1), TIP + timedelta(seconds=2)])
    ledger.record_sgm_prices(snap, LDAY, event_starts={LTAG: TIP}, clock=lambda: next(times),
                             post=lambda body: (200, {"price": {"quoteId": "q", "numerator": 1, "denominator": 1}}))
    (row,) = [r for r in ledger.read_rows(root, LDAY) if r["row_type"] == "sgm_price_obs"]
    assert row["requested_at"] == (TIP - timedelta(seconds=3)).astimezone(timezone.utc).isoformat()
    assert row["captured_at"] == (TIP + timedelta(seconds=1)).astimezone(timezone.utc).isoformat()
    assert row["recorded_at"] == (TIP + timedelta(seconds=2)).astimezone(timezone.utc).isoformat()
    assert row["post_tip"] is True and row["late_write"] is True
    assert not ledger._pre_tip(row)


def test_item9_sgm_close_uses_latest_pretip_quote_and_reports_bet_price_apart(root):
    ledger.append_rows(root, DAY, [
        _model("S1", "production", EARLY, "A", True), _model("S1", "production", EARLY, "B", True),
        _combo("S1", price=2.0),
        {"row_type": "sgm_price_obs", "target_date": DAY, "game_tag": TAG, "season_phase": "REGULAR_SEASON",
         "status": "ok", "snapshot_id": "S1", "combo_id": "1", "requested_at": "2026-12-20T08:59:59+00:00", "captured_at": "2026-12-20T09:00:00+00:00",
         "sportsbet_sgm_price": 4.0, **PRE},
        *_hits()])
    sgm = ledger.evaluate(root=root)["sgm"]
    assert sgm["sportsbet_sgm_implied"] == {"n": 1, "brier": 0.5625, "mean_p": 0.25, "realised_rate": 1.0}
    assert sgm["sportsbet_sgm_bet_implied"] == {"n": 1, "brier": 0.25, "mean_p": 0.5, "realised_rate": 1.0}


def test_fit_inputs_all_missing_is_json_safe():
    import pandas as pd
    import json
    import nba_extractor as X
    rows = [{'_season': '2025-26', '_season_type': 'Regular Season', 'MIN': 30,
             'PTS': 10, 'REB': None, 'AST': 2, 'FG3M': 0} for _ in range(5)]
    fit = X.compute_fit_inputs(pd.DataFrame(rows), '2025-26')
    assert fit['totals']['REB'] is None
    assert fit['prior10_mean']['REB'] is None
    json.dumps(fit, allow_nan=False)


def test_empty_selection_snapshot_does_not_revive_old_picks(root):
    ledger.append_rows(root, DAY, [
        _model('S1', 'production', EARLY, 'A', True), _model('S1', 'production', EARLY, 'B', True), _combo('S1'),
        {'row_type': 'selection_obs', 'target_date': DAY, 'game_tag': TAG, 'season_phase': 'REGULAR_SEASON',
         'snapshot_id': 'S2', 'snapshot_role': 'final_refresh', 'snapshot_created_at': LATE,
         'diagnostics': {'candidates': 0}, 'banker_formal': False, **PRE}, *_hits()])
    result = ledger.evaluate(root=root)
    assert result['by_picked']['picked']['legs'] == 0
    assert result['sgm']['counts'].get('combos', 0) == 0


def test_bet_price_uses_production_even_if_refresh_cancels(root):
    ledger.append_rows(root, DAY, [
        _model('S1', 'production', EARLY, 'A', True), _model('S1', 'production', EARLY, 'B', True), _combo('S1', price=2),
        _model('S2', 'final_refresh', LATE, 'B', False), *_hits()])
    bet = ledger.evaluate(root=root)['sgm']['sportsbet_sgm_bet_implied']
    assert bet['n'] == 1 and bet['mean_p'] == 0.5


def test_zero_fractional_quote_is_not_valid(root, tmp_path):
    sys.path.insert(0, str(Path(__file__).parent))
    from test_nba_market_ledger import COMBO, LEGS, TAG as LTAG, DAY as LDAY, TIP, _snapshot
    snap = _snapshot(tmp_path / 'live', role='production', created=TIP - timedelta(hours=10),
                     extraction='2026-10-22 00:30:00', legs=LEGS, combos=COMBO)
    odds_path = snap / f'Sportsbet_Odds_{LTAG}.json'
    odds = json.loads(odds_path.read_text())
    odds['sgm_pricing'] = {'class_external_id': 16, 'competition_external_id': 19476, 'event_external_id': 1,
                           'outcomes': {'points': {'Jayson Tatum': {
                               '20': {'market_external_id': 1, 'outcome_external_id': 11},
                               '25': {'market_external_id': 2, 'outcome_external_id': 12}}}}}
    odds_path.write_text(json.dumps(odds))
    ledger.record_sgm_prices(snap, LDAY, event_starts={LTAG: TIP}, clock=lambda: TIP - timedelta(seconds=10),
                             post=lambda body: (200, {'price': {'quoteId': 'q', 'numerator': 0, 'denominator': 1}}))
    (row,) = [r for r in ledger.read_rows(root, LDAY) if r['row_type'] == 'sgm_price_obs']
    assert row['status'] != 'ok' and row['sportsbet_sgm_price'] is None


def test_bet_view_uses_first_production_with_combo(root):
    first = _combo('S1', 2.0)
    second = {**_combo('S2', 4.0), 'snapshot_created_at': LATE}
    ledger.append_rows(root, DAY, [first, second, *_hits()])
    sgm = ledger.evaluate(root=root)['sgm']
    assert sgm['sportsbet_sgm_bet_implied']['mean_p'] == 0.5


def test_legacy_quote_without_receipt_time_does_not_override_bet(root):
    quote = {'row_type': 'sgm_price_obs', 'target_date': DAY, 'game_tag': TAG,
             'status': 'ok', 'snapshot_id': 'S1', 'combo_id': '1',
             'captured_at': '2026-12-20T09:00:00+00:00', 'sportsbet_sgm_price': 4.0, **PRE}
    ledger.append_rows(root, DAY, [_combo('S1', 2.0), quote, *_hits()])
    assert ledger.evaluate(root=root)['sgm']['sportsbet_sgm_implied']['mean_p'] == 0.5


def test_measure_old_m3_reproduces_strict_half_boundary():
    import ast
    import math
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_engine_audit_20261226/measure.py'
    module = ast.parse(path.read_text())
    fn = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == 'old_m3')
    namespace = {'copy': copy, 'math': math}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), 'exec'), namespace)
    ctx = {'teams': {'AAA': {'a': {'start_share': 0.5, 'start_known': 4},
                              'b': {'start_share': 0.4, 'start_known': 5}}}}
    old = namespace['old_m3'](ctx)['teams']['AAA']
    assert old['a']['m3_start_share'] > 0.5
    assert old['b']['m3_start_share'] == 0.4
    assert ctx['teams']['AAA']['a']['start_share'] == 0.5


def test_late_rows_in_same_snapshot_do_not_enter_picked_or_sgm(root):
    late_b = dict(_model("S1", "production", EARLY, "B", True), late_write=True)
    late_combo = dict(_combo("S1", price=2.0), late_write=True)
    ledger.append_rows(root, DAY, [
        _model("S0", "production", "2026-12-19T20:00:00+11:00", "B", False),
        _model("S1", "production", EARLY, "A", True), late_b, late_combo, *_hits()])
    report = ledger.evaluate(root=root)
    assert report["by_picked"]["picked"]["legs"] == 1
    assert report["sgm"]["counts"].get("combos", 0) == 0
    assert report["sgm"]["sportsbet_sgm_bet_implied"]["n"] == 0
    assert ledger.evaluate(root=root)["by_picked"]["picked"]["legs"] == 1
