import json
import pytest
import sys
import subprocess
import os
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
    monkeypatch.setattr(shadow.subprocess, 'run', lambda *args, **kwargs: None)


def test_seal_is_immutable_and_unsealed_updates(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-19 Venue Race 1-2'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(shadow.exotic.early, 'odds_index', lambda *_: {})
    monkeypatch.setattr(shadow, '_price_combinations', lambda *args: None)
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


def test_combo_quote_sealed_and_time_rules(tmp_path, monkeypatch):
    import sb_exotic_price as sb
    meeting = tmp_path / '2026-12-19 Venue Race 1-1'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(shadow.exotic.early, 'odds_index', lambda *_: {})
    monkeypatch.setattr(sb, 'racecard', lambda *args, **kwargs: {})
    class Quoter:
        def __init__(self, *args, **kwargs): self.count = 0
        def quote(self, *args):
            self.count += 1
            return {'price': 8.25, 'quotation_id': 'id', 'price_captured_at': now.isoformat()}, None
    monkeypatch.setattr(sb, 'Quoter', Quoter)
    base = {'status': 'ok', 'quote_captured_at': now.isoformat(), 'odds_sha256': 'abc',
            'race_start': now.replace(hour=12).isoformat(), 'field_source': 'sb_status',
            'Q': [{'combo': ['1', '2'], 'p': .2}]}
    monkeypatch.setattr(shadow.exotic, 'race_exotics', lambda *args: base.copy())
    sealed = shadow.run_for_meeting(meeting, now, clock=lambda: now)
    assert sealed['races']['1']['Q'][0]['price'] is None
    shadow.supplement_prices([meeting], clock=lambda: now)
    combo = json.loads((meeting / 'AU_Exotic_Shadow.json').read_text())['races']['1']['Q'][0]
    assert combo['price'] == 8.25 and combo['quotation_id'] == 'id'
    assert combo['ev'] == pytest.approx(.65) and combo['bonus_conversion'] == pytest.approx(1.45)
    result = dict(base, sealed_at=now.isoformat(), quote_captured_at=now.replace(minute=31).isoformat(), Q=[{'combo': ['1', '2'], 'p': .2}])
    shadow._price_combinations(result, meeting, 1, now.replace(hour=12), lambda: now)
    assert result['Q'][0]['ev'] is None and result['Q'][0]['ev_reason'] == 'probability_after_price'


def test_clean_subprocess_import_and_optional_missing_price_module(tmp_path):
    # Isolated interpreter has no pytest-added AU paths.
    script = Path(shadow.__file__).resolve()
    code = """import importlib.util, pathlib, sys
p = pathlib.Path(sys.argv[1])
spec = importlib.util.spec_from_file_location('isolated_shadow', p)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
from datetime import datetime, timezone, timedelta
now = datetime.now(timezone.utc)
r = {'sealed_at': now.isoformat(), 'Q': [{'combo': ['1','2'], 'price': None}]}
sys.path.insert(0, str(p.parent.parent))
import sb_exotic_price
sys.path.remove(str(p.parent.parent))
del sys.modules['sb_exotic_price']
class Block:
    def find_spec(self, fullname, *args):
        if fullname == 'sb_exotic_price': raise ImportError('blocked for test')
sys.meta_path.insert(0, Block())
m._price_combinations(r, pathlib.Path('2026-12-19 Venue Race 1-1'), 1, now + timedelta(hours=1), lambda: now)
assert 'ImportError' in r['Q'][0]['price_reason']
sys.meta_path.pop(0)
sys.path.remove(str(p.parent.parent))
import requests
from unittest.mock import patch
with patch.object(requests, 'get', side_effect=RuntimeError('offline')):
    m._price_combinations(r, pathlib.Path('2026-12-19 Venue Race 1-1'), 1, now + timedelta(hours=1), lambda: now)
assert 'RuntimeError: offline' in r['Q'][0]['price_reason']
"""
    # Popen avoids the worker subprocess mock in this test module.
    proc = subprocess.Popen([sys.executable, '-c', code, str(script)], cwd=script.parent,
                            env={k: v for k, v in os.environ.items() if k != 'PYTHONPATH'},
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 0, (out, err)


def test_supplement_after_jump_preserves_sealed_fields(tmp_path):
    meeting = tmp_path / '2026-12-19 Venue Race 1-1'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    race = {'sealed_at': now.isoformat(), 'race_start': now.isoformat(), 'other': {'unchanged': 1},
            'Q': [{'combo': ['1', '2'], 'p': .2, 'price': None}]}
    path = meeting / 'AU_Exotic_Shadow.json'
    path.write_text(json.dumps({'races': {'1': race}, 'generated_at': 'unchanged'}))
    shadow.supplement_prices([meeting], clock=lambda: now)
    updated = json.loads(path.read_text())
    assert updated['generated_at'] == 'unchanged'
    assert updated['races']['1']['other'] == race['other']
    assert updated['races']['1']['Q'][0] == dict(race['Q'][0], price_reason='after_jump')


def test_worker_limits_supplement_to_scheduler_time_left(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-19 Venue Race 1-1'
    meeting.mkdir()
    (meeting / 'AU_Exotic_Shadow.json').write_text('{}')
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    ticks = iter([0, 100])
    monkeypatch.setattr(shadow.time, 'monotonic', lambda: next(ticks))
    monkeypatch.setattr(shadow, 'run_for_meeting', lambda *args, **kwargs: None)
    calls = []
    monkeypatch.setattr(shadow.subprocess, 'run', lambda *args, **kwargs: calls.append(kwargs))
    assert shadow.worker(tmp_path, now) == 'skipped_no_seal'
    assert calls[0]['timeout'] == 10


def test_quote_cap_spans_supplement_rounds_and_rejects_post_jump_price(monkeypatch):
    """Astra r2: the 3-quote cap is per race across rounds; a price quoted at/after the jump is dropped."""
    import sb_exotic_price as sb
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    start = now.replace(hour=12)
    posts = []
    monkeypatch.setattr(sb, 'racecard', lambda *args, **kwargs: {})
    class Failing:
        def __init__(self, *args, max_requests=3, **kwargs): self.count, self.cap = 0, max_requests
        def quote(self, *args):
            if self.count >= self.cap:
                return None, 'request_limit'
            self.count += 1
            posts.append(1)
            return None, 'HTTPError: 500'
    monkeypatch.setattr(sb, 'Quoter', Failing)
    result = {'sealed_at': now.isoformat(), 'quote_captured_at': now.isoformat(),
              'Q': [{'combo': ['1', '2'], 'price': None}, {'combo': ['1', '3'], 'price': None}]}
    meeting = Path('2026-12-19 Venue Race 1-1')
    for _ in range(3):
        shadow._price_combinations(result, meeting, 1, start, lambda: now)
    assert len(posts) == 3 and result['quote_attempts'] == 3
    assert {c['price_reason'] for c in result['Q']} == {'request_limit'}

    class Late:
        def __init__(self, *args, **kwargs): self.count = 0
        def quote(self, *args):
            self.count += 1
            return {'price': 9.0, 'quotation_id': 'x', 'price_captured_at': start.isoformat()}, None
    monkeypatch.setattr(sb, 'Quoter', Late)
    late = {'sealed_at': now.isoformat(), 'quote_captured_at': now.isoformat(), 'Q': [{'combo': ['1', '2'], 'price': None}]}
    shadow._price_combinations(late, meeting, 1, start, lambda: now)
    assert late['Q'][0]['price'] is None and late['Q'][0]['price_reason'] == 'after_jump'


def test_quote_attempt_is_persisted_before_post(tmp_path, monkeypatch):
    """Astra r3: a worker killed mid-POST must not lose the attempt count."""
    import sb_exotic_price as sb
    meeting = tmp_path / '2026-12-19 Venue Race 1-1'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    race = {'sealed_at': now.isoformat(), 'quote_captured_at': now.isoformat(),
            'race_start': now.replace(hour=12).isoformat(), 'Q': [{'combo': ['1', '2'], 'price': None}]}
    path = meeting / 'AU_Exotic_Shadow.json'
    path.write_text(json.dumps({'races': {'1': race}}))
    monkeypatch.setattr(sb, 'racecard', lambda *args, **kwargs: {})
    seen = []
    class Killed:
        def __init__(self, *args, **kwargs): self.count = 0
        def quote(self, *args):
            seen.append(json.loads(path.read_text())['races']['1'].get('quote_attempts'))
            self.count += 1
            raise KeyboardInterrupt  # simulates the worker being killed mid-request
    monkeypatch.setattr(sb, 'Quoter', Killed)
    with pytest.raises(KeyboardInterrupt):
        shadow.supplement_prices([meeting], clock=lambda: now)
    assert seen == [1]
    assert json.loads(path.read_text())['races']['1']['quote_attempts'] == 1


@pytest.mark.parametrize('used', [0, 1, 2, 3])
def test_every_durable_reservation_respects_quote_cap(monkeypatch, used):
    import sb_exotic_price as sb
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    start = now.replace(hour=12)
    race = {'sealed_at': now.isoformat(), 'quote_captured_at': now.isoformat(),
            'quote_attempts': used, 'Q': [{'combo': ['1', str(i)]} for i in range(2, 7)]}
    reserved, posts = [], []
    monkeypatch.setattr(sb, 'racecard', lambda *args, **kwargs: {})

    class Unavailable:
        def __init__(self, *args, max_requests, **kwargs):
            self.count, self.max_requests = 0, max_requests

        def quote(self, *args):
            if self.count >= self.max_requests:
                return None, 'request_limit'
            self.count += 1
            posts.append(reserved[-1])
            return None, 'http_503'

    monkeypatch.setattr(sb, 'Quoter', Unavailable)
    for at in (now, now, start):
        shadow._price_combinations(race, Path('2026-12-19 Venue Race 1-1'), 1, start,
                                   lambda: at, reserve=lambda: reserved.append(race['quote_attempts']))
    assert reserved == posts == list(range(used + 1, 4))
    assert race['quote_attempts'] == 3
    assert [q.get('last_quote_failure') for q in race['Q']] == ['http_503'] * (3 - used) + [None] * (2 + used)


@pytest.mark.parametrize('mode', ['window', 'bad_cache', 'missing_code'])
def test_scheduler_failure_keeps_worker_error_and_reports_timing(tmp_path, monkeypatch, mode):
    from types import SimpleNamespace
    import au_daily_schedule as schedule

    now = datetime(2026, 12, 19, 12, tzinfo=ZoneInfo('Australia/Sydney'))
    folder = tmp_path / '2026-12-19 Test Race 1-3'
    folder.mkdir()
    times = dict(source='sportsbet-allracing', venue='Test', abandoned=[], fetched_at=now.isoformat(),
                 races={str(i): int(now.timestamp()) + delta for i, delta in enumerate((-10, 900, 6000), 1)})
    rows = {str(i): {'status': 'unavailable', 'reason': 'no_eligible_early_quote'} for i in range(1, 4)}
    (folder / 'Race_Start_Times.json').write_text('{' if mode == 'bad_cache' else json.dumps(times))
    (folder / 'AU_Exotic_Shadow.json').write_text(json.dumps({'generated_at':now.isoformat(), 'races':rows}))
    monkeypatch.setattr(schedule, 'AU_RACING', tmp_path)
    monkeypatch.setattr(schedule, 'datetime', SimpleNamespace(now=lambda tz: now.astimezone(tz)))
    monkeypatch.setattr(schedule, 'run_cmd', lambda *a, **kw: (1, 'worker failed abc123'))
    if mode == 'missing_code':
        monkeypatch.setitem(sys.modules, 'fixed_quote_health', None)
    steps, messages = [], []
    monkeypatch.setattr(schedule, 'log', messages.append)
    log = SimpleNamespace(step=lambda *a, **kw: steps.append((a,kw)))
    schedule.step_exotic_shadow(log, now.date())
    assert len(steps) == 1 and steps[0][0] == ('exotic-shadow', 'failed')
    assert 'abc123' in steps[0][1]['detail'] and 'abc123' in messages[0]
    context = steps[0][1]['coverage_estimate']
    if mode == 'missing_code':
        assert context is None
    elif mode == 'bad_cache':
        assert context['unknown_time'] == context['unconfirmed'] == 3
    else:
        assert context == {'expected': 3, 'unconfirmed': 3, 'no_quote_ahead': 1,
                           'no_quote_in_window': 1, 'missing_after_start': 1, 'unknown_time': 0}
