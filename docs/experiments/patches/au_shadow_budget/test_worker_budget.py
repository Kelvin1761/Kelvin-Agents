"""Synthetic, offline tests against the actual AU shadow worker."""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing/au_daily_auto'))
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing'))
import au_exotic_shadow as worker
import sb_exotic_price as sb


def test_cold_seal_and_first_warm_ticks(tmp_path, monkeypatch):
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    start = now + timedelta(minutes=20)
    meeting = tmp_path / '2026-12-19 Synthetic Race 1-1'
    meeting.mkdir()
    path = meeting / 'AU_Exotic_Shadow.json'
    times = {'mono': 0., 'wall': 1000000., 'now': now}
    monkeypatch.setattr(worker, 'time', SimpleNamespace(monotonic=lambda: times['mono'], time=lambda: times['wall']))
    seal = {'status': 'ok', 'sealed_at': now.isoformat(), 'race_start': start.isoformat(),
            'quote_captured_at': now.isoformat(), 'field_source': 'sb_status',
            'Q': [{'combo': ['1', '2'], 'price': None, 'p': .2}]}
    calls = []
    def run_meeting(*args, outcome, **kwargs):
        if not path.exists():
            path.write_text(json.dumps({'races': {'1': seal}}))
            outcome['sealed'] += 1
            times['mono'] += 136
            times['wall'] += 136
    monkeypatch.setattr(worker, 'run_for_meeting', run_meeting)
    monkeypatch.setattr(sb, 'racecard', lambda *a, **kw: {})
    class Quoter:
        def __init__(self, *args, **kwargs): self.count = 0
        def quote(self, *args):
            self.count += 1
            calls.append('post')
            return {'price': 5., 'quotation_id': 'synthetic', 'price_captured_at': times['now'].isoformat()}, None
    monkeypatch.setattr(sb, 'Quoter', Quoter)
    def subprocess_run(*args, **kwargs):
        worker.supplement_prices([meeting], clock=lambda: times['now'])
    monkeypatch.setattr(worker.subprocess, 'run', subprocess_run)
    assert worker.worker(tmp_path, now) == 'sealed'
    assert calls == []
    assert json.loads(path.read_text())['races']['1']['Q'][0]['price'] is None
    times['wall'] += 60
    times['now'] += timedelta(seconds=196)
    assert worker.worker(tmp_path, now) == 'skipped_throttled'
    assert calls == []
    times['wall'] += 60
    times['now'] += timedelta(seconds=60)
    assert worker.worker(tmp_path, now) == 'skipped_no_seal'
    record = json.loads(path.read_text())['races']['1']
    assert record['Q'][0]['price'] == 5 and record['quote_attempts'] == 1
    assert len(calls) == 1
    assert worker.worker(tmp_path, now) == 'skipped_no_seal'
    assert len(calls) == 1


def test_worker_post_jump_never_quotes(tmp_path, monkeypatch):
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    meeting = tmp_path / '2026-12-19 Synthetic Race 1-1'
    meeting.mkdir()
    path = meeting / 'AU_Exotic_Shadow.json'
    race = {'sealed_at': now.isoformat(), 'race_start': (now + timedelta(minutes=1)).isoformat(),
            'Q': [{'combo': ['1', '2'], 'price': None}]}
    path.write_text(json.dumps({'races': {'1': race}}))
    monkeypatch.setattr(worker, 'run_for_meeting', lambda *a, **kw: None)
    monkeypatch.setattr(sb, 'racecard', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('network')))
    monkeypatch.setattr(worker.subprocess, 'run', lambda *a, **kw:
                        worker.supplement_prices([meeting], clock=lambda: now + timedelta(minutes=1)))
    assert worker.worker(tmp_path, now) == 'skipped_no_seal'
    result = json.loads(path.read_text())['races']['1']
    assert result['Q'][0]['price'] is None and result['Q'][0]['price_reason'] == 'after_jump'
    assert not result.get('quote_attempts')


def test_interrupted_seal_does_not_mark_worker_throttle(tmp_path, monkeypatch):
    import pytest
    now = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    meeting = tmp_path / '2026-12-19 Synthetic Race 1-1'
    meeting.mkdir()
    path = meeting / 'AU_Exotic_Shadow.json'
    seen = []
    def interrupted(*args, **kwargs):
        path.write_text(json.dumps({'races': {}}))
        raise KeyboardInterrupt
    monkeypatch.setattr(worker, 'run_for_meeting', interrupted)
    with pytest.raises(KeyboardInterrupt):
        worker.worker(tmp_path, now)
    assert (tmp_path / '.au-exotic-shadow-worker.lock').read_text() == ''
    monkeypatch.setattr(worker, 'run_for_meeting', lambda *a, **kw: None)
    monkeypatch.setattr(worker.subprocess, 'run', lambda *a, **kw: seen.append(kw['timeout']))
    assert worker.worker(tmp_path, now) == 'skipped_no_seal'
    assert len(seen) == 1 and 0 < seen[0] <= 60
