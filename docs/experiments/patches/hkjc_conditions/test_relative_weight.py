from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import relative_weight as lab


def race(day, grade, loads, previous=None):
    runners = []
    for n, load in enumerate(loads, 1):
        prior = None if not previous else dict(date=previous["date"], finish=n, grade=previous["grade"],
                                                rating=56, weight=120, trainer="T", jockey="J")
        runners.append(dict(id=f"A00{n}", identity=f"HK_2019_A00{n}", rank=n, n=n, finish=n,
                            weight=115, rating=53, p=1 / len(loads) if previous else None, load=load, claim=0,
                            trainer="T", jockey="J", prev=prior, prev2=None))
    return dict(date=day, race=1, grade=grade, venue="沙田", track="Turf", course="A", distance=1200, runners=runners)


def test_card_claim_once_and_identity_fail_closed():
    e = race("2021-08-20", 3, [110, 125])
    raw = "".join(f"馬號: {n}\n馬名: 馬{n}\n烙號: A00{n}\nHKJC馬匹ID: HK_2019_A00{n}\n"
                  f"負磅: 128\n評分: 53\n騎師: J (-5)\n" for n in [1, 2])
    lab.read_card(e, raw)
    assert [(r["load"], r["claim"]) for r in e["runners"]] == [(123, 5), (123, 5)]
    with pytest.raises(ValueError):
        lab.read_card(e, raw.replace("HK_2019_A001", "HK_2020_A001"))


def test_absolute_decrease_can_still_be_relatively_heavier_and_actual_never_selects():
    a = race("2021-08-20", 3, [128, 130])
    b = race("2021-09-02", 4, [126, 119], a)
    rows, _ = lab.collect([b, a])
    assert rows[0]["relative"] == "heavier" and rows[0]["absolute"] == "lighter"
    assert rows[1]["relative"] == "lighter"
    for e in [a, b]:
        for r in e["runners"]:
            r["weight"] = 134
    assert lab.collect([a, b])[0] == rows
    report = lab.describe(rows)
    assert report["within"]["diff"] == -1
    assert report["common"]["diff"] is None
    assert report["within"]["omit_one_day"] is None


def test_missing_load_or_absent_last_date_never_falls_back_to_older_race():
    a = race("2021-08-20", 3, [128, None])
    b = race("2021-09-02", 4, [126, 119], a)
    assert lab.collect([a, b]) == ([], dict(starts=2, loads=2, claims=0, result_diff=2, drop=2, absent_prior_loads=2))
    a["runners"][1]["load"] = 120
    b["runners"][0]["prev"]["date"] = "2021-08-26"
    rows, coverage = lab.collect([a, b])
    assert coverage["absent_prior_card"] == 1 and len(rows) == 1
    b["runners"][1]["prev"]["date"] = b["date"]
    with pytest.raises(ValueError):
        lab.collect([a, b])


def test_different_field_sizes_match_exactly_and_future_does_not_change_the_past():
    a = race("2021-08-20", 3, [120, 118, 122])
    b = race("2021-09-02", 4, [125, 125], a)
    rows, _ = lab.collect([a, b])
    assert rows[0]["relative"] == "equal"
    c = race("2021-09-22", 5, [124, 116], b)
    assert lab.collect([c, b, a])[0][:len(rows)] == rows
    wrong = deepcopy(b)
    wrong["runners"][1]["identity"] = wrong["runners"][0]["identity"]
    with pytest.raises(ValueError):
        lab.collect([a, wrong])
