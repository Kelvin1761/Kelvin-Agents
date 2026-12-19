"""Postgame shadow writes stay isolated and never alter legacy settlement."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

AUTO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AUTO))
sys.path.insert(0, str(AUTO.parent))
import nba_daily_schedule as schedule
import nba_slips_health
from nba_engine.slips import reconcile

DAY = '2026-12-14'


class Log:
    def __init__(self):
        self.payload = {'warnings': []}
        self.steps = []

    def step(self, *args, **kwargs):
        self.steps.append((args, kwargs))

    def write(self):
        pass


def run_archived(monkeypatch, tmp_path, mode):
    root = tmp_path / 'root'
    root.mkdir(exist_ok=True)
    archive = tmp_path / 'archive'
    archive.mkdir(exist_ok=True)
    brief = archive / 'brief.json'
    brief.write_text('{}')
    monkeypatch.setenv(schedule.market_ledger.ENV_ROOT, str(root))
    monkeypatch.setattr(schedule, 'live_dir', lambda day: tmp_path / 'missing')
    monkeypatch.setattr(schedule, 'archived_dirs', lambda day: [archive])
    monkeypatch.setattr(schedule, 'STATE_DIR', tmp_path / 'state')
    monkeypatch.setattr(schedule, '_record_settlement_evidence', lambda *a: None)
    monkeypatch.setattr(schedule, '_record_no_prediction_ledger', lambda *a: None)
    monkeypatch.setattr(schedule, '_settle_featured_shadow', lambda *a: None)
    monkeypatch.setattr(schedule, '_forward_tracker', lambda *a: None)
    monkeypatch.setattr(schedule.market_ledger, 'results_brief_for', lambda *a: brief)
    def settle(*args, **kwargs):
        (root / 'legacy.json').write_bytes(b'legacy bytes\n')
        return {'status': 'ok'}
    monkeypatch.setattr(schedule.market_ledger, 'settle', settle)
    monkeypatch.setattr(schedule.market_ledger, 'evaluate', lambda **kw: {'verdict_status': 'ok'})
    monkeypatch.setattr(schedule.market_ledger, 'write_evaluation', lambda *a, **kw: None)
    calls = []
    def invoke(command, **kw):
        calls.append((command, kw))
        if mode == 'exception':
            raise OSError('injected')
        if mode == 'timeout':
            raise subprocess.TimeoutExpired(command, 90)
        report = reconcile.reconcile(DAY, root / 'slips' / 'v1', {}, independent=True, evidence={})
        return subprocess.CompletedProcess(command, 0, json.dumps(report), '')
    monkeypatch.setattr(schedule.subprocess, 'run', invoke)
    monkeypatch.setattr(schedule, 'SLIPS_SHADOW', mode != 'disabled')
    log = Log()
    assert schedule.run_postgame(DAY, log) == 'already_archived'
    return root, log, calls


@pytest.mark.parametrize('mode', ['success', 'exception', 'timeout', 'disabled'])
def test_archived_postgame_isolated(monkeypatch, tmp_path, mode):
    root, log, calls = run_archived(monkeypatch, tmp_path, mode)
    assert (root / 'legacy.json').read_bytes() == b'legacy bytes\n'
    assert bool(calls) == (mode != 'disabled')
    if calls:
        command, kwargs = calls[0]
        assert command[command.index('--day') + 1] == DAY
        assert '--write' in command and '--independent' in command
        assert kwargs['timeout'] == 90
    assert (root / 'slips' / 'v1' / 'reports' / f'{DAY}.json').exists() == (mode == 'success')
    assert bool(log.payload['warnings']) == (mode in ('exception', 'timeout'))


def test_shadow_once_and_budget(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule, 'SLIPS_SHADOW', True)
    calls = []
    monkeypatch.setattr(schedule.subprocess, 'run', lambda *a, **kw: calls.append(kw) or
                        subprocess.CompletedProcess(a[0], 0, '{"status":"matched"}', ''))
    monkeypatch.setattr(schedule._time, 'monotonic', lambda: 5401)
    log = Log()
    log._postgame_started = 1
    schedule._slips_shadow(DAY, tmp_path, log)
    schedule._slips_shadow(DAY, tmp_path, log)
    assert len(calls) == 1
    assert calls[0]['timeout'] == 90
    late = Log()
    late._postgame_started = 0
    schedule._slips_shadow(DAY, tmp_path, late)
    schedule._slips_shadow(DAY, tmp_path, late)
    assert len(calls) == 1
    assert late.payload['warnings'] == ['slips shadow skipped: budget']


@pytest.mark.parametrize('mode', ['--dry-run', '--write'])
def test_reconcile_does_not_touch_tracking_reports(monkeypatch, tmp_path, mode):
    root = tmp_path / 'market'
    reports = root / 'reports'
    reports.mkdir(parents=True)
    (reports / 'existing.json').write_text('existing')
    ledger = root / 'ledger'
    ledger.mkdir()
    (ledger / f'{DAY}.jsonl').write_text('')
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in reports.iterdir()}
    monkeypatch.setenv('WONGCHOI_NBA_MARKET_LEDGER_ROOT', str(root))
    written = []
    original = Path.write_text
    def record_write(path, *args, **kwargs):
        written.append(path)
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'write_text', record_write)
    reconcile.main(['--day', DAY, mode, '--root', str(tmp_path / 'slips')])
    # Daily reconciliation must skip both season-wide research scans entirely.
    assert not any('picks-cache' in p.name or 'legs-cache' in p.name for p in written)
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in reports.iterdir()} == before
    # Positive control: the full dashboard export must still exercise both
    # calculations, and even then it may only use the supplied cache folder.
    from backend.services.nba_tracking import export_tracking
    cache = tmp_path / 'full-export'
    cache.mkdir()
    export_tracking(Path(__file__).resolve().parents[5], cache_dir=cache)
    assert any('picks-cache' in p.name for p in written)
    assert any('legs-cache' in p.name for p in written)
    assert all(cache in p.parents for p in written if 'picks-cache' in p.name or 'legs-cache' in p.name)
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in reports.iterdir()} == before


@pytest.mark.parametrize('report, age, text', [
    ({'status': 'different', 'difference_count': 3}, 0, '3 個差異'),
    ({'status': 'incomplete', 'incomplete': ['a', 'b']}, 0, '2 個原因'),
    ({'status': 'matched'}, 3, '未更新'),
])
def test_health(tmp_path, report, age, text):
    path = tmp_path / 'slips' / 'v1' / 'reports' / f'{DAY}.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(report))
    os.utime(path, (100, 100))
    assert text in ' '.join(nba_slips_health.summary(tmp_path, now=100 + age * 86400))


@pytest.mark.parametrize('status', ['matched', 'different', 'incomplete'])
def test_shadow_exposes_counts_not_private_details(tmp_path, monkeypatch, status):
    monkeypatch.setattr(schedule, 'SLIPS_SHADOW', True)
    doc = {'status': status, 'difference_count': int(status == 'different'),
           'incomplete': ['private detail'] if status == 'incomplete' else []}
    monkeypatch.setattr(schedule.subprocess, 'run', lambda *a, **k:
                        subprocess.CompletedProcess(a[0], int(status != 'matched'), json.dumps(doc), ''))
    log = Log()
    schedule._slips_shadow(DAY, tmp_path, log)
    [(args, facts)] = log.steps
    assert args == ('slips_shadow', status)
    assert facts['duration_s'] >= 0
    assert facts['incomplete_reasons'] == len(doc['incomplete'])
    assert facts['differences'] == doc['difference_count']
    assert 'private detail' not in str(facts)
