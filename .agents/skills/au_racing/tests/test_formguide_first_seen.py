import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / ".agents/skills/au_racing"))
import au_formguide_first_seen as store  # noqa: E402
import claw_sportsbet_form as claw  # noqa: E402


@pytest.fixture
def paths(tmp_path, monkeypatch):
    root = tmp_path / "override"
    monkeypatch.setattr(claw, "_sydney_today", lambda: "2026-11-30")
    monkeypatch.setattr(store.wongchoi_paths, "AU_RACING", root)
    monkeypatch.setenv("WONGCHOI_AU_DATA_ROOT", str(root))
    return tmp_path, root


def write(tmp_path, *, date="2026-12-01", margin="1.5", second=False):
    parsed = {"meta": {"distance": 1200}, "overview": {1: {"name": "Horse"}}}
    run = {"header": {"track": "Randwick", "date": "01/11/2026", "race": "2",
                      "dist": "1200", "going": "Good", "cls": "BM64"},
           "pos": "2", "field": "10", "margin": margin, "winning_time": "1:10.2"}
    runs = [run, {**run, "header": {**run["header"], "race": "3"}}] if second else [run]
    meeting = tmp_path / date
    meeting.mkdir(exist_ok=True)
    (meeting / "Race_Start_Times.json").write_text(json.dumps({"races": {"1": 4102444800}}))
    with patch("sb_people_stats.load_cache", return_value={}):
        claw.write_meeting([(1, parsed, [{"name": "Horse", "runs": runs}])],
                           tmp_path / date, date, "Test", verbose=False, pit_mode="live")


def query(root, sql):
    with sqlite3.connect(root / store.DB_NAME) as db:
        return db.execute(sql).fetchall()


def test_old_database_adds_captured_provenance(paths):
    tmp, root = paths
    root.mkdir()
    with sqlite3.connect(root / store.DB_NAME) as db:
        db.execute("""CREATE TABLE formguide_versions (
            id INTEGER PRIMARY KEY, meeting_date TEXT NOT NULL, venue TEXT NOT NULL,
            race_number TEXT NOT NULL, source_file TEXT NOT NULL,
            sha256 TEXT NOT NULL, history_sha256 TEXT NOT NULL,
            observed_at_utc TEXT NOT NULL, content BLOB NOT NULL,
            UNIQUE(meeting_date, venue, race_number, sha256, history_sha256))""")
        db.execute("INSERT INTO formguide_versions VALUES (1, '2026-01-01', 'Test', '1', 'old', 'sha', 'history', '2026-01-01T00:00:00+00:00', X'01')")
    store.record_formguide(tmp / 'new.md', b'new', '2026-01-01', 'Test', 2, [])
    assert query(root, 'SELECT provenance FROM formguide_versions ORDER BY id') == [('captured',), ('captured',)]


def test_same_day_retry_deduplicates_and_changed_value_appends(paths):
    tmp, root = paths
    write(tmp)
    first = query(root, "SELECT sha256, observed_at_utc, content FROM formguide_versions")
    write(tmp)
    assert query(root, "SELECT sha256, observed_at_utc, content FROM formguide_versions") == first
    write(tmp, margin="2.5")
    versions = query(root, "SELECT sha256, content FROM formguide_versions ORDER BY id")
    assert len(versions) == 2
    assert all(hashlib.sha256(content).hexdigest() == digest for digest, content in versions)
    assert query(root, "SELECT margin FROM formguide_history ORDER BY version_id") == [("1.5",), ("2.5",)]


def test_late_extraction_uses_observation_time_not_meeting_date(paths):
    tmp, root = paths
    before = datetime.now(timezone.utc)
    write(tmp, date="2026-11-10")
    row = query(root, "SELECT meeting_date, observed_at_utc FROM formguide_versions")[0]
    assert row[0] == "2026-11-10"
    assert before <= datetime.fromisoformat(row[1]) <= datetime.now(timezone.utc)
    assert row[1].endswith("+00:00")
    assert query(root, "SELECT track, race_date, race_number, distance, horse, winning_time, margin, going, race_class FROM formguide_history") == [
        ("Randwick", "2026-11-01", "2", "1200", "Horse", "1:10.2", "1.5", "Good", "BM64")]


def test_partial_write_rolls_back_and_retry_completes(paths, capsys):
    tmp, root = paths
    write(tmp)
    with sqlite3.connect(root / store.DB_NAME) as db:
        db.execute("CREATE TRIGGER fail_second BEFORE INSERT ON formguide_history "
                   "WHEN NEW.ordinal = 1 BEGIN SELECT RAISE(ABORT, 'injected'); END")
    write(tmp, margin="2.5", second=True)
    assert "首見紀錄失敗" in capsys.readouterr().out
    out = tmp / "2026-12-01"
    assert "2.5" in (out / "12-01 Race 1 Formguide.md").read_text()
    assert "Race 1" in (out / "12-01 Formguide_Index.md").read_text()
    assert "2 races" not in (out / "Meeting_Summary.md").read_text()
    assert "1 races extracted" in (out / "Meeting_Summary.md").read_text()
    assert len(query(root, "SELECT * FROM formguide_versions")) == 1
    assert len(query(root, "SELECT * FROM formguide_history")) == 1
    with sqlite3.connect(root / store.DB_NAME) as db:
        db.execute("DROP TRIGGER fail_second")
    write(tmp, margin="2.5", second=True)
    assert len(query(root, "SELECT * FROM formguide_versions")) == 2
    assert len(query(root, "SELECT * FROM formguide_history")) == 3


def test_data_root_override_used_in_fresh_process(tmp_path):
    import os
    import subprocess

    root = tmp_path / "env-root"
    source = tmp_path / "form.md"
    source.write_text("form", encoding="utf-8")
    env = {**os.environ, "WONGCHOI_AU_DATA_ROOT": str(root),
           "WONGCHOI_CONTROL_STATE_ROOT": str(tmp_path / "control"), "PYTHONDONTWRITEBYTECODE": "1"}
    code = ("import sys; sys.path.insert(0, sys.argv[1]); "
            "import au_formguide_first_seen as s; s.record_formguide(sys.argv[2], b'form', '2026-12-01', 'Test', 1, [])")
    subprocess.run([sys.executable, "-c", code, str(ROOT / ".agents/skills/au_racing"), str(source)],
                   env=env, cwd=ROOT, check=True)
    assert (root / store.DB_NAME).exists()


def test_changed_history_is_versioned_even_if_rendered_file_is_unchanged(paths):
    tmp, root = paths
    source = tmp / "form.md"
    source.write_text("same rendered form", encoding="utf-8")
    row = ("Track", "2026-11-01", "2", "1200", "Horse", "1:10.2", "1.5", "Good", "BM64")
    store.record_formguide(source, b"same rendered form", "2026-12-01", "Test", 1, [row])
    store.record_formguide(source, b"same rendered form", "2026-12-01", "Test", 1, [(*row[:-1], "BM  64")])
    assert len(query(root, "SELECT * FROM formguide_versions")) == 2


def test_overwritten_path_does_not_change_recorded_content(paths):
    tmp, root = paths
    original = store.record_formguide

    def overwrite_then_record(path, content, *args):
        Path(path).write_bytes(b"other extraction")
        original(path, content, *args)

    with patch.object(store, "record_formguide", side_effect=overwrite_then_record):
        write(tmp, margin="1.5")
    digest, content = query(root, "SELECT sha256, content FROM formguide_versions")[0]
    assert b"other extraction" not in content
    assert b"1.5" in content
    assert hashlib.sha256(content).hexdigest() == digest
    assert query(root, "SELECT margin FROM formguide_history") == [("1.5",)]


def test_cli_without_date_writes_legacy_files_without_recording(paths, monkeypatch):
    from types import SimpleNamespace
    tmp, root = paths
    parsed = {"meta": {"distance": 1200, "odds": {1: {"Sportsbet-FixedWin": 2}}},
              "overview": {1: {"name": "Horse"}}}
    fetcher = SimpleNamespace(get=lambda url: "html", get_cached=lambda url: None,
                              _cache_path=lambda url: tmp / "cache")
    monkeypatch.setattr(sys, "argv", ["claw", "--meeting-url", "https://x/123/1/",
                                     "--races", "1", "--out-dir", str(tmp / "out")])
    with patch.object(claw, "SportsbetFormFetcher", return_value=fetcher), \
         patch.object(claw, "parse_race", return_value=parsed), \
         patch.object(claw, "parse_runner_blocks", return_value=[]), \
         patch.dict(sys.modules, {"sb_expert_tips": SimpleNamespace(capture=lambda *a, **k: False),
                                  "sb_horse_index": SimpleNamespace(update=lambda x: {"runs_added": 0, "index_size": 0})}), \
         patch("sb_people_stats.load_cache", return_value={}):
        assert claw.main() == 0
    assert (tmp / "out/01-01 Race 1 Formguide.md").exists()
    assert (tmp / "out/01-01 Formguide_Index.md").exists()
    assert (tmp / "out/Meeting_Summary.md").exists()
    assert not (root / store.DB_NAME).exists()


@pytest.mark.parametrize("name", ["test_sportsbet_point_in_time", "test_sportsbet_extended_fields",
                                  "test_au_future_append_invariance"])
def test_legacy_module_setup_isolates_first_seen(paths, name):
    import importlib.util
    tmp, root = paths
    filename = ROOT / ".agents/skills/au_racing/au_wong_choi_auto/tests" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name + "_isolation_check", filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.setUpModule()
    try:
        isolated = Path(store.wongchoi_paths.AU_RACING)
        assert isolated != root
        store.record_formguide(tmp / "form.md", b"form", "2026-12-01", "Test", 1, [])
        assert (isolated / store.DB_NAME).exists()
        assert not (root / store.DB_NAME).exists()
    finally:
        module.tearDownModule()
    assert store.wongchoi_paths.AU_RACING == root
