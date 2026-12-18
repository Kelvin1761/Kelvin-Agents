import json
from datetime import date
import coverage as audit


def test_cutoff_and_snapshot_selection(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, 'START', date(2026, 12, 7))
    monkeypatch.setattr(audit, 'END', date(2026, 12, 7))
    snapshot = tmp_path / '2026-12-07 NBA Analysis' / '_prediction_snapshots' / 'one'
    snapshot.mkdir(parents=True)
    (snapshot / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-06T21:05:00+11:00', 'snapshot_role': 'production', 'target_date': '2026-12-07', 'game_tags': ['A_B']}))
    (snapshot / 'nba_game_data_A_B.json').write_text(json.dumps({'minutes_context': {'status': 'available', 'teams': {'A': {}}}}))
    later = tmp_path / '2026-12-08 NBA Analysis' / '_prediction_snapshots' / 'one'
    later.mkdir(parents=True)
    (later / 'manifest.json').write_text('invalid and must not be read')
    result = audit.scan(tmp_path)
    assert result['2026-27_snapshot_days'] == 1
    assert result['2026-27_s2_present_unverified'] == 1
    assert 'invalid_manifest' not in result
