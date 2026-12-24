import fcntl
import os
import subprocess
import sys
from pathlib import Path

import pytest
from scripts import tennis_daily_schedule as scheduler
from scripts import tennis_card_recovery, tennis_settle_tick, tennis_preclose_refresh, tennis_betfair_tick
from shared_wong_choi import scheduler_runtime as runtime


def test_night_wait_uses_fake_clock_and_preserves_failure(tmp_path, monkeypatch):
    lock = tmp_path / scheduler.LOCK_NAME
    now = [0.0]
    sleeps = []
    real_lease = runtime.lease
    def fake_sleep(n):
        sleeps.append(n)
        now[0] += n
    def fake_lease(spec):
        assert spec.path == lock and spec.wait_seconds == 2400
        return real_lease(spec, sleep=fake_sleep, clock=lambda: now[0])
    monkeypatch.setattr(scheduler, 'LOG_DIR', tmp_path)
    monkeypatch.setattr(scheduler, 'lease', fake_lease)
    alerts = []
    monkeypatch.setattr(scheduler, 'notify', alerts.append)
    with lock.open('w') as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert scheduler.main(['--night', '21:00']) == 75
    assert sum(sleeps) == 2400 and all(n == 30 for n in sleeps)
    assert len(alerts) == 1


def test_exception_releases_lock(tmp_path):
    lock = tmp_path / 'lock'
    with pytest.raises(ValueError):
        with runtime.lease(runtime.LockSpec(lock)) as held:
            assert held is not None
            raise ValueError()
    with runtime.lease(runtime.LockSpec(lock)) as held:
        assert held is not None


@pytest.mark.parametrize("args", [
    ["init-db"], ["price", "--date", "2026-01-01"],
    ["review", "--date", "2026-01-01"], ["featured", "--date", "2026-01-01"],
    ["record-live-prop-bet", "--prop-id", "1", "--odds", "2", "--stake-aud", "1"],
])
@pytest.mark.parametrize("explicit_log_dir", [True, False])
def test_process_exclusion_and_cli(tmp_path, args, explicit_log_dir):
    # 冇設 TENNIS_LOG_DIR：DB 喺另一個 checkout，要鎖嗰邊嗰把
    log_dir = tmp_path if explicit_log_dir else tmp_path / 'data' / 'logs'
    log_dir.mkdir(parents=True, exist_ok=True)
    lock = log_dir / scheduler.LOCK_NAME
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{tmp_path / 'other.db'}", PYTHONDONTWRITEBYTECODE='1',
               PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'))
    env.pop('TENNIS_LOG_DIR', None)
    if explicit_log_dir:
        env['TENNIS_LOG_DIR'] = str(tmp_path)
    with lock.open('w') as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result = subprocess.run([sys.executable, '-m', 'tennis_wc.cli', *args], env=env,
                                capture_output=True, text=True, timeout=15)
        assert result.returncode == 1 and '排程跑緊，遲啲再試' in result.stderr
        assert not (tmp_path / 'other.db').exists()
        assert tennis_card_recovery.runner_active(lock)
    assert not tennis_card_recovery.runner_active(lock)


@pytest.mark.parametrize('module,lock_name', [
    (tennis_settle_tick, scheduler.LOCK_NAME),
    (tennis_preclose_refresh, 'tennis_preclose_refresh.lock'),
    (tennis_betfair_tick, 'tennis_betfair_tick.lock'),
])
def test_tick_busy_exits_zero(tmp_path, monkeypatch, module, lock_name):
    monkeypatch.setattr(module, 'LOG_DIR', tmp_path)
    monkeypatch.setattr(module, 'disk_headroom', lambda: {'ok': True})
    monkeypatch.setattr(module, 'log', lambda message: None)
    if hasattr(module, 'OWN_LOCK'):
        monkeypatch.setattr(module, 'OWN_LOCK', tmp_path / lock_name)
    with (tmp_path / lock_name).open('w') as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert module.main([]) == 0


@pytest.mark.parametrize('source', ['env', 'dotenv'])
@pytest.mark.parametrize('relative', [True, False])
def test_scheduler_and_cli_resolve_same_lock(tmp_path, relative, source):
    root = Path(__file__).resolve().parents[1]
    url = 'sqlite:///sub/x.db' if relative else f"sqlite:///{tmp_path / 'sub' / 'x.db'}"
    env = dict(os.environ, DATABASE_URL=url, PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=f"{root / 'src'}{os.pathsep}{root}")
    env.pop('TENNIS_LOG_DIR', None)
    env.pop('TENNIS_ENV_FILE', None)
    if source == 'dotenv':
        (tmp_path / '.env').write_text(f'DATABASE_URL="{env.pop("DATABASE_URL")}"\n')
    code = ("from scripts.tennis_daily_schedule import LOG_DIR; from scripts.tennis_settle_tick import LOG_DIR as t; "
            "from tennis_wc.log_dir import runtime_log_dir as r; before = r(); "
            "from tennis_wc.config import get_settings as g; "
            "assert LOG_DIR == t == before == r() == g().sqlite_path.parent / 'data' / 'logs'; print(r())")
    out = subprocess.run([sys.executable, '-c', code], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == str(tmp_path.resolve() / 'sub' / 'data' / 'logs'), out.stderr
