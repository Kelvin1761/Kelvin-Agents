"""混合排名撤回監察：盲測、只判一次、三種判決、只計有用混合嘅賽前快照。"""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_forward_tracker as tracker  # noqa: E402
import au_model_blend_forward as F  # noqa: E402


def make(n, days, edge):
    """edge > 0 = 混合將頭馬推高；< 0 = 推低；0 = 有起有落。"""
    out = []
    for i in range(n):
        shift = edge if edge else (3 if i % 2 else -3) * (1 + (i % 7) / 10)
        out.append({"date": f"2027-01-{i % days + 1:02d}", "meeting": f"M{i % days}", "race": i, "meeting_path": Path("/x"), "rows": [
            {"n": k, "name": f"H{k}", "old": 60.0, "new": 60.0 + (shift if k == 1 else 0), "pos": k} for k in (1, 2, 3, 4)]})
    return out


@pytest.mark.parametrize("edge,verdict", [(4, "留低"), (-4, "建議撤回"), (0, "未分到，維持現狀")])
def test_verdict_rule(edge, verdict):
    got = F.evaluate(make(200, 20, edge))
    assert got["verdict"] == verdict and got["races"] == 200 and got["days"] == 20
    assert (got["ci95"][1] < 0) == (verdict == "建議撤回") and (got["ci95"][0] > 0) == (verdict == "留低")


def test_loss_uses_frozen_weight():
    import math
    w = F.model_blend.frozen()["engine_weight"]
    got = F._score(make(1, 1, 10)[0], w)
    assert got["old"]["loss"] == pytest.approx(math.log(4))
    assert got["new"]["loss"] == pytest.approx(math.log(1 + 3 * math.exp(-w)))
    assert got["new"]["champion"] == 1


def test_blind_then_single_frozen_verdict(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "TARGET_RACES", 30)
    data = make(29, 12, 4)
    usage = {"applied": 29, "engine_only": 0, "invalid": []}
    judged = []
    real = F.evaluate
    monkeypatch.setattr(F, "collect", lambda root: (data, usage))
    monkeypatch.setattr(F, "join_results", lambda rows: rows)
    monkeypatch.setattr(F, "evaluate", lambda rows: judged.append(len(rows)) or real(rows))
    out, frozen = tmp_path / "status.json", tmp_path / "v" / "verdict.json"
    F.run(tmp_path, out, verdict_file=frozen)
    text = out.read_text()
    assert not judged and not frozen.exists() and json.loads(text)["races_collected"] == 29
    assert not any(k in text for k in ("ci95", "win_ll_gain", "metrics", "evaluation"))      # 未夠數唔露表現
    data.extend(make(6, 12, 4))
    first = F.run(tmp_path, out, verdict_file=frozen)
    assert judged == [30] and first["evaluation"]["verdict"] == "留低" and first["races_collected"] == 30
    saved = frozen.read_bytes()
    data[:] = make(60, 12, -4)
    assert F.run(tmp_path, out, verdict_file=frozen)["evaluation"] == first["evaluation"]
    assert judged == [30] and frozen.read_bytes() == saved


def test_needs_enough_days(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "TARGET_RACES", 30)
    monkeypatch.setattr(F, "collect", lambda root: (make(40, 5, 4), {}))
    monkeypatch.setattr(F, "join_results", lambda rows: rows)
    status = F.run(tmp_path, tmp_path / "s.json", verdict_file=tmp_path / "v.json")
    assert "evaluation" not in status and status["race_days"] == 5


def test_collect_reads_only_applied_races_from_prerace_snapshot(tmp_path, monkeypatch):
    import corpus_paths
    import unified_reflector_core as core
    meeting, snap = tmp_path / "2026-12-27 Randwick Race 1-3", tmp_path / "snap"
    snap.mkdir()

    def logic(applied, broken=False):
        horses = {str(n): {"horse_number": n, "horse_name": f"H{n}", "python_auto": {
            "ability_score": 60 + n, **({"model_blend_delta": 1.5} if applied and not (broken and n == 2) else {})}} for n in (1, 2, 3)}
        return json.dumps({"horses": horses, "python_auto_model_blend": {"applied": applied}})

    for n, text in enumerate((logic(True), logic(False), logic(True, broken=True)), 1):
        (snap / f"Race_{n}_Logic.json").write_text(text)
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    monkeypatch.setattr(corpus_paths, "meeting_dirs", lambda root: [meeting, tmp_path / "2026-12-20 Old Race 1-1"])
    monkeypatch.setattr(core, "select_prerace_snapshot", lambda *a, **k: (snap, now, now + timedelta(hours=1)))
    races, usage = F.collect(tmp_path)
    assert [r["race"] for r in races] == [1] and usage["engine_only"] == 1 and len(usage["invalid"]) == 1
    assert races[0]["rows"][0] == {"n": 1, "name": "H1", "old": 59.5, "new": 61.0}


def test_tracker_registers_and_reports(tmp_path):
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "model_blend_live")
    assert test.minimum == F.TARGET_RACES and test.experiment == F.EXPERIMENT_ID

    def run(cmd):
        assert cmd[1].endswith("au_model_blend_forward.py") and Path(cmd[1]).is_file()
        (tmp_path / test.status_file).write_text(json.dumps({"races_collected": 12, "target_races": 1000, "race_days": 1}))
        return 0, ""
    got = tracker.progress(test, work_dir=tmp_path, run=run)
    assert got["count"] == 12 and not got["ready"] and not got["done"] and not got["error"]
    assert "model blend rc=1" in tracker.progress(test, work_dir=tmp_path, run=lambda c: (1, "x"))["error"]


def test_command_runs_on_empty_root(tmp_path):
    out = tmp_path / "s.json"
    env = {**__import__("os").environ, "WONGCHOI_CONTROL_STATE_ROOT": str(tmp_path / "control"), "HOME": str(tmp_path)}
    (tmp_path / "data").mkdir()
    done = subprocess.run([sys.executable, F.__file__, "--data-root", str(tmp_path / "data"), "--output", str(out)],
                          capture_output=True, text=True, env=env, timeout=120)
    assert done.returncode == 0, done.stderr
    assert json.loads(out.read_text())["races_collected"] == 0
