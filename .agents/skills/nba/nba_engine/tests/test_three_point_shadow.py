import math

from nba_engine.three_point_shadow import history_totals, probabilities, role_shrunk_rate


def test_history_excludes_game_day_and_later():
    log = {"dates": ["2026-12-11", "2026-12-12", "2026-12-13"],
           "FG3A": [4, 100, 200], "MIN": [20, 30, 40]}
    assert history_totals(log, "2026-12-12") == (4, 20, 1)
    assert history_totals({**log, "FG3A": [4]}, "2026-12-12") is None


def test_distribution_normalized_monotone_and_preserves_mean():
    pmf, reason = probabilities(2.3, 7.0)
    assert reason is None
    assert math.isclose(sum(pmf), 1, abs_tol=1e-10)
    assert math.isclose(sum(i * p for i, p in enumerate(pmf)), 2.3, abs_tol=1e-9)
    tails = [sum(pmf[i:]) for i in range(len(pmf))]
    assert all(a >= b for a, b in zip(tails, tails[1:]))
    assert all(p >= 0 for p in pmf)


def test_invalid_and_infeasible_are_null():
    assert probabilities(4, 3)[1] == "infeasible_make_probability"
    assert probabilities(float("nan"), 3)[1] == "invalid_input"


def test_non_games_are_excluded_but_missing_attempts_in_game_fail_closed():
    log = {"dates": ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"],
           "FG3A": [None, "DNP", 0, 4], "MIN": [None, 0, 20, 25]}
    assert history_totals(log, "2026-12-12") == (4, 45, 2)
    log["FG3A"][2] = None
    assert history_totals(log, "2026-12-12") == (4, 25, 1)


def test_role_prior_shrinks_rate_toward_peers():
    assert math.isclose(role_shrunk_rate(20, 100, 10, 100), .125)
    assert role_shrunk_rate(20, 100, 10, 0) is None


def test_blank_stat_line_with_minutes_is_skipped():
    from nba_engine import three_point_shadow as t
    log = {"dates": ["2026-12-01", "2026-12-02"], "FG3A": [5, 0], "MIN": [30, 25], "FGA": [12, 0], "PTS": [15, 0]}
    assert t.history_totals(log, "2026-12-10") == (5.0, 30.0, 1)
