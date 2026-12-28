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


@pytest.mark.parametrize("edge,verdict", [(4, "留低"), (-4, "未分到，維持現狀"), (0, "未分到，維持現狀")])
def test_verdict_rule(edge, verdict):
    got = F.evaluate(make(200, 20, edge))
    if edge < 0:
        assert "未有歷史重跑" in got["rollback_decision"]["note"]
    assert got["verdict"] == verdict and got["races"] == 200 and got["days"] == 20
    assert (got["ci95"][1] < 0) == (edge < 0) and (got["ci95"][0] > 0) == (verdict == "留低")


def test_loss_uses_frozen_weight():
    import math
    w = F.blend_receipt.frozen()["engine_weight"]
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


def test_enough_races_but_few_days_keeps_collecting_then_judges(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "TARGET_RACES", 30)
    data = make(40, 5, 4)
    monkeypatch.setattr(F, "collect", lambda root: (data, {}))
    monkeypatch.setattr(F, "join_results", lambda rows: rows)
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "model_blend_live")
    out, frozen = tmp_path / test.status_file, tmp_path / "v.json"

    def step():
        F.run(tmp_path, out, verdict_file=frozen)
        return tracker.progress(test, work_dir=tmp_path, run=lambda c: (0, ""))
    got = step()
    assert not frozen.exists() and got["count"] == 40 and not got["ready"] and not got["done"] and got["day_note"] == "仲要等賽日：5/10"
    extra = make(200, 25, 4)
    data.extend(r for r in sorted(extra, key=lambda r: r["date"]) if r["date"] > "2027-01-05")
    got = step()
    saved = json.loads(frozen.read_text())
    assert got["ready"] and got["done"] and got["verdict"] == "留低"
    assert saved["race_days"] == 10 and saved["races_collected"] == 40 + 4 * 8 + 1      # 第 10 日第一場就夠，唔再加
    assert len(saved["cohort"]) == saved["races_collected"]


def test_collect_reads_only_receipt_races_from_prerace_snapshot(tmp_path, monkeypatch):
    """收據式（K187）：快照入面有效收據 = 計；冇收據 = engine_only；收據壞 = invalid。"""
    import corpus_paths
    import unified_reflector_core as core
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared_racing/tests"))
    import blend_fixture as BF

    name = "2026-12-27 Randwick Race 1-3"
    snap = tmp_path / "snap" / name           # 封存快照：純引擎檔＋收據（收據入面 meeting = 賽事資料夾名）
    now = datetime(2026, 12, 26, 22, tzinfo=timezone.utc)
    receipts = BF.blended_meeting(snap, now=now, start=now + timedelta(hours=3), races=(1, 2, 3))
    (snap / BF.R.receipt_name(2)).unlink()
    broken = dict(receipts[3])
    broken["horses"] = {**broken["horses"], "1": {**broken["horses"]["1"], "score": 99.0}}
    (snap / BF.R.receipt_name(3)).write_text(json.dumps(broken), encoding="utf-8")      # 冇重新封印
    engine_bytes = (snap / "Race_1_Logic.json").read_bytes()

    meeting = tmp_path / "live" / name
    monkeypatch.setattr(corpus_paths, "meeting_dirs", lambda root: [meeting, tmp_path / "live" / "2026-12-20 Old Race 1-1"])
    monkeypatch.setattr(core, "select_prerace_snapshot", lambda *a, **k: (snap, now, now + timedelta(hours=1)))
    races, usage = F.collect(tmp_path)
    assert [r["race"] for r in races] == [1] and usage["applied"] == 1 and usage["engine_only"] == 1
    assert len(usage["invalid"]) == 1 and "R3" in usage["invalid"][0] and "（seal）" in usage["invalid"][0]
    official = BF.R.official(snap, 1)
    first = races[0]["rows"][0]
    assert first == {"n": 1, "name": "H1", "old": 66.0, "new": official.score["1"]}
    assert all(r["old"] == official.engine[str(r["n"])] and r["new"] == official.score[str(r["n"])] for r in races[0]["rows"])
    assert (snap / "Race_1_Logic.json").read_bytes() == engine_bytes          # 只讀


def test_collect_refuses_receipt_from_another_meeting(tmp_path, monkeypatch):
    import corpus_paths
    import unified_reflector_core as core
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared_racing/tests"))
    import blend_fixture as BF

    snap = tmp_path / "snap" / "2026-12-27 Flemington Race 1-1"
    now = datetime(2026, 12, 26, 22, tzinfo=timezone.utc)
    BF.blended_meeting(snap, now=now, start=now + timedelta(hours=3))
    monkeypatch.setattr(corpus_paths, "meeting_dirs", lambda root: [tmp_path / "live" / "2026-12-27 Randwick Race 1-1"])
    monkeypatch.setattr(core, "select_prerace_snapshot", lambda *a, **k: (snap, now, now + timedelta(hours=1)))
    races, usage = F.collect(tmp_path)
    assert races == [] and usage["applied"] == 0 and len(usage["invalid"]) == 1 and "（race）" in usage["invalid"][0]


def test_snapshot_scope_is_whole_meeting_before_sydney_cutoff(tmp_path, monkeypatch):
    import unified_reflector_core as core
    meeting = tmp_path / "2026-12-27 Randwick"
    root = tmp_path / "snapshots"
    for name, created, scope in (
        ("evening", "2026-12-26T22:00:00+11:00", "meeting"),
        ("morning", "2026-12-27T10:00:00+11:00", "per_race"),
        ("late", "2026-12-27T11:31:00+11:00", "meeting"),
    ):
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text(json.dumps({"created_at": created}))
        (folder / "Race_Snapshot_Scope.json").write_text(json.dumps({"scope": scope}))
        (folder / "Race_1_Logic.json").write_text("{}")
    monkeypatch.setattr(core, "prediction_snapshot_dir", lambda meeting, name: root)
    selected, _, cutoff = core.select_prerace_snapshot(meeting, "au", required_glob="Race_*_Logic.json")
    assert selected == root / "evening"
    assert (cutoff.hour, cutoff.minute) == (11, 30)


def test_tracker_registers_and_reports(tmp_path):
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "model_blend_live")
    assert test.minimum == F.TARGET_RACES and test.experiment == F.EXPERIMENT_ID

    def run(cmd):
        assert cmd[1].endswith("au_model_blend_forward.py") and Path(cmd[1]).is_file()
        (tmp_path / test.status_file).write_text(json.dumps({"races_collected": 12, "target_races": 1000, "race_days": 1, "target_days": 10, "ready": False}))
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
    assert not list((tmp_path / "control").rglob("*.json"))          # 試跑唔掂正式判決


def test_ready_notice_carries_ci_and_history(tmp_path):
    """夠數通知要並列實戰 CI 同歷史判決。"""
    import json
    import au_forward_tracker as T
    test = next(t for t in T.FORWARD_TESTS if t.key == "model_blend_live")
    status = {"races_collected": 1000, "target_races": 1000, "race_days": 20, "target_days": 10, "ready": True, "outcomes_visible": True,
              "evaluation": {"verdict": "未分到，維持現狀", "races": 1000, "days": 20, "win_ll_gain": .004, "ci95": [-.003, .011]}}
    (tmp_path / test.status_file).write_text(json.dumps(status))
    sent = []
    T.check(work_dir=tmp_path, push=lambda text: sent.append(text) or True, run=lambda *_a, **_k: (0, ""), tests=(test,))
    text = "\n".join(sent)
    assert "[-0.0030, +0.0110]" in text and "1,600 場" in text and "維持現狀" in text
