"""Fail closed when the declared combinations and reconstructed legs differ."""
from collections import Counter, defaultdict
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jackpot_diagnostic as j  # noqa: E402


def trio():
    return [{"date": "2021-01-01", "race": n, "venue": "沙田", "finish": [5, 3, 1],
             "picks": [1, 2, 3, 4, 5, 6]} for n in (4, 5, 6)]


def paid(text):
    return {"combination": text, "dividend_hkd_per_10": 20}


def test_any_combo_recognised_only_in_last_consolation_leg():
    p = {"TT_CONSOLATION": [paid("3,5,1/1,3,5/任何組合")]}
    assert j.check_triple(trio(), p) == "only_consolation_observed"
    with pytest.raises(ValueError):
        j.check_triple(trio(), dict(p, TT=[paid("3,5,1/1,3,5/任何組合")]))
    p["TT"] = [paid("1,3,5/1,3,5/1,3,5")]
    assert j.check_triple(trio(), p) == "full_and_consolation"
    for value in ("1,3,5/1,3,5/1,3,1", "1,3,5/1,3,5/1,3,6", "1,3,5/1,3,5", "退還本金"):
        with pytest.raises(ValueError):
            j.check_triple(trio(), dict(p, TT=[paid(value)]))


@pytest.mark.parametrize("change", [dict(venue="跑馬地"), dict(date="2021-01-04"), dict(race=7)])
def test_other_meeting_or_out_of_order_rejected(change):
    races = trio()
    races[1].update(change)
    with pytest.raises(ValueError):
        j.check_triple(races, {"TT_CONSOLATION": [paid("3,5,1/1,3,5/任何組合")]})


def test_banker_is_required_and_all_legs_include_consolation():
    rows = defaultdict(Counter)
    legs = trio()
    legs[2]["finish"] = [1, 3, 6]
    j.record_trios(rows, legs)
    assert [rows[k]["lines"] for k in ("5_0", "6_1", "5_1", "5_2")] == [1000, 1000, 216, 27]
    assert rows["5_0"]["two"] == 1 and rows["5_0"]["all"] == 0
    assert rows["6_1"]["two"] == rows["6_1"]["all"] == 1
    assert rows["5_2"]["two"] == rows["5_2"]["all"] == 0


def test_no_sixth_horse_means_no_common_cost_comparison():
    races = trio()
    races[0]["picks"].pop()
    output = defaultdict(Counter)
    with pytest.raises(ValueError):
        j.record_trios(output, races)
    assert len(output) == 0
