"""Preserve both denominators and the morning observation deadline."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import hashlib
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rq_card_preview as p  # noqa: E402
from test_rq_identity import NOW, page, parse  # noqa: E402
from test_rq_split_quality import horse  # noqa: E402


def example():
    card = parse(page())
    card["distance"] = 900
    trace = {"day": "2026-11-12", "race": 3, "captured": "2026-11-15T01:00:00+00:00",
             "observed": NOW - timedelta(hours=1), "archive_sha": "a"*64, "distance": 900,
             "relative": (.05, -.03, .01), "valid_splits": True,
             "source_row": horse([100, 300, 500, 700, 900], [6,12,12,12,12], 54)}
    race = {"race_number": 2, "start_time": int(card["start"].timestamp()), "distance": "900m",
            "horses": [{"horse_number": 1, "horse_name": "Silver Cup"},
                       {"horse_number": 4, "horse_name": "Absent", "is_scratched": True}]}
    meta = {"date": p.TODAY, "venue": "Cairns", "region": "au", "state": "QLD"}
    feed = {"races": {p.MEETING: {"meeting": meta, "races_by_analyst": {"Kelvin": [race]}}}}
    return card, {(2,1): [trace]}, race, feed


def test_measured_distances_field_and_first_off():
    card, linked, race, feed = example()
    available, errors = p.samples([card], linked, NOW)
    assert not errors
    latest, same = available[2,1]
    assert same is latest
    assert p.summary([latest]) == {"rows": 1, "first_lengths_m": {100: 1},
                                 "middle_segment_counts": {3: 1}, "last_200m": 1, "middle_200m_total": 3}
    assert p.compare([card], available, feed, NOW)["usable_same_distance"] == 1
    with pytest.raises(ValueError):
        p.compare([card], available, feed, card["start"])
    with pytest.raises(ValueError):
        p.samples([card], linked, card["observed"] - timedelta(seconds=1))


@pytest.mark.parametrize("fault", ["given_id", "name", "extra", "distance", "clock", "zone",
                                   "duplicate", "contradictory", "invalid", "race"])
def test_mismatched_public_field_is_never_counted(fault):
    card, linked, race, feed = example()
    available, _ = p.samples([card], linked, NOW)
    h = race["horses"][0]
    if fault == "given_id":
        h["horse_number"] = 8
    elif fault == "name":
        h["horse_name"] = "Replacement"
    elif fault == "extra":
        race["horses"][1]["is_scratched"] = False
    elif fault == "distance":
        race["distance"] = "1000m"
    elif fault == "clock":
        race["start_time"] += 3600
    elif fault == "zone":
        feed["races"][p.MEETING]["meeting"]["state"] = "NSW"
    elif fault == "duplicate":
        race["horses"].append(dict(h))
    elif fault == "contradictory":
        h.update(scratched=False, is_scratched=True)
    elif fault == "invalid":
        h["scratched"] = 0
    elif fault == "race":
        race["race_number"] = 1
    if fault in {"zone", "duplicate", "contradictory", "invalid", "race"}:
        with pytest.raises(ValueError):
            p.compare([card], available, feed, NOW)
    else:
        counts = p.compare([card], available, feed, NOW)
        assert counts["public_active"] >= 1 and counts["official_populated"] == 1
        assert not counts.get("verified_rows") and not counts.get("usable_prior")


def test_missing_recheck_time_and_ambiguity():
    card, linked, _, _ = example()
    row = linked[2, 1][0]
    row["captured"] = None
    assert not p.samples([card], linked, NOW)[0]
    with pytest.raises(KeyError):
        p.join_rechecks(linked, {})
    receipts = {("a"*64, "20261112"): NOW.isoformat()}
    final = p.join_rechecks(linked, receipts)
    assert row["captured"] is None and p.samples([card], final, NOW)[0]
    final[2,1].append(deepcopy(final[2,1][0]))
    assert p.samples([card], final, NOW)[1] == {"conflicting_day": 1}


def test_changed_clock_or_receipt_rejected(tmp_path, monkeypatch):
    key = "20261112"
    name = key+"_Ladbrokes_Cannon_Park_T.zip"
    target = tmp_path / ("redownload-"+name+".json")
    msg = {"url": "https://www.racingqueensland.com.au/RacingFile.ashx?path=/Sectional/"+name,
           "status": 200, "bytes": 31, "sha256": "a"*64, "start": NOW.isoformat(), "finished": NOW.isoformat(),
           "server_date": "Sat, 19 Dec 2026 17:00:00 GMT"}
    raw = json.dumps(msg).encode()
    target.write_bytes(raw)
    monkeypatch.setattr(p, "RECHECKS", {key: hashlib.sha256(raw).hexdigest()})
    assert p.reacquired(tmp_path, NOW)
    with pytest.raises(ValueError):
        p.reacquired(tmp_path, NOW-timedelta(seconds=1))
    target.write_bytes(raw+b" ")
    with pytest.raises(ValueError):
        p.reacquired(tmp_path, NOW)
