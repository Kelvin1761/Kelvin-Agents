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
    monkeypatch.setattr(mod, 'find_npx', lambda: ('/node/bin/npx', '/node/bin'))
    monkeypatch.setattr(mod, 'send_message', lambda *a, **k: {'ok': True, 'status': 'sent'})
    now = [1000]
    monkeypatch.setattr(mod.time, 'time', lambda: now[0])
    return now


def test_alert_dedup_stderr_and_recovery(monkeypatch, tmp_path):
    now = setup(monkeypatch, tmp_path)
    messages = []
    monkeypatch.setattr(mod, 'send_message', lambda message, **kw: messages.append((message, kw)) or {'ok': True, 'status': 'sent'})
    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, 'wrangler', stderr=b'x' * 600)
    monkeypatch.setattr(mod.subprocess, 'run', fail)
    for _ in range(5):
        mod.flush()
        now[0] += 10000
    state = json.loads((tmp_path / 'runtime_cache/benter_kv_state.json').read_text())
    assert state['last_stderr'] == 'x' * 500
    assert len(messages) == 1 and messages[0][1]['audience'] == 'primary'
    monkeypatch.setattr(mod.subprocess, 'run', lambda *a, **kw: None)
    mod.flush()
    mod.flush()
    assert len(messages) == 2 and '已恢復' in messages[1][0]


def test_missing_dependency_alert_and_telegram_disabled(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    messages = []
    monkeypatch.setattr(mod, 'send_message', lambda *a, **k: messages.append(a) or {'ok': True, 'status': 'sent'})
    monkeypatch.setattr(mod, 'find_npx', lambda: (_ for _ in ()).throw(RuntimeError('Node >=20 and npx not found')))
    mod.flush()
    assert len(messages) == 1
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', '1')
    assert not mod.notify('test')
    mod.flush()
    assert len(messages) == 1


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
    assert calls[0][0][0][:3] == ['/node/bin/npx', '--yes', 'wrangler@' + mod.wrangler_version()]
    assert calls[0][1]['cwd'] == mod.DASHBOARD
    assert calls[0][1]['env']['PATH'].split(mod.os.pathsep)[0] == '/node/bin'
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


def test_find_npx_prefers_path_then_latest_usable_nvm(monkeypatch, tmp_path):
    monkeypatch.setenv('HOME', str(tmp_path))
    def install(folder, major):
        folder.mkdir(parents=True)
        node = folder / 'node'
        node.write_text(f'#!/bin/sh\nprintf "{major}\\n"\n')
        node.chmod(0o755)
        npx = folder / 'npx'
        npx.write_text('#!/bin/sh\n')
        npx.chmod(0o755)
    path_bin = tmp_path / 'path'
    install(path_bin, 18)
    monkeypatch.setenv('PATH', str(path_bin))
    install(tmp_path / '.nvm/versions/node/v20.11.0/bin', 20)
    latest = tmp_path / '.nvm/versions/node/v22.1.0/bin'
    install(latest, 22)
    assert mod.find_npx() == (str(latest / 'npx'), str(latest))
    (path_bin / 'node').write_text('#!/bin/sh\nprintf "21\\n"\n')
    assert mod.find_npx() == (str(path_bin / 'npx'), str(path_bin))


def test_missing_npx_or_version_records_failure(monkeypatch, tmp_path):
    import pytest
    setup(monkeypatch, tmp_path)
    monkeypatch.setattr(mod, 'find_npx', lambda: (_ for _ in ()).throw(RuntimeError('missing npx')))
    mod.flush()
    state = json.loads((tmp_path / 'runtime_cache/benter_kv_state.json').read_text())
    assert state['failures'] == 1 and state['pending'] and not state['sent']
    assert state['next_retry_at'] == 1300
    monkeypatch.setattr(mod, 'DASHBOARD', tmp_path)
    with pytest.raises(RuntimeError):
        mod.wrangler_version()
    monkeypatch.setattr(mod.time, 'time', lambda: 1300)
    mod.flush()
    state = json.loads((tmp_path / 'runtime_cache/benter_kv_state.json').read_text())
    assert state['failures'] == 2 and state['pending'] and not state['sent']


def test_find_npx_missing(monkeypatch, tmp_path):
    import pytest
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('PATH', '')
    with pytest.raises(RuntimeError):
        mod.find_npx()


def test_production_wrappers_enable_push():
    for wrapper in ('au_racing/au_daily_auto/run_au_auxiliary.sh',
                    'hkjc_racing/hkjc_daily_auto/run_hkjc_daily_schedule.sh'):
        text = (mod.ROOT / '.agents/skills' / wrapper).read_text()
        assert 'export WC_BENTER_KV_PUSH=1' in text
