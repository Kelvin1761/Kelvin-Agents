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


def test_json_and_md_land_once_under_the_canonical_name(tmp_path, monkeypatch):
    db_root = tmp_path / "db"
    monkeypatch.setattr(sync, "ensure_results_database_dirs", lambda: {"root": db_root})
    meeting = tmp_path / "2026-11-08_ShaTin"
    meeting.mkdir()
    (meeting / "2026-11-08_ShaTin_全日賽果.json").write_text(json.dumps({"1": {"results": []}}), encoding="utf-8")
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
    meeting.mkdir()
    (meeting / '2026-11-08_ShaTin_全日賽果.json').write_text('{"1": {}}')
    dest = db / sync.infer_season_bucket('2026-11-08') / '2026-11-08' / 'full_day_results.json'
    dest.parent.mkdir(parents=True)
    dest.write_text('{"old": true}')
    with pytest.raises((RuntimeError, FileExistsError)):
        sync.sync_meeting_results(meeting)
    assert dest.read_text() == '{"old": true}'


def test_daily_database_sync_rejects_conflict(tmp_path, monkeypatch):
    import hkjc_results_db as db
    monkeypatch.setattr(db, 'get_results_database_root', lambda: tmp_path / 'db')
    meeting = tmp_path / '2026-11-08_ShaTin'
    meeting.mkdir()
    (meeting / '2026-11-08_ShaTin_全日賽果.json').write_text('{"1": {}}')
    dest = tmp_path / 'db' / db.season_folder_name('2026-11-08') / '2026-11-08' / 'full_day_results.json'
    dest.parent.mkdir(parents=True)
    dest.write_text('{"old": true}')
    with pytest.raises(RuntimeError, match='不同'):
        db.sync_meeting_results(meeting)


def test_interrupted_copy_leaves_no_official_file(tmp_path, monkeypatch):
    import hkjc_results_db as db
    source = tmp_path / 'source'
    source.write_text('results')
    target = tmp_path / 'full_day_results.json'
    def interrupted(src, dst):
        dst.write(b'partial')
        raise OSError('interrupted')
    monkeypatch.setattr(db.shutil, 'copyfileobj', interrupted)
    with pytest.raises(OSError):
        db.copy_results_exclusive(source, target)
    assert not target.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ['source']
