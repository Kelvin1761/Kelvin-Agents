import csv
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as S


class Log:
    def __init__(self):
        self.warnings, self.events = [], []
    def warn(self, message):
        self.warnings.append(message)
    def step(self, *args, **kwargs):
        self.events.append((args, kwargs))


def write_race(folder, race, value):
    for suffix in ('Logic.json', 'Auto_Analysis.md', 'Auto_Scoring.csv'):
        (folder / f'Race_{race}_{suffix}').write_text(value)


def write_csv(folder, rows):
    (folder / 'Meeting_Auto_Scoring.csv').write_text('race_number,rank,horse_name\n' + rows)


@pytest.mark.parametrize('start,now,expected', [(1300, 1000, 'new'), (1000, 1000, 'old'), (1110, 1000, 'old'), (1150, 1040, 'old')])
def test_freeze_timing_and_csv(tmp_path, monkeypatch, start, now, expected):
    monkeypatch.setattr(S, 'PROJECT_ROOT', tmp_path)
    folder = tmp_path / 'meeting'
    folder.mkdir()
    log = Log()
    write_race(folder, 1, 'old')
    write_race(folder, 2, 'old2')
    write_csv(folder, '1,1,old\n2,1,old2\n')
    S.backup_race_outputs(log, folder)
    write_race(folder, 1, 'new')
    write_race(folder, 2, 'new2')
    write_csv(folder, '1,1,new\n2,1,new2\n')
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': start, '2': 5000}}))
    with patch.object(S.time, 'time', return_value=now):
        S.restore_started_races(log, folder)
    for suffix in ('Logic.json', 'Auto_Analysis.md', 'Auto_Scoring.csv'):
        assert (folder / f'Race_1_{suffix}').read_text() == expected
    with (folder / 'Meeting_Auto_Scoring.csv').open() as f:
        rows = {r['race_number']: r['horse_name'] for r in csv.DictReader(f)}
    assert rows == {'1': expected, '2': 'new2'}
    assert bool(log.events) == (expected == 'old')


@pytest.mark.parametrize('times', [None, {}, {'1': 900}])
def test_missing_times_or_first_analysis(tmp_path, monkeypatch, times):
    monkeypatch.setattr(S, 'PROJECT_ROOT', tmp_path)
    folder = tmp_path / 'meeting'
    folder.mkdir()
    log = Log()
    S.backup_race_outputs(log, folder)
    write_race(folder, 1, 'new')
    if times is not None:
        (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': times}))
    with patch.object(S.time, 'time', return_value=1000):
        S.restore_started_races(log, folder)
    assert (folder / 'Race_1_Logic.json').read_text() == 'new'
    assert bool(log.warnings) == (times != {'1': 900})


def test_pending_backup_survives_new_run_after_interruption(tmp_path):
    folder = tmp_path / 'meeting'
    folder.mkdir()
    write_race(folder, 1, 'original')
    S.backup_race_outputs(Log(), folder)
    pending = folder / '.race_freeze_backup' / 'pending.json'
    assert set(json.loads(pending.read_text())) == {'run_id', 'created_at'}
    write_race(folder, 1, 'rebuilt')
    log = Log()
    S.backup_race_outputs(log, folder)
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': 900}}))
    with patch.object(S.time, 'time', return_value=1000):
        S.restore_started_races(log, folder)
    assert (folder / 'Race_1_Logic.json').read_text() == 'original'
    assert pending.exists()


def test_incomplete_existing_backup_fails_closed(tmp_path):
    folder = tmp_path / 'meeting'
    folder.mkdir()
    (folder / '.race_freeze_backup').mkdir()
    with pytest.raises(ValueError, match='incomplete race freeze backup'):
        S.backup_race_outputs(Log(), folder)


def test_failed_restore_does_not_stop_other_meeting_evidence(tmp_path, monkeypatch):
    bad, good = tmp_path / 'bad', tmp_path / 'good'
    bad.mkdir()
    good.mkdir()
    log = Log()
    log.data = {}
    def restore(_log, folder):
        if folder == bad:
            raise ValueError('CSV mismatch')
    monkeypatch.setattr(S, 'restore_started_races', restore)
    monkeypatch.setattr(S, 'scoring_recommendations', lambda folder: [])
    monkeypatch.setattr(S, 'build_feature_projection', lambda *a, **k: {})
    monkeypatch.setattr(S, 'create_immutable_snapshot', lambda folder, **k: folder / 'snapshot')
    monkeypatch.setattr(S, 'record_prediction_decision_if_configured', lambda **k: {})
    assert S.step_prediction_evidence(log, [bad, good])
    assert 'bad' in log.data['freeze_failed']
    assert any(event[1].get('meetings', [{}])[0].get('meeting') == 'good'
               for event in log.events if event[0][0] == 'prediction-evidence')


def test_bet_list_excludes_failed_meeting(monkeypatch, tmp_path):
    import au_betting as B
    bad, good = tmp_path / 'bad', tmp_path / 'good'
    monkeypatch.setattr(B, '_folders', lambda day: [bad, good])
    called = []
    def meeting_bets(folder, which):
        called.append(folder.name)
        return [], [], []
    monkeypatch.setattr(B, 'meeting_bets', meeting_bets)
    B.bet_list('2026-12-04', 'last', exclude_meetings={'bad'})
    assert called == ['good']
