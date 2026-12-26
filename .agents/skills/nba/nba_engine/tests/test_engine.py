"""nba_engine: model maths, leg building, selection search and the publication firewall."""
import hashlib
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nba_engine import model, publish, report  # noqa: E402
from nba_engine.legs import Leg, build_legs  # noqa: E402
from nba_engine.run import analyse  # noqa: E402
from nba_engine import banker  # noqa: E402


def leg(player, team="AAA", stat="REB", line=5.0, price=1.5, p=0.7, **kw):
    base = dict(player=player, team=team, opponent="BBB", stat=stat, line=line, price=price, l10=[6.0] * 10,
                minutes_l10=32.0, hit_l10=0.9, hit_l5=1.0, hit_l3=1.0, avg=6.0, median=6.0, l3_avg=6.0, cov=0.2,
                market=1 / price, p_c=p, p_s=p, p_ms=None, availability="ok", flags=[])
    base.update(kw)
    return Leg(**base)


# --- model ------------------------------------------------------------------
def test_c_layer_matches_frozen_formula():
    c = model.config()["c_layer"]
    z = c["intercepts"]["PTS"] + c["beta_market"] * math.log(0.5 / 0.5) + c["gamma_l10"] * math.log(0.8 / 0.2)
    assert model.c_prob("PTS", 2.0, 0.8) == pytest.approx(1 / (1 + math.exp(-z)))


@pytest.mark.parametrize("price,hit", [(1.0, 0.5), (None, 0.5), ("x", 0.5), (2.0, None), (2.0, 1.5)])
def test_c_layer_refuses_bad_inputs(price, hit):
    assert model.c_prob("PTS", price, hit) is None


def test_nb_tail_matches_direct_sum():
    mu, k = 6.3, 9.0
    p = k / (k + mu)
    pmf = lambda x: math.comb(int(x + k - 1), x) if False else math.exp(  # noqa: E731
        math.lgamma(x + k) - math.lgamma(k) - math.lgamma(x + 1) + k * math.log(p) + x * math.log(1 - p))
    assert model.nb_tail(5, mu, k) == pytest.approx(1 - sum(pmf(x) for x in range(5)))


def season_log(n=12, minutes=30.0, reb=7.0, season="2026-27", team="AAA"):
    days = [(datetime(2026, 11, 1) - timedelta(days=2 * i)).strftime("%Y-%m-%d") for i in range(n)]
    col = lambda v: [v] * n  # noqa: E731
    return {"dates": days, "MIN": col(minutes), "PTS": col(20.0), "REB": col(reb), "AST": col(4.0),
            "FG3M": col(2.0), "FGA": col(15.0), "FG3A": col(5.0), "FTA": col(4.0), "FGM": col(7.0),
            "FTM": col(3.0), "season_types": col("Regular Season"), "seasons": col(season), "teams": col(team)}


OPP = {"status": "available", "allowed": {"REB": [44.0] * 5, "PTS": [112.0] * 5, "AST": [25.0] * 5,
                                          "FG3M": [12.0] * 5},
       "league_avg": {"REB": 44.0, "PTS": 112.0, "AST": 25.0, "FG3M": 12.0}}


def test_season_rate_mean_is_minutes_times_rate_for_flat_history():
    mu, _ = model.season_mu(season_log(), "REB", OPP, "2026-27", "AAA")
    assert mu == pytest.approx(7.0)


def test_season_rate_needs_opponent_and_history():
    assert model.s_prob(season_log(), "REB", 5, {"status": "source_unavailable"}, "2026-27", "AAA") is None
    assert model.s_prob(season_log(n=3), "REB", 5, OPP, "2026-27", "AAA") is None
    assert model.s_prob(season_log(), "REB", 5.5, OPP, "2026-27", "AAA") is None


def test_games_discards_box_scores_with_three_point_attempts_over_field_goals():
    log = season_log(n=2)
    log["FG3A"][0] = 16.0
    games = model._games(log)
    assert games is not None and len(games) == 1
    assert games[0]["date"] == log["dates"][1]


def test_opponent_that_allows_more_raises_the_mean():
    soft = json.loads(json.dumps(OPP))
    soft["allowed"]["REB"] = [55.0] * 5
    assert model.s_prob(season_log(), "REB", 7, soft, "2026-27", "AAA") > model.s_prob(season_log(), "REB", 7, OPP, "2026-27", "AAA")


# --- MS layer ---------------------------------------------------------------
def test_ms_layer_matches_frozen_formula_and_falls_back_to_c():
    c = model.config()["ms_layer"]
    z = c["intercepts"]["REB"] + c["beta_market"] * math.log(0.6 / 0.4) + c["gamma_s"] * math.log(0.7 / 0.3)
    assert model.ms_prob("REB", 1 / 0.6, 0.7) == pytest.approx(1 / (1 + math.exp(-z)))
    assert model.ms_prob("REB", 1.5, None) is None
    assert leg("A", p=0.7, p_ms=None).p_final == 0.7
    assert leg("A", p=0.7, p_ms=0.66).p_final == 0.66


# --- B2 banker ---------------------------------------------------------------
def test_strict_pool_rules():
    good = dict(hit_l10=0.9, hit_l5=0.8, price=1.5, cov=0.3, l3_avg=7.0, avg=7.0, line=6.0)
    assert banker.pool([leg("A", **good)], banker.STRICT)
    for change in (dict(hit_l10=0.7), dict(hit_l5=0.6), dict(price=1.15), dict(cov=0.7), dict(l3_avg=5.0),
                   dict(avg=6.5), dict(availability="dtd"), dict(flags=["bench_minutes"]), dict(flags=["new_team"])):
        assert not banker.pool([leg("A", **{**good, **change})], banker.STRICT), change


def test_ast_at_or_above_median_needs_season_model_edge():
    base = dict(stat="AST", line=4.0, median=4.0, price=1.5, avg=5.0, l3_avg=5.0)
    assert not banker.ast_guard_ok(leg("A", p_s=None, **base))
    assert not banker.ast_guard_ok(leg("A", p_s=0.68, **base))           # 1.5 -> 66.7% market, +1.3pp
    assert banker.ast_guard_ok(leg("A", p_s=0.71, **base))
    assert banker.ast_guard_ok(leg("A", p_s=None, **{**base, "median": 5.0}))


def test_b2_builds_to_the_price_target_with_structural_rules():
    legs = [leg(f"P{i}", team="AB"[i % 2], stat=["PTS", "REB", "AST"][i % 3], price=1.35 + 0.05 * i,
                hit_l10=1.0 if i < 2 else 0.9, avg=8.0, l3_avg=8.0, line=6.0) for i in range(8)]
    combo, rule = banker.select_b2(legs)
    assert rule == "banker" and 2 <= len(combo) <= 4
    assert 2.0 <= banker.product(combo) <= 3.5 * banker.TOLERANCE
    assert banker.allowed(combo) and len({l.player for l in combo}) == len(combo)


def test_b2_falls_back_then_gives_up():
    legs = [leg(f"P{i}", hit_l10=0.7, hit_l5=0.7, price=1.5, avg=6.2, l3_avg=6.0, line=6.0) for i in range(3)]
    assert banker.select_b2(legs)[1] == "banker_fallback"
    assert banker.select_b2([leg("A", hit_l10=0.5)]) == ([], "none")


def test_c_maximises_probability_with_structural_constraints():
    legs = [leg("A", team="AAA", stat="AST", p=0.99),
            leg("B", team="AAA", stat="AST", p=0.98),
            leg("C", team="AAA", stat="REB", p=0.90),
            leg("D", team="BBB", stat="REB", p=0.80)]
    combo, rule = banker.select_c(legs)
    assert rule == "banker_c"
    assert {l.player for l in combo} == {"A", "C"}
    assert banker.allowed(combo) and banker.product(combo) >= 2


def test_c_breaks_probability_ties_by_fewer_legs_then_price():
    legs = [leg("A", price=1.5, p=1), leg("B", price=1.5, p=1),
            leg("C", team="BBB", price=1.6, p=1)]
    combo, _ = banker.select_c(legs)
    assert len(combo) == 2
    assert banker.product(combo) == pytest.approx(2.4)


def test_c_fallback_and_no_combo():
    legs = [leg(f"P{i}", hit_l10=0.7, hit_l5=0.7) for i in range(2)]
    assert banker.select_c(legs)[1] == "banker_c_fallback"
    assert banker.select_c(legs[:1]) == ([], "none")


# --- end to end ------------------------------------------------------------------
def game():
    gamelog = {"PTS": [25.0] * 10, "REB": [8.0] * 10, "AST": [5.0] * 10, "FG3M": [2.0] * 10, "MIN": [34.0] * 10,
               "season_log": season_log(reb=8.0)}
    players = {t: [{"name": f"{t} Star{i}", "status": "Active", "gamelog": gamelog} for i in range(3)]
               for t in ("AAA", "BBB")}
    odds = {"away_team": "AAA", "home_team": "BBB", "extraction_time": "2026-11-04 18:00:00",
            "event_start_time": "2026-11-05T11:00:00+11:00",
            "player_props": {"rebounds": {f"{t} Star{i}": {"lines": {"6": "1.45", "10": "3.2", "7.5": "1.9"}}
                                          for t in ("AAA", "BBB") for i in range(3)}}}
    package = {"meta": {"roster_season": "2026-27", "season_phase": "EARLY_REGULAR"}, "players": players,
               "opponent_context": {"AAA": OPP, "BBB": OPP}, "injuries": {"BBB": {"BBB Star2": "Out"}}}
    return odds, package


def test_build_legs_skips_decimal_lines_and_out_players():
    legs, skipped = build_legs(*game())
    assert {l.line for l in legs} == {6.0, 10.0}
    assert "BBB Star2" not in {l.player for l in legs} and skipped["out"] == 1
    assert all(l.p_c is not None and l.p_s is not None and l.p_final == l.p_ms for l in legs)


def test_build_legs_skips_zero_plus_lines():
    odds, package = game()
    for props in odds["player_props"].values():
        for entry in props.values():
            entry["lines"]["0"] = "1.5"
    legs, _ = build_legs(odds, package)
    assert legs and all(l.line >= 1 for l in legs)


class Quoted:
    def __init__(self, quote):
        self.quote = quote


def test_analyse_bets_only_on_a_valid_quote_at_or_above_two():
    odds, package = game()
    ok = lambda o, legs: Quoted({"status": "ok", "decimal_odds": 2.1})  # noqa: E731
    low = lambda o, legs: Quoted({"status": "ok", "decimal_odds": 1.9})  # noqa: E731
    _, combo, quote, _ = analyse(odds, package, quote=ok, valid=lambda q, o, l: True)
    assert combo and quote["decimal_odds"] == 2.1
    _, combo, _, diag = analyse(odds, package, quote=low, valid=lambda q, o, l: True)
    assert combo == [] and diag["no_bet_reason"].startswith("quote_rejected")
    _, combo, _, diag = analyse(odds, package, quote=ok, valid=lambda q, o, l: True, paused="S1")
    assert combo == [] and diag["no_bet_reason"] == "steady_paused:S1"
    package["meta"]["season_phase"] = "PRESEASON"
    _, combo, _, diag = analyse(odds, package, quote=ok, valid=lambda q, o, l: True)
    assert combo == [] and diag["no_bet_reason"] == "preseason_shadow_only"


def test_report_and_sidecar_are_bound_and_the_sidecar_carries_what_the_dashboard_shows(tmp_path):
    odds, package = game()
    odds["captured_at_utc"] = "2026-12-08T01:00:00+00:00"
    ok = lambda o, legs: Quoted({"status": "ok", "decimal_odds": 2.1})  # noqa: E731
    legs, combo, quote, diag = analyse(odds, package, quote=ok, valid=lambda q, o, l: True)
    text = report.render(odds, package, legs, combo, quote, diag)
    payload = report.sidecar(text, odds, package, legs, combo, quote, diag)
    assert payload["captured_at_utc"] == odds["captured_at_utc"]
    assert payload["report_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    (combo_row,) = payload["combos"]
    assert combo_row["heading"].endswith("組合賠率 @2.1") and f"### {combo_row['heading']}" in text
    assert combo_row["sportsbet_sgm_price"] == 2.1
    assert all(row.get("cov") is not None and row.get("p_market") for row in payload["legs"])
    # The reflector still reads the leg rows (see report.py); keep them matching the sidecar.
    rows = [r for r in text.splitlines() if r.startswith("| 🧩")]
    assert [r.split("|")[2].strip() for r in rows] == [l["desc"] for l in combo_row["legs"]]
    assert sum(l["picked"] for l in payload["legs"]) == len(combo)


def test_firewall_blocks_a_report_edited_after_writing(tmp_path):
    odds, package = game()
    legs, combo, quote, diag = analyse(odds, package)   # no network under pytest -> NO BET
    text = report.render(odds, package, legs, combo, quote, diag)
    out = tmp_path / "Game_AAA_BBB_Full_Analysis.md"
    report.write(str(out), text, report.sidecar(text, odds, package, legs, combo, quote, diag))
    (tmp_path / "Sportsbet_Odds_AAA_BBB.json").write_text(json.dumps(odds))
    assert publish.validate(out, tmp_path / "Sportsbet_Odds_AAA_BBB.json") == (True, [])
    out.write_text(text + "\nedited")
    passed, blocks = publish.validate(out, tmp_path / "Sportsbet_Odds_AAA_BBB.json")
    assert not passed and "does not belong" in blocks[0]


def test_player_identity_normalises_accents_and_suffixes_but_never_guesses():
    from nba_engine.legs import _find
    players = [{"name": "Luka Dončić"}, {"name": "Gary Payton Jr."}]
    assert _find(players, "Luka Doncic")["name"] == "Luka Dončić"
    assert _find(players, "Dončić") is None
    assert _find(players, "Gary Payton Sr.") is None
    assert _find([{"name": "Luka Dončić"}, {"name": "Luka Doncic"}], "Luka Doncic") is None


def test_early_season_and_new_team_flags():
    from nba_engine.legs import _flags
    previous = {"l10_seasons": ["2026-27"] * 3 + ["2025-26"] * 7, "l10_matchups": ["BOS vs. NYK"] * 10}
    assert "l10_mostly_previous_season" in _flags("AST", previous, "BOS", "2026-27", 30.0)
    assert "l10_mostly_previous_season" not in _flags("PTS", previous, "BOS", "2026-27", 30.0)
    moved = {"l10_seasons": ["2026-27"] * 10, "l10_matchups": ["LAL vs. NYK"] * 7 + ["BOS @ MIA"] * 3}
    assert "new_team" in _flags("REB", moved, "BOS", "2026-27", 30.0)
    assert "bench_minutes" in _flags("REB", moved, "BOS", "2026-27", 22.0)


def test_paused_or_underpriced_b2_is_still_recorded_for_tracking():
    odds, package = game()
    ok = lambda o, legs: Quoted({"status": "ok", "decimal_odds": 2.1})  # noqa: E731
    low = lambda o, legs: Quoted({"status": "ok", "decimal_odds": 1.9})  # noqa: E731
    for quote, paused in ((ok, "S1"), (low, None)):
        legs, combo, q, diag = analyse(odds, package, quote=quote, valid=lambda *a: True, paused=paused)
        assert combo == []
        payload = report.sidecar("text", odds, package, legs, combo, q, diag)
        research = payload["review_candidates"][0]
        assert research["candidate_id"] == "steady" and research["decision"] == "OBSERVE"
        assert research["version"] == report.RESEARCH_VERSION and 2 <= len(research["legs"]) <= 4
        assert research["odds"] == q["decimal_odds"] and "research" not in payload["selection_diagnostics"]
    _, combo, q, diag = analyse(odds, package, quote=ok, valid=lambda *a: False)
    assert combo == [] and report.research_record([], q, False)["odds"] is None


# --- S2 shadow (EXP-20261111-03) ----------------------------------------------
def test_s2_with_unit_ratio_is_s_and_scales_with_minutes():
    log = season_log(reb=8.0)
    s = model.s_prob(log, "REB", 8, OPP, "2026-27", "AAA")
    assert model.s2_prob(log, "REB", 8, OPP, "2026-27", "AAA", 1.0) == pytest.approx(s)
    assert model.s2_prob(log, "REB", 8, OPP, "2026-27", "AAA", 0.8) < s < model.s2_prob(log, "REB", 8, OPP, "2026-27", "AAA", 1.2)
    assert model.s2_prob(log, "REB", 8, OPP, "2026-27", "AAA", None) is None


def test_ms2_published_with_legacy_and_fallback():
    odds, package = game()
    odds["game_lines"] = {"spread_away": "+4.5"}
    for team, plist in package["players"].items():
        for i, p in enumerate(plist):
            p["player_id"] = f"{team}{i}"
    base, _ = build_legs(odds, package)
    feats = {"m_hl": 34.0, "m_season": 33.0, "m_l10": 34.0, "m_last": 35.0, "games": 10, "started_prev": True,
             "start_share": 1.0, "rest": 1, "gap_last": 1, "missed_prev": False, "pool_prev": 0.0}
    package["minutes_context"] = {"status": "available",
                                  "teams": {t: {f"{t}{i}": dict(feats) for i in range(3)} for t in ("AAA", "BBB")}}
    shadow, _ = build_legs(odds, package)
    assert [l.p_legacy for l in shadow] == [l.p_final for l in base]
    # Kelvin 2026-12-02：M2 先上線 —— 發佈 = MS2 公式用 p_s3；p_ms2（用 p_s2）留做 rollback shadow
    assert all(l.p_final == model.ms2_prob(l.stat, l.price, l.p_s3) for l in shadow)
    assert all(l.p_ms2 == model.ms2_prob(l.stat, l.price, l.p_s2) for l in shadow)
    assert all(l.p_final == l.p_legacy for l in base)
    assert all(l.p_legacy == (l.p_ms if l.p_ms is not None else l.p_c) for l in shadow)
    assert all(l.p_s2 is not None and l.minutes_ratio is not None for l in shadow)
    assert all(l.p_s2 is None for l in base)
    away = next(l for l in shadow if l.team == "AAA")
    home = next(l for l in shadow if l.team == "BBB")
    assert away.minutes_ratio != home.minutes_ratio        # the favourite and the underdog get different spreads


def test_season_fit_factors_multiply_to_the_same_mean_season_mu_returns():
    """Display breakdown (dashboard「點解揀」) must explain the model's own number, not a second one."""
    for stat in ("REB", "PTS"):
        fit = model.season_fit(season_log(), stat, OPP, "2026-27", "AAA")
        assert (fit["mu"], fit["k"]) == model.season_mu(season_log(), stat, OPP, "2026-27", "AAA")
        assert abs(fit["minutes"] * fit["per_minute"] * fit["opponent_factor"] - fit["mu"]) < 1e-9
    assert model.season_fit(season_log(n=3), "REB", OPP, "2026-27", "AAA") is None


def test_featured_legacy_uses_old_probability():
    from nba_engine import featured
    scored = leg("Player", stat="PTS", line=10, p=0.25, p_ms=0.25, p_ms2=0.8)
    odds = {"player_props_two_way": {"points": {"Player": {"9.5": {"over": 2.0, "under": 2.0}}}}}
    live = featured.game_pick(odds, [scored])
    shadow = featured.game_pick(odds, [scored], prob="p_legacy")
    assert live["side"] == "over" and shadow["side"] == "under"
    assert live["p_model"] == 0.8 and shadow["p_model"] == 0.75


def test_legacy_probability_model_id():
    from nba_engine import model
    assert model.legacy_probability_model_id() == "nba_engine:ms:a140747bfae0c724"


def test_c_published_with_separately_quoted_b2_shadow():
    odds, package = game()
    calls = []
    def quote(o, payload):
        calls.append(payload)
        return Quoted({'status': 'ok', 'decimal_odds': 2.2})
    legs, combo, q, diag = analyse(odds, package, quote=quote, valid=lambda *a: True)
    c, _ = banker.select_c(legs, package['meta'].get('season_phase'))
    b2, _ = banker.select_b2(legs, package['meta'].get('season_phase'))
    assert combo == c and len(calls) == 2
    assert diag['sgm_rule'] == banker.C_RULE
    assert [x['player'] for x in diag['research_shadow']['legs']] == [x.player for x in b2]
    payload = report.sidecar(report.render(odds, package, legs, combo, q, diag), odds, package, legs, combo, q, diag)
    assert payload['sgm_rule'] == banker.C_RULE and len(payload['review_candidates']) == 1
    assert payload['selection_diagnostics']['research_shadow'] == diag['research_shadow']


def test_failed_shadow_quote_does_not_block_c():
    odds, package = game()
    calls = []
    def quote(o, payload):
        calls.append(payload)
        if len(calls) == 2:
            raise RuntimeError('shadow unavailable')
        return Quoted({'status': 'ok', 'decimal_odds': 2.2})
    _, combo, _, diag = analyse(odds, package, quote=quote, valid=lambda *a: True)
    assert combo and diag['research_shadow']['sgm_quote']['status'] == 'quote_error:RuntimeError' and len(calls) == 2


def test_quote_keyerror_fails_closed_and_reuses_failure():
    odds, package = game()
    calls = []
    def missing_outcome(o, payload):
        calls.append(payload)
        raise KeyError('outcome_external_id')
    _, combo, q, diag = analyse(odds, package, quote=missing_outcome)
    assert not combo and q['status'] == 'quote_error:KeyError'
    assert 'quote_error:KeyError' in diag['no_bet_reason']
    assert diag['research_shadow']['sgm_quote']['status'] == 'quote_error:KeyError'
    assert len(calls) == 2


def test_identical_shadow_reuses_c_quote(monkeypatch):
    import nba_engine.run as run
    monkeypatch.setattr(run, 'select_b2', lambda legs, phase: run.select_c(legs, phase))
    odds, package = game()
    calls = []
    def quote(o, payload):
        calls.append(payload)
        return Quoted({'status': 'ok', 'decimal_odds': 2.2})
    _, combo, _, diag = run.analyse(odds, package, quote=quote, valid=lambda *a: True)
    assert combo and len(calls) == 1 and diag['research_shadow']['sgm_quote']['status'] == 'ok'


def test_missing_outcome_id_writes_report_and_sidecar(tmp_path):
    from pathlib import Path
    from nba_engine import run, report
    odds, package = game()
    legs, _ = run.build_legs(odds, package)
    pricing = {'class_external_id': 'c', 'competition_external_id': 'p', 'event_external_id': 'e', 'outcomes': {}}
    for leg in legs:
        pricing['outcomes'].setdefault({'PTS': 'points', 'REB': 'rebounds', 'AST': 'assists', '3PM': 'threes_made'}[leg.stat], {}).setdefault(leg.player, {})[f'{leg.line:g}'] = {'market_external_id': 'm'}
    odds['sgm_pricing'] = pricing
    odds['event_start_time'] = '2099-01-01T00:00:00+00:00'
    legs, combo, quote, diag = run.analyse(odds, package)
    assert not combo and quote['status'] == 'quote_error:KeyError'
    rendered = report.render(odds, package, legs, combo, quote, diag)
    path = tmp_path / 'report.md'
    report.write(str(path), rendered, report.sidecar(rendered, odds, package, legs, combo, quote, diag))
    assert path.exists() and Path(str(path) + '.market_legs.json').exists()


def _m2_game(out_status, monkeypatch=None):
    odds, package = game()
    odds["game_lines"] = {"spread_away": "+4.5"}
    for team, plist in package["players"].items():
        for i, p in enumerate(plist):
            p["player_id"] = f"{team}{i}"
    feats = {"m_hl": 24.0, "m_season": 20.0, "m_l10": 21.0, "m_last": 30.0, "games": 10, "started_prev": True,
             "start_share": 0.4, "rest": 2, "gap_last": 2, "missed_prev": False, "pool_prev": 26.0}
    package["minutes_context"] = {"status": "available",
                                  "teams": {t: {f"{t}{i}": dict(feats) for i in range(3)} for t in ("AAA", "BBB")},
                                  "absent_prev": {"AAA": {"AAA9": 26.0}, "BBB": {}}}
    package["players"]["AAA"].append({"name": "Big Man", "player_id": "AAA9", "status": ""})
    package["injuries"] = {"AAA": {"Big Man": out_status}, "BBB": {}}
    return odds, package


def test_m2_continuing_absence_feeds_pool_persist_and_return_does_not():
    """EXP-20261202-05/-06：上一場缺陣＋今日 Out = 持續傷缺；上一場缺陣但今日唔 Out = 復出（pool_persist 0）。"""
    odds, package = _m2_game("Out")
    legs, _ = build_legs(odds, package)
    away = [l for l in legs if l.team == "AAA"]
    assert away and all(l.pool_persist == 26.0 for l in away)
    assert all(l.p_s3 is not None and l.minutes_ratio_m2 is not None for l in away)
    assert all(l.minutes_ratio_m2 > l.minutes_ratio for l in away)      # 接手球員：M2 估多啲分鐘
    odds, package = _m2_game("")
    back, _ = build_legs(odds, package)
    assert all(l.pool_persist == 0.0 for l in back if l.team == "AAA")


def test_m2_rollback_env_publishes_v2(monkeypatch):
    odds, package = _m2_game("Out")
    legs, _ = build_legs(odds, package)
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "v2")
    assert all(l.p_final == l.p_ms2 for l in legs if l.p_ms2 is not None)
    assert model.probability_model_id().startswith("nba_engine:ms2:")
    monkeypatch.delenv("WC_NBA_MINUTES_MODEL")
    assert model.probability_model_id().startswith("nba_engine:ms2m3:")


def test_m3_pools_shadow_and_rollback(monkeypatch, tmp_path):
    import nba_minutes
    coef = tmp_path / "empty.json"
    coef.write_text('{"features": ["first_game_out_pool"], "coef": [0]}')
    monkeypatch.setattr(nba_minutes, "M3_COEF_PATH", coef)
    odds, package = _m2_game('Out')
    package['players']['AAA'].append({'name': 'Return', 'player_id': 'AAA8', 'status': ''})
    package['meta']['availability'] = {'rosters': {'AAA': ['Return', 'Big Man']}}
    package['minutes_context']['m3_history'] = {'AAA': {
        'AAA9': {'average': 32, 'missed': 0},
        'AAA8': {'average': 30, 'missed': 3},
        'AAA7': {'average': 40, 'missed': 0},  # no verified roster
    }}
    legs, _ = build_legs(odds, package)
    away = [leg for leg in legs if leg.team == 'AAA']
    assert away and all((leg.first_game_out_pool, leg.returning_pool) == (32, 30) for leg in away)
    assert all(leg.p_final == leg.p_ms2_m2 for leg in legs)
    assert model.probability_model_id().startswith('nba_engine:ms2m3:')
    monkeypatch.setenv('WC_NBA_MINUTES_MODEL', 'm2')
    assert all(leg.p_final == leg.p_ms2_m2 for leg in legs)
    assert model.probability_model_id().startswith('nba_engine:ms2m2:')


def test_m3_bench_interactions_use_recent_start_share(monkeypatch, tmp_path):
    import json
    import nba_minutes
    coef = tmp_path / 'coef.json'
    coef.write_text(json.dumps({'features': ['first_x_bench', 'returning_x_bench'], 'coef': [0.1, -0.1]}))
    monkeypatch.setattr(nba_minutes, 'M3_COEF_PATH', coef)
    odds, package = _m2_game('Out')
    package['players']['AAA'].append({'name': 'Return', 'player_id': 'AAA8', 'status': ''})
    package['meta']['availability'] = {'rosters': {'AAA': ['Return', 'Big Man']}}
    package['minutes_context']['m3_history'] = {'AAA': {'AAA9': {'average': 32, 'missed': 0}, 'AAA8': {'average': 30, 'missed': 3}}}
    legs, _ = build_legs(odds, package)
    away = [leg for leg in legs if leg.team == 'AAA']
    assert away and all(leg.minutes_ratio_m3 == round(leg.minutes_ratio_m2 + 0.2 / 24, 4) for leg in away)


def test_m3_excludes_departed_and_rollback_ignores_bad_coefficients(monkeypatch, tmp_path):
    import nba_minutes
    import pytest
    odds, package = _m2_game('Out')
    package['players']['AAA'].append({'name': 'Departed', 'player_id': 'old', 'status': ''})
    package['minutes_context']['m3_history'] = {'AAA': {'old': {'average': 35, 'missed': 4}}}
    coef = tmp_path / 'bad.json'
    coef.write_text('{bad')
    monkeypatch.setattr(nba_minutes, 'M3_COEF_PATH', coef)
    monkeypatch.setenv('WC_NBA_MINUTES_MODEL', 'm2')
    legs, _ = build_legs(odds, package)
    assert all(l.returning_pool == 0 and l.p_final == l.p_ms2_m2 for l in legs)
    assert model.probability_model_id().startswith('nba_engine:ms2m2:')
    monkeypatch.setenv('WC_NBA_MINUTES_MODEL', 'm3')
    with pytest.warns(UserWarning):
        legs, _ = build_legs(odds, package)
        identity = model.probability_model_id()
    assert identity.startswith('nba_engine:ms2m2:')
    assert all(l.p_final == l.p_ms2_m2 for l in legs)


def test_m3_real_coefficients_only_affect_nonzero_features(monkeypatch):
    monkeypatch.setenv('WC_NBA_MINUTES_MODEL', 'm3')
    odds, package = _m2_game('Out')
    package['minutes_context']['m3_history'] = {'AAA': {'AAA9': {'average': 32, 'missed': 0}}}
    legs, _ = build_legs(odds, package)
    affected = [l for l in legs if l.team == 'AAA' and l.minutes_ratio_m2 is not None]
    unaffected = [l for l in legs if l.team == 'BBB' and l.minutes_ratio_m2 is not None]
    assert affected and any(l.minutes_ratio_m3 != l.minutes_ratio_m2 for l in affected)
    assert all(l.minutes_ratio_m3 == l.minutes_ratio_m2 for l in unaffected)


def test_m3_unknown_starts_do_not_trigger_bench_interaction(monkeypatch, tmp_path):
    import json
    import nba_minutes
    coef = tmp_path / 'coef.json'
    coef.write_text(json.dumps({'features': ['first_x_bench'], 'coef': [1]}))
    monkeypatch.setattr(nba_minutes, 'M3_COEF_PATH', coef)
    odds, package = _m2_game('Out')
    package['minutes_context']['m3_history'] = {'AAA': {'AAA9': {'average': 32, 'missed': 0}}}
    for f in package['minutes_context']['teams']['AAA'].values():
        f.update(start_known=2, m3_start_share=0)
    legs, _ = build_legs(odds, package)
    assert all(l.minutes_ratio_m3 == l.minutes_ratio_m2 for l in legs if l.team == 'AAA')


# --- r4 (Sol 12-04)：M2 逐位不變、離隊、舊 package、壞係數 -------------------------------
def _m2_fields(legs):
    return [(l.team, l.player, l.line, l.pool_persist, l.minutes_ratio_m2, l.p_s3, l.p_ms3, l.p_ms2_m2, l.p_final) for l in legs]


def test_m2_unchanged_by_roster_metadata_and_m3_inputs(monkeypatch):
    """WC_NBA_MINUTES_MODEL=m2：M2 數字同 origin/main 一樣——舊 package（只靠 status=Out）持續傷缺池仍然 26，
    加 roster 元數據／m3_history／離隊球員都唔准郁到 M2 任何欄位。"""
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "m2")
    odds, base = _m2_game("Out")
    base_legs, _ = build_legs(odds, base)
    assert all(l.pool_persist == 26.0 for l in base_legs if l.team == "AAA")
    # 舊 package：球員只靠 status=Out，傷停表冇佢，roster 元數據都冇
    odds, old = _m2_game("")
    old["injuries"] = {"AAA": {}, "BBB": {}}
    next(p for p in old["players"]["AAA"] if p["player_id"] == "AAA9")["status"] = "Out"
    old_legs, _ = build_legs(odds, old)
    assert [l.pool_persist for l in old_legs if l.team == "AAA"] == [26.0] * len([l for l in old_legs if l.team == "AAA"])
    assert _m2_fields(old_legs) == _m2_fields(base_legs)
    # 新 package：有 roster 元數據（球員唔喺名單 = 離隊）、有 m3_history、有離隊球員喺傷停表
    odds, new = _m2_game("Out")
    new["meta"]["availability"] = {"rosters": {"AAA": ["AAA Star0", "AAA Star1", "AAA Star2"], "BBB": []}}
    new["players"]["AAA"].append({"name": "Gone", "player_id": "old", "status": "Not On Verified Roster"})
    new["injuries"]["AAA"]["Gone"] = "Not On Verified Roster"
    new["minutes_context"]["m3_history"] = {"AAA": {"AAA9": {"average": 32, "missed": 0}, "old": {"average": 35, "missed": 4}}, "BBB": {}}
    assert _m2_fields(build_legs(odds, new)[0]) == _m2_fields(base_legs)
    # m3 模式下 M2 欄位（p_ms3／pool_persist／minutes_ratio_m2）同樣唔變
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "m3")
    m3_legs, _ = build_legs(odds, new)
    assert [l[:8] for l in _m2_fields(m3_legs)] == [l[:8] for l in _m2_fields(base_legs)]


def test_m3_departed_via_injury_table_is_not_returning(monkeypatch):
    """傷停表將離隊球員加返入 roster（Not On Verified Roster）——缺席四場都唔當復出。"""
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "m3")
    odds, package = _m2_game("Out")
    package["meta"]["availability"] = {"rosters": {"AAA": ["AAA Star0", "Big Man"], "BBB": []}}
    package["players"]["AAA"].append({"name": "Gone", "player_id": "old", "status": "Not On Verified Roster"})
    package["injuries"]["AAA"]["Gone"] = "Not On Verified Roster"
    package["minutes_context"]["m3_history"] = {"AAA": {"old": {"average": 35, "missed": 4}, "AAA9": {"average": 32, "missed": 0}}, "BBB": {}}
    legs, _ = build_legs(odds, package)
    away = [l for l in legs if l.team == "AAA"]
    assert away and all((l.returning_pool, l.first_game_out_pool) == (0, 32) for l in away)
    # 冇 Not On Verified Roster 字眼、但 roster 元數據冇佢 = 都係離隊
    package["players"]["AAA"][-1]["status"] = ""
    package["injuries"]["AAA"]["Gone"] = "Out"
    legs, _ = build_legs(odds, package)
    assert all(l.returning_pool == 0 for l in legs if l.team == "AAA")


def test_old_package_without_m3_history_falls_back_to_m2_with_warning(monkeypatch):
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "m3")
    odds, package = _m2_game("Out")          # _m2_game 冇 m3_history = 舊 extractor package
    assert "m3_history" not in package["minutes_context"]
    with pytest.warns(UserWarning, match="M3 history missing"):
        legs, _ = build_legs(odds, package)
    assert legs and all(l.p_ms4 is None and l.minutes_ratio_m3 is None and (l.first_game_out_pool, l.returning_pool) == (0, 0) for l in legs)
    assert all(l.p_final == l.p_ms2_m2 or l.p_ms3 is None for l in legs)
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "m2")
    m2_legs, _ = build_legs(odds, package)
    assert [l.p_final for l in legs] == [l.p_final for l in m2_legs]


@pytest.mark.parametrize("content", [
    '{"features": [], "coef": [], "note": NaN}',
    '{"features": ["first_game_out_pool"], "coef": [NaN]}',
    '{"features": ["first_game_out_pool"], "coef": [Infinity]}',
    '{"features": ["first_game_out_pool"], "coef": ["x"]}',
    '[1, 2]', '{bad', '',
    '{"features": [], "coef": []}',                                   # 空陣列 = 壞檔，唔准靜靜標 M3
    '{"features": ["first_game_out_pool", "returning_pool"], "coef": [0.1]}',   # 長度唔一致
    '{"features": ["first_game_out_pool"], "coef": [0.1], "note": 1e999}',      # 溢出成 inf
    '{"features": ["first_game_out_pool"], "coef": [1e999]}',
    '{"features": ["first_game_out_pool"], "coef": [0.1], "meta": {"x": [1, {"y": -1e999}]}}',
    '{"features": ["first_game_out_pool"], "coef": [0.1], "big": %s}' % ("9" * 400),
])
def test_bad_m3_coefficients_warn_and_fall_back_to_m2_never_raise(monkeypatch, tmp_path, content):
    import nba_minutes
    coef = tmp_path / "bad.json"
    coef.write_text(content)
    monkeypatch.setattr(nba_minutes, "M3_COEF_PATH", coef)
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "m3")
    odds, package = _m2_game("Out")
    package["minutes_context"]["m3_history"] = {"AAA": {"AAA9": {"average": 32, "missed": 0}}, "BBB": {}}
    with pytest.warns(UserWarning):
        legs, _ = build_legs(odds, package)
        identity = model.probability_model_id()
    assert identity.startswith("nba_engine:ms2m2:")
    assert legs and all(l.p_ms4 is None and l.p_final == l.p_ms2_m2 for l in legs)
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "m2")
    assert model.probability_model_id().startswith("nba_engine:ms2m2:")


def test_m3_returning_needs_verified_roster_metadata(monkeypatch):
    """冇 ESPN 名單元數據就無從確認未離隊：復出池保守當 0（首場缺陣池靠 Out 狀態，唔受影響）。"""
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "m3")
    odds, package = _m2_game("Out")
    package["players"]["AAA"].append({"name": "Return", "player_id": "AAA8", "status": ""})
    package["minutes_context"]["m3_history"] = {"AAA": {"AAA8": {"average": 30, "missed": 3}, "AAA9": {"average": 32, "missed": 0}}, "BBB": {}}
    away = [l for l in build_legs(odds, package)[0] if l.team == "AAA"]
    assert away and all((l.returning_pool, l.first_game_out_pool) == (0, 32) for l in away)


def test_malformed_m3_history_entry_is_skipped_in_every_mode(monkeypatch):
    """傷缺球員歷史缺 average／missed 或者壞數字：跳過該球員，三個模式都唔准中斷（新引入嘅 M3 風險，origin/main 冇讀 m3_history）。"""
    odds, package = _m2_game("Out")
    package["minutes_context"]["m3_history"] = {"AAA": {
        "AAA9": {"missed": 0}, "x1": {"average": None, "missed": 0}, "x2": "bad",
        "x3": {"average": float("nan"), "missed": 0}, "x4": {"average": 30}}, "BBB": {}}
    for mode in ("m3", "m2", "v2"):
        monkeypatch.setenv("WC_NBA_MINUTES_MODEL", mode)
        legs, _ = build_legs(odds, package)
        assert legs and all(l.first_game_out_pool == 0 and l.returning_pool == 0 for l in legs)
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "m2")
    base, _ = build_legs(odds, _m2_game("Out")[1])
    assert _m2_fields(legs) == _m2_fields(base)


def test_sidecar_uses_each_leg_effective_model_identity(monkeypatch):
    monkeypatch.setenv('WC_NBA_MINUTES_MODEL', 'm3')
    m3 = leg('A', p_ms4=.8, p_ms3=.7)
    m2 = leg('B', p_ms4=None, p_ms3=.7)
    assert m3.probability_model_id.startswith('nba_engine:ms2m3:')
    assert m2.probability_model_id.startswith('nba_engine:ms2m2:')
    assert m2.p_final == .7
    result = report.sidecar('', {'away_team': 'AAA', 'home_team': 'BBB'}, {}, [m3, m2], [], None, {})
    assert [x['probability_model_id'] for x in result['legs']] == [m3.probability_model_id, m2.probability_model_id]
    legacy = leg('C', p_ms4=None, p_ms3=None, p_ms2=None, p_ms=.6)
    assert legacy.p_final == .6
    assert legacy.probability_model_id == model.legacy_probability_model_id()


def test_value_pair_rows_use_c_pool_and_record_quote_failures():
    from nba_daily_auto.nba_sgm_value import pair_rows
    from types import SimpleNamespace
    legs = [leg(name, p_ms2=0.8, avg=7.0) for name in ('A', 'A', 'B', 'C', 'D', 'E')]
    calls = []
    def fake_quote(odds, payload):
        calls.append(payload)
        if len(calls) == 1:
            raise RuntimeError('offline')
        return SimpleNamespace(quote={'status': 'ok', 'decimal_odds': 2.4, 'quote_id': 'q',
                                      'request_sha256': 'hash', 'captured_at': 'time'})
    rows = pair_rows({'sgm_pricing': {'event_external_id': 'event'}}, legs,
                     target_date='2026-12-12', game_tag='AAA_BBB', snapshot_id='s',
                     model_commit='commit', quote=fake_quote)
    assert len(rows) == 6  # unique pairs from the first five entries
    assert rows[0]['failure_reason'] == 'quote_error:RuntimeError'
    assert rows[1]['quote_id'] == 'q' and rows[1]['request_sha256'] == 'hash'
    assert rows[1]['independence_product'] == pytest.approx(0.64)
    assert all(x['probability_model_id'] for row in rows for x in row['legs'])
    assert all(x['player'] != 'E' for row in rows for x in row['legs'])


def test_c_selection_pool_preserves_fallback():
    legs = [leg('A', hit_l10=0.7, hit_l5=0.7, avg=7.0),
            leg('B', hit_l10=0.7, hit_l5=0.7, avg=7.0)]
    selected, rule, candidates = banker.c_selection_and_pool(legs)
    assert (selected, rule) == banker.select_c(legs)
    assert rule == 'banker_c_fallback' and candidates == legs


def test_3pm_shadow_sidecar_does_not_change_existing_probabilities(monkeypatch):
    from nba_engine import legs as leg_module, featured
    odds, package = game()
    package["meta"]["date"] = "2026-11-05T00:00:00Z"
    for team, roster in package["players"].items():
        for i, player in enumerate(roster):
            player["player_id"] = f"{team}{i}"
            player["position"] = "SG"
    odds["player_props"]["threes_made"] = {"AAA Star0": {"lines": {"2": "1.5"}}}
    odds["player_props_two_way"] = {"threes_made": {"AAA Star0": {"1.5": {"over": 1.9, "under": 1.9}}}}
    original, _ = build_legs(odds, package)
    shadow_leg = next(l for l in original if l.stat == "FG3M")
    assert 0 < shadow_leg.p_3pm_bb < 1
    side = report.sidecar("fixture", odds, package, original, [], None, {})
    assert next(l for l in side["legs"] if l["market"] == "fg3m")["p_3pm_bb"] is not None
    over, under = side["two_way_legs"]
    assert over["p_3pm_bb"] + under["p_3pm_bb"] == pytest.approx(1)
    with monkeypatch.context() as patch:
        patch.setattr(leg_module, "_shadow_distribution", lambda *args: (None, "disabled"))
        baseline, _ = build_legs(odds, package)
    assert [l.p_final for l in original] == [l.p_final for l in baseline]
    assert featured.game_pick(odds, original) == featured.game_pick(odds, baseline)
    assert report.render(odds, package, original, [], None, {}) == report.render(odds, package, baseline, [], None, {})


def test_3pm_shadow_uses_live_m3_mean(monkeypatch):
    from nba_engine import legs as leg_module
    monkeypatch.setenv('WC_NBA_MINUTES_MODEL', 'm3')
    odds, package = game()
    package['meta']['date'] = '2026-11-05T00:00:00Z'
    package.setdefault('minutes_context', {})['m3_history'] = {'AAA': {}, 'BBB': {}}
    odds['player_props']['threes_made'] = {'AAA Star0': {'lines': {'2': '1.5'}}}
    monkeypatch.setattr(leg_module, 'minutes_ratio_m2', lambda *args: 0.8)
    monkeypatch.setattr(leg_module, 'minutes_ratio_m3', lambda *args: 1.2)
    captured = []
    original_s2 = model.s2_prob
    def capture_s2(log, stat, line, ctx, season, team, ratio):
        result = original_s2(log, stat, line, ctx, season, team, ratio)
        if stat == 'FG3M':
            captured.append((ratio, result))
        return result
    monkeypatch.setattr(model, 's2_prob', capture_s2)
    shadow_means = []
    def capture_shadow(player, players, tip, fit, ratio):
        shadow_means.append(fit['mu'] * ratio)
        return [0.1, 0.1, 0.8], 'ok'
    monkeypatch.setattr(leg_module, '_shadow_distribution', capture_shadow)
    legs, _ = build_legs(odds, package)
    leg = next(l for l in legs if l.stat == 'FG3M')
    player = next(p for p in package['players']['AAA'] if p['name'] == 'AAA Star0')
    fit = model.season_fit(player['gamelog']['season_log'], 'FG3M',
                           (package.get('opponent_context') or {}).get('AAA'),
                           package['meta'].get('roster_season'), 'AAA')
    assert leg.minutes_ratio_m2 != leg.minutes_ratio_m3
    assert captured[-1][0] == 1.2 and leg.p_s4 == captured[-1][1]
    assert leg.p_final == leg.p_ms4
    assert shadow_means == [fit['mu'] * captured[-1][0]]
    assert leg.p_3pm_bb_formula == 'm3'
    side = report.sidecar('', odds, package, legs, [], None, {})
    assert next(row for row in side['legs'] if row['market'] == 'fg3m')['p_3pm_bb_formula'] == 'm3'


def test_featured_v2_activation_uses_sidecar_game_date(monkeypatch):
    from nba_engine import featured
    odds, package = game()
    v1 = {'rule': featured.RULE, 'player': 'P', 'market': 'pts', 'ou_line': 9.5,
          'side': 'over', 'edge': .1, 'p_model': .6}
    v2 = {**v1, 'rule': featured.V2_RULE}
    monkeypatch.setattr(featured, 'game_pick', lambda *args, **kwargs: v1)
    calls = []
    def filter_v2(picks, sidecars):
        calls.append((picks, sidecars))
        return [v2], picks, []
    monkeypatch.setattr(featured, 'v2_day', filter_v2)
    package['meta']['date'] = '2026-12-21'
    _, _, _, old = analyse(odds, package, paused='test')
    assert old['featured'] == v1 and 'featured_v1_shadow' not in old and not calls
    package['meta']['date'] = '2026-12-22'
    _, _, _, new = analyse(odds, package, paused='test')
    assert new['featured'] == v2 and new['featured_v1_shadow'] == v1 and len(calls) == 1


def test_provider_alias_requires_matching_roster_id():
    from nba_engine.legs import _find
    for alias, name, pid in [("Cam Johnson", "Cameron Johnson", "3138196"),
                             ("Jabari Smith", "Jabari Smith Jr.", "4432639"),
                             ("Ron Holland II", "Ronald Holland II", "4683771")]:
        assert _find([{"name": name, "player_id": pid}], alias)["player_id"] == pid
        assert _find([{"name": name, "player_id": "wrong"}], alias) is None
        assert _find([{"name": name}], alias) is None


def test_alias_real_espn_ids_and_downstream_roster_verification():
    from nba_engine.legs import _find
    from nba_identity import verified_roster_name
    for alias, name, pid in [('Cam Johnson', 'Cameron Johnson', '3138196'),
                             ('Jabari Smith', 'Jabari Smith Jr.', '4432639'),
                             ('Ron Holland II', 'Ronald Holland II', '4683771')]:
        player = {'name': name, 'player_id': pid}
        assert _find([player], alias) == player
        assert verified_roster_name(alias, name, pid) == name
        assert verified_roster_name(alias, name, 'wrong') is None


def test_alias_build_legs_cross_team_and_injury_guard():
    from copy import deepcopy
    odds, package = game()
    original = package['players']['AAA'][0]
    original.update(name='Jabari Smith Jr.', player_id='4432639')
    odds['player_props']['rebounds'] = {'Jabari Smith': {'lines': {'6': '1.45'}}}
    legs, _ = build_legs(odds, package)
    assert len(legs) == 1 and legs[0].roster_name == 'Jabari Smith Jr.' and legs[0].player_id == '4432639'
    package['players']['BBB'].append(deepcopy(original))
    assert not build_legs(odds, package)[0]
    package['players']['BBB'].pop()
    package['injuries']['AAA'] = {'Jabari Smith Jr.': 'Out'}
    assert not build_legs(odds, package)[0]


def test_firewall_checks_alias_id_and_team_roster(tmp_path, monkeypatch):
    odds, package = game()
    package['players']['AAA'][0].update(name='Jabari Smith Jr.', player_id='4432639')
    odds['player_props']['rebounds'] = {'Jabari Smith': {'lines': {'6': '1.45'}}}
    legs, _ = build_legs(odds, package)
    leg = legs[0]
    package['meta']['availability'] = {'rosters': {'AAA': ['Jabari Smith Jr.'], 'BBB': []}}
    quote = {'status': 'ok', 'decimal_odds': 2.1}
    payload = report.sidecar('report', odds, package, legs, [leg], quote, {})
    report_path = tmp_path / 'report.md'
    report_path.write_text('report')
    sidecar_path = tmp_path / 'report.md.market_legs.json'
    odds_path = tmp_path / 'odds.json'
    odds_path.write_text(json.dumps(odds))
    monkeypatch.setattr(publish, 'quote_valid', lambda *a, **k: True)
    monkeypatch.setattr(publish, 'availability_current', lambda *a, **k: True)
    monkeypatch.setattr(publish, 'statistics_current', lambda *a, **k: True)
    sidecar_path.write_text(json.dumps(payload))
    assert publish.validate(report_path, odds_path) == (True, [])
    payload['combos'][0]['legs'][0]['player_id'] = 'wrong'
    sidecar_path.write_text(json.dumps(payload))
    assert not publish.validate(report_path, odds_path)[0]
    payload['combos'][0]['legs'][0]['player_id'] = '4432639'
    payload['combos'][0]['legs'][0]['team'] = 'BBB'
    sidecar_path.write_text(json.dumps(payload))
    assert not publish.validate(report_path, odds_path)[0]
