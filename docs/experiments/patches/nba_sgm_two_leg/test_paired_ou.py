from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paired_ou as p


def board():
    header = dict(day="2026-12-02", game_tag="AAA_BBB", sportsbet_event_id=12, snapshot_id="abc",
                  start_time_utc="2026-12-02T11:00:00+11:00", published_at="2026-12-01T21:02:20+11:00",
                  settled_at="2026-12-02T14:00:00+11:00", stake=1)
    one = dict(player="Example One", state="won", metrics={"model_probability": .90})
    two = dict(player="Another Two", state="lost", metrics={"model_probability": .78})
    pick = dict(player="Example One", state="won", side="under", ou_line=3.5, actual=3, price=1.8)
    return {"records": [dict(header, odds=2.2, state="lost", profit=-1, rule=p.RULES["records"],
                             legs=[one, two], model_probability=.43)],
            "featured_records": [dict(header, odds=1.8, state="won", profit=.8, legs=[pick],
                                      rule=p.RULES["featured_records"], p_model=.62, p_fair=.54, edge=.08)]}


def test_same_game_same_publication_excludes_same_player_and_no_guess_at_combined_price():
    day = board()
    saved = deepcopy(day)
    out = p.evaluate(day)
    assert out["jointly_valid"] == 1
    assert out["mixed"]["both_won"] == 0 and out["mixed"]["partner_won"] == 0
    assert out["paired_ou"]["ev"] == pytest.approx(.116)
    assert out["paired_ou"]["net"] == .8 and out["paired_sgm"]["net"] == -1
    assert out["mixed_ev"] is None and out["mixed_roi"] is None
    assert saved == day


@pytest.mark.parametrize("field,value", [
    ("snapshot_id", "other"), ("sportsbet_event_id", 23),
    ("published_at", "2026-12-01T21:02:21+11:00"), ("start_time_utc", "2026-12-02T11:01:00+11:00")])
def test_not_the_same_quote_group(field, value):
    day = board()
    day["records"][0][field] = value
    assert p.evaluate(day)["same"] == 0


@pytest.mark.parametrize("field,value", [
    ("published_at", "2026-12-02T09:00:00+11:00"), ("sportsbet_event_id", True),
    ("published_at", "2026-12-01T21:03:00"), ("odds", 1.99), ("profit", 1.2),
    ("rule", "prior"), ("state", "void"), ("model_probability", float("nan"))])
def test_invalid_proof_is_not_a_loss(field, value):
    day = board()
    day["records"][0][field] = value
    with pytest.raises(ValueError):
        p.evaluate(day)


def test_void_or_pending_does_not_replace_a_player_and_duplicate_is_never_counted():
    day = board()
    sgm = day["records"][0]
    sgm["legs"][0]["state"] = "void"
    sgm.update(state="void", profit=None)
    assert p.evaluate(day)["jointly_valid"] == 0
    sgm["legs"][0]["state"] = "pending"
    sgm.update(state="lost", profit=-1)
    assert p.evaluate(day)["jointly_valid"] == 1
    sgm["legs"].reverse()
    sgm["legs"][0]["player"], sgm["legs"][1]["player"] = "Example One", "Another Two"
    assert p.evaluate(day)["mixed"]["missing_partner"] == 1
    day["records"].append(deepcopy(sgm))
    with pytest.raises(ValueError):
        p.evaluate(day)
