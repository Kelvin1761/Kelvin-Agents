"""Use synthetic sealed races only, with no result files and no network."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE.parents[3] / "scripts"))
import au_sectional_audit as audit  # noqa: E402
from shared_wong_choi.immutable_snapshot import create_immutable_snapshot  # noqa: E402

REGISTERED = audit._registered
DAY = "2026-12-19"
START = datetime(2026, 12, 19, 4, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def isolated_registry(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "test-control"))
    monkeypatch.setattr(audit, "_registered", lambda *args: None)


def _logic(status="ok", moved=False):
    return {
        "race_analysis": {"race_number": 1, "date": DAY, "venue": "Test"},
        "horses": {str(i): {"horse_name": name, "horse_number": i, "python_auto": {
            "score_pre_lpos": float(10 - i), "ability_score": float(10 - i + (2 if moved and i == 2 else 0)),
            "lpos_status": status, "lpos_avg4": 0.0 if status == "ok" else None}}
            for i, name in enumerate(("One", "Two"), 1)}
    }


def _write(root, *, decision=-300, start=0, status="ok", bad=None, moved=False, zone="Australia/Sydney"):
    folder = root / f"{DAY} Test Race 1-1"
    folder.mkdir(parents=True, exist_ok=True)
    when = START + timedelta(seconds=decision)
    table = {"tz_basis": {"timezone": zone}, "decision_at": when.isoformat(), "races": {"1": (START + timedelta(seconds=start)).isoformat()}}
    logic = _logic(status, moved)
    if bad:
        bad(logic)
    (folder / "Race_1_Logic.json").write_text(json.dumps(logic))
    snapshot = create_immutable_snapshot(
        folder, domain="au", event_id=folder.name, patterns=["Race_1_Logic.json"], recommendations=[],
        at=when, additional_files={"Race_Start_Times.sealed.json": json.dumps(table).encode(),
                                   "Race_Snapshot_Scope.json": b'{"scope":"per_race","race":1}'})
    manifest = snapshot / "manifest.json"
    doc = json.loads(manifest.read_text())
    doc["sealed_completed_at"] = (when + timedelta(seconds=2)).isoformat()
    manifest.write_text(json.dumps(doc))
    return folder, snapshot


def test_earlier_cutoff_wins_and_live_results_are_ignored(tmp_path):
    folder, _ = _write(tmp_path, status="no_prerace_page")
    _write(tmp_path, decision=10, start=400)
    (folder / "Race_1_Logic.json").write_text("invalid")
    r = audit.audit_day(tmp_path, DAY, expected_venues=["Test", "Lost"])
    assert r["missing_meetings"] == 1 and r["verified"]["no_prerace_page"] == 2
    assert r["verified"]["unavailable_races"] == 1


def test_unconfirmed_clock_and_tampered_latest_cannot_be_backfilled(tmp_path):
    _, first = _write(tmp_path)
    m = first / "manifest.json"
    manifest = json.loads(m.read_text())
    manifest.pop("sealed_completed_at")
    m.write_text(json.dumps(manifest))
    legacy = audit.audit_day(tmp_path, DAY)
    assert legacy["verified"] == {} and legacy["creation_only"]["ok"] == 2
    _, latest = _write(tmp_path, decision=-30, status="no_history")
    (latest / "Race_1_Logic.json").write_text("{}")
    report = audit.audit_day(tmp_path, DAY)
    assert report["invalid_logic"] == 1 and not report["verified"] and not report["creation_only"]


@pytest.mark.parametrize("change", [
    lambda d: d["horses"]["1"].update(horse_number=2),
    lambda d: d["horses"]["2"].update(horse_name="ONE"),
    lambda d: d["horses"]["1"]["python_auto"].update(lpos_avg4=None),
    lambda d: d["horses"]["1"]["python_auto"].update(lpos_avg4=float("nan")),
    lambda d: d["race_analysis"].update(venue="Elsewhere"),
])
def test_invalid_entries_never_count_as_zero_coverage(tmp_path, change):
    _write(tmp_path, bad=change)
    r = audit.audit_day(tmp_path, DAY)
    assert r["invalid_logic"] == 1 and r["verified"] == {}


def test_crossing_start_duplicate_and_excluded_meetings(tmp_path, monkeypatch):
    _write(tmp_path, decision=-1)
    assert audit.audit_day(tmp_path, DAY)["no_pre_start"] == 1
    _write(tmp_path / "Archive")
    report = audit.audit_day(tmp_path, DAY)
    assert report["duplicate_or_linked_meeting"] == 1 and report["verified"] == {}
    monkeypatch.setattr(audit, "is_excluded", lambda *a: True)
    report = audit.audit_day(tmp_path, DAY)
    assert report["excluded"] == 1 and report["verified"] == {}


def test_no_data_score_changes_are_an_error_not_an_improvement(tmp_path):
    _write(tmp_path, status="no_history", moved=True)
    report = audit.audit_day(tmp_path, DAY)["verified"]
    assert report["missing_moved"] == 1 and report["leader_changed"] == 1
    assert report["unavailable_races"] == 0


def test_distinguish_healthy_no_history_unavailable_and_missing_score_in_sydney(tmp_path, monkeypatch):
    import data_health_daily as daily
    monkeypatch.setattr(daily, "au_expected", lambda now, runs: {"meetings": [(DAY, "Test")], "known": True})
    # UTC still the 19th. Sydney just passed midnight.
    now = datetime(2026, 12, 19, 13, 10, tzinfo=timezone.utc).timestamp()
    def check():
        return daily.au_sectional_check(now, root=tmp_path)
    assert check()["status"] == "error"
    _write(tmp_path, status="no_history")
    assert check()["status"] == "ok" and check()["runtime"]["no_history"] == 2
    _write(tmp_path, status="no_prerace_page", decision=-200)
    assert check()["status"] == "warn" and check()["runtime"]["pages"] == 1
    _write(tmp_path, status="no_history", decision=-100, moved=True)
    assert check()["status"] == "error" and check()["runtime"]["moved"] == 1



def test_current_correction_cannot_extend_cutoff_or_requalify_late_seal(tmp_path):
    folder, _ = _write(tmp_path, decision=-120)
    timetable = folder / "Race_Start_Times.json"
    timetable.write_text(json.dumps({"venue": "Test", "races": {"1": START.timestamp() - 150}}))
    assert audit.audit_day(tmp_path, DAY)["no_pre_start"] == 1
    _write(tmp_path, decision=20, status="no_history")
    timetable.write_text(json.dumps({"venue": "Test", "races": {"1": START.timestamp() + 300}}))
    assert audit.audit_day(tmp_path, DAY)["verified"]["ok"] == 2


def test_unregistered_completion_clock_is_not_accepted(tmp_path, monkeypatch):
    _, snapshot = _write(tmp_path)
    monkeypatch.setattr(audit, "_registered", REGISTERED)
    report = audit.audit_day(tmp_path, DAY)
    assert not report["verified"] and report["unverified_meeting"] == 1
    # Bind the receipt to this exact manifest, then alter just its end clock.
    import hashlib
    path = snapshot / "manifest.json"
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    record_id = f"wc:au:prediction:{digest[:24]}"
    body = json.loads(raw)
    record = {"record_id": record_id, "domain": "au", "kind": "prediction",
              "body": {"event_id": body["event_id"], "source_cutoff_at": body["created_at"],
                       "snapshot_manifest_sha256": digest},
              "artifacts": [{"path": str(path), "sha256": digest}]}
    monkeypatch.setattr(audit.EvidenceStore, "load", lambda self, key: record)
    assert audit.audit_day(tmp_path, DAY)["verified"]["ok"] == 2
    body["sealed_completed_at"] = (START - timedelta(seconds=3)).isoformat()
    path.write_text(json.dumps(body))
    assert audit.audit_day(tmp_path, DAY)["verified"] == {}


def test_western_australia_local_date_takes_priority(tmp_path, monkeypatch):
    local = datetime(2026, 12, 19, 14, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(sys.modules[__name__], "START", local)
    _write(tmp_path, zone="Australia/Perth")
    assert audit.audit_day(tmp_path, DAY)["verified"]["races"] == 1


def test_missing_zone_cannot_default_to_sydney(tmp_path):
    _write(tmp_path, zone=None)
    report = audit.audit_day(tmp_path, DAY)
    assert report["unknown_zone"] == 1 and not report["verified"]


def test_blank_live_cutoff_skips_only_affected_race(tmp_path):
    folder, _ = _write(tmp_path)
    (folder / "Race_Start_Times.json").write_text(json.dumps({"venue": "Test", "races": {"1": " "}}))
    report = audit.audit_day(tmp_path, DAY)
    assert report["blank_live_jump"] == 1 and not report["verified"]
    assert not report.get("unverified_meeting")


def test_excluded_meeting_cannot_shadow_valid_same_venue(tmp_path, monkeypatch):
    _write(tmp_path)
    extra = tmp_path / f"{DAY} Test Race 1-2"
    extra.mkdir()
    monkeypatch.setattr(audit, "is_excluded", lambda domain, key: key == extra.name)
    report = audit.audit_day(tmp_path, DAY)
    assert report["excluded"] == 1 and report["verified"]["races"] == 1


def test_missing_per_race_receipt_quarantines_only_its_own_race(tmp_path, monkeypatch):
    import hashlib

    meeting = tmp_path / f"{DAY} Test Race 1-2"
    meeting.mkdir()
    receipts = {}
    for no, delta, register in [(1, -360, True), (1, -300, False), (2, -240, True)]:
        when = START + timedelta(seconds=delta)
        clock = {"tz_basis": {"timezone": "Australia/Sydney"}, "decision_at": when.isoformat(),
                 "races": {str(no): START.isoformat()}}
        logic = _logic()
        logic["race_analysis"]["race_number"] = no
        name = f"Race_{no}_Logic.json"
        (meeting / name).write_text(json.dumps(logic))
        path = create_immutable_snapshot(
            meeting, domain="au", event_id=meeting.name, patterns=[name], recommendations=[],
            at=when, additional_files={"Race_Start_Times.sealed.json": json.dumps(clock).encode(),
                                       "Race_Snapshot_Scope.json": json.dumps({"scope": "per_race", "race": no}).encode()})
        manifest = path / "manifest.json"
        doc = json.loads(manifest.read_text())
        doc["sealed_completed_at"] = (when + timedelta(seconds=2)).isoformat()
        manifest.write_text(json.dumps(doc))
        if register:
            digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
            rid = f"wc:au:prediction:{digest[:24]}"
            receipts[rid] = {"record_id": rid, "domain": "au", "kind": "prediction",
                             "body": {"event_id": meeting.name, "source_cutoff_at": doc["created_at"],
                                      "snapshot_manifest_sha256": digest},
                             "artifacts": [{"path": str(manifest), "sha256": digest}]}

    def load(self, rid):
        if rid not in receipts:
            raise FileNotFoundError(rid)
        return receipts[rid]

    monkeypatch.setattr(audit, "_registered", REGISTERED)
    monkeypatch.setattr(audit.EvidenceStore, "load", load)
    races, issues = audit.collect(tmp_path, DAY)
    assert [r["race"] for r in races] == [2]
    assert issues["unregistered_snapshots"] == issues["unregistered_races"] == 1
    assert not issues.get("unverified_meeting")
    # A missing ledger file during a disk read is not an unregistered ID.
    def broken(self, rid):
        raise FileNotFoundError("/unmounted/record.json")
    monkeypatch.setattr(audit.EvidenceStore, "load", broken)
    assert audit.audit_day(tmp_path, DAY)["unverified_meeting"] == 1
