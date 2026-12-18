import json
import pytest
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_exotic_shadow as shadow


@pytest.fixture(autouse=True)
def fixed_shadow_clock(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 19, 10, 30, tzinfo=tz)

    monkeypatch.setattr(shadow, 'datetime', Clock)
    monkeypatch.setattr(shadow.time, 'time', lambda: 1000000.0)


def test_seal_is_immutable_and_unsealed_updates(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-19 Venue Race 1-2'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(shadow.exotic.early, 'odds_index', lambda *_: {})
    state = {'calls': []}
    def race(_, no, now):
        state['calls'].append(no)
        return {'status': 'ok' if no == 1 else 'incomplete_prices', 'quote_captured_at': now.isoformat(),
                'odds_sha256': 'abc', 'race_start': now.replace(hour=12).isoformat(), 'lambdas': {'lambda2': .8}, 'Q': [{'combo': ['1', '2'], 'p': .2}]}
    monkeypatch.setattr(shadow.exotic, 'race_exotics', race)
    first = shadow.run_for_meeting(meeting, now, clock=lambda: now)
    state['calls'].clear()
    second = shadow.run_for_meeting(meeting, now.replace(minute=31), clock=lambda: now.replace(minute=31))
    assert second['races']['1'] == first['races']['1']
    assert state['calls'] == [2]
    assert second['races']['1']['Q'][0]['price'] is None
    assert json.loads((meeting / 'AU_Exotic_Shadow.json').read_text()) == second


def test_scheduler_failure_is_logged(monkeypatch, tmp_path):
    import au_daily_schedule as schedule
    from datetime import date
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 19, 10, 31, tzinfo=tz)
    class RunLog:
        def __init__(self):
            self.steps = []
        def step(self, *args, **kwargs):
            self.steps.append(args)
    (tmp_path / '2026-12-19 Venue Race 1-2').mkdir()
    monkeypatch.setattr(schedule, 'datetime', Clock)
    monkeypatch.setattr(schedule, 'AU_RACING', tmp_path)
    monkeypatch.setattr(schedule, 'log', lambda *_: None)
    def timeout(cmd, *, timeout):
        assert timeout == 120
        assert cmd[-1].endswith('au_exotic_shadow.py')
        return 124, 'TIMEOUT after 120s'
    monkeypatch.setattr(schedule, 'run_cmd', timeout)
    log = RunLog()
    schedule.step_exotic_shadow(log, date(2026, 12, 19))
    assert log.steps == [('exotic-shadow', 'failed')]


def test_worker_runs_only_after_cutoff_and_throttles(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-19 Venue Race 1-2'
    meeting.mkdir()
    seen = []
    def seal(path, now, *, outcome):
        seen.append(path)
        outcome['sealed'] += 1
    monkeypatch.setattr(shadow, 'run_for_meeting', seal)
    before = datetime(2026, 12, 19, 10, 29, tzinfo=ZoneInfo('Australia/Sydney'))
    assert shadow.worker(tmp_path, before) == 'skipped_before_cutoff'
    assert not seen
    after = before.replace(minute=30)
    assert shadow.worker(tmp_path, after) == 'sealed'
    assert seen == [meeting]
    assert shadow.worker(tmp_path, after) == 'skipped_throttled'


def test_worker_retries_after_race_failure(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-19 Venue Race 1-1'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(shadow.exotic.early, 'odds_index', lambda *_: {})
    calls = []
    def race(_, no, at):
        calls.append(no)
        if len(calls) == 1:
            raise ValueError('temporary failure')
        return {'status': 'ok', 'quote_captured_at': at.isoformat(),
                'odds_sha256': 'abc', 'race_start': at.replace(hour=12).isoformat()}
    monkeypatch.setattr(shadow.exotic, 'race_exotics', race)
    assert shadow.worker(tmp_path, now) == 'failed'
    assert shadow.worker(tmp_path, now) == 'sealed'
    assert len(calls) == 2


def test_scheduler_logs_busy_as_skipped(monkeypatch):
    import au_daily_schedule as schedule
    from datetime import date
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 19, 10, 31, tzinfo=tz)
    class RunLog:
        def __init__(self):
            self.steps = []
        def step(self, *args, **kwargs):
            self.steps.append(args)
    monkeypatch.setattr(schedule, 'datetime', Clock)
    monkeypatch.setattr(schedule, 'run_cmd', lambda *args, **kwargs: (0, '{"status": "skipped_busy"}'))
    log = RunLog()
    schedule.step_exotic_shadow(log, date(2026, 12, 19))
    assert log.steps == [('exotic-shadow', 'skipped_busy')]


def test_each_race_is_persisted_and_errors_are_isolated(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-19 Venue Race 1-3'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(shadow.exotic.early, 'odds_index', lambda *_: {})
    def race(_, no, now):
        if no == 2:
            assert json.loads((meeting / 'AU_Exotic_Shadow.json').read_text())['races']['1']['sealed_at']
            raise ValueError('broken race')
        return {'status': 'ok', 'quote_captured_at': now.isoformat(), 'odds_sha256': 'abc', 'race_start': now.replace(hour=12).isoformat()}
    monkeypatch.setattr(shadow.exotic, 'race_exotics', race)
    result = shadow.run_for_meeting(meeting, now, clock=lambda: now)
    assert result['races']['2']['status'] == 'error'
    assert result['races']['3']['sealed_at']


def test_meeting_lock_times_out(tmp_path):
    import fcntl
    meeting = tmp_path / '2026-12-19 Venue Race 1-1'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    with (meeting / '.au_exotic_shadow.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        import pytest
        with pytest.raises(TimeoutError):
            shadow.run_for_meeting(meeting, now, lock_timeout=0)


def test_crossing_start_during_calculation_or_write_never_seals(tmp_path, monkeypatch):
    from datetime import timedelta
    meeting = tmp_path / '2026-12-19 Venue Race 1-2'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    start = now + timedelta(seconds=1)
    monkeypatch.setattr(shadow.exotic.early, 'odds_index', lambda *_: {})
    seen = []
    def race(_, no, at):
        seen.append(at)
        return {'status': 'ok', 'quote_captured_at': at.isoformat(),
                'odds_sha256': 'abc', 'race_start': start.isoformat()}
    monkeypatch.setattr(shadow.exotic, 'race_exotics', race)
    moments = iter([now, now, start, start, start])
    result = shadow.run_for_meeting(meeting, now, clock=lambda: next(moments))
    assert [r['reason'] for r in result['races'].values()] == ['after_jump', 'after_jump']
    assert seen == [now, start]
    assert not any('sealed_at' in r for r in result['races'].values())


@pytest.mark.parametrize('failure', ['unavailable', 'error'])
def test_worker_retries_failed_race_even_when_another_seals(tmp_path, monkeypatch, failure):
    meeting = tmp_path / '2026-12-19 Venue Race 1-2'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(shadow.exotic.early, 'odds_index', lambda *_: {})
    calls = []

    def race(_, no, at):
        calls.append(no)
        if no == 2 and calls.count(2) == 1:
            if failure == 'error':
                raise OSError('temporary failure')
            return {'status': 'unavailable', 'reason': 'input_or_cache_unavailable'}
        return {'status': 'ok', 'quote_captured_at': at.isoformat(),
                'odds_sha256': 'abc', 'race_start': at.replace(hour=12).isoformat()}

    monkeypatch.setattr(shadow.exotic, 'race_exotics', race)
    assert shadow.worker(tmp_path, now) == 'failed'
    assert shadow.worker(tmp_path, now) == 'sealed'
    assert calls == [1, 2, 2]
    assert shadow.worker(tmp_path, now) == 'skipped_throttled'


def test_after_jump_does_not_mark_batch_failed(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-19 Venue Race 1-2'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(shadow.exotic.early, 'odds_index', lambda *_: {})
    monkeypatch.setattr(shadow.exotic, 'race_exotics', lambda _, no, at:
                        {'status': 'unavailable', 'reason': 'after_jump'} if no == 2 else
                        {'status': 'ok', 'quote_captured_at': at.isoformat(),
                         'odds_sha256': 'abc', 'race_start': at.replace(hour=12).isoformat()})
    assert shadow.worker(tmp_path, now) == 'sealed'
    assert shadow.worker(tmp_path, now) == 'skipped_throttled'


def test_seal_records_first_snapshot_topn_and_available_ev(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-19 Venue Race 1-1'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    odds = tmp_path / 'Odds.json'
    first = {'captured_at': now.replace(hour=9).isoformat(), 'races': {'1': {'1': {}}},
             'topn': {'1': {'1': {'top2': 1.2, 'top3': 1.05, 'top4': 1.02}}},
             'topn_captured_at': {'1': now.replace(hour=8, minute=58).isoformat()}}
    later = {'captured_at': now.replace(hour=10).isoformat(), 'races': {'1': {'1': {}}},
             'topn': {'1': {'1': {'top2': 9}}}, 'topn_captured_at': {'1': now.replace(hour=10).isoformat()}}
    evidence = {'sha256': 'abc', 'document': {'snapshots': [later, first]}}
    monkeypatch.setattr(shadow.exotic.early, 'odds_index', lambda *_: {meeting.name: odds})
    monkeypatch.setattr(shadow.exotic, '_odds_evidence', lambda _: evidence)
    monkeypatch.setattr(shadow.exotic, 'race_exotics', lambda *args: {
        'status': 'ok', 'quote_captured_at': now.isoformat(), 'odds_sha256': 'abc',
        'race_start': now.replace(hour=12).isoformat(), 'source': 'stage2', 'field_source': 'sb_status',
        'runners': [{'no': str(i), 'p_place': .6} for i in range(1, 9)]})
    result = shadow.run_for_meeting(meeting, now, clock=lambda: now)['races']['1']
    topn = result['topn']
    assert topn['captured_at'] == first['topn_captured_at']['1']  # quote time, not file time
    assert topn['snapshot_at'] == first['captured_at']
    for label in ('top2', 'top3', 'top4'):
        assert topn['runners']['1'][label]['ev'] is None
        assert topn['runners']['1'][label]['ev_reason'] == 'probability_after_price'
    result['quote_captured_at'] = '2026-12-18T21:55:00+00:00'  # 08:55 Sydney, before the 08:58 quote
    aligned = shadow._first_topn(evidence, 1, now, now.replace(hour=12), result)
    assert aligned['runners']['1']['top3']['ev'] == pytest.approx(.6 * 1.05 - 1)
    assert aligned['runners']['1']['top2']['ev_reason'] == 'probability_unavailable'
    result['field_source'] = 'racecard'
    assert shadow._first_topn(evidence, 1, now, now.replace(hour=12), result)['runners']['1']['top3']['ev_reason'] == 'field_time_unavailable'
    result['field_source'] = 'sb_status'
    result['quote_captured_at'] = '2026-12-19T09:00:00'
    assert shadow._first_topn(evidence, 1, now, now.replace(hour=12), result)['runners']['1']['top3']['ev_reason'] == 'probability_time_unavailable'
    # Probability newer than the quote but older than the file write must not pass (Astra r2).
    result['quote_captured_at'] = '2026-12-18T21:59:00+00:00'  # 08:59 > 08:58 quote
    assert shadow._first_topn(evidence, 1, now, now.replace(hour=12), result)['runners']['1']['top3']['ev_reason'] == 'probability_after_price'
    del first['topn_captured_at']
    assert shadow._first_topn(evidence, 1, now, now.replace(hour=12), result) is None
    del first['topn']
    assert shadow._first_topn(evidence, 1, now, now.replace(hour=12), result) is None
