import hashlib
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
    monkeypatch.setattr(store.wongchoi_paths, "AU_RACING", root)
    monkeypatch.setenv("WONGCHOI_AU_DATA_ROOT", str(root))
    return tmp_path, root


def write(tmp_path, *, date="2026-12-01", margin="1.5", second=False):
    parsed = {"meta": {"distance": 1200}, "overview": {1: {"name": "Horse"}}}
    run = {"header": {"track": "Randwick", "date": "01/11/2026", "race": "2",
                      "dist": "1200", "going": "Good", "cls": "BM64"},
           "pos": "2", "field": "10", "margin": margin, "winning_time": "1:10.2"}
    runs = [run, {**run, "header": {**run["header"], "race": "3"}}] if second else [run]
    with patch("sb_people_stats.load_cache", return_value={}):
        claw.write_meeting([(1, parsed, [{"name": "Horse", "runs": runs}])],
                           tmp_path / date, date, "Test", verbose=False, pit_mode="live")


def query(root, sql):
    with sqlite3.connect(root / store.DB_NAME) as db:
        return db.execute(sql).fetchall()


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
            "import au_formguide_first_seen as s; s.record_formguide(sys.argv[2], '2026-12-01', 'Test', 1, [])")
    subprocess.run([sys.executable, "-c", code, str(ROOT / ".agents/skills/au_racing"), str(source)],
                   env=env, cwd=ROOT, check=True)
    assert (root / store.DB_NAME).exists()


def test_changed_history_is_versioned_even_if_rendered_file_is_unchanged(paths):
    tmp, root = paths
    source = tmp / "form.md"
    source.write_text("same rendered form", encoding="utf-8")
    row = ("Track", "2026-11-01", "2", "1200", "Horse", "1:10.2", "1.5", "Good", "BM64")
    store.record_formguide(source, "2026-12-01", "Test", 1, [row])
    store.record_formguide(source, "2026-12-01", "Test", 1, [(*row[:-1], "BM  64")])
    assert len(query(root, "SELECT * FROM formguide_versions")) == 2
