"""AU archive and live input semantics across Facts, PF, WinningTime and S2."""
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
for path in (SCRIPTS, SCRIPTS.parents[1], SCRIPTS.parents[3] / "scripts"):
    sys.path.insert(0, str(path))

from au_racing_engine import data_prep as dp, sb_full_time as s2, winning_time_speed as wt
from claw_sportsbet_form import _parse_flat_runs, run_line
from inject_fact_anchors import parse_formguide_for_horse

DAY = "2026-08-05"
HEAD = "[1] Star Runner (2)\n"
RUN = ("Belmont R3 2026-08-01 1200m cond:Good4 $30000 J Smith (2) 57kg "
       "WinningTime:1:12.00 PF[Source: sportsbet_race_context L600 Delta: 0.4]")
RESULT = "1-Star Runner (57kg), 2-Star Runners Up (56kg) 5.75L"
STANDARDS = ({("Belmont", 1200): 72.0}, {}, 10)


def test_unmeasured_loser_cannot_supply_third_speed_but_race_clock_survives(tmp_path):
    valid = [RUN.replace("08-01", date) + " finish:2/10 margin:1L" for date in ("07-01", "07-15")]
    incomplete = RUN + " finish:4/10"
    future = incomplete.replace("08-01", "08-05") + " margin:0L"
    block = "\n".join(valid + [incomplete, future])
    assert wt.runner_speed_best3(block, STANDARDS, DAY) is None
    assert wt.runner_speed_best3(block.replace("finish:4/10", "finish:1/10"), STANDARDS, DAY) == pytest.approx(-0.08)
    (tmp_path / "Race 1 Formguide.md").write_text(incomplete)
    rows, conflicts = wt.collect_reference(tmp_path)
    assert (len(rows), rows[0]["winning_time"], conflicts) == (1, 72, 0)


@pytest.mark.parametrize(("placing", "result", "margin", "expected"), [
    ("finish:1/10", "", "margin:5.75L", 0.0),
    ("", RESULT, "margin:5.75L", 0.0),
    ("", RESULT, "", 0.0),
    ("finish:3/10", RESULT, "margin:5.75L", 5.75),  # provider finish takes precedence
    ("", RESULT.replace("1-Star Runner (", "1-Star Runners ("), "margin:5.75L", 5.75),
    ("finish:1/10", "", "margin:0L", 0.0),
])
def test_one_beaten_margin_in_all_speed_inputs_and_rebuild(tmp_path, placing, result, margin, expected):
    prior = RUN + f" {placing} {margin}\n{result}"
    future = prior.replace("08-01", "08-05")
    text = HEAD + prior + "\n" + future
    (tmp_path / "Race 1 Formguide.md").write_text(text)
    for _ in range(2):
        parsed = dp._parse_formguide_pf_metrics(tmp_path / "Race 1 Facts.md", target_date=DAY)
        run, = parsed["1"]["pf_runs"]
        assert run["margin"] == expected
        assert run["own_l600_delta"] == pytest.approx(round(0.4 + 0.17 * expected, 4))
        block = HEAD + "\n".join(prior.replace("08-01", d) for d in ("07-01", "07-15", "08-01"))
        assert wt.runner_speed_best3(block, STANDARDS, DAY) == pytest.approx(-0.12 * expected)
        events, _ = s2.build_events([(DAY, tmp_path)])
        event, = events
        assert event["rows"][0]["time"] == pytest.approx(72.0 + 0.17 * expected)


@pytest.mark.parametrize(("purse", "cls", "is_trial", "amount"), [
    ("", "BM78", False, None),
    ("(of $1.2m)", "BM78", False, None),
    ("(of $40,000)", "BM78", False, 40000),
    ("(of 0)", "BM78", True, 0),  # explicit zero is independent trial evidence
    ("", "OPEN-BT Barrier Trial", True, 0),
    ("", "OPEN-BT", True, 0),
])
def test_prize_round_trip_through_formguide_facts_and_pf(purse, cls, is_trial, amount):
    raw = (f"Flemington ( Good 4 ) 01/08/2026 Race 7 1200m {cls} "
           f"Finished 3/12 1.5L {purse}, Jockey J Smith, Barrier 4, Weight 57kg 7.50")
    run, = _parse_flat_runs(raw)
    line, result = run_line(run)
    first = line + " PF[Source: sportsbet_race_context L600 Delta: 0.3]\n" + result
    text = HEAD + "\n".join((first.replace("08-01", "08-05"), first, RUN.replace("08-01", "07-01")))
    entries = dp._parse_formguide_entries(text, "Star Runner")
    assert len(entries) == 3
    assert (entries[1]["is_trial"], entries[1]["prize"], entries[1]["jockey"]) == (is_trial, amount, "J Smith")
    for _ in range(2):
        recent, earlier = parse_formguide_for_horse(text, 1, "Star Runner", [], as_of=DAY)
        assert (recent["is_trial"], recent["jockey"], recent["weight"]) == (is_trial, "J Smith", "57kg")
        assert earlier["jockey"] == "J Smith"
        if amount is None:
            assert recent["prize"] in ("-", "", None) and recent["class_change"] == "?"
        pf = dp._parse_formguide_pf_metrics(Path("Facts.md"), formguide_text=text, target_date=DAY)
        assert [r["run_kind"] for r in pf["1"]["pf_runs"]] == ["trial" if is_trial else "formal", "formal"]


def test_locked_speed_readers_keep_the_original_numeric_margins():
    from au_speed_recency_shadow import recency_speed
    from au_speed_venue_audit import runner_speed_best3 as frozen_best3
    block = HEAD + "\n".join(
        RUN.replace("08-01", date) + suffix
        for date, suffix in (("07-01", " finish:3/10"), ("07-15", " finish:1/10 margin:5L"),
                             ("08-01", " finish:2/10 margin:1L")))
    assert frozen_best3(block, STANDARDS, DAY) == pytest.approx(-0.24)
    assert recency_speed(block, STANDARDS, DAY) == pytest.approx((-0.12 - 0.8 * 0.60) / 2.44)


def test_unknown_purse_short_formal_run_keeps_its_race_identity():
    # No class label; the race's short distance and the previous note describe no trial here.
    line = RUN.replace("1200m", "900m").replace("$30000", "$-")
    guide = HEAD + RUN.replace("08-01", "08-05") + "\nNote: previous **(TRIAL)**\n" + line
    entry, = parse_formguide_for_horse(guide, 1, "Star Runner", [], as_of=DAY)
    assert entry["is_trial"] is False
    assert dp._parse_formguide_entries(guide, "Star Runner")[-1]["is_trial"] is False


def test_rendering_a_cached_run_cannot_invent_a_numeric_purse():
    run = {"header": {"track": "Belmont", "race": "3", "dist": "1200",
                      "going": "Good4", "date": "01/08/2026"},
           "prize": "$1.2m", "jockey": "J Smith", "weight": "57", "barrier": "2"}
    line, _ = run_line(run)
    entry, = dp._parse_formguide_entries(line, "Star Runner")
    assert entry["prize"] is None and not entry["is_trial"]


def test_s2_lookup_uses_existing_event_time_and_skips_unclocked_runs(tmp_path):
    # Lookup only needs the event identifier. A rebuild needs a usable source clock.
    damaged = RUN + " margin:1..1L"
    unclocked = damaged.replace("WinningTime:1:12.00 ", "")
    assert s2.block_runs(HEAD + damaged, DAY) == [("belmont", "2026-08-01", 3, 1200)]
    (tmp_path / "Race 1 Formguide.md").write_text(HEAD + unclocked)
    events, _ = s2.build_events([(DAY, tmp_path)])
    assert not events


def test_old_podium_uses_same_original_horse_name_in_s2_and_pf(tmp_path):
    name = "Café Runner"
    body = f"[1] {name} (2)\n{RUN} margin:2L\n1-{name} (57kg), 2-Starlight (55kg)"
    (tmp_path / "Race 1 Formguide.md").write_text(body)
    metrics = dp._parse_formguide_pf_metrics(tmp_path / "Race 1 Facts.md", target_date=DAY)
    assert metrics["1"]["pf_runs"][0]["margin"] == 0
    event, = s2.build_events([(DAY, tmp_path)])[0]
    assert event["rows"][0]["time"] == 72
