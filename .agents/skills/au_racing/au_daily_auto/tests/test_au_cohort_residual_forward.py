import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_cohort_residual_forward as forward
import au_forward_tracker as tracker


def review(root, day, n, hits, expected):
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{day}.json").write_text(json.dumps({"reconciliation": {"ok": True}, "cohorts": [{"cohort": forward.COHORT,
        "today_n": n, "today_hits": hits, "today_model_expected": expected}]}))


def test_reviews_cutoff_and_frozen(monkeypatch, tmp_path):
    monkeypatch.setattr(forward, "TARGET_HORSES", 3)
    reviews, status = tmp_path / "reviews", tmp_path / "status.json"
    review(reviews, "2026-12-16", 100, 100, 0)
    review(reviews, "2026-12-17", 1, 0, 0.8)
    assert forward.update(reviews, status)["races_collected"] == 1
    review(reviews, "2026-12-18", 2, 0, 1.6)
    review(reviews, "2026-12-19", 2, 2, 0)
    result = forward.update(reviews, status)
    assert result["evaluation"]["cutoff"] == "2026-12-18"
    assert result["evaluation"]["verdict"] == "supported"
    review(reviews, "2026-12-17", 100, 100, 0)
    assert forward.update(reviews, status) == result


def test_day_bootstrap_and_validation(monkeypatch, tmp_path):
    monkeypatch.setattr(forward, "TARGET_HORSES", 4)
    review(tmp_path, "2026-12-17", 2, 2, 1)
    review(tmp_path, "2026-12-18", 2, 0, 1)
    result = forward.evaluate(forward.read_days(tmp_path), draws=1000)
    assert result["ci95"] == [-0.5, 0.5]
    assert result["verdict"] == "undecided"
    review(tmp_path, "2026-12-19", 2, 3, 1)
    with pytest.raises(ValueError):
        forward.read_days(tmp_path)


def test_tracker_notifies_once_and_publishes(monkeypatch, tmp_path):
    monkeypatch.setattr(forward, "TARGET_HORSES", 3)
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "forward_tests"))
    review(tmp_path / "reviews" / "au", "2026-12-17", 3, 0, 2)
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "wet_cohort")
    messages = []
    for _ in range(2):
        report = tracker.check(work_dir=tmp_path / "work", tests=(test,), push=lambda msg: messages.append(msg) or True)
    assert report[test.key]["done"] and len(messages) == 1
    board = json.loads((tmp_path / "work" / "forward_tests" / "au.json").read_text())
    assert "wet_cohort" in json.dumps(board)


def test_bad_reconciliation_and_status_are_excluded(monkeypatch, tmp_path):
    monkeypatch.setattr(forward, "TARGET_HORSES", 4)
    for i in range(17, 22):
        review(tmp_path, f"2026-12-{i}", 4, 0, 3)
    for day, changes in [(17, {"reconciliation": {"ok": False}}),
                         (18, {"status": "failed"}),
                         (19, {"reconciliation": {"ok": True, "status": "partial"}}),
                         (20, {"reconciliation": None})]:
        path = tmp_path / f"2026-12-{day}.json"
        doc = json.loads(path.read_text())
        doc.update(changes)
        path.write_text(json.dumps(doc))
    result = forward.update(tmp_path, tmp_path / "status" / "result.json")
    assert result["races_collected"] == 4
    assert result["evaluation"]["cutoff"] == "2026-12-21"
    excluded = result["excluded_days"]
    assert [x["day"] for x in excluded] == [f"2026-12-{i}" for i in range(17, 21)]
    assert all(x["reasons"] for x in excluded)
