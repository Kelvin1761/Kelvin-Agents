"""Only synthetic pre-race inputs. Nothing sends notifications."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import au_lpos_common as lp
import au_lpos_input_audit as inputs


def run(i, sentinel=False):
    speed = 0.7 if sentinel else 60.
    return {"date": f"2026-11-{i:02d}", "kmh": {"400m": 60., "200m": 60., "Fnsh": speed},
            "split": {"400m": 12., "200m": 12., "Fnsh": 999. if sentinel else 12.}}


class Seal:
    files = ["2026-12-17 Sample Race 4 Formguide.md"]

    def verified(self, name):
        if name not in self.files:
            raise KeyError
        return ("[1] Example (1)\n" + "\n".join(
            f"R4 2026-11-{i:02d} 1200m cond:good RaceL600:35.1 5th@800m starters:10" for i in range(1, 9)
        )).encode()


def setup_case():
    mob = [{"name": "Example", "number": 1, "runs": [run(4), run(2, True)]}]
    race = {"date": "2026-12-17", "race": 4, "seal": Seal(),
            "rows": [{"name": "Example", "n": 1, "status": "ok"}]}
    replay(race, mob)
    return race, mob


def replay(race, mob):
    history = inputs._guide(race)[lp._norm("Example")]
    race["rows"][0]["lpos"] = lp.lpos_avg4(mob[0]["runs"], history, race["date"])


def test_affected_is_one_runner_even_with_several_bad_dates():
    race, mob = setup_case()
    mob[0]["runs"].append(run(3, True))
    replay(race, mob)
    snapshot = deepcopy([race["rows"], mob])
    assert inputs.audit_inputs(race, mob) == dict(placeholder_horses=1, placeholder_runs=2, placeholder_impact=1)
    assert snapshot == [race["rows"], mob]


def test_exposure_is_not_impact_if_prior_date_not_used():
    race, mob = setup_case()
    mob[0]["runs"].extend(run(i) for i in (5, 6, 7))
    replay(race, mob)
    assert inputs.audit_inputs(race, mob)["placeholder_unchanged"] == 1


@pytest.mark.parametrize("state", ["no_prerace_page", "no_history"])
def test_no_recorded_signal_does_not_imply_affected(state):
    race, mob = setup_case()
    race["rows"][0].update(status=state, lpos=None)
    assert inputs.audit_inputs(race, mob)["placeholder_unused"] == 1


@pytest.mark.parametrize("fault", ["duplicate", "today", "drift", "missing", "guide", "id", "zero", "other"])
def test_uncertain_proof_never_reported_as_changed_or_clean(fault):
    race, mob = setup_case()
    if fault == "duplicate":
        mob[0]["runs"].append(run(2))
    if fault == "today":
        mob[0]["runs"][1]["date"] = race["date"]
    if fault == "drift":
        race["rows"][0]["lpos"] += .001
    if fault == "missing":
        race["seal"].files = []
    if fault == "guide":
        race["seal"].verified = lambda name: b""
    if fault == "id":
        mob[0]["name"] = "Unknown"
    if fault == "zero":
        race["rows"][0]["lpos"] = None
    if fault == "other":
        race["rows"][0]["status"] = "identity_mismatch"
    report = inputs.audit_inputs(race, mob)
    assert report["placeholder_unverified"] == 1
    assert not report["placeholder_impact"] and not report["placeholder_unchanged"]
    assert "未能核實" in inputs.input_summary(report)


def test_no_inference_from_rounding_slow_pace_or_early_cell():
    for label, seconds, speed in (("Fnsh", 20.3, 35.6), ("Fnsh", 25.6, 28.1),
                                  ("800m", 999, .7), ("Fnsh", 999, 60), ("Fnsh", 12, .7)):
        assert not inputs.tail_placeholder({"split": {label: seconds}, "kmh": {label: speed}})
    assert not inputs.tail_placeholder(None)
    assert not inputs.input_summary({})


@pytest.mark.parametrize("fault", ["duplicate", "boolean_card", "boolean_mobile", "broken", "missing"])
def test_untrusted_roster_cannot_claim_an_impact(fault):
    race, mob = setup_case()
    if fault == "duplicate":
        race["rows"] *= 2
    elif fault == "boolean_card":
        race["rows"][0]["n"] = True
    elif fault == "boolean_mobile":
        mob[0]["number"] = True
    elif fault == "broken":
        race["rows"][0]["n"] = []
    else:
        race.pop("rows")
    assert inputs.audit_inputs(race, mob) == dict(
        placeholder_horses=1, placeholder_runs=1, placeholder_unverified=1)
