import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_exotic_shadow as shadow


def test_seal_is_immutable_and_unsealed_updates(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-19 Venue Race 1-2'
    meeting.mkdir()
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(shadow.exotic.early, 'odds_index', lambda *_: {})
    state = {'calls': []}
    def race(_, no, now):
        state['calls'].append(no)
        return {'status': 'ok' if no == 1 else 'incomplete_prices', 'quote_captured_at': now.isoformat(),
                'odds_sha256': 'abc', 'lambdas': {'lambda2': .8}, 'Q': [{'combo': ['1', '2'], 'p': .2}]}
    monkeypatch.setattr(shadow.exotic, 'race_exotics', race)
    first = shadow.run_for_meeting(meeting, now)
    state['calls'].clear()
    second = shadow.run_for_meeting(meeting, now.replace(minute=31))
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
    monkeypatch.setattr(shadow, 'run_for_meeting', lambda *_: (_ for _ in ()).throw(ValueError('broken')))
    log = RunLog()
    schedule.step_exotic_shadow(log, date(2026, 12, 19))
    assert log.steps == [('exotic-shadow', 'failed')]


def test_worker_runs_only_after_cutoff_and_throttles(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-19 Venue Race 1-2'
    meeting.mkdir()
    seen = []
    monkeypatch.setattr(shadow, 'run_for_meeting', lambda path, now: seen.append(path))
    before = datetime(2026, 12, 19, 10, 29, tzinfo=ZoneInfo('Australia/Sydney'))
    assert shadow.worker(tmp_path, before) == 'skipped'
    assert not seen
    after = before.replace(minute=30)
    assert shadow.worker(tmp_path, after) == 'ok'
    assert seen == [meeting]
    assert shadow.worker(tmp_path, after) == 'throttled'
