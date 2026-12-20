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


def test_observation_result_is_serialized_independently_of_job_status(capsys):
    schedule._PRERACE_STEPS.clear()
    try:
        with schedule.timed_prerace_step("scratched_shadow") as step:
            step["result"] = "timeout"
        schedule.set_control_outcome("succeeded")
        schedule.emit_control_outcome(argparse.Namespace(control_json=True, mode="prerace"), 0)
        payload = json.loads(capsys.readouterr().out)
        assert payload["status"] == "succeeded" and payload["steps"][0]["result"] == "timeout"
    finally:
        schedule._PRERACE_STEPS.clear()


@pytest.mark.parametrize('case, expected, shadow_calls', [
    ('outside', 'outside_window', 0), ('missing', 'failed', 0),
    ('complete', 'complete', 1), ('mismatch', 'mismatch', 1)])
def test_shadow_branches_use_completed_frozen_inputs(tmp_path, monkeypatch, case, expected, shadow_calls):
    from datetime import date
    meeting = {'date': '2026-12-19', 'venue': 'Test', 'url': 'unused'}
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 12, 19))
    monkeypatch.setattr(schedule, 'meeting_dir_for', lambda *a, **kw: tmp_path)
    monkeypatch.setattr(schedule, 'capture_prerace_odds', lambda *a, **kw: {})
    monkeypatch.setattr(schedule, '_shadow_deadline', lambda *a: 0 if case == 'outside' else 100)
    monkeypatch.setattr(schedule, 'collect_pipeline_timings', lambda _: None)
    monkeypatch.setattr(schedule, 'notify', lambda *a: None)
    monkeypatch.setattr(schedule, '_record_prerace_failure', lambda *a: ('key', {}, 1, False))
    def run(*args, **kwargs):
        if case != 'missing':
            (Path(kwargs['env_overlay']['WC_HKJC_FREEZE_STATS_TO']) / '.complete').touch()
        return 0, ''
    monkeypatch.setattr(schedule, 'run_cmd', run)
    calls = []
    def shadow(args, timeout, env):
        calls.append((args, timeout, env))
        assert (Path(env['WC_HKJC_STATS_ROOT']) / '.complete').is_file()
        return 0, 'control_mismatch' if case == 'mismatch' else 'ok'
    monkeypatch.setattr(schedule, '_run_shadow', shadow)
    def stop_after_shadow(*args, **kwargs):
        raise ValueError('stop after observation')
    monkeypatch.setattr(schedule, 'create_prediction_snapshot', stop_after_shadow)
    schedule._PRERACE_STEPS.clear()
    try:
        schedule._run_prerace_impl({}, tmp_path / 'state', meeting=meeting, collect_speedpro=False)
        record = next(x for x in schedule._PRERACE_STEPS if x['name'] == 'scratched_shadow')
        assert record['result'] == expected and len(calls) == shadow_calls
    finally:
        schedule._PRERACE_STEPS.clear()


@pytest.mark.parametrize('kind,expected', [('empty','unavailable'), ('missing','unavailable'), ('ok','complete')])
def test_immutable_stats_copy_has_own_timing(tmp_path, monkeypatch, capsys, kind, expected):
    scripts = Path(__file__).resolve().parents[2] / "hkjc_wong_choi" / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    import hkjc_orchestrator as pipeline

    src, dst = tmp_path/'stats', tmp_path/'frozen'
    if kind != 'missing':
        src.mkdir()
    if kind == 'ok':
        (src/'one.csv').write_text('test')
        (src/'Full').mkdir()
        (src/'Full/two.csv').write_text('excluded')
        pipeline._freeze_stats(src, dst)
        assert (dst/'one.csv').read_text() == 'test'
        assert (dst/'.complete').is_file() and not (dst/'Full').exists()
    else:
        with pytest.raises(RuntimeError):
            pipeline._freeze_stats(src, dst)
        assert not (dst/'.complete').exists()
    monkeypatch.setattr(schedule, '_PRERACE_STEPS', [])
    schedule.collect_pipeline_timings(capsys.readouterr().out)
    record, = schedule._PRERACE_STEPS
    assert record['name'] == 'freeze_stats'
    assert record['result'] == expected and record['seconds'] >= 0
    assert str(tmp_path) not in str(record)
