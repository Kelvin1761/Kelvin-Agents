import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nba_postponed_void import read, resolve, sweep


def test_absent_event_is_not_positive_evidence(tmp_path):
    tip = datetime(2026, 12, 1, tzinfo=timezone.utc)
    result = sweep(tmp_path, tip + timedelta(hours=49), schedule={'BOS_NYK': tip}, espn_status={})
    assert result['added'] == 0
    assert result['unconfirmed'] == ['BOS_NYK']
    assert read(tmp_path) == {}


def test_positive_identified_status_requires_48_hours(tmp_path):
    tip = datetime(2026, 12, 1, tzinfo=timezone.utc)
    status = {'BOS_NYK': {'status_name': 'STATUS_POSTPONED', 'event_id': '401'}}
    assert sweep(tmp_path, tip + timedelta(hours=47), schedule={'BOS_NYK': tip}, espn_status=status)['added'] == 0
    assert sweep(tmp_path, tip + timedelta(hours=48), schedule={'BOS_NYK': tip}, espn_status=status)['added'] == 1
    assert read(tmp_path)['BOS_NYK']['espn_event_id'] == '401'


def test_resolver_detects_game_level_conflict(tmp_path):
    (tmp_path / 'Postponed_Voids.json').write_text(json.dumps({'BOS_NYK': {}}))
    row = {'row_type': 'settlement', 'game_tag': 'BOS_NYK', 'outcome': 'miss', 'actual': 10,
           'results_sha256': 'a' * 64, 'settled_at': '2026-01-01T00:00:00Z'}
    assert resolve(tmp_path, 'BOS_NYK', [row]) == 'conflict'
    assert resolve(tmp_path, 'BOS_NYK', []) == 'void'
    assert resolve(tmp_path, 'LAL_GSW', [row]) == 'normal'


def test_failed_refresh_preserves_archived_brief_and_skips_sweep(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import nba_postponed_void
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import nba_daily_schedule as schedule
    brief = tmp_path / 'Results_Brief_2026-11-30.json'
    original = b'{"archived": true}\n'
    brief.write_bytes(original)
    monkeypatch.setattr(schedule, 'load_espn_event_status', lambda day: ({}, True))
    monkeypatch.setattr(schedule, '_run', lambda *args, **kwargs: SimpleNamespace(returncode=1))
    monkeypatch.setattr(nba_postponed_void, 'sweep', lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('sweep ran')))
    steps = []
    schedule._sweep_postponed(tmp_path, '2026-12-01', SimpleNamespace(step=lambda *a, **kw: steps.append((a, kw))))
    assert brief.read_bytes() == original
    assert steps[-1][1]['reason'] == 'results_fetch_failed'


def test_archive_void_validator_checks_date_counts_and_postponed_rows(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'nba_reflector' / 'scripts'))
    import nba_daily_review_archive as archive
    (tmp_path / 'Postponed_Voids.json').write_text(json.dumps({'BOS_NYK': {
        'void_reason': 'postponed_no_result', 'rule': '48h',
        'tip_utc': '2026-11-30T00:00:00Z', 'decided_at_utc': '2026-12-02T00:00:00Z'}}))
    path = tmp_path / 'Results_Brief_2026-11-30.json'
    names = ['Game_BOS_NYK_Full_Analysis.md']
    game = {'status': 'Postponed', 'away': {'team': 'BOS'}, 'home': {'team': 'NYK'}}
    brief = {'_version': 'RESULTS_BRIEF_V1', 'date': '2026-11-30', 'total_games': 1, 'games': [game]}
    path.write_text(json.dumps(brief))
    assert archive.results_are_final(path, report_names=names) == (True, 'all_games_postponed_void')
    for field, value in [('date', '2026-11-29'), ('total_games', 0)]:
        path.write_text(json.dumps({**brief, field: value}))
        assert not archive.results_are_final(path, report_names=names)[0]
    path.write_text(json.dumps({**brief, 'games': [], 'total_games': 0}))
    assert archive.results_are_final(path, report_names=names)[0]
