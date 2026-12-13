import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_wong_choi'))
import learning_snapshot_observer as observer
from tennis_wc.select.learning_seal import default_output_root, seal_run


@pytest.mark.parametrize("override", ['matching', 'stale', 'absent'])
def test_writer_and_witness_follow_configured_data_root(tmp_path, monkeypatch, capsys, override):
    expected = tmp_path / 'new-root' / 'Wong Choi Tennis Analysis'
    old = tmp_path / 'old-root' / 'reports'
    if override != 'absent':
        monkeypatch.setenv('TENNIS_ANALYSIS_OUTPUT_ROOT', str(expected if override == 'matching' else old))
    else:
        monkeypatch.delenv('TENNIS_ANALYSIS_OUTPUT_ROOT', raising=False)
    monkeypatch.delenv('PYTEST_CURRENT_TEST', raising=False)
    monkeypatch.setattr(observer.paths, 'DATA_ROOT', tmp_path / 'new-root')
    monkeypatch.setattr(observer.paths, 'TENNIS_ANALYSIS', tmp_path / 'Wong Choi Tennis Analysis')
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE featured_picks (match_id, prop_id, selection, odds, match_label, run_id, match_date)')
    db.execute('CREATE TABLE featured_shadow_picks (match_id, prop_id, selection, odds, match_label, run_id, match_date, arm)')
    db.execute('CREATE TABLE fixture_observations (id INTEGER PRIMARY KEY, match_id, fixture_json, observed_at)')
    now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
    path = seal_run(db, '2026-12-09', '23:00', 'run1', now, sealed_at=now, published_clock=lambda: now)
    db.close()
    assert path.is_relative_to(expected)
    assert default_output_root() == expected
    assert [p for _, p, _ in observer.manifests(only=('tennis',))] == [path / 'manifest.json']
    warning = capsys.readouterr().err
    if override == 'stale':
        assert str(old) in warning and str(expected) in warning
    else:
        assert not warning
