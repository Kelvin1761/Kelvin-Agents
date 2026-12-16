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
    (meeting / '2026-12-16 Race 1 排位表.md').write_text('時間: 19:00')
    (meeting / '2026-12-16 Race 2 排位表.md').write_text('時間: 19:40')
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
