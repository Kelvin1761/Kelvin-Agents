from datetime import datetime, timedelta
from pathlib import Path
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hkjc_live_results as live


def test_windows_and_hong_kong_day(tmp_path, monkeypatch):
    monkeypatch.delenv('WC_HKJC_ODDS_CAPTURE', raising=False)
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    calls = []
    monkeypatch.setattr(live, '_launch_odds', lambda *a, **kw: calls.append(kw))
    start = datetime(2026, 12, 16, 21, 20, tzinfo=live.HK)
    now = (start - timedelta(minutes=10)).astimezone(ZoneInfo('Australia/Sydney'))
    assert now.day == 17
    live.capture_live_odds(meeting, {1: start}, now)
    assert calls == [{'label': 'live_t10_R1'}]


def test_missing_start_is_queued_even_when_all_times_missing(tmp_path, monkeypatch):
    monkeypatch.delenv('WC_HKJC_ODDS_CAPTURE', raising=False)
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    (meeting / '2026-12-16 Race 1 排位表.md').write_text('時間: missing')
    calls = []
    monkeypatch.setattr(live, '_launch_odds', lambda *a, **kw: calls.append(kw))
    monkeypatch.setattr(live, 'meeting_dirs', lambda now: [meeting])
    live.tick(datetime(2026, 12, 16, 19, tzinfo=live.HK), fetch=lambda *a: None)
    assert calls == [{'missing_race': 1}]


def test_live_result_does_not_wait_for_sixty_second_capture(tmp_path, monkeypatch):
    monkeypatch.delenv('WC_HKJC_ODDS_CAPTURE', raising=False)
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    (meeting / '2026-12-16 Race 1 排位表.md').write_text('場次: 第1場\n日期: 2026-12-16\n地點: 跑馬地\n時間: 19:00\n')
    (meeting / '2026-12-16 Race 2 排位表.md').write_text('場次: 第2場\n日期: 2026-12-16\n地點: 跑馬地\n時間: 19:40\n')
    monkeypatch.setattr(live, 'HK_RACING', tmp_path)
    monkeypatch.setattr(live, 'LOG', tmp_path / 'live.log')
    real_popen = subprocess.Popen
    children = []
    def spawn(*args, **kwargs):
        child = real_popen([sys.executable, '-c', 'import time; time.sleep(60)'], **kwargs)
        children.append(child)
        return child
    monkeypatch.setattr(live.subprocess, 'Popen', spawn)
    try:
        started = time.monotonic()
        result = live.tick(datetime(2026, 12, 16, 19, 10, tzinfo=live.HK),
                           fetch=lambda *a: None, provisional=lambda *a: None)
        assert time.monotonic() - started < 5
        assert result['pending'] == ['2026-12-16 R1']
        assert children and children[0].poll() is None
    finally:
        for child in children:
            child.terminate()
            child.wait(timeout=5)


def test_worker_missing_start_warns_and_alerts_once(tmp_path, monkeypatch):
    import hkjc_odds_capture as odds
    import hkjc_daily_schedule as sched
    import json
    from types import SimpleNamespace
    messages, warnings = [], []
    monkeypatch.setattr(sched, 'notify', messages.append)
    monkeypatch.setattr(sched, 'log', warnings.append)
    args = SimpleNamespace(live_state=tmp_path / 'state.json', missing_race=1,
                           venue_code='HV', date='2026-12-16', meeting_dir=tmp_path,
                           label='manual')
    assert odds.live_worker(args) == 0
    assert odds.live_worker(args) == 0
    assert len(messages) == len(warnings) == 1
    assert '1' in json.loads(args.live_state.read_text())['missing_start_times']


def test_worker_lock_skips_without_fetch(tmp_path, monkeypatch):
    import fcntl
    import hkjc_odds_capture as odds
    from types import SimpleNamespace
    args = SimpleNamespace(live_state=tmp_path / 'state.json', missing_race=None,
                           venue_code='HV', date='2026-12-16', meeting_dir=tmp_path,
                           label='live_t10_R1')
    monkeypatch.setattr(odds, 'capture_meeting', lambda *a, **k: (_ for _ in ()).throw(AssertionError()))
    with args.live_state.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert odds.live_worker(args) == 0
    assert not args.live_state.exists()


def test_worker_failure_records_streak(tmp_path, monkeypatch):
    import hkjc_odds_capture as odds
    import hkjc_daily_schedule as sched
    import json
    from types import SimpleNamespace
    args = SimpleNamespace(live_state=tmp_path / 'state.json', missing_race=None,
                           venue_code='HV', date='2026-12-16', meeting_dir=tmp_path,
                           label='live_t10_R1')
    alerts = []
    monkeypatch.setattr(sched, 'notify', alerts.append)
    monkeypatch.setattr(sched, 'log', lambda *a: None)
    def fail(*a, **k):
        raise odds.OddsCaptureError('missing PLA')
    monkeypatch.setattr(odds, 'capture_meeting', fail)
    assert odds.live_worker(args) == 1
    assert odds.live_worker(args) == 1
    state = json.loads(args.live_state.read_text())
    assert state['meetings']['2026-12-16|HappyValley']['odds_capture']['failure_streak'] == 2
    assert len(alerts) == 1


def test_all_windows_boundaries_and_no_overlap(tmp_path, monkeypatch):
    monkeypatch.delenv('WC_HKJC_ODDS_CAPTURE', raising=False)
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    calls = []
    monkeypatch.setattr(live, '_launch_odds', lambda *a, **kw: calls.append(kw['label']))
    start = datetime(2026, 12, 16, 21, tzinfo=live.HK)
    windows = [('t30', 1680, 1920), ('t10', 480, 720),
               ('t5', 240, 360), ('t2', 90, 150), ('t1', 20, 80)]
    for seconds in range(0, 2001):
        calls.clear()
        live.capture_live_odds(meeting, {3: start}, start - timedelta(seconds=seconds))
        expected = [f'live_{name}_R3' for name, lo, hi in windows if lo <= seconds <= hi]
        assert calls == expected
        assert len(calls) <= 1


def test_t1_every_sixty_second_tick_phase_has_a_capture(tmp_path, monkeypatch):
    monkeypatch.delenv('WC_HKJC_ODDS_CAPTURE', raising=False)
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    calls = []
    monkeypatch.setattr(live, '_launch_odds', lambda *a, **kw: calls.append(kw['label']))
    start = datetime(2026, 12, 16, 21, tzinfo=live.HK)
    for offset in range(60):
        calls.clear()
        for seconds in (80 + offset, 20 + offset):
            live.capture_live_odds(meeting, {1: start}, start - timedelta(seconds=seconds))
        assert 'live_t1_R1' in calls


def test_simultaneous_races_retry_after_lock_release(tmp_path, monkeypatch):
    import fcntl
    import hkjc_odds_capture as odds
    import hkjc_daily_schedule as sched
    from types import SimpleNamespace
    monkeypatch.delenv('WC_HKJC_ODDS_CAPTURE', raising=False)
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    state = tmp_path / 'state.json'
    labels = []
    monkeypatch.setattr(sched, 'capture_prerace_odds', lambda state, path, meeting, directory, label, **kw: labels.append(label) or {'status': 'ok'})
    def launch(directory, day, venue, *, label):
        args = SimpleNamespace(live_state=state, missing_race=None, venue_code='HV', date=day, meeting_dir=directory, label=label)
        odds.live_worker(args)
    monkeypatch.setattr(live, '_launch_odds', launch)
    start = datetime(2026, 12, 16, 21, tzinfo=live.HK)
    with state.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        live.capture_live_odds(meeting, {1: start, 2: start}, start - timedelta(seconds=80))
    assert labels == []
    live.capture_live_odds(meeting, {1: start, 2: start}, start - timedelta(seconds=20))
    assert labels == ['live_t1_R1', 'live_t1_R2']


def test_blocked_publication_still_dispatches_t10_and_joins(tmp_path, monkeypatch):
    import threading
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    (meeting / '12-16 Race 5 排位表.md').write_text('場次: 第5場\n日期: 2026-12-16\n地點: 跑馬地\n時間: 20:40\n')
    monkeypatch.setattr(live, 'HK_RACING', tmp_path)
    monkeypatch.delenv('WC_HKJC_ODDS_CAPTURE', raising=False)
    start = datetime(2026, 12, 16, 20, 26, 49, tzinfo=live.HK)
    now = [start]
    observed = threading.Event()
    labels = []

    def launch(*args, label):
        labels.append(label)
        observed.set()

    def slow_tick(t, *, queue_odds):
        assert t == start and not queue_odds
        now[0] = start.replace(minute=28, second=1)
        assert observed.wait(3)
        return {'deployed': True}

    monkeypatch.setattr(live, '_launch_odds', launch)
    monkeypatch.setattr(live, 'tick', slow_tick)
    assert live._run_live_tick(start, clock=lambda: now[0], interval=.01) == {'deployed': True}
    assert labels == ['live_t10_R5']
    assert not any(t.name == 'hkjc-odds-windows' for t in threading.enumerate())


def test_final_odds_window_check_on_deploy_failure(tmp_path, monkeypatch):
    import pytest
    meeting = tmp_path / '2026-12-20_ShaTin'
    meeting.mkdir()
    (meeting / '12-20 Race 1 排位表.md').write_text('場次: 第1場\n日期: 2026-12-20\n地點: 沙田\n時間: 12:30\n')
    monkeypatch.setattr(live, 'HK_RACING', tmp_path)
    monkeypatch.delenv('WC_HKJC_ODDS_CAPTURE', raising=False)
    start = datetime(2026, 12, 20, 12, 28, 35, tzinfo=live.HK)
    labels = []
    monkeypatch.setattr(live, '_launch_odds', lambda *a, label: labels.append(label))

    def broken_tick(*args, **kwargs):
        raise RuntimeError('deploy failed')

    monkeypatch.setattr(live, 'tick', broken_tick)
    with pytest.raises(RuntimeError, match='deploy failed'):
        live._run_live_tick(start, clock=lambda: start + timedelta(seconds=10), interval=600)
    assert labels == ['live_t1_R1']


def test_slow_tick_preserves_retry_cadence_and_distinct_targets(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-20_ShaTin'
    meeting.mkdir()
    monkeypatch.delenv('WC_HKJC_ODDS_CAPTURE', raising=False)
    start = datetime(2026, 12, 20, 12, 30, tzinfo=live.HK)
    calls = []
    monkeypatch.setattr(live, '_launch_odds', lambda *a, label: calls.append(label))
    queued = {}
    for seconds in (150, 120, 91, 90, 80, 50, 20, 19, -1):
        live.capture_live_odds(meeting, {1: start}, start - timedelta(seconds=seconds), queued=queued)
    assert calls == ['live_t2_R1', 'live_t2_R1', 'live_t1_R1', 'live_t1_R1']
    monkeypatch.setenv('WC_HKJC_ODDS_CAPTURE', '0')
    live.capture_live_odds(meeting, {2: start}, start - timedelta(seconds=60), queued=queued)
    assert len(calls) == 4


def test_short_windows_allow_jittered_retry_but_not_back_to_back(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-20_ShaTin'
    meeting.mkdir()
    monkeypatch.delenv('WC_HKJC_ODDS_CAPTURE', raising=False)
    now = datetime(2026, 12, 20, 12, 30, tzinfo=live.HK)
    calls, queued = [], {}
    monkeypatch.setattr(live, '_launch_odds', lambda *args, label: calls.append(label))
    for remaining in [150, 120, 91, 80, 50, 21]:
        live.capture_live_odds(meeting, {1: now}, now-timedelta(seconds=remaining), queued=queued)
    assert calls == ['live_t2_R1'] * 2 + ['live_t1_R1'] * 2


def test_live_sealer_after_capture_outside_state_lock_and_errors_do_not_retry(tmp_path, monkeypatch):
    import fcntl
    import json
    import hkjc_odds_capture as odds
    import hkjc_daily_schedule as sched
    import hkjc_exotic_shadow as shadow
    from types import SimpleNamespace
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    state = tmp_path / 'worker.json'
    calls = []
    def seal(path, n):
        assert path == meeting
        with state.with_suffix('.lock').open('a') as file:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            calls.append((n, sorted(json.loads(state.read_text())["live_odds_done"])))
        if n == '1':
            raise ValueError('bad shadow file')
        return 'sealed'
    monkeypatch.setattr(shadow, 'seal_live_prices', seal)
    monkeypatch.setattr(sched, 'capture_prerace_odds', lambda *a, **kw: {'status':'ok'})
    for label in ['live_t30_R1', 'live_t5_R1', 'live_t5_R1', 'live_t2_R2', 'manual']:
        args = SimpleNamespace(live_state=state, missing_race=None, venue_code='HV',
                               date='2026-12-16', meeting_dir=meeting, label=label)
        assert odds.live_worker(args) == 0
    assert [n for n, labels in calls] == ['1', '2']
    assert 'live_t5_R1' in calls[0][1] and 'live_t2_R2' in calls[1][1]
    assert set(json.loads(state.read_text())['live_odds_done']) == {
        'live_t30_R1', 'live_t5_R1', 'live_t2_R2', 'manual'}


def test_audit_meeting_dirs_includes_suffix_and_sydney_date_skips_refresh(tmp_path, monkeypatch):
    hk = tmp_path / '2026-12-16_HappyValley'
    backup = tmp_path / '2026-12-16_HappyValley_backup'
    hk.mkdir()
    backup.mkdir()
    monkeypatch.setattr(live, 'HK_RACING', tmp_path)
    hk_time = datetime(2026, 12, 16, 22, 0, tzinfo=live.HK)
    assert set(live.meeting_dirs(hk_time)) == {hk, backup}
    calls = []
    monkeypatch.setattr(live, 'capture_live_odds', lambda *args, **kwargs: calls.append(args))
    sydney = hk_time.astimezone(ZoneInfo('Australia/Sydney'))
    assert sydney.day == 17
    assert not live._refresh_live_odds(sydney, {})
    assert calls == []
