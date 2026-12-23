import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import system_scorecard as card  # noqa: E402
from shared_wong_choi import release_gate  # noqa: E402

NOW = datetime(2026, 12, 28, tzinfo=timezone.utc)


def attempt(root, name, state, days_ago, number=1, key=None):
    path = root / "runs/au" / name / f"attempt-{number}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"state": state, "attempt": number, "idempotency_key": key or name,
                                "completed_at": (NOW - timedelta(days=days_ago)).isoformat()}))


def test_counts_last_attempt_and_splits_weeks(tmp_path):
    attempt(tmp_path, "a", "failed", 1, 1)
    attempt(tmp_path, "a", "succeeded", 1, 2)
    attempt(tmp_path, "b", "blocked", 2)
    attempt(tmp_path, "c", "succeeded", 9)
    report = card.collect(tmp_path, NOW)
    assert report["this"]["runs"]["au"] == {"runs": 2, "ok": 1, "locked": 0}
    assert report["last"]["runs"]["au"] == {"runs": 1, "ok": 1, "locked": 0}
    message = card.text(report)
    assert "澳洲 50%（100%）" in message and "網球 未有紀錄" in message
    assert "發佈檢查：未有紀錄" in message


def test_gate_times_and_corrupt_lines(tmp_path):
    rows = [{"at": (NOW - timedelta(days=1)).isoformat(), "check": "full", "seconds": s, "ok": s < 1000}
            for s in (600, 1200)] + [{"at": (NOW - timedelta(days=1)).isoformat(), "check": "quick", "seconds": 9, "ok": True}]
    (tmp_path / "gate_times.jsonl").write_text("壞行\n" + "\n".join(map(json.dumps, rows)))
    gates = card.collect(tmp_path, NOW)["this"]["gates"]
    assert gates == {"count": 2, "failed": 1, "median_minutes": 15.0, "total_hours": 0.5}


def test_gate_recorder_never_raises_and_prunes_only_old_small_logs(tmp_path):
    release_gate.record_time(tmp_path / "missing", "full", "a" * 40, 1, True)
    release_gate.record_time(tmp_path, "full", "a" * 40, 12.34, True)
    row = json.loads((tmp_path / "gate_times.jsonl").read_text())
    assert row["seconds"] == 12.3 and row["ok"] is True
    old = time.time() - 3 * 86400
    for name, size, stamp in (("old.log", 10, old), ("big.log", 9000, old), ("new.log", 10, time.time())):
        (tmp_path / name).write_text("x" * size)
        os.utime(tmp_path / name, (stamp, stamp))
    assert release_gate.prune_small_logs(tmp_path) == 1
    assert sorted(p.name for p in tmp_path.glob("*.log")) == ["big.log", "new.log"]


def test_repairs_count_each_incident_once_with_non_overlapping_weeks(tmp_path):
    def put(folder, day, key, status):
        path = tmp_path / "self_repair" / folder / f"{day}-{key * 20}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"status": status}))
    put("ready", "2026-12-27", "a", "regressed")
    put("needs_opus", "2026-12-27", "a", "regressed")
    put("ready", "2026-12-26", "b", "verified")
    put("ready", "2026-12-21", "c", "saved")            # 界線日只計一次
    report = card.collect(tmp_path, NOW)
    assert report["this"]["repairs"] == {"fixed": 1, "waiting": 0, "no_fix": 0, "kelvin": 0, "open": 1}
    assert report["last"]["repairs"]["fixed"] == 1


def test_every_gate_outcome_is_recorded_once(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(release_gate, "_run_gate", lambda *a, **k: "receipt")
    assert release_gate.run_gate(tmp_path, "quick") == "receipt"
    def boom(*a, **k):
        raise RuntimeError("timed out")
    monkeypatch.setattr(release_gate, "_run_gate", boom)
    try:
        release_gate.run_gate(tmp_path, "quick")
    except RuntimeError:
        pass
    assert [json.loads(line)["ok"] for line in (tmp_path / "gate_times.jsonl").read_text().splitlines()] == [True, False]
