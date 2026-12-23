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
