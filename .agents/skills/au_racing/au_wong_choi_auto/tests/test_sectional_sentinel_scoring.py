"""Regression tests for the paired sectional placeholder in scoring."""
from copy import deepcopy
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import au_lpos_common as lpos


def history(number, cell=None, pair=(999., .7)):
    names = ("400m", "200m", "Fnsh")
    row = dict(date=f"2026-11-{number:02d}", kmh=dict.fromkeys(names, 60.),
               split=dict.fromkeys(names, 12.))
    if cell:
        row["split"][cell], row["kmh"][cell] = pair
    return row


@pytest.mark.parametrize("cell", ["400m", "200m", "Fnsh"])
def test_skip_whole_run_for_one_missing_split(cell):
    row = history(1, cell)
    before = deepcopy(row)
    assert lpos.ams.own_l600(row) is None
    assert row == before


@pytest.mark.parametrize("cell,pair", [(None, None), ("800m", (999., .7)),
                                       ("200m", (20.3, 35.6)), ("Fnsh", (25.6, 28.1)),
                                       ("400m", (999., 60.)), ("Fnsh", (12., .7))])
def test_no_broad_cutoff_or_skipping_a_different_cell(cell, pair):
    row = history(3, cell, pair)
    assert lpos.ams.own_l600(row) == sum(720. / row["kmh"][n] for n in ("400m", "200m", "Fnsh"))


def test_missing_speed_stays_missing():
    row = history(1)
    del row["kmh"]["Fnsh"]
    assert lpos.ams.own_l600(row) is None


def test_reselect_last_four_eligible_only():
    rows = [history(n, "200m" if n == 5 else None) for n in range(1, 9)]
    guide = {r["date"]: dict(starters=11, pos800=4, race_l600=35. + .25 * i)
             for i, r in enumerate(rows)}
    original = deepcopy((rows, guide))
    expected = sum(lpos.run_lpos(r, guide[r["date"]]) for r in
                   [rows[i - 1] for i in (6, 4, 3, 2)]) / 4
    assert lpos.lpos_avg4(rows, guide, "2026-11-07") == pytest.approx(expected)
    assert lpos.lpos_avg4(rows[4:5], guide, "2026-11-07") is None
    assert lpos.zscores([None, None]) == [0., 0.]
    assert (rows, guide) == original


def test_exclusion_trace_stops_after_four_valid_pairs():
    rows = [history(n, "200m" if n in (1, 5) else None) for n in range(1, 7)]
    guide = {r["date"]: dict(starters=11, pos800=4, race_l600=35.) for r in rows}
    excluded = []
    lpos.lpos_avg4(rows, guide, "2026-11-07", excluded=excluded)
    assert excluded == ["2026-11-05"]


def test_exclusion_trace_requires_matching_guide():
    excluded = []
    lpos.lpos_avg4([history(1, "Fnsh")], {}, "2026-11-07", excluded=excluded)
    assert excluded == []


@pytest.mark.parametrize("missing", ["pos800", "starters", "race_l600", "speed"])
def test_exclusion_trace_requires_other_scoring_inputs(missing):
    row = history(1, "Fnsh")
    guide = dict(starters=11, pos800=4, race_l600=35.)
    if missing == "speed":
        del row["kmh"]["200m"]
    else:
        guide[missing] = None
    excluded = []
    assert lpos.lpos_avg4([row], {row["date"]: guide}, "2026-11-07", excluded=excluded) is None
    assert excluded == []


@pytest.mark.parametrize("time,speed,blank,valid", [
    (999., .7, True, False), (None, None, True, False), (12., 60., False, True),
    (999., 60., False, False), (12., .7, False, False), (12., None, False, False),
    (None, 60., False, False)])
def test_audit_classifies_exact_paired_marker_at_every_distance(time, speed, blank, valid):
    from au_sectional_split_quality import SEG, examine
    row = dict(distance=1400, split=dict.fromkeys(SEG, time), kmh=dict.fromkeys(SEG, speed))
    for label in SEG:
        assert bool(examine(row)['placeholder_' + label]) == (time == 999. and speed == .7)
        assert bool(examine(row)['blank_' + label]) == blank
        assert bool(examine(row)['valid_' + label]) == valid


def test_one_source_placeholder_is_not_six_observed_splits():
    from au_sectional_split_quality import SEG, examine
    run = dict(distance=1400, split=dict.fromkeys(SEG, 12.), kmh=dict.fromkeys(SEG, 60.))
    assert examine(run)['all_six_observed'] == 1
    run['split']['Fnsh'], run['kmh']['Fnsh'] = 999., .7
    assert examine(run)['all_six_observed'] == 0
