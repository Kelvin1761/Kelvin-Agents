import importlib.util
import json
from pathlib import Path
import subprocess

spec = importlib.util.spec_from_file_location('benter_kv_push', Path(__file__).resolve().parents[1] / 'benter_kv_push.py')
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def setup(monkeypatch, tmp_path):
    monkeypatch.setenv('WC_BENTER_KV_PUSH', '1')
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    monkeypatch.delenv('WC_BENTER_KV_DISABLE', raising=False)
    monkeypatch.setattr(mod, 'control_state_root', lambda: tmp_path)
    monkeypatch.setattr(mod, 'previews', lambda: [('au', '2026-12-18', 'A', {'day': '2026-12-18', 'races': []})])
    now = [1000]
    monkeypatch.setattr(mod.time, 'time', lambda: now[0])
    return now


def test_throttle_deduplicate_and_queue(monkeypatch, tmp_path):
    now = setup(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(mod.subprocess, 'run', lambda *a, **kw: calls.append((a, kw)))
    mod.flush()
    mod.flush()
    mod.flush()
    assert len(calls) == 1
    now[0] += 300
    monkeypatch.setattr(mod, 'previews', lambda: [('au', '2026-12-18', 'B', {'day': '2026-12-18', 'races': []})])
    mod.flush()
    assert len(calls) == 2
    assert calls[0][1]['timeout'] == 30
    assert calls[1][0][0][-2] == 'benter:au:2026-12-18:B'


def test_failure_backoff_and_disable(monkeypatch, tmp_path):
    now = setup(monkeypatch, tmp_path)
    calls = []
    def fail(*a, **kw):
        calls.append(1)
        raise subprocess.TimeoutExpired('wrangler', 30)
    monkeypatch.setattr(mod.subprocess, 'run', fail)
    mod.flush()
    now[0] += 299
    mod.flush()
    assert len(calls) == 1
    now[0] += 1
    mod.flush()
    state = json.loads((tmp_path / 'runtime_cache/benter_kv_state.json').read_text())
    assert state['next_retry_at'] == now[0] + 600
    monkeypatch.setenv('WC_BENTER_KV_DISABLE', '1')
    now[0] += 1000
    mod.flush()
    assert len(calls) == 2


def test_daily_cap_and_telegram_isolation(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(mod.subprocess, 'run', lambda *a, **kw: calls.append(1))
    path = tmp_path / 'runtime_cache/benter_kv_state.json'
    path.parent.mkdir()
    path.write_text(json.dumps({'day': mod.datetime.now(mod.timezone.utc).date().isoformat(), 'count': 400}))
    mod.flush()
    assert not calls
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', '1')
    before = path.read_text()
    mod.flush()
    assert path.read_text() == before


def test_detached_spawn_and_disabled(monkeypatch):
    monkeypatch.setenv('WC_BENTER_KV_PUSH', '1')
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    monkeypatch.delenv('WC_BENTER_KV_DISABLE', raising=False)
    calls = []
    monkeypatch.setattr(mod.subprocess, 'Popen', lambda *args, **kwargs: calls.append((args, kwargs)))
    mod.spawn_flush()
    assert len(calls) == 1
    assert calls[0][0][0][-1] == '--flush'
    assert calls[0][1]['start_new_session'] is True
    for name in ('WC_TELEGRAM_DISABLE', 'WC_BENTER_KV_DISABLE'):
        monkeypatch.setenv(name, '1')
        mod.spawn_flush()
        monkeypatch.delenv(name)
    assert len(calls) == 1
    monkeypatch.setattr(mod.subprocess, 'Popen', lambda *a, **kw: (_ for _ in ()).throw(OSError()))
    mod.spawn_flush()


def test_two_processes_contend_without_waiting(monkeypatch, tmp_path):
    import multiprocessing
    setup(monkeypatch, tmp_path)
    ctx = multiprocessing.get_context('fork')
    entered, release = ctx.Event(), ctx.Event()
    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(5)
    monkeypatch.setattr(mod.subprocess, 'run', slow)
    first = ctx.Process(target=mod.flush)
    first.start()
    assert entered.wait(5)
    second = ctx.Process(target=mod.flush)
    second.start()
    second.join(2)
    try:
        assert not second.is_alive()
        assert second.exitcode == 0
    finally:
        release.set()
        first.join(5)
        if second.is_alive():
            second.terminate()
            second.join()
    assert first.exitcode == 0
    state = json.loads((tmp_path / 'runtime_cache/benter_kv_state.json').read_text())
    assert state['count'] == 1


def test_scan_uses_local_day_and_splits_au_venues(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    monkeypatch.undo()
    day = mod.datetime.now(mod.ZoneInfo('Australia/Sydney')).date().isoformat()
    monkeypatch.setattr(mod, 'AU_RACING', tmp_path)
    monkeypatch.setattr(mod, 'HK_RACING', tmp_path / 'hk')
    (tmp_path / 'AU_Benter_Preview.json').write_text(json.dumps({'day': day, 'races': [
        {'meeting': day + ' Rosehill Race 1-8'}, {'meeting': day + ' Flemington'}]}))
    assert {x[2] for x in mod.previews()} == {'Rosehill', 'Flemington'}


def test_opt_in_and_reserved_before_push(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(mod.subprocess, 'Popen', lambda *a, **k: calls.append(1))
    monkeypatch.delenv('WC_BENTER_KV_PUSH')
    mod.spawn_flush()
    mod.flush()
    assert not calls
    monkeypatch.setenv('WC_BENTER_KV_PUSH', '1')
    def interrupted(*args, **kwargs):
        state = json.loads((tmp_path / 'runtime_cache/benter_kv_state.json').read_text())
        assert state['count'] == 1 and state['last_attempt_at'] == 1000
        raise KeyboardInterrupt()
    monkeypatch.setattr(mod.subprocess, 'run', interrupted)
    import pytest
    with pytest.raises(KeyboardInterrupt):
        mod.flush()


def test_hkjc_venue_matches_dashboard_key(monkeypatch, tmp_path):
    day = mod.datetime.now(mod.ZoneInfo('Asia/Hong_Kong')).date().isoformat()
    monkeypatch.setattr(mod, 'AU_RACING', tmp_path / 'au')
    monkeypatch.setattr(mod, 'HK_RACING', tmp_path)
    folder = tmp_path / (day + '_沙田')
    folder.mkdir()
    (folder / 'HKJC_Benter_Preview.json').write_text(json.dumps({'day': day, 'races': [{'meeting': folder.name}]}))
    assert [item[2] for item in mod.previews()] == ['ShaTin']
