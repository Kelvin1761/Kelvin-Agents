import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_wong_choi'))
import learning_snapshot_observer as observer
from tennis_wc.select.learning_seal import default_output_root, seal_run


def test_writer_and_witness_follow_configured_data_root(tmp_path, monkeypatch):
    monkeypatch.delenv('TENNIS_ANALYSIS_OUTPUT_ROOT', raising=False)
    monkeypatch.delenv('PYTEST_CURRENT_TEST', raising=False)
    monkeypatch.setattr(observer.paths, 'DATA_ROOT', tmp_path)
    monkeypatch.setattr(observer.paths, 'TENNIS_ANALYSIS', tmp_path / 'Wong Choi Tennis Analysis')
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE featured_picks (match_id, prop_id, selection, odds, match_label, run_id, match_date)')
    db.execute('CREATE TABLE featured_shadow_picks (match_id, prop_id, selection, odds, match_label, run_id, match_date, arm)')
    db.execute('CREATE TABLE fixture_observations (id INTEGER PRIMARY KEY, match_id, fixture_json, observed_at)')
    now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
    path = seal_run(db, '2026-12-09', '23:00', 'run1', now, sealed_at=now, published_clock=lambda: now)
    db.close()
    assert path.is_relative_to(default_output_root())
    assert [p for _, p, _ in observer.manifests(only=('tennis',))] == [path / 'manifest.json']


def test_override_within_root_shared_and_external_rejected(tmp_path, monkeypatch):
    monkeypatch.delenv('PYTEST_CURRENT_TEST', raising=False)
    monkeypatch.setattr(observer.paths, 'DATA_ROOT', tmp_path)
    monkeypatch.setenv('TENNIS_ANALYSIS_OUTPUT_ROOT', str(tmp_path / 'alternate'))
    manifest = default_output_root() / '2026-12-09/Learning_Snapshots/run/version/manifest.json'
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{}')
    assert [p for _, p, _ in observer.manifests(only=('tennis',))] == [manifest]
    monkeypatch.setenv('TENNIS_ANALYSIS_OUTPUT_ROOT', str(tmp_path.parent / 'outside'))
    with pytest.raises(ValueError, match='inside WONGCHOI_DATA_ROOT'):
        default_output_root()
    with pytest.raises(ValueError, match='inside WONGCHOI_DATA_ROOT'):
        list(observer.manifests(only=('tennis',)))
