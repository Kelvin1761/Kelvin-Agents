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
