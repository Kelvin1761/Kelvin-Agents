"""由排位表原文行到細項分嘅凍結樣本（I203）。獨立程序跑，免得同其他測試共用已載入嘅資料根。"""
import os
import subprocess
import sys
from pathlib import Path


def test_raw_golden():
    script = Path(__file__).with_name("golden") / "raw_golden.py"
    done = subprocess.run([sys.executable, str(script)], capture_output=True, encoding="utf-8",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=300)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-4000:]


def test_capture_rejects_malformed_results_instead_of_dropping_them():
    """重新抽樣時，賽果檔讀得到但內容壞咗，以前會靜靜當「冇樣本馬」篩走。"""
    import importlib.util
    import json

    import pytest
    spec = importlib.util.spec_from_file_location("raw_golden_unit", Path(__file__).with_name("golden") / "raw_golden.py")
    raw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(raw)
    race = {"racedate": "2026-09-01", "dividends": "x", "results": [{"horse_name": "甲 (A123)"}]}
    keep = lambda data: raw._sample_results("x.json", json.dumps(data), "2026-12-16", {"A123"})
    assert json.loads(keep({"1": race, "2": {**race, "racedate": "2026-12-20"}, "3": {**race, "results": []}})) == {
        "1": {"racedate": "2026-09-01", "results": race["results"]}}
    assert keep({"1": {**race, "racedate": "2026-12-20"}}) is None
    for bad in ("壞咗", None, {"racedate": "2026-09-01"}, {**race, "results": "壞咗"}, {**race, "results": ["壞咗"]},
                {**race, "racedate": "01/01/2027"}, {**race, "racedate": "2026-9-1"}, {**race, "racedate": 20270101},
                *({**race, "racedate": day} for day in (0, False, [], {}, "2026-99-99", "2026-02-30", "20260901"))):
        with pytest.raises(SystemExit, match="x.json"):
            keep({"1": race, "2": bad})
    with pytest.raises(SystemExit, match="x.json"):
        keep([race])


def test_capture_reports_results_without_a_date(capsys):
    """已知有一個賽日用另一個格式、冇 racedate：照舊唔入樣本，但要講出嚟。"""
    import importlib.util
    import json
    spec = importlib.util.spec_from_file_location("raw_golden_unit", Path(__file__).with_name("golden") / "raw_golden.py")
    raw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(raw)
    for undated in ({}, {"racedate": ""}, {"racedate": None}):
        text = json.dumps({"1": {**undated, "results": [{"horse_name": "甲 (A123)"}]}})
        assert raw._sample_results("x.json", text, "2026-12-16", {"A123"}) is None, undated
        assert "x.json" in capsys.readouterr().out
