"""Reproductions from the 2026-12-26 NBA engine audit (engine side: items 1, 4, 5, 6, 10).

Synthetic, in-memory data only. Each test was written to fail on b2bdccfdc and pass with the fix,
except item 10, which pins current behaviour (the frozen featured rule is not changed here).
"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nba_engine import banker, featured, model  # noqa: E402
from nba_engine.legs import Leg, build_legs  # noqa: E402
from nba_engine.slips.joint import all_hit  # noqa: E402


def leg(player, team="AAA", stat="REB", line=5.0, price=1.5, p=0.7, **kw):
    base = dict(player=player, team=team, opponent="BBB", stat=stat, line=line, price=price, l10=[7.0] * 10,
                minutes_l10=32.0, hit_l10=0.9, hit_l5=0.8, hit_l3=1.0, avg=7.0, median=7.0, l3_avg=7.0, cov=0.3,
                market=1 / price, p_c=p, p_s=p, p_ms=None, availability="ok", flags=[])
    base.update(kw)
    return Leg(**base)


def season_log(n=10, minutes=30.0, reb=7.0, season="2026-27", team="AAA"):
    days = [(datetime(2026, 11, 20) - timedelta(days=2 * i)).strftime("%Y-%m-%d") for i in range(n)]
    col = lambda v: [v] * n  # noqa: E731
    return {"dates": days, "MIN": col(minutes), "PTS": col(20.0), "REB": col(reb), "AST": col(4.0),
            "FG3M": col(2.0), "FGA": col(15.0), "FG3A": col(5.0), "FTA": col(4.0), "FGM": col(7.0),
            "FTM": col(3.0), "season_types": col("Regular Season"), "seasons": col(season), "teams": col(team)}


OPP = {"status": "available", "allowed": {s: [v] * 5 for s, v in (("REB", 44.0), ("PTS", 112.0), ("AST", 25.0), ("FG3M", 12.0))},
       "league_avg": {"REB": 44.0, "PTS": 112.0, "AST": 25.0, "FG3M": 12.0}}


# ── item 1: an unknown ESPN value is never a zero ─────────────────────────────
def test_item1_unknown_box_values_are_skipped_by_s_not_read_as_zero():
    full = season_log()
    unknown, zero = season_log(), season_log()
    for i in (0, 1):                       # the two most recent games lost their rebounds
        unknown["REB"][i] = None
        zero["REB"][i] = 0.0               # what the extractor used to write
    games = model._games(unknown)
    assert games is not None and len(games) == 8 and all(g["REB"] == 7.0 for g in games)
    p_full = model.s_prob(full, "REB", 7, OPP, "2026-27", "AAA")
    assert model.s_prob(unknown, "REB", 7, OPP, "2026-27", "AAA") == pytest.approx(p_full)
    assert model.s_prob(zero, "REB", 7, OPP, "2026-27", "AAA") < p_full - 0.1   # the audit's 52% -> 31%


def _item1_game(reb_l10):
    gamelog = {"PTS": [20.0] * 10, "REB": reb_l10, "AST": [4.0] * 10, "FG3M": [2.0] * 10, "MIN": [30.0] * 10,
               "season_log": season_log()}
    players = {"AAA": [{"name": "Test Player", "status": "Active", "gamelog": gamelog}],
               "BBB": [{"name": "Other Player", "status": "Active", "gamelog": dict(gamelog, REB=[7.0] * 10)}]}
    odds = {"away_team": "AAA", "home_team": "BBB",
            "player_props": {"rebounds": {"Test Player": {"lines": {"7": "1.80"}}},
                             "points": {"Test Player": {"lines": {"20": "1.80"}}}}}
    package = {"meta": {"roster_season": "2026-27", "season_phase": "REGULAR_SEASON"}, "players": players,
               "opponent_context": {"AAA": OPP, "BBB": OPP}, "injuries": {}}
    return odds, package


def test_item1_unknown_l10_value_disables_only_that_stat():
    odds, package = _item1_game([None, None] + [7.0] * 8)
    legs, skipped = build_legs(odds, package)
    assert skipped.get("incomplete_history") == 1
    assert {(l.player, l.stat) for l in legs} == {("Test Player", "PTS")}, "REB disabled, PTS still scored"
    json.dumps(package, allow_nan=False)                     # None is valid JSON; NaN never written


# ── item 4: M3 bench role counts this team's appearances only ─────────────────
def _m3_package(features):
    gamelog = {"PTS": [20.0] * 10, "REB": [7.0] * 10, "AST": [4.0] * 10, "FG3M": [2.0] * 10, "MIN": [30.0] * 10,
               "season_log": season_log()}
    players = {"AAA": [{"name": "Moved", "player_id": "p", "status": "Active", "gamelog": gamelog},
                       {"name": "Main", "player_id": "main", "status": ""}],
               "BBB": [{"name": "Other", "player_id": "o", "status": "Active", "gamelog": gamelog}]}
    odds = {"away_team": "AAA", "home_team": "BBB", "game_lines": {"spread_away": "+4.5"},
            "player_props": {"rebounds": {"Moved": {"lines": {"7": "1.80"}}}}}
    base = {"m_hl": 24.0, "m_season": 24.0, "m_l10": 24.0, "m_last": 24.0, "games": 5, "started_prev": True,
            "rest": 2, "gap_last": 2, "missed_prev": False, "pool_prev": 0.0}
    package = {"meta": {"roster_season": "2026-27", "season_phase": "REGULAR_SEASON"}, "players": players,
               "opponent_context": {"AAA": OPP, "BBB": OPP}, "injuries": {"AAA": {"Main": "Out"}, "BBB": {}},
               "minutes_context": {"status": "available", "teams": {"AAA": {"p": {**base, **features}}, "BBB": {}},
                                   "absent_prev": {}, "m3_history": {"AAA": {"main": {"average": 32, "missed": 0}}, "BBB": {}}}}
    return odds, package


def test_item4_traded_player_with_two_new_team_starts_gets_no_bench_interaction(monkeypatch, tmp_path):
    import nba_minutes
    coef = tmp_path / "coef.json"
    coef.write_text(json.dumps({"features": ["first_x_bench"], "coef": [1.0]}))
    monkeypatch.setattr(nba_minutes, "M3_COEF_PATH", coef)
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "m3")
    # two starts for AAA after three bench games for the old team: M2 share 0.4 (cross-team, unchanged)
    fixed = {"start_share": 0.4, "start_known": 5, "m3_start_share": 1.0, "m3_start_known": 2}
    (moved,), _ = build_legs(*_m3_package(fixed))
    assert moved.first_game_out_pool == 32
    assert moved.minutes_ratio_m3 == moved.minutes_ratio_m2, "fewer than 3 same-team games: no bench role"
    # an old package (no m3_start_known) keeps the old fallback, so it still reads the cross-team share
    old = {"start_share": 0.4, "start_known": 5, "m3_start_share": 0.4}
    (legacy,), _ = build_legs(*_m3_package(old))
    assert legacy.minutes_ratio_m3 == pytest.approx(legacy.minutes_ratio_m2 + 32 / 24.0, abs=2e-4)


# ── item 5: the classifier's POSTSEASON label switches the playoff leg rules on ──
def test_item5_postseason_label_from_the_classifier_applies_playoff_rules():
    from nba_season import classify_nba_season
    context = classify_nba_season("2027-05-01", {"season_type": "Playoffs"})
    assert (context["season_phase"], context["strategy_phase"]) == ("POSTSEASON", "PLAYOFFS")
    volatile_ast = leg("A", stat="AST", line=4.0, price=1.5, p=0.8, l10=[6.0] * 8 + [0.0] * 2, hit_l10=0.8,
                       hit_l5=0.8, avg=4.8, median=6.0, l3_avg=6.0, cov=0.5, minutes_l10=27.0)
    reb = leg("B", team="BBB", stat="REB", line=5.0, price=1.5, p=0.8)
    phase = context["season_phase"]               # what run.analyse／Ladbrokes／Bet Return pass in
    assert not banker.playoff_ok(volatile_ast, phase)
    assert banker.select_c([volatile_ast, reb], phase) == banker.select_c([volatile_ast, reb], "PLAYOFFS")
    assert banker.select_c([volatile_ast, reb], phase) == ([], "none")
    assert banker.select_c([volatile_ast, reb], "REGULAR_SEASON")[1] == "banker_c"   # regular season unchanged


# ── item 6: two spellings of one player are one player ────────────────────────
def test_item6_same_player_under_two_spellings_is_never_two_independent_legs():
    five = leg("Test A", line=5.0, price=1.45, p=0.6843)
    six = leg("Test Á", line=6.0, price=1.65, p=0.5799, avg=7.0)
    other = leg("Other B", team="BBB", line=5.0, price=1.5, p=0.55)
    assert not banker.allowed([five, six])
    assert banker.select_c([five, six]) == ([], "none"), "6+ contains 5+: the product 39.68% is not a joint probability"
    combo, rule = banker.select_c([five, six, other])
    assert rule == "banker_c" and {l.player for l in combo} == {"Test A", "Other B"}
    assert all_hit([l.p_final for l in combo]) == pytest.approx(0.6843 * 0.55)
    combo, _ = banker.select_b2([five, six, other])
    assert len({banker.same_player_key(l) for l in combo}) == len(combo)


# ── item 10: featured edge rounding at the 5pp gate (pinned, NOT changed) ────
def _featured_case():
    six = leg("Edge Case", stat="REB", line=6.0, price=1.55, p=0.6061332991)
    odds = {"player_props_two_way": {"rebounds": {"Edge Case": {"5.5": {"over": 1.70, "under": 2.13}}}}}
    return odds, [six]


def test_item10_rounded_edge_currently_admits_a_raw_edge_below_5pp():
    """Pins the live behaviour: raw edge 4.99975pp is stored as 0.0500 and passes the 0.05 gate.

    The featured rule is frozen (EXP-20261110-01) and registered forward tests read it, so this
    audit does not change it; switching to full precision needs Kelvin's decision first.
    """
    odds, legs = _featured_case()
    over = next(c for c in featured.candidates(odds, legs) if c["side"] == "over")
    raw = 0.6061332991 - (1 / 1.70) / (1 / 1.70 + 1 / 2.13)
    assert raw < featured.MIN_EDGE and over["edge"] == 0.05
    assert featured.game_pick(odds, legs) is not None


@pytest.mark.xfail(strict=True, reason="audit item 10: frozen rule unchanged pending Kelvin's decision")
def test_item10_full_precision_gate_would_reject_the_boundary_pick():
    odds, legs = _featured_case()
    assert featured.game_pick(odds, legs) is None


def test_m3_two_bench_games_do_not_qualify_and_half_starts_is_bench(monkeypatch, tmp_path):
    import nba_minutes
    coef = tmp_path / 'coef.json'
    coef.write_text(json.dumps({'features': ['first_x_bench'], 'coef': [1.0]}))
    monkeypatch.setattr(nba_minutes, 'M3_COEF_PATH', coef)
    monkeypatch.setenv('WC_NBA_MINUTES_MODEL', 'm3')
    (short,), _ = build_legs(*_m3_package({'start_share': 0, 'start_known': 5, 'm3_start_share': 0, 'm3_start_known': 2}))
    assert short.minutes_ratio_m3 == short.minutes_ratio_m2
    (half,), _ = build_legs(*_m3_package({'start_share': 0.5, 'start_known': 4, 'm3_start_share': 0.5, 'm3_start_known': 4}))
    assert half.minutes_ratio_m3 == pytest.approx(half.minutes_ratio_m2 + 32 / 24.0, abs=2e-4)


def test_offered_checks_all_equivalent_player_spellings():
    from nba_engine.publish import _offered
    odds = {'player_props': {'rebounds': {'Test A': {'lines': {'5': {}}}, 'Test Á': {'lines': {'6': {}}}}}}
    assert _offered(odds, {'player': 'Test Á', 'market': 'reb', 'line': 6})


def test_missing_rebounds_does_not_change_valid_assists_probability():
    full = season_log()
    full['AST'][:2] = [9.0, 9.0]
    missing = json.loads(json.dumps(full))
    missing['REB'][:2] = [None, None]
    expected = model.s_prob(full, 'AST', 5, OPP, '2026-27', 'AAA')
    assert model.s_prob(missing, 'AST', 5, OPP, '2026-27', 'AAA') == pytest.approx(expected)
    missing['AST'][0] = None
    assert model.season_fit(missing, 'AST', OPP, '2026-27', 'AAA')['games'] == 9


def test_fg3m_scoring_rejects_contradictory_makes_but_not_unrelated_missing_data():
    full = season_log()
    bad = season_log()
    bad['FG3M'][0], bad['FGM'][0] = 4.0, 3.0
    assert len(model._games(bad, 'FG3M')) == 9
    assert model.s_prob(bad, 'FG3M', 3, OPP, '2026-27', 'AAA') == pytest.approx(
        model.s_prob({k: v[1:] for k, v in bad.items()}, 'FG3M', 3, OPP, '2026-27', 'AAA'))
    full['REB'][0] = None
    assert len(model._games(full, 'FG3M')) == 10
    full['FGM'][0] = None
    assert len(model._games(full, 'FG3M')) == 10


@pytest.mark.parametrize("field,value", [("FG3A", 16), ("FGM", 17), ("FTM", 5)])
def test_fg3m_rejects_other_available_shooting_contradictions(field, value):
    log = season_log()
    log[field][0] = value
    assert len(model._games(log, "FG3M")) == 9
    log[field][0] = None
    assert len(model._games(log, "FG3M")) == 10
    assert len(model._games(season_log(), "FG3M")) == 10
