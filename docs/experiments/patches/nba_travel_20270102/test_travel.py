from datetime import date
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import travel
import power


def game(n, day, city, arena, teams, hour="23:00", **kwargs):
    return dict(game_id=n, season=2023, game_date=date.fromisoformat(day),
                start_date=f"{day}T{hour}Z", time_valid=True, neutral_site=False,
                venue_address_city=city, venue_full_name=arena,
                home_id=teams[0], away_id=teams[1], status_type_name="STATUS_FINAL") | kwargs


def sequence():
    return [game(1, "2023-03-10", "Los Angeles", "crypto.com Arena", (13, 7)),
            game(2, "2023-03-12", "Denver", "Ball Arena", (7, 13)),
            game(3, "2023-03-14", "Phoenix", "Footprint Center", (21, 13))]


def row(rows, n, team):
    return travel.itineraries(pd.DataFrame(rows)).set_index(["game_id", "team_id"]).loc[n, team]


def test_normal_and_dst():
    r = row(sequence(), 2, 13)
    assert 1300 < r.z_rest_flight_km < 1450
    assert (r.z_rest_zone_shift, r.z_rest_away_run, r.z_rest_altitude_guest, r.z_rest_local_hour) == (1, 1, 1, 17)
    assert row(sequence(), 3, 13).z_rest_zone_shift == -1
    later = [game(4, "2023-03-15", "Phoenix", "Footprint Center", (21, 13))]
    assert row(sequence() + later, 4, 13).z_rest_flight_km == 0


@pytest.mark.parametrize("city,arena", [("Las Vegas", "T-Mobile Arena"), ("London", "The O2"),
                                       ("Mexico City", "Arena CDMX"), ("Paris", "Accor Arena")])
def test_nominal_host_at_neutral_site(city, arena):
    r = row([game(1, "2023-01-05", city, arena, (7, 26))], 1, 7)
    assert r.z_rest_away_run == 1 and r.z_rest_altitude_guest == 0
    assert np.isnan(r.z_rest_flight_km)


def test_relocation_and_bubble():
    old = game(1, "2020-03-11", "Oakland", "ORACLE Arena", (9, 13), season=2020)
    bubble = [game(i, d, "Lake Buena Vista", "ESPN Wide World of Sports Complex", teams, season=2020)
              for i, d, teams in [(2, "2020-07-31", (13, 9)), (3, "2020-08-02", (9, 13))]]
    assert np.isnan(row([old, *bubble], 2, 9).z_rest_flight_km)
    r = row([old, *bubble], 3, 9)
    assert (r.z_rest_flight_km, r.z_rest_away_run, r.z_rest_zone_shift) == (0, 0, 0)
    assert travel.venue("Detroit", "The Palace of Auburn Hills") != travel.venue("Detroit", "Little Caesars Arena")
    assert travel.venue("Los Angeles", "crypto.com Arena") != travel.venue("Inglewood", "Intuit Dome")
    assert travel.venue("Tampa", "Amalie Arena") != travel.venue("Toronto", "Scotiabank Arena")


def test_missing_previous_and_unknown_time():
    g = sequence()
    g[1].update(venue_address_city=None, venue_full_name=None, time_valid=False)
    r = row(g, 3, 13)
    assert np.isnan(r.z_rest_flight_km) and np.isnan(r.z_rest_zone_shift)
    assert np.isnan(row(g, 2, 13).z_rest_local_hour)
    g[-1].update(season=2024, game_date=date(2023, 10, 30), start_date="2023-10-30T23:00Z")
    assert np.isnan(row(g, 3, 13).z_rest_flight_km)


def test_contradictory_records_are_visible():
    g = sequence()
    with pytest.raises(ValueError):
        row(g + [g[0] | {"away_id": 5}], 1, 13)
    with pytest.raises(ValueError):
        row(g + [g[0] | {"game_id": 4}], 1, 13)
    with pytest.raises(ValueError):
        travel.venue("Denver", "Intuit Dome")
    with pytest.raises(ValueError):
        row([g[0] | {"away_id": 13}], 1, 13)


def test_past_only_replay_and_postponement():
    g = sequence()
    current = row(g[:2], 2, 13)
    pd.testing.assert_series_equal(current, row(list(reversed(g)) + [g[0]], 2, 13))
    pd.testing.assert_series_equal(current, row([g[0], g[1] | {"status_type_name": "STATUS_POSTPONED"}], 2, 13))
    moved = row([g[0], g[1] | {"status_type_name": "STATUS_POSTPONED"}, g[2]], 3, 13)
    assert moved.z_rest_away_run == 1 and moved.z_rest_zone_shift == 0


def test_scope():
    for d in ["2026-10-28", "2026-10-29", "2026-10-31", "2026-11-01", "2026-11-02",
              "2026-11-03", "2026-11-30", "2026-12-01"]:
        assert not travel.november_us(d)
    assert travel.november_us("2026-11-04") and travel.november_us("2026-11-29")


def test_design_constant_and_known_signal():
    f = pd.DataFrame(dict(season=[2022]*10, z_rest_home=[1]*10, z_rest_owndays=[1]*10,
                          **{c: [0.]*10 for c in travel.FEATURES}))
    flat = power.sensitivity(f, 0.0001)
    assert flat["max_gain"] == 0 and flat["power"] == pytest.approx(.025)
    f.loc[5:, "z_rest_flight_km"] = 3000
    f.loc[5:, "z_rest_zone_shift"] = -3
    f.loc[5:, "z_rest_altitude_guest"] = 1
    result = power.sensitivity(f, 0.0001)
    assert result["max_gain"] == pytest.approx(.12**2/32)
    assert result["power"] > .99
    assert result == power.sensitivity(f.iloc[::-1], .0001)
    f.loc[5:, "z_rest_home"] = 0
    assert power.sensitivity(f, 0.0001)["max_gain"] == 0


def test_incomplete_schedule_identity_and_unknown_site():
    g = sequence()
    for bad in ({"game_date": None}, {"season": 2025}, {"away_id": None}):
        with pytest.raises(ValueError):
            travel.itineraries(pd.DataFrame([g[0] | bad]))
    g[0].update(venue_address_city=None, venue_full_name=None)
    assert np.isnan(row(g, 1, 13).z_rest_away_run)
    g[0].update(start_date="2023-03-09T00:05Z")
    with pytest.raises(ValueError):
        travel.itineraries(pd.DataFrame(g))


def test_date_and_team_join():
    schedule = travel.itineraries(pd.DataFrame(sequence()))
    one = pd.DataFrame([dict(game_id=2, team_id=13, player_id=99, date="2023-03-12",
                             z_rest_home=0, z_rest_owndays=1)])
    assert power.join_players(one, schedule, 2023).z_rest_altitude_guest.tolist() == [1]
    for bad in (one.assign(team_id=5), one.assign(date="2023-03-13"),
                one.assign(z_rest_home=1), pd.concat([one, one])):
        with pytest.raises(ValueError):
            power.join_players(bad, schedule, 2023)
    missing = one.assign(date="2026-11-03")
    with pytest.raises(ValueError):
        power.join_players(missing, schedule, 2027)


def test_altitude_home_and_shift_direction():
    g = [game(1, "2023-01-05", "Salt Lake City", "Delta Center", (26, 18)),
         game(2, "2023-01-09", "New York", "Madison Square Garden", (18, 26)),
         game(3, "2023-01-12", "Salt Lake City", "Vivint Arena", (26, 18))]
    assert row(g, 1, 26).z_rest_altitude_guest == 0
    assert row(g, 1, 18).z_rest_altitude_guest == 1
    assert row(g, 2, 26).z_rest_zone_shift == 2
    assert row(g, 3, 26).z_rest_zone_shift == -2


def test_power_missing_observations_have_no_artificial_signal():
    f = pd.DataFrame(dict(season=[2024]*4, z_rest_home=[1]*4, z_rest_owndays=[1]*4,
                          **{c: [np.nan]*4 for c in travel.FEATURES}))
    f.loc[0, "z_rest_flight_km"] = 3000
    r = power.sensitivity(f, .0001)
    assert r["max_gain"] == 0 and r["missing"]["z_rest_flight_km"] == 3
    with pytest.raises(ValueError):
        power.sensitivity(f, 0)
