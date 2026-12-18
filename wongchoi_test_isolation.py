"""Isolate test data before test modules import path constants."""
import os
import shutil
import site
import tempfile
import sys
from pathlib import Path

import pytest

_REAL_HOME = Path.home().resolve()
_USER_SITE = site.getusersitepackages()
_ARCHIVE = Path('/Volumes/Kelvin Hardisk 1').resolve()
_violations = []


def _protected(path):
    if not isinstance(path, (str, bytes, os.PathLike)):
        return False
    p = Path(os.fsdecode(path)).resolve()
    data = _REAL_HOME / 'WongChoiData'
    return (p == data or data in p.parents or p == _ARCHIVE or _ARCHIVE in p.parents
            or (p.parent == _REAL_HOME and p.name.startswith('.wongchoi_')))


_BLOCKED_HOSTS = {'api.telegram.org', 'site.api.espn.com',
                  'site.web.api.espn.com', 'sports.core.api.espn.com'}
_NOTIFY_ENV_KEYS = (
    'TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID',
    'WC_NOTIFY_TELEGRAM_TOKEN', 'WC_NOTIFY_TELEGRAM_CHAT', 'WC_NOTIFY_TELEGRAM_EXTRA',
    'WC_NOTIFY_NTFY_TOPIC', 'WC_NOTIFY_WEBHOOK',
)


def _blocked_host(host):
    if isinstance(host, bytes):
        host = host.decode('ascii', 'ignore')
    return isinstance(host, str) and host.lower().rstrip('.') in _BLOCKED_HOSTS


def _audit_access(event, args):
    # 2026-12-17：測試漏出嘅 thread 喺 session 完咗之後發咗真 Telegram。audit hook 拆唔走，
    # 所以呢度一攔，連 monkeypatch 還原後先行嘅 thread 都發唔到；唔理 sender 有冇睇 WC_TELEGRAM_DISABLE。
    if event in ('socket.getaddrinfo', 'socket.gethostbyname') and args and _blocked_host(args[0]):
        _violations.append((event, args[0]))
        raise PermissionError('pytest blocked a real network request: %s' % args[0])
    if event == 'http.client.connect' and len(args) > 1 and _blocked_host(args[1]):
        _violations.append((event, args[1]))
        raise PermissionError('pytest blocked a real network request: %s' % args[1])
    # HTTPS proxies connect to the proxy first; block the CONNECT target too.
    if event == 'http.client.send' and len(args) > 1 and isinstance(args[1], bytes):
        first = args[1].split(b'\r\n', 1)[0].split()
        if len(first) >= 2 and first[0].upper() == b'CONNECT':
            host = first[1].rsplit(b':', 1)[0]
            if _blocked_host(host):
                _violations.append((event, host))
                raise PermissionError('pytest blocked a real network request: %s' % os.fsdecode(host))
    paths = ()
    if event == 'open':
        paths = args[:1]
    elif event in ('os.listdir', 'os.scandir'):
        paths = args[:1]
    elif event in ('os.remove', 'os.rmdir', 'os.mkdir', 'os.chmod', 'os.truncate', 'os.utime'):
        paths = args[:1]
    elif event in ('os.rename', 'os.link', 'os.symlink'):
        paths = args[:2]
    for path in paths:
        if _protected(path):
            _violations.append((event, os.fsdecode(path)))
            raise PermissionError('pytest blocked access to real Wong Choi data: %s' % os.fsdecode(path))


sys.addaudithook(_audit_access)


@pytest.fixture(autouse=True)
def _no_real_data_access():
    start = len(_violations)
    yield
    assert len(_violations) == start, 'attempted access to real data: %r' % (_violations[start:],)


def pytest_configure(config):
    # 唔放入 _wongchoi_old_env：unconfigure 唔還原，session 完咗仲行緊嘅 thread 都係關住。
    # 要測發送嘅 test 自己 monkeypatch.delenv("WC_TELEGRAM_DISABLE")。
    os.environ["WC_TELEGRAM_DISABLE"] = "1"
    # 清走 credentials 係額外防線，防止其他 sender 冇睇停用旗，
    # 所以連 credentials 都拎走；HOME 已轉去 tmp，~/.wongchoi_notify.env 亦被 audit hook 攔住。同樣唔還原。
    for key in _NOTIFY_ENV_KEYS:
        os.environ.pop(key, None)
    root = Path(tempfile.mkdtemp(prefix="wongchoi-pytest-"))
    config._wongchoi_test_root = root
    config._wongchoi_old_env = {}
    (root / 'home').mkdir()
    paths = {
        "HOME": root / "home",
        "WONGCHOI_DATA_ROOT": root / "data",
        "WONGCHOI_AU_DATA_ROOT": root / "data" / "au",
        "WONGCHOI_HK_DATA_ROOT": root / "data" / "hkjc",
        "WONGCHOI_NBA_DATA_ROOT": root / "data" / "nba",
        "WONGCHOI_AU_MIRROR_ROOT": root / "mirror" / "au",
        "WONGCHOI_HK_MIRROR_ROOT": root / "mirror" / "hkjc",
        "WONGCHOI_CONTROL_STATE_ROOT": root / "control",
        "WC_FORWARD_BOARD_ROOT": root / "forward-board",
        "WC_SNAPSHOT_ARCHIVE_ROOT": root / "snapshots",
        "WC_HOT_DATA_ROOT": root / "data",
        "WC_WARM_ARCHIVE_ROOT": root / "warm-archive",
        "WC_AU_TIME_BUNDLE": root / "no-au-time-bundle.json",
        "WC_OFFSITE_CONFIG": root / "offsite.json",
        "WC_OFFSITE_STATE": root / "offsite-state.json",
    }
    # Changing HOME also changes Python's user-site lookup in child processes.
    # Preserve installed test dependencies without exposing the real home as HOME.
    # PYTHONUSERBASE 令子程序（就算自己覆蓋 PYTHONPATH，例如 research worker）都搵到 user site 嘅 scipy 等依賴。
    pythonpath = os.environ.get('PYTHONPATH', '')
    paths['PYTHONPATH'] = os.pathsep.join(p for p in (_USER_SITE, pythonpath) if p)
    paths['PYTHONUSERBASE'] = site.getuserbase()
    for key, value in paths.items():
        config._wongchoi_old_env[key] = os.environ.get(key)
        os.environ[key] = str(value)


def pytest_unconfigure(config):
    for key, value in getattr(config, "_wongchoi_old_env", {}).items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    root = getattr(config, "_wongchoi_test_root", None)
    if root is not None:
        shutil.rmtree(root, ignore_errors=True)
