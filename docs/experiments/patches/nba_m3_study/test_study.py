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


def test_choose_snapshot_uses_latest_and_enforces_age_and_quality():
    day = date(2026, 11, 1)
    def row(hour, minute=0, **changes):
        result = {'captured_sydney': f'2026-11-01T{hour:02}:{minute:02}:00+11:00',
                  'status': 'complete', 'injuries_present': True}
        result.update(changes)
        return result
    assert study.choose_snapshot(day, [row(8, 59), row(21, 1)]) is None
    assert study.choose_snapshot(day, [row(9), row(20), row(21, status='failed')]) == row(20)
    assert study.choose_snapshot(day, [row(21, injuries_present=False), row(9)]) == row(9)
    assert study.choose_snapshot(day, [row(21)]) == row(21)
