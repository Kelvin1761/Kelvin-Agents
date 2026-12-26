"""`sync_hkjc_results_database` writes each day once, under the canonical name.

It used to copy `<date>_<venue>_全日賽果.json` under its own name *and* as
`full_day_results.json`; every `*/*.json` reader then counted each race twice
(EXP-20261110-07: 350 races from 2026-05).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import sync_hkjc_results_database as sync  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hkjc_daily_auto" / "tests"))
from verified_fixture import official_meeting  # noqa: E402

ROWS = [{"pos": str(n), "horse_no": str(n), "horse_name": f"馬{n}"} for n in (1, 2, 3)]


def _official(meeting):
    return official_meeting(meeting, {1: ROWS}, name=f"{meeting.name}_全日賽果.json")


def test_json_and_md_land_once_under_the_canonical_name(tmp_path, monkeypatch):
    db_root = tmp_path / "db"
    monkeypatch.setattr(sync, "ensure_results_database_dirs", lambda: {"root": db_root})
    meeting = tmp_path / "2026-11-08_ShaTin"
    _official(meeting)
    (meeting / "2026-11-08_ShaTin_全日賽果.md").write_text("# results", encoding="utf-8")

    copies = sync.sync_meeting_results(meeting)

    target = db_root / sync.infer_season_bucket("2026-11-08") / "2026-11-08"
    assert sorted(p.name for p in target.iterdir()) == ["full_day_results.json", "full_day_results.md"]
    assert len(copies) == 2


def test_reject_wrong_date_before_copying(tmp_path, monkeypatch):
    db_root = tmp_path / "db"
    monkeypatch.setattr(sync, "ensure_results_database_dirs", lambda: {"root": db_root})
    meeting = tmp_path / "2026-12-26_ShaTin"
    meeting.mkdir()
    (meeting / "2026-12-20_ShaTin_全日賽果.json").write_text('{}')
    with pytest.raises(RuntimeError, match="日期"):
        sync.sync_meeting_results(meeting)
    assert not db_root.exists()


def test_existing_database_result_never_overwritten(tmp_path, monkeypatch):
    db = tmp_path / 'db'
    monkeypatch.setattr(sync, 'ensure_results_database_dirs', lambda: {'root': db})
    meeting = tmp_path / '2026-11-08_ShaTin'
    _official(meeting)
    dest = db / sync.infer_season_bucket('2026-11-08') / '2026-11-08' / 'full_day_results.json'
    dest.parent.mkdir(parents=True)
    dest.write_text('{"old": true}')
    with pytest.raises(RuntimeError, match='衝突'):
        sync.sync_meeting_results(meeting)
    assert dest.read_text() == '{"old": true}'


def test_incomplete_meeting_is_not_synced(tmp_path, monkeypatch):
    db = tmp_path / 'db'
    monkeypatch.setattr(sync, 'ensure_results_database_dirs', lambda: {'root': db})
    meeting = tmp_path / '2026-11-08_ShaTin'
    _official(meeting).write_text('{"1": {"results": []}}')
    with pytest.raises(RuntimeError, match='未齊'):
        sync.sync_meeting_results(meeting)
    assert not db.exists()


def test_sync_all_lists_skipped_meetings(tmp_path, monkeypatch):
    db = tmp_path / 'db'
    monkeypatch.setattr(sync, 'ensure_results_database_dirs', lambda: {'root': db})
    monkeypatch.setattr(sync, 'get_analysis_archive_root', lambda: tmp_path / 'archive')
    good = tmp_path / 'archive' / '2026-11-08_ShaTin'
    _official(good)
    bad = tmp_path / 'archive' / '2026-11-11_HappyValley'
    _official(bad).write_text('{"1": {"results": []}}')
    skipped = []
    copies = sync.sync_all_hkjc_meetings(skipped=skipped)
    assert [name for name, _ in skipped] == [bad.name]
    assert [src.parent.name for src, _ in copies] == [good.name]


def test_daily_database_sync_rejects_conflict(tmp_path, monkeypatch):
    import hkjc_results_db as db
    monkeypatch.setattr(db, 'get_results_database_root', lambda: tmp_path / 'db')
    meeting = tmp_path / '2026-11-08_ShaTin'
    _official(meeting)
    dest = tmp_path / 'db' / db.season_folder_name('2026-11-08') / '2026-11-08' / 'full_day_results.json'
    dest.parent.mkdir(parents=True)
    dest.write_text('{"old": true}')
    assert db.sync_meeting_results(meeting)['status'] == 'conflict'
    assert dest.read_text() == '{"old": true}'


def test_interrupted_copy_leaves_no_official_file(tmp_path, monkeypatch):
    import hkjc_results_db as db
    source = tmp_path / 'source'
    source.write_text('results')
    target = tmp_path / 'full_day_results.json'

    def interrupted(fd):
        raise OSError('interrupted')
    monkeypatch.setattr(db.os, 'fsync', interrupted)
    with pytest.raises(OSError):
        db.copy_results_exclusive(source, target)
    assert not target.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ['source']
