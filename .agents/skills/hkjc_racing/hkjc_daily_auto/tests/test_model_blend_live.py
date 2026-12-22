import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_daily_schedule as sched  # noqa: E402
import hkjc_model_blend_live as live  # noqa: E402

NOW = dt.datetime(2026, 12, 23, 1, tzinfo=dt.timezone.utc)


def fixture():
    horses = {str(n): {"hkjc_horse_id": f"H{n}", "jockey": "J", "barrier": n, "weight": 120} for n in (1, 2)}
    manifest = {"date": "2026-12-23", "prerace_sha256": "abc",
                "races": {"1": {"start_utc": "2026-12-23T10:40:00+00:00", "engine_raw": {"1": 60, "2": 61}}}}
    return manifest, {"1": {"1": .4, "2": .6}}, {"1": horses}


def test_build_requires_every_race_and_horse_before_start():
    m, p, h = fixture()
    assert live.build(m, p, h, NOW)["races"]["1"]["horses"]["2"]["p"] == .6
    for bad in ({}, {"1": {"1": .4}}, {"1": {"1": .4, "2": .6, "3": .1}}):
        with pytest.raises(ValueError):
            live.build(m, bad, h, NOW)
    with pytest.raises(ValueError):
        live.build(m, p, h, dt.datetime(2026, 12, 23, 11, tzinfo=dt.timezone.utc))


def test_refresh_keeps_same_input_and_stops_near_start(tmp_path, monkeypatch):
    m, p, h = fixture(); meeting = tmp_path / "meeting"; meeting.mkdir()
    (meeting / "Race_1_Logic.json").write_text(json.dumps({"horses": h["1"]}))
    monkeypatch.setattr(live.paper, "prepare", lambda *a, **k: m)
    def no_cloud(*a, **k): raise AssertionError("cloud used")
    monkeypatch.setattr(live.paper, "submit", no_cloud)
    target = meeting / "Model_Blend.json"; live.write_atomic(target, live.build(m, p, h, NOW)); before = target.read_bytes()
    assert live.refresh(meeting, tmp_path / "root", clock=lambda: NOW) == "unchanged"
    assert target.read_bytes() == before
    with pytest.raises(ValueError, match="too close"):
        live.refresh(meeting, tmp_path / "root", clock=lambda: dt.datetime(2026, 12, 23, 10, 15, tzinfo=dt.timezone.utc))
    m["prerace_sha256"] = "new"
    with pytest.raises(AssertionError):
        live.refresh(meeting, tmp_path / "root", clock=lambda: NOW)
    assert target.read_bytes() == before


@pytest.mark.parametrize("mode", ["ok", "bad_exit", "crash", "no_prediction"])
def test_schedule_restores_engine_output_on_failure(tmp_path, monkeypatch, mode):
    logic = tmp_path / "Race_1_Logic.json"; logic.write_text('{"old": 1}'); calls = []
    def run(cmd, *, timeout, env_overlay):
        calls.append((Path(cmd[1]).name, env_overlay))
        if len(calls) == 1:
            return (1 if mode == "no_prediction" else 0), "x"
        logic.write_text(json.dumps({"python_auto_model_blend": {"applied": mode == "ok"}})); (tmp_path / "Race_2_Logic.json").write_text("{}")
        if mode == "crash": raise RuntimeError("boom")
        return (1 if mode == "bad_exit" else 0), "x"
    monkeypatch.setattr(sched, "run_cmd", run)
    if mode == "crash":
        with pytest.raises(RuntimeError):
            sched.apply_model_blend(tmp_path, "strict", "/stats")
    else:
        result = sched.apply_model_blend(tmp_path, "strict", "/stats")
    assert calls[1][1]["WC_HKJC_MODEL_BLEND"] == "1" and calls[1][1]["WC_HKJC_LIVE_CARD"] == "1"
    if mode in ("bad_exit", "crash"):
        assert logic.read_text() == '{"old": 1}' and not (tmp_path / "Race_2_Logic.json").exists()
    else:
        assert result == ("applied_1_of_2" if mode == "ok" else "applied_0_of_2")
