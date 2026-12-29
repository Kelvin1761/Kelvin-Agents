"""賽果檔 vs 之後 Formguide 往績（I403）：正反例。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
import au_formline_results_diff as D  # noqa: E402

RESULTS = "# Kerang Race Results — 2026-12-01\n\n## Race 1\n1st: #1 Alpha\n2nd: #2 Beta (0.5L) SP$4.0\n3rd: #3 Gamma (1.0L)\n\n"


def _later(root: Path, name: str, horse: str, starters: int, top: str, venue: str = "Kerang") -> None:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "12-10 Race 1 Formguide.md").write_text(
        f"RACE 1 — 1200m\n[4] {horse} (4)\n5yoG\n\n"
        f"{venue} R1 2026-12-01 1200m cond:Good $20000 J Doe (4) 57.0kg Flucs:$- $9.00 . starters:{starters}\n"
        f"{top}\nVideo: \n", encoding="utf-8")


def _target(root: Path) -> Path:
    folder = root / "Archive" / "2026-12-01 Kerang Race 1-1"
    folder.mkdir(parents=True)
    (folder / "Race_Results_Reflector.md").write_text(RESULTS, encoding="utf-8")
    return folder


TOP = "1-Alpha (57.0kg), 2-Beta (56.0kg) 0.50L, 3-Gamma (55.0kg) 1.00L"


def _run(root: Path, capsys, *extra) -> list:
    assert D.main(["--root", str(root), "--meeting", "Kerang", "--json", *extra]) == 0
    return json.loads(capsys.readouterr().out)


def test_missing_runner_and_starters_flagged(tmp_path, capsys):
    _target(tmp_path)
    _later(tmp_path, "2026-12-10 Bendigo Race 1-1", "Delta", 4, TOP)
    [rep] = _run(tmp_path, capsys)
    assert rep["counts"] == {"runner_missing": 1, "starters_mismatch": 1}
    assert {"race": 1, "kind": "runner_missing", "horse": "Delta"} in rep["items"]


def test_top3_mismatch_flagged(tmp_path, capsys):
    _target(tmp_path)
    _later(tmp_path, "2026-12-10 Bendigo Race 1-1", "Alpha", 3,
           "1-Beta (56.0kg), 2-Alpha (57.0kg) 0.50L, 3-Gamma (55.0kg) 1.00L")
    [rep] = _run(tmp_path, capsys)
    assert rep["counts"] == {"top3_mismatch": 2}


def test_consistent_formline_has_no_items(tmp_path, capsys):
    _target(tmp_path)
    _later(tmp_path, "2026-12-10 Bendigo Race 1-1", "Alpha", 3, TOP)
    [rep] = _run(tmp_path, capsys)
    assert rep["total"] == 0 and rep["races_in_formlines"] == [1]


def test_other_venue_or_out_of_window_ignored(tmp_path, capsys):
    _target(tmp_path)
    _later(tmp_path, "2026-12-10 Bendigo Race 1-1", "Delta", 4, TOP, venue="Kerang Synthetic")
    _later(tmp_path, "2027-09-01 Bendigo Race 1-1", "Echo", 4, TOP)        # 超過 --days
    _later(tmp_path, "2026-11-20 Bendigo Race 1-1", "Foxtrot", 4, TOP)     # 早過賽日
    [rep] = _run(tmp_path, capsys)
    assert rep["total"] == 0 and rep["races_in_formlines"] == []


def test_read_only(tmp_path, capsys):
    target = _target(tmp_path)
    _later(tmp_path, "2026-12-10 Bendigo Race 1-1", "Delta", 4, TOP)
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    _run(tmp_path, capsys)
    assert {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")} == before
    assert (target / "Race_Results_Reflector.md").read_text(encoding="utf-8") == RESULTS


def test_unknown_meeting_reports_error(tmp_path, capsys):
    (tmp_path / "Archive").mkdir()
    assert _run(tmp_path, capsys) == [{"meeting": "Kerang", "error": "搵唔到場次資料夾"}]
