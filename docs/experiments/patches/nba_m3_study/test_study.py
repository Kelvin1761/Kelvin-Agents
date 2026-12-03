import importlib.util
import json
from datetime import date
from pathlib import Path

spec = importlib.util.spec_from_file_location('m3_study', Path(__file__).with_name('study.py'))
study = importlib.util.module_from_spec(spec)
spec.loader.exec_module(study)


def test_dev_dates_exclude_holdout():
    assert study.in_dev(date(2026, 2, 8))
    assert not study.in_dev(date(2026, 2, 9))
    assert not study.in_dev(date(2026, 10, 22))


def test_snapshot_capture_time_is_checked(tmp_path, monkeypatch):
    folder = tmp_path / '2026-11-01'
    folder.mkdir()
    (folder / 'manifest.json').write_text(json.dumps({'day': '2026-11-01',
        'captured_at': '2026-10-31T14:28:14+00:00', 'status': 'complete'}))
    monkeypatch.setattr(study, 'SNAPSHOTS', tmp_path)
    rows = study.audit_snapshots()
    assert len(rows) == 1
    assert rows[0]['captured_sydney'].startswith('2026-11-01T01:28:14')
    assert not rows[0]['exact_2100']
