from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import straight_neighbors as study


def field():
    return [{"id": str(n), "draw": n} for n in range(1, 5)]


def table():
    return {"horses": {"1": [["2021-01-01", .5], ["2021-02-01", .4]],
                       "3": [["2021-01-01", .9], ["2021-02-01", .7]]}}


def test_no_same_day_or_later_front_and_gaps_are_not_repaired():
    rows, history = field(), table()
    assert study.adjacent(rows[1], rows, "2021-02-01", history) == "unknown"
    assert study.adjacent(rows[1], rows, "2021-02-02", history) == "other"
    history["horses"]["1"][0][1] = .1
    assert study.adjacent(rows[1], rows, "2021-02-02", history) == "front"
    history["horses"]["1"].append(["2021-02-02", 1.])
    assert study.adjacent(rows[1], rows, "2021-02-02", history) == "front"
    assert study.adjacent(rows[1], rows[1:], "2021-02-02", history) == "other"
    assert study.adjacent(rows[3], [rows[0], rows[3]], "2021-02-02", history) == "unknown"


def test_one_front_is_enough_and_ambiguous_draw_fails():
    runners, history = field(), table()
    history["horses"]["1"] = [["2021-01-01", .1], ["2021-02-01", .2]]
    history["horses"].pop("3")
    assert study.adjacent(runners[1], runners, "2021-02-02", history) == "front"
    runners[2]["draw"] = 1
    with pytest.raises(ValueError):
        study.adjacent(runners[1], runners, "2021-02-02", history)


def test_both_unknown_and_known_nonfront_does_not_count_as_clear():
    rows, history = field(), table()
    history["horses"].pop("1")
    assert study.adjacent(rows[1], rows, "2021-02-02", history) == "unknown"


def test_history_matches_finished_runners_and_only_development():
    one = dict(Date="2020-10-01", RaceNo="1", HorseID="A123", Rank="1.0", RunningPos="2 1")
    two = {**one, "Rank": "2", "HorseID": "C111", "RunningPos": "1 2"}
    three = {**one, "Rank": "", "HorseID": "C112"}
    doc = study.build_style_table([one, two, three])
    assert doc["horses"] == {"A123": [[one["Date"], 1.]], "C111": [[one["Date"], .5]]}
    for extra in (one, {**one, "Date": "2024-08-01"}):
        with pytest.raises(ValueError):
            study.build_style_table([one, extra])


def test_same_strata_and_omission_do_not_include_unknown():
    row = dict(date="2023-01-03", season="a", band="mid", group="front", win=0, p=.4)
    other = {**row, "date": "2023-01-05", "group": "other", "win": 1, "p": .2}
    spare = {**row, "date": "2023-01-08", "group": "unknown"}
    stats = study.compare([row, other, spare])
    assert stats["matched_strata"] == 1 and stats["matched_difference"] == pytest.approx(1.2)
    assert stats["matched_races"] == 2 and stats["usable_leaveouts"] == 1
    assert study.compare([row, {**other, "band": "low"}])["matched_difference"] is None
