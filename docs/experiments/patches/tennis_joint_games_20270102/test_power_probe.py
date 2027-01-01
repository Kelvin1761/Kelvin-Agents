"""I578 smoke uses historical labels only to estimate earlier paired errors."""
from collections import defaultdict
import json
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import power_probe as probe


def fixture(day, score="6-2 6-3", source_names=("Amy Cole", "Beth Hill"), fmt="BO3", contradict=False):
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE player_match_history (id,match_date,tour,history_status,player_id,opponent_id,
            won,format,raw_response_id,provider_match_id,tournament_external_id,round);
        CREATE TABLE players (id,name);
        CREATE TABLE raw_api_responses (id,endpoint,response_json);
        INSERT INTO players VALUES (3,'Amy Cole'),(7,'Beth Hill');
    """)
    db.execute("INSERT INTO player_match_history VALUES (1,?,'WTA','ACTIVE',3,7,1,?,1,"
               "'WTA-2023-0123-8-winner','2023-0123','F')", (day, fmt))
    raw = dict(tourney_id="2023-0123", match_num="8", tourney_date=day.replace("-", ""),
               best_of="3", round="F", winner_name=source_names[0], loser_name=source_names[1], score=score)
    db.execute("INSERT INTO raw_api_responses VALUES (1,'/wta_matches_2023.csv',?)", (json.dumps([raw]),))
    first, second = probe.gate.match_sides(1, 3, 7)
    sides = {1: (first, second, "WTA", int((first == 3) != contradict))}
    try:
        return probe.collect(db, {1: (day, -0.4)}, sides)
    finally:
        db.close()


def test_historical_margins_only_reach_early_noise_scale():
    a, b = "6-2 6-3", "6-2 5-7 6-0"
    assert fixture("2023-06-30", a)[0] != fixture("2023-06-30", b)[0]
    assert fixture("2023-07-01", a) == fixture("2023-07-01", b)
    assert fixture("2023-04-01")[0] and fixture("2023-09-30")[1]
    assert fixture("2023-07-01") == fixture("2023-07-01")


@pytest.mark.parametrize("day", ["2023-03-31", "2023-10-01"])
def test_refuse_dates_outside_probe_before_source_access(day):
    with pytest.raises(ValueError, match="period"):
        probe.collect(None, {1: (day, 0.1)}, {})


@pytest.mark.parametrize("override", [
    dict(score="6-3 1-2 RET"), dict(score="W/O"), dict(score=None),
    dict(score="6-0 6-0 6-0"), dict(source_names=("Beth Hill", "Amy Cole")), dict(fmt="BO5"), dict(contradict=True),
])
def test_invalid_scores_identity_and_format_excluded(override):
    early, late, omitted = fixture("2023-04-01", **override)
    assert not early and not late and sum(omitted.values()) == 1


def test_noise_controls_and_missing_clusters():
    late = {"a": [0.004]*5, "b": [0.004]*5}
    def power(scale):
        return probe.design({"x": [scale]*5, "y": [-scale]*5}, late)["pilot_power"]
    assert power(0.0001) > 0.99
    assert power(0.1) < 0.05
    with pytest.raises(ValueError, match="dates"):
        probe.design(defaultdict(list), late)
