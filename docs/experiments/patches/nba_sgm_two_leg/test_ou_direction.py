"""Small synthetic O/U pairs. No private archive or betting account."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ou_direction as ou


def pair():
    group = dict(target_date="2026-12-02", game_tag="AAA_BBB", player="Synthetic", market="reb",
                 snapshot_id="ref", snapshot_created_at="2026-12-01T21:00:00+11:00",
                 odds_captured_at="2026-12-01T20:58:00+11:00", tip_off="2026-12-02T02:00:00+00:00",
                 recorded_at="2026-12-01T21:00:10+11:00", post_tip=False, late_write=False, tip_unknown=False,
                 snapshot_role="production", tip_source="official_schedule")
    key = ("2026-12-02", "AAA_BBB", "Synthetic", "reb", 5.5)
    rows = {side: dict(group, row_type="ou_model_obs", side=side, price_at_model=1.9, line=5.5,
                       p_final=.60 if side == "under" else .40) for side in ou.SIDES}
    ref = dict(group, row_type="model_obs", side="over", line=6, p_final=.40)
    return key, rows, ref


def test_two_sided_price_and_exact_half_line():
    key, rows, ref = pair()
    candidates = ou.validate_pair(key, rows, ref)
    assert candidates["under"]["edge"] == .1 and candidates["over"]["edge"] == -.1


@pytest.mark.parametrize("fault", ["side", "probability", "timing", "milestone", "missing", "bad_price"])
def test_malformed_pair_never_accepted(fault):
    key, rows, ref = pair()
    if fault == "side":
        rows["under"]["side"] = "over"
    if fault == "probability":
        rows["over"]["p_final"] = .5
    if fault == "timing":
        ref["snapshot_id"] = "other"
    if fault == "milestone":
        ref["line"] = 5
    if fault == "missing":
        rows.pop("over")
    if fault == "bad_price":
        rows["over"]["price_at_model"] = float("nan")
    with pytest.raises(ValueError):
        ou.validate_pair(key, rows, ref)


def test_settlement_is_complete_consistent_and_post_start():
    key, rows, ref = pair()
    at = ou.timepoint(ref["tip_off"])
    outcomes = {(*key, side): dict(actual=5, results_sha256="same", outcome="hit" if side == "under" else "miss",
                                    settled_at="2026-12-02T06:00:00+00:00") for side in ou.SIDES}
    assert ou.settle(key, outcomes, at) == "under"
    assert ou.settle(key, {}, at) == "unknown"
    outcomes[(*key, "over")]["actual"] = 6
    with pytest.raises(ValueError):
        ou.settle(key, outcomes, at)


def test_preserve_void_and_require_evidence_before_both_clocks():
    key, rows, ref = pair()
    day, tag = key[:2]
    selected = dict(snapshot_id="ref", published_at=ref["snapshot_created_at"],
                    start_time_utc="2026-12-02T02:10:00+00:00", p_model=.6, odds=1.9, edge=.1,
                    state="void", legs=[dict(side="under", player="Synthetic", market="reb", ou_line=5.5)])
    feed = [ref, *rows.values()]
    before = deepcopy(feed)
    late = ou.timepoint("2026-12-03T00:00:00+00:00")
    out = ou.collect(day, feed, {(day, tag): selected}, late, Counter())
    assert feed == before and all(r["result"] == "void" for r in out[day, tag][0].values())
    selected["start_time_utc"] = "2026-12-01T20:59:00+11:00"
    with pytest.raises(ValueError):
        ou.collect(day, feed, {(day, tag): selected}, late, Counter())
    assert not ou.earlier({**ref, "late_write": True}, late)
    assert not ou.earlier({**ref, "odds_captured_at": ref["tip_off"]}, late)
    with pytest.raises(ValueError):
        ou.collect(day, [*feed, rows["under"]], {}, late, Counter())


def test_equal_game_weight_no_repair_and_omit_whole_day():
    def line(chosen, state):
        return {"under": dict(model=.55, eligible=True, chosen=chosen, result=state)}
    games = {("a", "1"): [line(True, "over"), line(False, "under")],
             ("a", "2"): [line(True, "over"), line(False, "under"), line(False, "under")],
             ("b", "3"): [line(True, "under"), line(False, "over")],
             ("b", "4"): [line(True, "void"), line(False, "under")],
             ("b", "5"): [line(True, "under")]}
    out = ou.paired_gap(games)
    assert out["counts"]["games"] == 3 and out["counts"]["comparison_lines"] == 4
    assert out["counts"]["selected_unsettled"] == 1 and out["counts"]["no_other_eligible"] == 1
    assert out["omit_one_day_range"] == [-1, 1] and out["gap_difference"] == pytest.approx(1/3)
