from copy import deepcopy
from datetime import datetime, timezone

import pytest

import sectionals as s


def run(day="2026-10-01", horse="Alpha", speed=60, heat=1):
    return dict(
        name=horse,
        date=day,
        track="Scone",
        race=heat,
        distance=1400,
        condition="Good 4",
        time=90,
        pos="2",
        starters=8,
        kmh=dict.fromkeys(s.COLS, speed),
        split=dict.fromkeys(s.COLS, round(720 / speed, 1)),
    )


def test_units_partial_and_impossible_total():
    row = run()
    assert list(s.cells(row)) == [60] * 6
    row["kmh"]["Fnsh"] = 45
    assert s.cells(row)[-1] is None and s.cells(row)[0] == 60
    assert s.cells(dict(row, split=[])) == (None,) * 6
    assert s.cells(dict(run(), time=60)) == (None,) * 6
    assert s.cells(dict(run(), distance=1000))[:2] == (None, None)


def test_duplicate_normal_missing_conflict_repeat_and_day_boundary():
    a = run()
    b = deepcopy(a)
    b["kmh"]["Fnsh"] = 57.6
    b["split"]["Fnsh"] = 12.5
    results = [s.unique(rows, "2026-10-02") for rows in ([a, b, a], [b, a])]
    assert results[0] == results[1]
    assert not results[0][0] and len(results[0][1]) == 1
    assert len(s.unique([a, a], "2026-10-02")[0]) == 1
    assert not s.unique([a], a["date"])[0]
    assert not s.unique([dict(a, date="not a day")], "2026-10-02")[0]


def test_old_par_other_heat_and_opponent_excludes_self():
    prior = [run(f"2026-09-{d:02}", horse=f"P{d}", speed=58 + d % 3) for d in range(1, 25)]
    target = run(speed=62)
    rival = run(horse="Other", speed=60)
    other_heat = run(horse="Else", heat=2, speed=58)
    rows = prior + [target, rival, other_heat]
    f = s.profiles(rows, "2026-10-02", "A")
    key = s.identity(target)
    assert f[key]["peer_Fnsh"] == pytest.approx(2)
    assert f[key]["relative_Fnsh"] > 0
    assert f[key]["day_Fnsh"] is not None
    assert f[key]["position"] is None
    assert s.profiles(rows + [run("2026-10-02", speed=72)], "2026-10-02", "A") == f
    assert (
        f[key]["relative_Fnsh"]
        == s.profiles(rows + [run(horse="Third", speed=72)], "2026-10-02", "A")[key]["relative_Fnsh"]
    )
    assert s.profiles([target], "2026-10-02", "A")[key]["relative_Fnsh"] is None


def test_arm_isolation_and_missing_markers():
    a = run()
    rows = [a]
    aa = s.profiles(rows, "2026-10-02", "A")
    a["kmh"]["1000m"] = None
    assert aa == s.profiles(rows, "2026-10-02", "A")
    f = s.profiles(rows, "2026-10-02", "B")[s.identity(a)]
    assert f["missing_1000m"] == 1 and f["missing_Fnsh"] == 0


def test_freshness_and_no_timestamp_guess():
    score = datetime(2026, 10, 2, 4, tzinfo=timezone.utc)
    page = dict(day="2026-10-02", event_id=71, runners=[], fetched_at="2026-10-02T03:59:59+00:00")
    jump = score.replace(hour=5)
    assert s.timely(page, 71, page["day"], score, jump)
    assert not s.timely(dict(page, fetched_at=score.isoformat()), 71, page["day"], score, jump)
    assert not s.timely(dict(page, fetched_at="2026-10-02T03:00:00"), 71, page["day"], score, jump)
    assert not s.timely(page, 72, page["day"], score, jump)


def test_rounding_in_complete_grid_and_measured_peak():
    x = dict(run(), distance=1200, time=71.85)
    assert s.cells(x) == (60,) * 6
    assert s.profiles([x], "2026-10-02", "B")[s.identity(x)]["peak_kmh"] == 60


def test_enrichment_without_disagreement_is_not_a_conflict():
    x = dict(run(), guide=None)
    y = dict(x, guide={"pos800": 2, "starters": 8, "race_l600": 35.0})
    for rows in ([x, y], [y, x]):
        good, bad = s.unique(rows, "2026-10-02")
        assert not bad and good[s.identity(x)]["guide"] == y["guide"]


def test_six_latest_recency_distance_condition_and_missing():
    rows = [run("2026-09-01", speed=60), dict(run("2026-10-01", speed=66), condition="Soft 6", distance=2000)]
    f = s.profiles(rows, "2026-10-02", "A")

    def peak(d, going):
        return s.recent(rows, f, s._norm("Alpha"), "2026-10-02", d, going, "A")["peak_kmh"]

    assert 60 < peak(1400, "good") < peak(2000, "soft") < 66
    assert s.recent([], f, s._norm("Alpha"), "2026-10-02", 1400, "soft", "A")["peak_kmh"] is None


def test_different_heats_distances_and_going_do_not_supply_peers():
    horse = run(speed=63)
    peer = run(horse="Beta", speed=60)
    for diff in (dict(race=2), dict(distance=1600), dict(condition="Soft 6")):
        f = s.profiles([horse, dict(peer, **diff)], "2026-10-02", "B")
        assert f[s.identity(horse)]["peer_Fnsh"] is None


def test_exact_distance_and_going_have_their_own_denominator():
    rows = [run("2026-09-01", speed=60), dict(run("2026-10-01", speed=66), condition="Soft 6", distance=2000)]
    f = s.profiles(rows, "2026-10-02", "A")
    summary = s.recent(rows, f, "alpha", "2026-10-02", 1400, "soft", "A")
    assert summary["same_distance_peak"] == 60
    assert summary["same_going_peak"] == 66
    assert s.recent(rows, f, "alpha", "2026-10-02", 1200, None, "A")["same_going_peak"] is None


def test_invalid_total_and_absent_total_are_distinct():
    assert s.cells(dict(run(), time=-3)) == (None,) * 6
    assert s.cells(dict(run(), time=None)) == (60,) * 6
