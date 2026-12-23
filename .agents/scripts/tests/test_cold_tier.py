import importlib.util
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / '.agents/scripts'))
import wongchoi_paths as paths

spec = importlib.util.spec_from_file_location('cold_tier', ROOT / '.agents/scripts/cold_tier.py')
cold = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cold)


@pytest.fixture(autouse=True)
def no_real_chats(tmp_path, monkeypatch):
    """run() 會順手搬舊對話：測試永遠唔准見到真對話或者真外置碟。"""
    monkeypatch.setattr(cold, 'CHATS', {})
    monkeypatch.setattr(cold, 'CHAT_ROOT', tmp_path / 'ai-chats')


def test_move_and_repeat(tmp_path):
    root = tmp_path / 'local'
    root.mkdir()
    src = root / 'x'
    src.write_text('test')
    old = time.time() - 50 * 86400
    os.utime(src, (old, old))
    dest = tmp_path / 'cold/x'
    cold.move_file(src, dest, root)
    assert not src.exists()
    assert dest.read_text() == 'test'
    assert dest.stat().st_mtime == pytest.approx(old)
    assert (root / '.cold-tier.json').is_file()
    src.write_text('test')
    cold.move_file(src, dest, root)
    assert not src.exists()


def test_conflict_and_checksum_failure_leave_local(tmp_path):
    src = tmp_path / 'x'
    src.write_text('source')
    dest = tmp_path / 'cold/x'
    dest.parent.mkdir()
    dest.write_text('different')
    with pytest.raises(RuntimeError, match='conflicting'):
        cold.move_file(src, dest, tmp_path)
    assert src.read_text() == 'source' and dest.read_text() == 'different'
    dest.unlink()
    with patch.object(cold, 'digest', side_effect=['a', 'b']):
        with pytest.raises(RuntimeError, match='checksum'):
            cold.move_file(src, dest, tmp_path)
    assert src.exists() and not dest.exists()


def test_source_changed_leaves_local(tmp_path, monkeypatch):
    src = tmp_path / 'x'
    src.write_text('source')
    original = cold.identity
    count = 0
    def changed(path):
        nonlocal count
        count += 1
        return original(path) if count == 1 else (0,)
    monkeypatch.setattr(cold, 'identity', changed)
    with pytest.raises(RuntimeError, match='source changed'):
        cold.move_file(src, tmp_path / 'cold/x', tmp_path)
    assert src.exists()


def test_fallback_glob_warning_and_mtime(tmp_path, monkeypatch, capsys):
    local = tmp_path / 'local'
    local.mkdir()
    archive = tmp_path / 'archive'
    target = archive / 'sportsbetform'
    target.mkdir(parents=True)
    (local / '.cold-tier.json').write_text('{}')
    (target / 'a.html').write_text('cold')
    (target / 'b.html').write_text('cold b')
    (local / 'b.html').write_text('hot b')
    monkeypatch.setenv('WC_SB_CACHE', str(local))
    monkeypatch.setattr(paths, 'COLD_CACHE_ROOT', archive)
    monkeypatch.setattr(paths.os.path, 'ismount', lambda _: False)
    monkeypatch.setattr(paths, '_cold_warned', False)
    assert paths.cold_file(local / 'a.html', 'sportsbetform') == local / 'a.html'
    paths.cold_file(local / 'a.html', 'sportsbetform')
    assert capsys.readouterr().err.count('⚠️') == 1
    monkeypatch.setattr(paths.os.path, 'ismount', lambda _: True)
    old = time.time() - 100000
    os.utime(target / 'a.html', (old, old))
    assert paths.cold_file(local / 'a.html', 'sportsbetform').stat().st_mtime == pytest.approx(old)
    files = {p.name: p for p in paths.cold_glob(local, '*.html', 'sportsbetform')}
    assert files == {'a.html': target / 'a.html', 'b.html': local / 'b.html'}


def test_archive_unavailable_skips(monkeypatch, capsys):
    monkeypatch.setattr(cold, 'archive_ready', lambda _: 'offline')
    assert cold.run(45, 1, False) == 0
    assert 'offline' in capsys.readouterr().out


def test_age_gate_and_dry_run(tmp_path, monkeypatch):
    local = tmp_path / 'local'
    local.mkdir()
    archive = tmp_path / 'archive'
    monkeypatch.setattr(cold, 'COLD_CACHE_ROOT', archive)
    monkeypatch.setattr(cold, 'archive_ready', lambda _: None)
    monkeypatch.setattr(cold, 'cold_local_root', lambda tier: local if tier == 'sportsbetform' else tmp_path / 'missing')
    old = time.time() - 50 * 86400
    for name in ('old', 'recent-access', 'recent-write'):
        (local / name).write_text(name)
    os.utime(local / 'old', (old, old))
    os.utime(local / 'recent-access', (time.time(), old))
    os.utime(local / 'recent-write', (old, time.time()))
    assert cold.run(45, 10, True) == 0
    assert not archive.exists() and (local / 'old').exists()
    assert cold.run(45, 10, False) == 0
    assert (archive / 'sportsbetform/old').is_file()
    assert (local / 'recent-access').exists() and (local / 'recent-write').exists()
    assert cold.run(45, 10, False) == 0


def test_espn_reader_fallback_preserves_freshness(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import json
    root = tmp_path / 'responses'
    archive = tmp_path / 'archive'
    monkeypatch.setenv('WC_NBA_ESPN_HTTP_RESPONSES_DIR', str(root))
    monkeypatch.setattr(paths, 'COLD_CACHE_ROOT', archive)
    monkeypatch.setattr(paths.os.path, 'ismount', lambda _: True)
    sys.path.insert(0, str(ROOT / '.agents/skills/nba'))
    import nba_espn_http as espn
    url = 'https://example.invalid/data'
    now = datetime.now(timezone.utc)
    target = archive / 'espn_http' / espn._cache_path(url).name
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({'url': url, 'fetched_at': now.isoformat(), 'payload': {'ok': 1}}))
    assert espn.cached(url, now - timedelta(seconds=1)) == {'ok': 1}
    assert espn.cached(url, now + timedelta(seconds=1)) is None


def test_no_permission_on_the_external_disk_is_a_miss_not_a_crash(tmp_path, monkeypatch, capsys):
    import wongchoi_paths as paths
    monkeypatch.setenv('WC_SB_CACHE', str(tmp_path / 'local'))
    monkeypatch.setattr(paths, 'COLD_CACHE_ROOT', tmp_path / 'cold')
    monkeypatch.setattr(paths, '_cold_online', lambda tier: True)
    monkeypatch.setattr(paths, '_cold_warned', False)
    (tmp_path / 'local').mkdir()
    (tmp_path / 'cold' / 'sportsbetform').mkdir(parents=True)
    real = paths.Path.is_file

    def denied(self):
        if (tmp_path / 'cold') in self.parents:
            raise PermissionError(1, 'Operation not permitted')
        return real(self)
    monkeypatch.setattr(paths.Path, 'is_file', denied)
    local = tmp_path / 'local' / 'a.html'
    assert paths.cold_file(local, 'sportsbetform') == local
    assert '讀唔到' in capsys.readouterr().err


def test_refetched_same_content_keeps_the_newer_fetch_time(tmp_path):
    root = tmp_path / 'local'
    root.mkdir()
    src, dest = root / 'x', tmp_path / 'cold/x'
    for age in (90, 50):
        src.write_text('same')
        when = time.time() - age * 86400
        os.utime(src, (when, when))
        cold.move_file(src, dest, root)
    assert dest.stat().st_mtime == pytest.approx(when)


def test_new_version_written_while_moving_is_never_deleted(tmp_path, monkeypatch):
    src, dest = tmp_path / 'x', tmp_path / 'cold/x'
    src.write_text('old')
    real = os.rename

    def race(a, b):
        real(a, b)
        if Path(b).name.startswith('.cold-held-'):
            src.write_text('new')
    monkeypatch.setattr(cold.os, 'rename', race)
    cold.move_file(src, dest, tmp_path)
    assert src.read_text() == 'new' and dest.read_text() == 'old'


def test_overlapping_roots_are_refused(tmp_path, monkeypatch, capsys):
    folder = tmp_path / 'cold' / 'espn_http'
    folder.mkdir(parents=True)
    page = folder / 'a.json'
    page.write_text('only copy')
    os.utime(page, (1, 1))
    monkeypatch.setattr(cold, 'COLD_CACHE_ROOT', tmp_path / 'cold')
    monkeypatch.setattr(cold, 'archive_ready', lambda root: None)
    monkeypatch.setenv('WC_SB_CACHE', str(tmp_path / 'none'))
    monkeypatch.setenv('WC_NBA_ESPN_HTTP_RESPONSES_DIR', str(folder))
    assert cold.run(45, 60, False) == 1
    assert page.read_text() == 'only copy'


def _uuid(n):
    return f'{n:08x}-0000-4000-8000-000000000000'


def _chats(tmp_path, monkeypatch):
    home, store = tmp_path / 'home', tmp_path / 'store'
    monkeypatch.setattr(cold, 'CHAT_ROOT', store)
    monkeypatch.setattr(cold, 'CHATS', {
        'codex': (home / 'codex', '**/*.jsonl'), 'gemini': (home / 'gemini', '*.db'), 'claude': (home / 'claude', '*/*.jsonl')})

    def write(name, text=None, days=8):
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text or name)
        stamp = time.time() - days * 86400
        os.utime(path, (stamp, stamp))
        return path
    return store, write


def test_old_chats_move_restore_and_never_touch_other_files(tmp_path, monkeypatch):
    store, write = _chats(tmp_path, monkeypatch)
    moved = [write(f'codex/2026/12/01/rollout-2026-12-01T00-00-00-{_uuid(1)}.jsonl'), write(f'gemini/{_uuid(2)}.db'),
             write(f'claude/proj/{_uuid(3)}.jsonl')]
    kept = [write('claude/proj/memory/MEMORY.md'), write(f'claude/proj/{_uuid(4)}.jsonl', days=0), write('gemini/index.db'),
            write(f'gemini/{_uuid(5)}.db'), write(f'gemini/{_uuid(5)}.db-wal')]
    assert cold.move_chats(60, True) == 0 and all(p.exists() for p in moved)
    assert cold.move_chats(60, False) == 0
    assert not any(p.exists() for p in moved) and all(p.exists() for p in kept)
    assert cold.restore_chat(_uuid(3)) == 0 and moved[2].read_text().startswith('claude/proj/')
    assert cold.move_chats(60, False) == 0 and moved[2].exists()          # 搬返嗰個唔會今晚又走
    assert cold.restore_chat('zzzzzzzz') == 1 and cold.restore_chat('c') == 2


def test_open_chat_is_never_moved(tmp_path, monkeypatch):
    store, write = _chats(tmp_path, monkeypatch)
    path = write(f'claude/proj/{_uuid(1)}.jsonl')
    with path.open('a') as writer:
        assert cold.move_chats(60, False) == 0 and path.exists() and not list(store.rglob('*.jsonl'))
        real = cold.in_use                                               # 核對之後先開：改名後嗰次一樣要捉到
        monkeypatch.setattr(cold, 'in_use', lambda p: False if p == path else real(p))
        assert cold.move_chats(60, False) == 1
        writer.write('新一句')
    assert path.read_text().endswith('新一句')


def test_continued_chat_keeps_both_versions_and_restore_never_overwrites(tmp_path, monkeypatch):
    store, write = _chats(tmp_path, monkeypatch)
    name = f'claude/proj/{_uuid(1)}.jsonl'
    path = write(name, 'v1')
    assert cold.move_chats(60, False) == 0
    write(name, 'v1 v2')
    assert cold.move_chats(60, False) == 0 and not path.exists()
    assert sorted(p.read_text() for p in store.rglob('*.jsonl')) == ['v1', 'v1 v2']
    assert cold.restore_chat(_uuid(1)) == 0 and path.read_text() == 'v1 v2'
    path.unlink()
    real = os.link

    def app_wins(src, dst):
        Path(dst).write_text('app 新版')
        return real(src, dst)
    monkeypatch.setattr(cold.os, 'link', app_wins)
    assert cold.restore_chat(_uuid(1)) == 0 and path.read_text() == 'app 新版'
    assert not list(path.parent.glob('.cold-restore-*'))


def test_lsof_failure_after_rename_puts_the_chat_back(tmp_path, monkeypatch):
    store, write = _chats(tmp_path, monkeypatch)
    path = write(f'claude/proj/{_uuid(1)}.jsonl', 'only')

    def hung(*args, **kwargs):
        raise cold.subprocess.TimeoutExpired('lsof', 60)
    real = cold.in_use
    monkeypatch.setattr(cold.subprocess, 'run', hung)
    assert cold.move_chats(60, False) == 0 and path.read_text() == 'only'      # 第一次查唔到：唔郁
    monkeypatch.setattr(cold, 'in_use', lambda p: False if p == path else real(p))
    assert cold.move_chats(60, False) == 1 and path.read_text() == 'only'      # 改名後查唔到：復原
    assert not list(path.parent.glob('.cold-held-*'))


def test_three_versions_with_the_same_timestamp_are_all_kept(tmp_path, monkeypatch):
    store, write = _chats(tmp_path, monkeypatch)
    for text in ('v1', 'v2', 'v3'):
        path = write(f'gemini/{_uuid(1)}.db', text)
        os.utime(path, (1_700_000_000, 1_700_000_000))
        assert cold.move_chats(60, False) == 0
    assert sorted(p.read_text() for p in store.rglob('*.db')) == ['v1', 'v2', 'v3']
