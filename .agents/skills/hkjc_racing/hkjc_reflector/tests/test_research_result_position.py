import csv
import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import hkjc_expanded_corpus as corpus
import rescore_backtest as backtest


def test_backtest_load_results_uses_shared_parser(tmp_path, monkeypatch):
    original = backtest.result_position
    seen = []

    def parse(value):
        seen.append(value)
        return original(value)

    monkeypatch.setattr(backtest, "result_position", parse)
    positions = ["1", "3 平頭馬", "退出", "0", None]
    path = tmp_path / "results.json"
    path.write_text(json.dumps({"1": {"results": [
        {"horse_no": i, "pos": pos} for i, pos in enumerate(positions, 1)
    ]}}), encoding="utf-8")

    assert backtest.load_results(path) == {1: {1: 1, 2: 3}}
    assert seen == positions


def test_expanded_corpus_uses_shared_parser(tmp_path, monkeypatch):
    original = corpus.result_position
    seen = []

    def parse(value):
        seen.append(value)
        return original(value)

    monkeypatch.setattr(corpus, "result_position", parse)
    positions = ["1", "2", "3 平頭馬", "4", "退出", "0"]
    meeting = tmp_path / "hkjc results 2020 21" / "2020-09-06"
    meeting.mkdir(parents=True)
    rows = [{"horse_no": i, "horse_name": f"Horse (A{i:03d})", "pos": pos}
            for i, pos in enumerate(positions, 1)]
    (meeting / "full_day_results.json").write_text(
        json.dumps({"1": {"racedate": "2020-09-06", "results": rows}}),
        encoding="utf-8",
    )
    out = tmp_path / "corpus.csv"

    assert corpus.build(tmp_path, out) == 0
    with out.open(encoding="utf-8", newline="") as handle:
        result = list(csv.DictReader(handle))
    assert seen == positions
    assert [row["pos"] for row in result] == ["1", "2", "3", "4", "", ""]
    assert {row["field"] for row in result} == {"4"}
