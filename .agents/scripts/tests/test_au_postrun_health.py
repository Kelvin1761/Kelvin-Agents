import json
from datetime import datetime
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_postrun_health as health  # noqa: E402


NOW = datetime.fromisoformat("2027-01-01T07:45:00+11:00").timestamp()
DAY = "2026-12-31"
MEETING = DAY + " Demo Race 1-1"
SCOPE = {"runtime": {"date": DAY, "samples": 1}}


def _emit(root, suffix, items):
    path = root / f"AU_Benter_Stage2{suffix}.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in items), encoding="utf-8")
    return path


def _setup(root):
    folder = root / "reviews" / "au"
    folder.mkdir(parents=True)
    review = {"platform": "au", "date": DAY, "summary": {"races": 1},
              "generated_at": "2026-12-31T23:02:22+11:00",
              "reconciliation": {"ok": True, "missing_races": 0, "unjoined_horses": 0,
                                 "meetings": [{"meeting": MEETING, "results_races": 1,
                                               "prob_races": 1, "detail_races": 1}]}}
    (folder / f"{DAY}.json").write_text(json.dumps(review))
    (folder / f"{DAY}.md").write_text(f"# AU 自動覆盤 {DAY}\n\n核數通過\n")
    ok = {"written": 1, "candidates": 1, "skipped": 0, "skip_reasons": {}}
    skip = {"written": 0, "candidates": 1, "skipped": 1, "skip_reasons": {"no_probability": 1}}
    receipt = {"day": DAY, "status": "ok", "arms": {a: ok if a == "sb_place_early" else skip
                                                   for a in health._ARMS}}
    _emit(root, "_Status", [receipt])
    key = {"day": DAY, "meeting": MEETING, "race": 1}
    place = dict(key, arm="sb_place_early", k=2)
    p = {**place, "field": {"1": "A", "2": "B", "3": "C"}}
    _emit(root, "", [p])
    results = [dict(key, status="matched"), dict(place, status="matched", placed=["A", "B"])]
    _emit(root, "_Results", results)
    return review, receipt, p, results


def _run(root):
    return health.check(root, root, NOW, SCOPE)


def test_cross_year_respects_no_fixture_or_in_flight_and_read_only(tmp_path):
    assert health.check(tmp_path, tmp_path, NOW - 1, SCOPE) == []
    assert health.check(tmp_path, tmp_path, NOW, {}) == []
    assert health.check(tmp_path, tmp_path, NOW, {"runtime": {"date": DAY, "samples": 0}}) == []
    assert not list(tmp_path.iterdir())
    assert [r["status"] for r in _run(tmp_path)] == ["error", "error"]
    _setup(tmp_path)
    before = {f: f.read_bytes() for f in tmp_path.rglob("*") if f.is_file()}
    assert [r["status"] for r in _run(tmp_path)] == ["ok", "ok"]
    assert before == {f: f.read_bytes() for f in tmp_path.rglob("*") if f.is_file()}


@pytest.mark.parametrize("change", ["date", "future", "missing", "md", "bad_md", "count", "join", "pair", "duplicate"])
def test_corrupt_or_wrong_day_report_does_not_hide_benter(tmp_path, change):
    report, _, _, _ = _setup(tmp_path)
    folder = tmp_path / "reviews/au"
    if change == "date":
        report["date"] = "2026-12-30"
    elif change == "future":
        report["generated_at"] = "2027-01-01T07:45:01+11:00"
    elif change == "missing":
        report["reconciliation"]["missing_races"] = 1
    elif change == "md":
        (folder / f"{DAY}.md").unlink()
    elif change == "bad_md":
        (folder / f"{DAY}.md").write_text("# Not the right day")
    elif change == "count":
        report["summary"]["races"] = True
    elif change == "join":
        report["reconciliation"]["meetings"][0]["detail_races"] = 0
    elif change == "pair":
        report["pair_autopsy"] = {"error": "/private/path"}
    else:
        report["reconciliation"]["meetings"] *= 2
    (folder / f"{DAY}.json").write_text(json.dumps(report))
    rows = _run(tmp_path)
    assert [r["status"] for r in rows] == ["error", "ok"]
    assert "/private/path" not in str(rows)


@pytest.mark.parametrize("mode", ["settle_error", "missing", "void", "unmatched", "matched"])
def test_places_account_for_void_pending_and_bad_base_separately(tmp_path, mode):
    _, _, _, rows = _setup(tmp_path)
    if mode == "missing":
        rows.pop()
    elif mode == "unmatched":
        rows[0]["status"] = mode
    elif mode != "matched":
        rows[1].pop("placed")
        rows[1]["status"] = mode
    _emit(tmp_path, "_Results", rows)
    _, row = _run(tmp_path)
    stats = row["runtime"]
    assert row["status"] == ("ok" if mode in ("void", "matched") else "warn")
    assert stats["pending"] == int(mode in ("settle_error", "missing"))
    assert stats["settle_errors"] == int(mode == "settle_error")
    assert stats["missing_place"] == int(mode == "missing")
    assert stats["pending"] == stats["settle_errors"] + stats["missing_place"]
    assert stats["unpaired"] == int(mode == "unmatched")
    assert stats["void"] == int(mode == "void")
    assert stats["matched"] + stats["pending"] + stats["void"] == stats["samples"] == 1


@pytest.mark.parametrize("bad", ["duplicate", "partial", "unknown", "phantom", "day", "nonfinite",
                                 "k", "placed", "mismatch", "arm", "foreign", "offline", "symlink", "no_preds"])
def test_ambiguous_inputs_fail_closed(tmp_path, bad):
    _, receipt, p, results = _setup(tmp_path)
    if bad == "duplicate":
        results.append(results[1])
    elif bad == "unknown":
        results[1]["status"] = "success"
    elif bad == "day":
        results[1]["day"] = "2026-02-31"
    elif bad == "nonfinite":
        results[0]["race"] = True
    elif bad == "k":
        results[1]["k"] = 3
    elif bad == "placed":
        results[1]["placed"] = ["A", "A"]
    elif bad == "mismatch":
        results[1]["placed"] = ["A", "private"]
    elif bad == "arm":
        receipt["arms"].pop("bf_t10")
    elif bad == "phantom":
        results[1]["arm"] = "bf_place_t10"
    elif bad == "foreign":
        results[0]["meeting"] = DAY + " Elsewhere Race 1-1"
    elif bad == "offline":
        receipt["status"] = "offline"
    elif bad == "no_preds":
        _emit(tmp_path, "", [])
    _emit(tmp_path, "_Status", [receipt])
    out = _emit(tmp_path, "_Results", results)
    if bad == "partial":
        with out.open("ab") as stream:
            stream.write(b'{"day"')
    elif bad == "symlink":
        out.rename(tmp_path / "original")
        out.symlink_to(tmp_path / "original")
    row = _run(tmp_path)[1]
    assert row["status"] == "error" and row["runtime"]["code"] == "au_benter_error"
    assert "private" not in str(row)


def test_last_status_wins_and_rerun_can_reference_sealed_rows(tmp_path):
    _, receipt, _, _ = _setup(tmp_path)
    receipt["arms"]["sb_place_early"].update(written=0, skipped=1, skip_reasons={"already_sealed": 1})
    _emit(tmp_path, "_Status", [dict(receipt, status="pending_catalogue"), receipt])
    assert _run(tmp_path)[1]["status"] == "ok"
    _emit(tmp_path, "_Status", [receipt, dict(receipt, status="offline")])
    assert _run(tmp_path)[1]["status"] == "error"
