"""Synthetic time-only changes; no network, publication or real data."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from au_timetable_projection import postponed


def sample():
    dt = datetime(2026, 12, 20, 2, tzinfo=timezone.utc)
    off = int(dt.timestamp()) + 4200
    before = dict(venue="Example", source="sportsbet-allracing", abandoned=[],
                  events={"1":{"id":1},"2":{"id":2}}, races={"1":off,"2":off+3600})
    after = deepcopy(before)
    after['races'] = {"1":off+1800,"2":off+5400}
    meta = dict(date="2026-12-20", venue="Example", region="au", first_start=off, analysts=["Kelvin"])
    rows = [dict(race_number=k, start_time=v, horses=[{"rank":1}], au_exotic_shadow={"status":"unavailable"})
            for k,v in before['races'].items()]
    card = {"meeting":deepcopy(meta), "races_by_analyst":{"Kelvin":rows}}
    return dict(payload=dict(meetings=[meta], races={"2026-12-20|Example":card}), day=meta['date'],
                venue=meta['venue'], before=before, after=after, now=dt)


def test_postponed_changes_only_timetable_and_preserves_unavailable_exotics():
    s = sample()
    original = deepcopy(s)
    expected = deepcopy(s["payload"])
    m = expected["races"]["2026-12-20|Example"]
    m["meeting"]["first_start"] += 1800
    expected["meetings"][0]["first_start"] += 1800
    for r in m['races_by_analyst']['Kelvin']:
        r["start_time"] += 1800
    assert postponed(**s) == expected
    assert original == s


@pytest.mark.parametrize("error", ["live", "cancel", "early", "cross_day", "mismatch",
                                   "naive", "missing", "duplicate", "old", "price", "other"])
def test_no_changes_on_incomplete_or_stale_input(error):
    s = sample()
    m = s["payload"]["races"]["2026-12-20|Example"]
    races = m["races_by_analyst"]["Kelvin"]
    if error == "live":
        s["now"] = datetime.fromtimestamp(s["before"]["races"]["1"], timezone.utc)
    elif error == "cancel":
        races[-1]["abandoned"] = True
    elif error == "early":
        s["after"]["races"]["1"] -= 1801
    elif error == "cross_day":
        s["after"]["races"]["2"] += 86400
    elif error == "mismatch":
        s["after"]["events"]["2"] = {"id":9}
    elif error == "naive":
        s["now"] = s["now"].replace(tzinfo=None)
    elif error == "missing":
        races.pop()
    elif error == "duplicate":
        races[1]["race_number"] = "1"
    elif error == "old":
        races[0]["start_time"] -= 1
    elif error == "price":
        races[0]["au_exotic_shadow"] = {"status":"ok"}
    elif error == "other":
        m["meeting"]["venue"] = "Other"
    original = deepcopy(s)
    with pytest.raises(ValueError):
        postponed(**s)
    assert original == s


@pytest.mark.parametrize("problem", ["ok", "contract", "snapshot", "mutate", "collision", "folder"])
def test_output_is_immutable_after_validation_only(tmp_path, problem):
    import json
    from types import SimpleNamespace
    from au_timetable_projection import validated_candidate
    s = sample()
    # UTC evening is already tomorrow in Sydney.
    s['now'] = datetime(2026, 12, 19, 22, tzinfo=timezone.utc)
    live = tmp_path / 'live.json'
    live.write_text(json.dumps(s.pop("payload")))
    original = live.read_bytes()
    output = tmp_path / 'output.json'
    for n in (1,2):
        (tmp_path / f'Race_{n}_Logic.json').touch()
    if problem == 'collision':
        output.write_text("prior")
    def shrink(run, path, day):
        assert path != output and day.isoformat() == s['day']
        return path
    def validate(run, path, absent):
        assert absent == [] and path != output
        if problem == "mutate":
            path.write_text("{}")
        return {"ok": problem != "snapshot"}
    api = SimpleNamespace(archive_dashboard_key=lambda _: "" if problem == "folder" else "2026-12-20|Example",
                          ANALYSIS_PENDING="pending", DATA_CONTRACT=live,
                          check_data_contract=lambda run, folders: ["failed"] if problem=="contract" else [],
                          shrink_to_fit=shrink, MAX_UPLOAD_SNAPSHOT_MIB=25, validate_snapshot=validate)
    if problem == "ok":
        cand = validated_candidate(api,None,tmp_path,live,output,**s)
        assert json.loads(output.read_bytes()) == cand
        assert cand["meetings"][0]["first_start"] == s['after']['races']['1']
    else:
        with pytest.raises((ValueError,FileExistsError)):
            validated_candidate(api,None,tmp_path,live,output,**s)
        assert output.read_text() == "prior" if problem == "collision" else not output.exists()
    assert not list(tmp_path.glob('.checking-*')) and live.read_bytes() == original
