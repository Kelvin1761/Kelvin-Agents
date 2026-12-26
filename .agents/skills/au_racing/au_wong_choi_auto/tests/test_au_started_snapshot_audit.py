"""AU 舊 forward arm 開跑後快照核對工具（第九輪 3-forward 第 6 項）：真揀法、真開跑時間，唔寫檔。"""
import importlib.util
import json
from pathlib import Path

PATH = Path(__file__).resolve().parents[5] / "docs/experiments/patches/au_forward_started_audit/audit.py"


def _load():
    spec = importlib.util.spec_from_file_location("au_started_audit", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _meeting(root, name, created, starts):
    snap = root / name / "_prediction_snapshots" / "one"
    snap.mkdir(parents=True)
    (snap / "manifest.json").write_text(json.dumps({"created_at": created}))
    (snap / "Race_1_Auto_Scoring.csv").write_text("x")
    if starts:
        (snap / "Race_Start_Times.json").write_text(json.dumps({"races": starts}))
    return root / name


def test_lists_started_races_and_never_writes(tmp_path):
    tool = _load()
    meetings = [
        _meeting(tmp_path, "2026-12-06 Hawkesbury Race 1-8", "2026-12-06T11:25:00+11:00",
                 {"1": "2026-12-06T11:10:00+11:00", "2": "2026-12-06T11:45:00+11:00"}),
        _meeting(tmp_path, "2026-12-07 Randwick Race 1-8", "2026-12-07T09:00:00+11:00", {"1": "2026-12-07T12:30:00+11:00"}),
        _meeting(tmp_path, "2026-12-08 Randwick Race 1-8", "2026-12-08T09:00:00+11:00", None)]
    before = sorted(tmp_path.rglob("*"))
    got = tool.audit(meetings)
    assert got["started"] == [("2026-12-06 Hawkesbury Race 1-8", [1])]
    assert got["early_start"] == [("2026-12-06 Hawkesbury Race 1-8", "11:10")]
    assert got["with_times"] == 2 and got["no_times"] == ["2026-12-08 Randwick Race 1-8"]
    assert sorted(tmp_path.rglob("*")) == before
    assert len(tool.arms()) == 7 and "EXP-20261224-46" not in tool.arms()
