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


def test_input_error_counts_in_sealed_coverage_separately_from_missing_pages(tmp_path):
    _write(tmp_path, status="input_error")
    stats = audit.audit_day(tmp_path, DAY)["verified"]
    assert stats["input_error"] == stats["horses"] == 2
    assert stats["unavailable_races"] == stats["missing_moved"] == 0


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
    # A score status cannot by itself authenticate the source or capture time.
    report = check()
    assert report["status"] == "warn" and report["runtime"]["unverified_segments"] == 1
    import au_lpos_timing_audit as timing
    from collections import Counter
    monkeypatch.setattr(timing, "segment_coverage", lambda *a, **kw: Counter(verified_races=1, verified_runners=2))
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


@pytest.mark.parametrize("cause", ["race_missing_page", "race_unknown", "race_after_jump",
                                    "race_after_seal_start", "race_roster_unverified"])
def test_one_reason_each_for_sealed_source_checks(cause):
    data = {"verified_races": 2, cause: 1, "missing_sealed_race": 3, "runner_first": 0}
    assert audit.source_problems(data, 3) == {cause: 1}
    assert "1 場" in audit.source_summary({cause: 1})
    assert audit.source_problems({"verified_races": 2, "missing_sealed_race": 3,
                                  "first_candidate": 0, "runner_first": 0}, 2) == {}


@pytest.mark.parametrize("summary", [{}, None, {"verified_races": True}, {"verified_races": 3},
                                     {"verified_races": 2, "race_unknown": 1},
                                     {"verified_races": 1, "race_unknown": -2}, {"unavailable": 1}])
def test_gaps_never_reported_as_verified(summary):
    assert audit.source_problems(summary, 2) == {"unchecked": 2}


def test_current_source_does_not_demand_later_races_or_lookahead(monkeypatch, tmp_path):
    import au_mobile_sectionals as mobile
    import au_lpos_timing_audit as timing
    from types import SimpleNamespace
    seen = []
    def row(t,n):
        return dict(date=DAY,venue="Test",race=n,seal=SimpleNamespace(completed=t),scoped=True,
                    rows=[{"n": 1, "status":"no_prerace_page", "base": 9, "cand":9}])
    inputs = [row(None,1),row(START,2),row(START+timedelta(seconds=10),3)]
    monkeypatch.setattr(audit,"collect",lambda root,day:(inputs,{"expected":4}))
    monkeypatch.setattr(mobile,"load_prerace",
                        lambda day,*,before,root: seen.append((day,before,root)) or [])
    def count(races,pages,*,expected):
        assert not pages and [r["race"] for r in races]==[2] and expected==[(DAY,"Test",2)]
        return {"race_missing_page":1,"verified_races":0}
    monkeypatch.setattr(timing,"segment_coverage",count)
    pending = audit.current_sources(tmp_path,DAY,START)
    assert pending["sealed"] == pending["input_error"] == 0 and not seen
    now = START+timedelta(seconds=5)
    result = audit.current_sources(tmp_path,DAY,now)
    assert pending.keys() == result.keys()
    assert seen == [(DAY,now,tmp_path)]
    assert result["problems"] == {"race_missing_page":1} and result["expected"] == 4
    assert result["unused"] == 1 and not result["mismatch"]
    with pytest.raises(ValueError):
        audit.current_sources(tmp_path,DAY,START+timedelta(days=1))


def test_partial_missing_is_separate_from_entirely_unused_pages():
    def race(*statuses):
        return {"scoped": True, "rows": [dict(status=s, n=i, base=1, cand=1)
                                        for i, s in enumerate(statuses, 1)]}
    result = audit.coverage([
        race("no_prerace_page", "no_prerace_page"),
        race("ok", "no_prerace_page", "no_prerace_page"),
        race("identity_mismatch", "no_prerace_page"),
        race("no_history", "ok")])
    assert result["partial_races"] == 2 and result["partial_missing_horses"] == 3
    assert result["unavailable_races"] == 1 and result["no_prerace_page"] == 5
    assert audit.partial_summary(result) == "2 場有部分馬匹欠分段頁，共 3 匹"
    assert audit.partial_summary(audit.coverage([race("no_prerace_page")])) == ""


def test_sealed_daily_partial_page_or_invalid_split_warns(tmp_path, monkeypatch):
    from collections import Counter
    import data_health_daily as daily
    monkeypatch.setattr(daily, "au_expected", lambda *a: {"meetings": [(DAY, "Test")], "known": True})
    now = datetime(2026, 12, 19, 13, 10, tzinfo=timezone.utc).timestamp()
    verified = Counter(races=1, horses=3, ok=3)
    segments = Counter(verified_races=1, verified_runners=3)
    monkeypatch.setattr(audit, "audit_day", lambda *a, **kw: dict(
        expected=1, verified=verified, segments=segments, creation_only={}))
    def check():
        return daily.au_sectional_check(now, root=tmp_path)
    assert check()["status"] == "ok"
    verified["input_error"], verified["ok"] = 3, 0
    report = check()
    assert report["status"] == "warn" and "3 匹分段輸入讀取失敗" in report["error"]
    assert report["runtime"]["input_error"] == 3 and report["runtime"]["pages"] == 0
    verified["input_error"], verified["ok"] = 0, 3
    segments["placeholder_unverified"] = 1
    assert check()["status"] == "warn" and "未能核實有冇影響" in check()["error"]
    segments["placeholder_unverified"] = 0
    segments["placeholder_impact"] = 1
    assert check()["status"] == "error" and check()["runtime"]["placeholder_impact"] == 1
    segments["placeholder_impact"] = 0
    segments["cell_placeholder"] = 24
    assert check()["status"] == "ok" and "24 格" in check()["error"]
    segments["cell_invalid"] = 2
    assert check()["status"] == "warn" and "異常分段 2 格" in check()["error"]
    segments["cell_invalid"] = 0
    verified.update(partial_races=1, no_prerace_page=1, partial_missing_horses=1)
    verified["ok"] = 2
    report = check()
    assert report["status"] == "warn" and "1 場有部分馬匹欠分段頁，共 1 匹" in report["error"]
    assert report["runtime"]["pages"] == 0 and report["runtime"]["partial_missing_horses"] == 1
    assert "全場未用" not in report["error"]


def test_ambiguous_alias_is_counted_without_poisoning_an_unrelated_inventory(tmp_path):
    _write(tmp_path)
    for label in ("Other", "O-THER"):
        (tmp_path / f"{DAY} {label} Race 1-2").mkdir()
    inventory = []
    races, info = audit.collect(tmp_path, DAY, inventory=inventory)
    assert info["duplicate_or_linked_meeting"] == 2 and info["expected"] == 5
    assert len(races) == 1 and inventory == [(DAY, "Test", 1)]


@pytest.mark.parametrize("bad", [None, {True}, {0}, {2}, "broken"])
def test_invalid_cancellation_never_reduces_inventory(tmp_path, monkeypatch, bad):
    _write(tmp_path)
    monkeypatch.syspath_prepend(str(HERE.parents[2] / "shared_racing/scripts"))
    import au_timetable_evidence as times
    def invalid(*_):
        if bad == "broken":
            raise OSError
        return bad
    monkeypatch.setattr(times, "confirmed_abandoned", invalid)
    races, info = audit.collect(tmp_path, DAY, after_day=START + timedelta(days=1))
    assert info["expected"] == 1 and info["unverified_cancellation"] == 1 and len(races) == 1
