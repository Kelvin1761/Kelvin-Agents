from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_daily_schedule as schedule


@pytest.mark.parametrize("fails", [False, True])
def test_fake_step_timing_is_in_control_payload(fails, capsys):
    schedule._PRERACE_STEPS.clear()
    try:
        with schedule.timed_prerace_step("fake"):
            if fails:
                raise RuntimeError("fake failure")
    except RuntimeError:
        assert fails
    schedule.set_control_outcome("failed" if fails else "succeeded")
    schedule.emit_control_outcome(argparse.Namespace(control_json=True, mode="prerace"), int(fails))
    step = json.loads(capsys.readouterr().out)["steps"][0]
    assert step["name"] == "fake"
    assert datetime.fromisoformat(step["started_at"]).tzinfo is not None
    assert datetime.fromisoformat(step["finished_at"]).tzinfo is not None
    assert step["seconds"] >= 0
    schedule._PRERACE_STEPS.clear()


def test_pipeline_step_records_are_collected():
    schedule._PRERACE_STEPS.clear()
    record = {"name": "facts", "started_at": "start", "finished_at": "end", "seconds": 1.2}
    schedule.collect_pipeline_timings("log\nHKJC_STEP_TIMING=" + json.dumps(record))
    assert schedule._PRERACE_STEPS == [record]
    schedule._PRERACE_STEPS.clear()


@pytest.mark.parametrize("fails", [False, True])
def test_orchestrator_fake_step_records_timing_on_exit(fails, capsys):
    orchestrator_dir = Path(__file__).resolve().parents[2] / "hkjc_wong_choi" / "scripts"
    sys.path.insert(0, str(orchestrator_dir))
    import hkjc_orchestrator

    try:
        with hkjc_orchestrator._timed_step("extract"):
            if fails:
                raise SystemExit(1)
    except SystemExit:
        assert fails
    schedule._PRERACE_STEPS.clear()
    schedule.collect_pipeline_timings(capsys.readouterr().out)
    step = schedule._PRERACE_STEPS.pop()
    assert step["name"] == "extract"
    assert datetime.fromisoformat(step["started_at"]).tzinfo is not None
    assert datetime.fromisoformat(step["finished_at"]).tzinfo is not None
    assert step["seconds"] >= 0


def test_timeout_preserves_completed_pipeline_output(monkeypatch):
    def fail(*args, **kwargs):
        raise schedule.subprocess.TimeoutExpired(args[0], 1, output=b'HKJC_STEP_TIMING={"name":"facts"}\n')
    monkeypatch.setattr(schedule.subprocess, "run", fail)
    schedule._PRERACE_STEPS.clear()
    code, output = schedule.run_cmd(["fake"], timeout=1)
    schedule.collect_pipeline_timings(output)
    assert code == 124
    assert schedule._PRERACE_STEPS == [{"name": "facts"}]
    schedule._PRERACE_STEPS.clear()


def test_dashboard_lock_timeout_records_pending(tmp_path, monkeypatch):
    def fail(*args):
        raise TimeoutError("publication lock busy")
    monkeypatch.setattr(schedule, "publish_dashboard_meetings", fail)
    state = {}
    meeting = tmp_path / "meeting"
    assert not schedule.refresh_dashboard_after_results(state, tmp_path / "state.json", meeting_dirs=[meeting])
    assert state["pending_dashboard_refresh"]["meeting_dirs"] == [str(meeting)]
    assert "publication lock busy" in state["pending_dashboard_refresh"]["error_excerpt"]
