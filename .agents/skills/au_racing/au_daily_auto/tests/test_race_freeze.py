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


# ── r3 餘下三樣 ────────────────────────────────────────────────────────────
def _snapshot(folder, name='20261204T000000.000000+0000-aaaa', logic=None):
    snap = folder / '_prediction_snapshots' / name
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text('{}')
    for race, value in (logic or {}).items():
        for suffix in ('Logic.json', 'Auto_Analysis.md', 'Auto_Scoring.csv'):
            (snap / f'Race_{race}_{suffix}').write_text(value)
    return snap


def _evidence_env(monkeypatch, recs):
    seen = {}
    monkeypatch.setattr(S, 'scoring_recommendations', lambda folder: list(recs))
    monkeypatch.setattr(S, 'build_feature_projection', lambda *a, **k: {})

    def create(folder, **k):
        seen['recommendations'] = k['recommendations']
        return folder / 'new_snapshot'
    monkeypatch.setattr(S, 'create_immutable_snapshot', create)
    monkeypatch.setattr(S, 'record_prediction_decision_if_configured', lambda **k: {'status': 'created'})
    return seen


def _frozen_meeting(tmp_path, monkeypatch, now=1000, starts=None):
    monkeypatch.setattr(S, 'PROJECT_ROOT', tmp_path)
    folder = tmp_path / 'meeting'
    folder.mkdir()
    log = Log()
    log.data = {}
    write_race(folder, 1, 'old')
    write_race(folder, 2, 'old2')
    write_csv(folder, '1,1,old\n2,1,old2\n')
    S.backup_race_outputs(log, folder)
    write_race(folder, 1, 'new')
    write_race(folder, 2, 'new2')
    write_csv(folder, '1,1,new\n2,1,new2\n')
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': starts or {'1': 900, '2': 5000}}))
    return folder, log


def test_frozen_race_gets_no_new_evidence_partial(tmp_path, monkeypatch):
    folder, log = _frozen_meeting(tmp_path, monkeypatch)
    _snapshot(folder, logic={1: 'old'})
    seen = _evidence_env(monkeypatch, [{'race': '1', 'rank': 1}, {'race': '2', 'rank': 1}])
    with patch.object(S.time, 'time', return_value=1000):
        assert S.step_prediction_evidence(log, [folder])
    assert seen['recommendations'] == [{'race': '2', 'rank': 1}]
    assert log.data['race_freeze']['meeting']['frozen'] == [1]
    # 舊 snapshot 完全冇被郁
    assert sorted(p.name for p in (folder / '_prediction_snapshots').iterdir()) == ['20261204T000000.000000+0000-aaaa']


def test_all_frozen_reuses_latest_snapshot_and_writes_nothing(tmp_path, monkeypatch):
    folder, log = _frozen_meeting(tmp_path, monkeypatch, starts={'1': 900, '2': 900})
    old = _snapshot(folder, logic={1: 'old', 2: 'old2'})
    seen = _evidence_env(monkeypatch, [{'race': '1', 'rank': 1}, {'race': '2', 'rank': 1}])
    with patch.object(S.time, 'time', return_value=1000):
        assert S.step_prediction_evidence(log, [folder])
    assert 'recommendations' not in seen  # create_immutable_snapshot 冇被叫
    receipt = [e[1]['meetings'][0] for e in log.events if e[0][0] == 'prediction-evidence'][0]
    assert receipt['snapshot'] == str(old) and receipt['status'] == 'frozen_reused'
    assert any(e[0] == ('race-freeze', 'evidence_reused') for e in log.events)


def test_frozen_without_earlier_snapshot_or_mismatch_is_quarantined(tmp_path, monkeypatch):
    folder, log = _frozen_meeting(tmp_path, monkeypatch, starts={'1': 900, '2': 900})
    _evidence_env(monkeypatch, [{'race': '1', 'rank': 1}, {'race': '2', 'rank': 1}])
    with patch.object(S.time, 'time', return_value=1000):
        S.step_prediction_evidence(log, [folder])
    assert 'no earlier sealed snapshot' in log.data['freeze_failed']['meeting']
    (tmp_path / 'b').mkdir()
    folder2, log2 = _frozen_meeting(tmp_path / 'b', monkeypatch, starts={'1': 900, '2': 900})
    _snapshot(folder2, logic={1: 'DIFFERENT', 2: 'old2'})
    with patch.object(S.time, 'time', return_value=1000):
        S.step_prediction_evidence(log2, [folder2])
    assert '唔一致' in log2.data['freeze_failed']['meeting']


def test_unfrozen_meeting_still_writes_full_evidence(tmp_path, monkeypatch):
    folder, log = _frozen_meeting(tmp_path, monkeypatch)
    seen = _evidence_env(monkeypatch, [{'race': '1', 'rank': 1}, {'race': '2', 'rank': 1}])
    with patch.object(S.time, 'time', return_value=100):
        assert S.step_prediction_evidence(log, [folder])
    assert len(seen['recommendations']) == 2


def test_backup_released_only_after_successful_publish(tmp_path):
    folder = tmp_path / 'meeting'
    folder.mkdir()
    write_race(folder, 1, 'x')
    log = Log()
    log.data = {}
    S.backup_race_outputs(log, folder)
    backup = folder / '.race_freeze_backup'
    assert S.release_race_freeze_backups(log, [folder], published=False) == [] and backup.exists()
    log.data['publication_rejected'] = {'meeting': 'x'}
    assert S.release_race_freeze_backups(log, [folder], published=True) == [] and backup.exists()
    log.data = {'freeze_failed': {'meeting': 'x'}}
    assert S.release_race_freeze_backups(log, [folder], published=True) == [] and backup.exists()
    log.data = {}
    assert S.release_race_freeze_backups(log, [folder], published=True) == ['meeting']
    assert not backup.exists()
    # 冇喺今次 run 做過備份嘅場次（舊 pending）唔會被刪
    log2 = Log()
    log2.data = {}
    (folder / '.race_freeze_backup').mkdir()
    assert S.release_race_freeze_backups(log2, [folder], published=True) == []
    assert backup.exists()


def _job(tmp_path, live_value, copy_value, starts):
    import au_progressive_publish as P
    live = tmp_path / 'live'
    live.mkdir()
    write_race(live, 1, 'orig')
    S.backup_race_outputs(Log(), live)
    (live / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': starts}))
    copy = tmp_path / 'copy'
    copy.mkdir()
    write_race(copy, 1, copy_value)
    return P, {'source_folder': str(live), 'folder': str(copy)}


@pytest.mark.parametrize('copy_value,start,now,late', [
    ('rebuilt', 900, 1000, [1]),     # 入隊後先開跑，重算版同備份唔同 -> 擋
    ('orig', 900, 1000, []),         # 內容同開跑前一樣 -> 放行
    ('rebuilt', 5000, 1000, []),     # 未開跑 -> 放行
    ('rebuilt', 1100, 1000, [1]),    # 120 秒緩衝內 -> 擋
])
def test_publisher_rechecks_start_time_before_upload(tmp_path, copy_value, start, now, late):
    P, job = _job(tmp_path, 'x', copy_value, {'1': start})
    assert P.late_started_changes(S, job, now=now) == late


def test_publisher_no_backup_or_bad_times_is_noop(tmp_path):
    P, job = _job(tmp_path, 'x', 'rebuilt', {'1': 900})
    (tmp_path / 'live' / S.RACE_START_TIMES_FILE).write_text('{"races": []}')
    assert P.late_started_changes(S, job, now=1000) == []
    import shutil
    shutil.rmtree(tmp_path / 'live' / '.race_freeze_backup')
    assert P.late_started_changes(S, job, now=1000) == []


def test_publish_batch_rejects_late_job_and_skips_dashboard(tmp_path, monkeypatch):
    P, job = _job(tmp_path, 'x', 'rebuilt', {'1': 900})
    job.update(digest='irrelevant', meeting='copy')
    rejected = []
    class FakeSchedule:
        RACE_START_TIMES_FILE = S.RACE_START_TIMES_FILE
        WORK_DIR = None
        class RunLog:
            def __init__(self, *a, **k):
                self.data = {}
                self.path = tmp_path / 'log.json'
            def flush(self): pass
            def error(self, *a): pass
        @staticmethod
        def reject_publication(log, folder, reason):
            log.data.setdefault('publication_rejected', {})[folder.name] = reason
            rejected.append(reason)
        @staticmethod
        def step_dashboard(log, valid, *a, **k):
            assert valid == []
            return True
    monkeypatch.setattr(P.time, 'time', lambda: 1000)
    from datetime import date
    (tmp_path / 'root').mkdir()
    result = P.publish_batch(FakeSchedule, tmp_path / 'root', [job], [], 1, date(2026, 12, 4))
    assert result['rejected'] == {'copy': rejected[0]} and 'started after queueing' in rejected[0]
