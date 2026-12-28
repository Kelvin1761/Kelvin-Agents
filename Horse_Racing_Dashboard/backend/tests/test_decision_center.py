"""Public daily checks must preserve useful counts without publishing the private diagnosis."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "Horse_Racing_Dashboard/backend"))
sys.path.insert(0, str(ROOT / ".agents/skills/shared_wong_choi"))

import daily_data_health as health
from services import decision_center as center

NOW = datetime(2026, 12, 19, 8, tzinfo=timezone.utc)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def test_health_slot_is_typed_and_private(tmp_path):
    report = {"date": "2026-12-19", "generated_at": "2026-12-19T06:00:00+00:00",
              "sources": [{"domain": "nba", "source": "schedule", "status": "ok"}],
              "runtime_checks": [
                  {"domain": "nba", "status": "warn", "error": "secret note",
                   "runtime": {"code": "locked", "slot": "19:00", "samples": 14, "locked": 13}},
                  {"domain": "nba", "status": "error", "error": "/Users/private",
                   "runtime": {"code": "secret note", "slot": "fake", "issues": -1}},
              ]}
    write(tmp_path / "data_health/latest.json", report)
    out = center._health(tmp_path, health, NOW)
    checks = [c for c in out["domains"]["nba"]["checks"] if c["id"] == "runtime"]
    assert out["domains"]["nba"]["status"] == "failed"
    assert (checks[0]["slot"], checks[0]["locked"], checks[0]["count"]) == ("19:00", 13, 14)
    assert "slot" not in checks[1] and "code" not in checks[1] and "issues" not in checks[1]
    assert not any(s in json.dumps(out) for s in ("secret note", "/Users", "fake"))
    report["date"] = "2026-12-18"
    write(tmp_path / "data_health/latest.json", report)
    out = center._health(tmp_path, health, NOW)
    assert not any(c["id"] == "runtime" for c in out["domains"]["nba"]["checks"])


def test_existing_report_with_unsettled_featured_is_not_green(tmp_path):
    write(tmp_path / "reviews/nba/2026-12-18.json", {
        "domain": "nba", "date": "2026-12-18", "generated_at": "2026-12-18T12:00:00+00:00",
        "summary": {"legs": 330}, "reconciliation": {"ok": True, "featured_unsettled": 1}})
    actual = center._health(tmp_path, health, NOW)
    checks = actual["domains"]["nba"]["checks"]
    assert [r["status"] for r in checks if r["id"] == "review"] == ["warning"]


def test_unknown_state_and_private_research_title():
    assert center._public_title("follow /Users/private/project") == "研究建議"
    assert center._public_title("private key token") == "研究建議"
    assert center._public_title("落雨  對表現嘅影響") == "落雨 對表現嘅影響"



def test_sealed_races_and_unavailable_count_are_exported_without_free_text(tmp_path):
    report = {"date": "2026-12-19", "generated_at": "2026-12-19T06:00:00+00:00",
              "sources": [{"domain": "au", "source": "sample", "status": "ok"}],
              "runtime_checks": [{"domain": "au", "status": "warn", "error": "private note",
                                  "runtime": {"code": "sectional", "samples": 9, "sealed": 8,
                                              "pages": 1, "moved": -2, "mismatched": 2}}]}
    write(tmp_path / "data_health/latest.json", report)
    out = center._health(tmp_path, health, NOW)
    row = next(c for c in out["domains"]["au"]["checks"] if c["id"] == "runtime")
    assert (row["code"], row["count"], row["sealed"], row["pages"]) == ("sectional", 9, 8, 1)
    assert row["mismatched"] == 2 and "moved" not in row and "private note" not in json.dumps(out)


def test_review_and_place_counts_reach_au_summary_without_private_fields(tmp_path):
    report = {"date": "2026-12-19", "generated_at": "2026-12-19T06:00:00+00:00",
              "sources": [{"domain": "au", "source": "results", "status": "ok"}],
              "runtime_checks": [
                  {"domain": "au", "status": "warn", "error": "/Users/private",
                   "runtime": {"code": "au_results", "samples": 8, "pending_priced": 2, "podiums": 7,
                               "pending": 4, "irregular": 1}},
                  {"domain": "au", "status": "warn", "error": "/Users/private",
                   "runtime": {"code": "au_benter", "matched": 6, "samples": 10, "pending": 3,
                               "void": 1, "unpaired": 2, "field": ["private"]}},
                  {"domain": "au", "status": "error", "runtime": {"code": "au_review", "samples": 8}},
                  {"domain": "au", "status": "error",
                   "runtime": {"code": "au_benter_error", "matched": True, "pending": "/Users/private"}},
              ]}
    write(tmp_path / "data_health/latest.json", report)
    out = center._health(tmp_path, health, NOW)
    rows = {r["code"]: r for r in out["domains"]["au"]["checks"] if r["id"] == "runtime"}
    assert rows["au_results"]["pending_priced"] == 2 and rows["au_results"]["podiums"] == 7
    assert rows["au_benter"]["count"] == 10 and rows["au_benter"]["matched"] == 6
    assert rows["au_benter"]["pending"] == 3 and rows["au_benter"]["unpaired"] == 2
    assert rows["au_review"]["count"] == 8 and rows["au_review"]["status"] == "failed"
    assert "matched" not in rows["au_benter_error"]
    assert "private" not in json.dumps(out)


def test_ai_review_status_is_specific_and_does_not_publish_private_text(tmp_path):
    report = {"date": "2026-12-19", "generated_at": "2026-12-19T06:00:00+00:00",
              "sources": [{"domain": "nba", "source": "schedule", "status": "ok"}],
              "runtime_checks": [{"domain": "nba", "status": "warn", "error": "private message",
                                  "runtime": {"code": "ai_missing", "narrative": "private text"}}]}
    write(tmp_path / "data_health/latest.json", report)
    out = center._health(tmp_path, health, NOW)
    rows = [c for c in out["domains"]["nba"]["checks"] if c["id"] == "runtime"]
    assert len(rows) == 1 and rows[0]["code"] == "ai_missing"
    assert "private" not in str(out)


def test_research_missing_queue_is_not_an_empty_vote(tmp_path):
    write(tmp_path / "learning/research_loop.json", {"research_only": True, "approval_check": "ok",
        "as_of": NOW.isoformat(), "dev_screen": {"status": "missing_queue", "evaluated": 0}})
    item = center._research(tmp_path, NOW)
    assert item["status"] == "missing_queue" and item["evaluated"] == 0


def test_source_notes_exclude_unchecked_fields_and_cannot_clear_warnings(tmp_path):
    te = dict(code="redirect_detected", run_day="2026-12-18", review_day="2026-12-17",
              url="https://private.example/", parsed_rows=True, parse_skipped=2)
    au = dict(day="2026-12-19", diagnostic_only=True, races_expected=10,
              before_cutoff=False, race_states=dict(verified_fresh=4, verified_stale=1, secret=5))
    report = dict(date="2026-12-19", generated_at="2026-12-19T06:00:00+00:00",
                  sources=[dict(domain="tennis", status="warn", source="feed")],
                  source_observations=dict(tennis_history=te, fixed_q=au))
    write(tmp_path / "data_health/latest.json", report)
    data = center._health(tmp_path, health, NOW)
    obs = data["domains"]["tennis"]["observation"]
    assert obs == dict(code="redirect_detected", run_day="2026-12-18", review_day="2026-12-17", parse_skipped=2)
    assert data["domains"]["tennis"]["status"] in ("warning", "failed")
    assert data["domains"]["au"]["observation"]["race_states"]["other"] == 5
    assert "secret" not in json.dumps(data) and "private.example" not in json.dumps(data)
    # Even a fresh pre-rendered health file is sanitized again.
    raw = health.build_report(tmp_path, now=NOW)
    raw["domains"]["tennis"]["observation"].update(code="private", token="not-for-output", parsed_rows=-1)
    raw["domains"]["au"]["observation"]["races_expected"] = 1
    write(tmp_path / "learning/daily_data_health.json", raw)
    latest = center._health(tmp_path, health, NOW)
    assert latest["source"] == "daily"
    assert latest["domains"]["tennis"]["observation"]["code"] == "check_unavailable"
    assert "not-for-output" not in json.dumps(latest)
    assert "observation" not in latest["domains"]["au"]


def test_source_notes_ignore_wrong_run_day_and_stale_health(tmp_path):
    te = dict(code="history_store_completed_nonempty", run_day="2026-12-19", review_day="2026-12-17", parsed_rows=5)
    doc = dict(date="2026-12-19",generated_at="2026-12-19T06:00:00+00:00",
               source_observations=dict(tennis_history=te))
    for day in ("2026-12-19","2026-12-18"):
        doc["date"] = day
        write(tmp_path / "data_health/latest.json", doc)
        assert "observation" not in center._health(tmp_path, health, NOW)["domains"]["tennis"]


def test_research_board_counts_drafts_without_calling_them_evaluations(tmp_path):
    rows = {domain: dict(total=0, statuses={}, duplicate_rows=0, recorded_underpowered=0,
                         fingerprint_comparable=0, fingerprint_unavailable=0)
            for domain in ("au", "hkjc", "nba", "tennis")}
    counts = {"blocked_full_dev_unverified": 2}
    rows["au"].update(total=2, statuses=counts, fingerprint_unavailable=2)
    stage = dict(research_only=True, status="blocked_no_verified_full_dev", worklist=rows,
                 counts=counts, evaluated=0, title="private-draft")
    report = dict(research_only=True, approval_check="ok", as_of=NOW.isoformat(), dev_screen=stage)
    target = tmp_path / "learning/research_loop.json"
    write(target, report)
    result = center._research(tmp_path, NOW)
    assert result["status"] == "blocked" and result["intake"]["drafts"] == 2
    assert result["intake"]["domains"]["au"]["evidence"] == 2
    assert result["intake"]["evaluated"] == 0 and "private-draft" not in json.dumps(result)
    rows["au"]["total"] = 3
    write(target, report)
    assert center._research(tmp_path, NOW)["status"] == "error"


def test_outdated_research_counts_are_hidden_even_when_loop_has_old_numbers(tmp_path):
    from datetime import timedelta
    base = tmp_path / "learning"
    report = {"research_only": True, "approval_check": "ok", "as_of": NOW.isoformat(),
              "leads": [1], "approved_research": [1], "dev_screen": {
                  "status": "blocked_no_verified_full_dev", "evaluated": 0,
                  "counts": {"blocked_no_dev_adapter": 1, "blocked_full_dev_unverified": 1}}}
    write(base / "research_loop.json", report)
    assert center._research(tmp_path, NOW)["leads"] == 1
    for change, work, status in [
            ({"as_of": (NOW - timedelta(hours=37)).isoformat()}, None, "stale"),
            ({"as_of": (NOW + timedelta(hours=1)).isoformat()}, None, "stale"),
            ({"approval_check": "bad"}, None, "error"), ({}, {"status": "error"}, "error"),
            ({}, {"status": "invalid"}, "unknown"),
            ({}, {"status": "running", "started_at": NOW.isoformat()}, "running"),
            ({}, {"status": "ok", "completed_at": (NOW + timedelta(minutes=1)).isoformat()}, "unknown"),
            ({}, {}, "unknown")]:
        write(base / "research_loop.json", {**report, **change})
        if work is not None:
            write(base / "research_update_status.json", work)
        item = center._research(tmp_path, NOW)
        assert item["status"] == status
        assert "intake" not in item
        assert all(item[name] is None for name in
                   ("leads", "approved", "evaluated", "missing_adapter", "missing_evidence"))


def test_live_windows_are_typed_counts_only(tmp_path):
    write(tmp_path / "data_health/latest.json", {
        "date": "2026-12-19", "generated_at": "2026-12-19T06:00:00+00:00",
        "sources": [{"domain": "hkjc", "source": "fixture", "status": "ok"}],
        "runtime_checks": [
            {"domain": "hkjc", "status": "warn", "error": "private note",
             "runtime": {"code": "hk_live", "samples": 11, "matched": 10, "races": [2, 2, None, True, 23],
                         "ordinary_missing": ["private note"], "unverified_reason": "missing_readiness"}},
            {"domain": "hkjc", "status": "error",
             "runtime": {"code": "hk_live_unreadable", "races": [1]}}]})
    out = center._health(tmp_path, health, NOW)
    first, second = [c for c in out["domains"]["hkjc"]["checks"] if c["id"] == "runtime"]
    assert (first["code"], first["count"], first["matched"], first["races"]) == ("hk_live", 11, 10, [2])
    assert first["unverified_reason"] == "missing_readiness"
    assert second["code"] == "hk_live_unreadable" and "races" not in second
    assert "private note" not in json.dumps(out)


def test_sectional_aggregate_excludes_raw_segments(tmp_path):
    write(tmp_path / "data_health/latest.json", {
        "date":"2026-12-19", "generated_at":"2026-12-19T06:00:00+00:00",
        "sources":[{"domain":"au","source":"fixture","status":"ok"}],
        "runtime_checks":[{"domain":"au","status":"warn","error":"private note",
                           "runtime":{"code":"sectional","samples":9,"sealed":8,"pages":1,
                                      "unverified_segments":3,"invalid_cells":29,"horses":80,
                                      "placeholder_impact":1,"placeholder_unverified":False,
                                      "partial_races":2,"partial_missing_horses":3,"input_error":4,
                                      "segments":{"name":"private note"}}}]})
    out = center._health(tmp_path,health,NOW)
    row, = [r for r in out["domains"]["au"]["checks"] if r["id"] == "runtime"]
    assert row["unverified_segments"] == 3 and row["pages"] == 1
    assert row["horses"] == 80 and row["placeholder_impact"] == 1 and row["invalid_cells"] == 29
    assert row["input_error"] == 4
    assert row["partial_races"] == 2 and row["partial_missing_horses"] == 3
    assert "placeholder_unverified" not in row
    assert "private note" not in json.dumps(out)


def test_kelvin_projection_is_whitelisted_and_survives_bad_file(tmp_path):
    import kelvin_decisions as decisions
    item = dict(kind='other', domain='system', title='決定', what='做乜', gain='未知', risk='未知', recommend='wait', if_yes='可撤回')
    decisions.propose(tmp_path, item)
    (tmp_path / 'decisions/D2.json').write_text('{')
    out = center._kelvin(tmp_path, decisions)
    assert out['status'] == 'error' and out['errors'] == 1
    assert out['pending'][0]['title'] == '決定'
    assert 'actor' not in out['pending'][0] and 'created_at' not in out['pending'][0]


def test_missing_required_schedule_reaches_dashboard(tmp_path):
    write(tmp_path / 'data_health/latest.json', {'date': '2026-12-19', 'generated_at': '2026-12-19T00:00:00+00:00',
        'sources': [{'domain': 'nba', 'source': 'schedule', 'status': 'ok'}], 'stale_jobs': [],
        'required_schedules': {'labels': ['nba'], 'missing': ['nba'], 'invalid': []},
        'summary': {'check_errors': [], 'missing_schedules': 1, 'ok': False}})
    out = center._health(tmp_path, health, NOW)
    assert out['system'] == 'warning' and out['errors'] == 1
