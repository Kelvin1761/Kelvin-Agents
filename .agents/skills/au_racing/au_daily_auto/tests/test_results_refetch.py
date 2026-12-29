"""半份賽果重抓工具（I409）：dry-run 唔出網唔寫檔；--apply 守門。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
import au_daily_schedule as S  # noqa: E402
import au_results_refetch as T  # noqa: E402

NAME = "2026-11-27 Sunshine Coast Race 1-6"


@pytest.fixture
def root(tmp_path, monkeypatch):
    archive = tmp_path / "Archive"
    folder = archive / NAME
    folder.mkdir(parents=True)
    for race in range(1, 7):
        (folder / f"11-27 Race {race} Racecard.md").write_text(
            "1. Alpha\n2. Beta\n3. Gamma\n4. Delta status:Scratched\n", encoding="utf-8")
    body = "".join(f"## Race {r}\n1st: #1 Alpha\n2nd: #2 Beta\n3rd: #3 Gamma\n\n" for r in range(1, 6))
    (folder / T.RESULTS).write_text(body + "## Race 6\n1st: #1 Alpha\n\n", encoding="utf-8")
    monkeypatch.setattr(S, "AU_RACING", tmp_path)
    monkeypatch.setattr(S, "ARCHIVE_ROOT", archive)
    monkeypatch.setattr(S, "load_mapping", lambda: {NAME: {"meetingId": "m1", "races": [f"r{i}" for i in range(1, 7)],
                                                           "date": "2026-11-27", "slug": "sunshine_coast"}})
    monkeypatch.setattr(S, "_race_id_map", lambda meta: ({i: f"r{i}" for i in range(1, 7)}, True))
    fetch = mock.Mock(side_effect=AssertionError("dry-run 唔准出網"))
    monkeypatch.setattr(S, "fetch_page", fetch)
    return folder


def _snapshot(path: Path) -> dict:
    return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else b"") for p in path.rglob("*")}


def test_dry_run_reports_half_result_without_writing(root, capsys):
    before = _snapshot(root.parent.parent)
    assert T.main(["--no-defaults", "--race", "2026-11-27|Sunshine Coast|6"]) == 0
    out = json.loads(capsys.readouterr().out)
    [item] = out["plans"]
    assert out["mode"] == "dry-run"
    assert item["results_rows"] == 1 and item["starters"] == 3 and item["archived"] is True
    assert item["url"].endswith("/m1/r6/") and item["race_id_verified"] is True
    S.fetch_page.assert_not_called()
    assert _snapshot(root.parent.parent) == before


def test_full_race_and_missing_meeting(root, capsys):
    assert T.main(["--no-defaults", "--race", "2026-11-27|Sunshine Coast|2",
                   "--race", "2026-12-17|Pinjarra|6"]) == 0
    full, missing = json.loads(capsys.readouterr().out)["plans"]
    assert full["results_rows"] == 3 == full["starters"]
    assert missing == {"target": "2026-12-17 Pinjarra R6", "error": "搵唔到場次資料夾"}


def test_defaults_are_the_three_kelvin_races(root, capsys):
    assert T.main([]) == 0
    targets = [p["target"] for p in json.loads(capsys.readouterr().out)["plans"]]
    assert targets == ["2026-11-27 Sunshine Coast R6", "2026-12-09 Launceston R8", "2026-12-17 Pinjarra R6"]


@pytest.mark.parametrize("argv", [
    ["--apply"],                                   # 冇 --out-dir
    ["--race", "2026-11-27|Sunshine Coast"],       # 格式錯
])
def test_bad_args_rejected(root, argv):
    assert T.main(["--no-defaults", *argv]) == 2
    S.fetch_page.assert_not_called()


def test_apply_refuses_out_dir_inside_data_root(root):
    assert T.main(["--no-defaults", "--race", "2026-11-27|Sunshine Coast|6",
                   "--apply", "--out-dir", str(root.parent / "staging")]) == 2
    S.fetch_page.assert_not_called()
    assert not (root.parent / "staging").exists()


def test_scan_partial_lists_meetings_missing_races(root, capsys):
    full = root.parent / "2026-11-28 Doomben Race 1-1"
    full.mkdir()
    (full / "11-28 Race 1 Racecard.md").write_text("1. A\n2. B\n3. C\n", encoding="utf-8")
    (full / T.RESULTS).write_text("## Race 1\n1st: #1 A\n2nd: #2 B\n3rd: #3 C\n", encoding="utf-8")
    assert T.main(["--scan-partial", "--since", "2026-11-01"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == [{"meeting": NAME, "missing_races": [6], "incomplete_races": [6]}]


@pytest.mark.parametrize("page, applied", [(6, True), (7, False), (None, False)])
def test_apply_rejects_page_of_another_race(tmp_path, monkeypatch, page, applied):
    """次序估出嚟嘅場次編號會錯；抓到第二場嗰頁唔准當成功。"""
    folder = tmp_path / "2026-12-12 Toowoomba Race 1-8"
    folder.mkdir()
    monkeypatch.setattr(S, "fetch_page", lambda *a, **k: "<html>")
    monkeypatch.setattr(S, "close_browser", lambda *a, **k: None)
    monkeypatch.setattr(S, "build_results_file", lambda *a, **k: {"ok": True, "races_with_results": [6]})
    monkeypatch.setattr(T, "fetched_race_number", lambda url: page)
    item = {"target": "x R6", "folder": str(folder), "race": 6, "url": "u", "key": "k"}
    out = T.apply([item], tmp_path / "out")
    assert out[0]["applied"] is applied
    if not applied:
        assert "唔係 R6" in out[0]["detail"]
