from copy import deepcopy
import pytest

import pack
import sectionals as s
from test_sectionals import run


def test_late_page_projection_before_any_other_run_field():
    class Private(dict):
        def get(self, key, default=None):
            assert key == "date"
            return super().get(key, default)

    good = run("2026-11-23")
    other = Private(date="2026-11-24")
    page = dict(
        event_id=17,
        day="2026-12-01",
        fetched_at="2026-12-01T10:00:00+11:00",
        runners=[dict(name="Alpha", number=1, runs=[good, other], summary="secret")],
    )
    rows = list(pack.project(page, page["day"], 17))
    assert len(rows) == 1 and rows[0]["date"] == good["date"]
    assert not {"race", "summary", "number", "fetched_at"} & rows[0].keys()
    assert list(pack.project(dict(page, runners=page["runners"] * 2), page["day"], 17)) == []
    assert rows == list(pack.project(deepcopy(page), page["day"], 17))


def test_three_day_release_and_older_run():
    history = [run("2026-08-0" + str(i)) for i in (5, 4, 3, 2, 1)]
    assert [r["date"] for r in s.history_at(history, "2026-08-05")] == ["2026-08-02", "2026-08-01"]
    assert s.history_at([], "2026-08-05") == []


def test_projection_keeps_only_six_split_keys_and_known_event():
    row = run("2026-10-01")
    row["split"]["summary"] = "forbidden"
    p = dict(day="2026-12-01", event_id=3, runners=[dict(name="A", number=2, runs=[row])])
    (projected,) = pack.project(p, p["day"], 3)
    assert set(projected["split"]) == set(s.COLS)
    with pytest.raises(ValueError):
        list(pack.project(dict(p, event_id=None), p["day"], 3))


def test_earlier_heat_newly_witnessed_for_two_rivals():
    a, b = run("2026-07-01", speed=65, heat=None), run("2026-07-01", horse="Beta", speed=60, heat=None)
    source = {s.identity(r): r for r in (a, b)}
    profiles = {arm: s.profiles(source.values(), "2026-11-24", arm) for arm in s.ARMS}
    assert profiles["A"][s.identity(a)]["peer_Fnsh"] is None
    pack.set_heats(source, profiles, {k: {4} for k in source}, pack.day_tracks(source))
    assert profiles["A"][s.identity(a)]["peer_Fnsh"] == 5
    assert profiles["B"][s.identity(b)]["peer_Fnsh"] == -5
    pack.set_heats(source, profiles, {s.identity(a): {3, 4}}, pack.day_tracks(source))
    assert profiles["A"][s.identity(b)]["peer_Fnsh"] is None


def test_future_only_runner_never_enters_identity_counts():
    class Private(dict):
        def get(self, key, default=None):
            assert key == "runs"
            return super().get(key, default)

    page = dict(day="2026-12-01", event_id=3, runners=[Private(runs=[{"date": "2026-11-25"}])])
    assert list(pack.project(page, page["day"], 3)) == []


def test_position_fit_uses_only_earlier_starts_not_frozen_november_coefficients():
    obs = {}
    for i in range(1, 7):
        x = float(i % 3) / 2
        obs[str(i), f"2026-07-{i:02}"] = {(x, 1 + 2 * x)}
    target = ("alpha", "2026-07-07")
    obs[target] = {(0.5, 3.0)}
    fit = pack.position_residuals(obs)
    assert fit[target] == pytest.approx(1.0)
    obs["late", "2026-07-08"] = {(0.0, 1000.0)}
    obs["same_day", "2026-07-07"] = {(0.0, -800.0)}
    assert pack.position_residuals(obs)[target] == pytest.approx(1.0)
    obs[target].add((0.4, 3.0))
    assert target not in pack.position_residuals(obs)
    assert not pack.position_residuals({target: {(0.5, 3.0)}})
