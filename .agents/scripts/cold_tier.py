#!/usr/bin/env python3
"""Offload old, unused HTTP cache files and old AI chats after copying and verifying them.

舊 AI 對話（Kelvin 2026-12-23 批）：7 日冇郁過先搬；搬咗之後 app 開唔返，要睇就：
  python3 .agents/scripts/cold_tier.py --restore-chat <對話 ID>
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from wongchoi_paths import COLD_CACHE_ROOT, cold_local_root  # noqa: E402
from offload_prediction_snapshots import archive_ready  # noqa: E402


CHAT_ROOT = COLD_CACHE_ROOT.parent / 'ai-chats'
CHAT_DAYS = 7
# 只搬對話本身；記憶、設定、索引一律唔掂。
CHATS = {'codex': (Path.home() / '.codex/sessions', '**/*.jsonl'),
         'gemini': (Path.home() / '.gemini/antigravity-cli/conversations', '*.db'),
         'claude': (Path.home() / '.claude/projects', '*/*.jsonl')}

# 檔名一定以對話 UUID 收尾；索引、設定或者舊版本唔會中
CHAT_NAME = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.(?:jsonl|db)$')


def in_use(path: Path) -> bool:
    """有程式開住（按 inode 認）；查唔到就當有人用。"""
    try:
        done = subprocess.run(['/usr/sbin/lsof', '-t', '--', str(path)], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return True
    return bool(done.stdout.strip()) or done.returncode != 1 or bool(done.stderr.strip())


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def identity(path: Path) -> tuple[int, ...]:
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns     # 冇 ctime：改名都會變


def move_file(source: Path, dest: Path, root: Path | None, check_open: bool = False) -> None:
    before = identity(source)
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = None
    try:
        with tempfile.NamedTemporaryFile(prefix='.cold-', dir=dest.parent, delete=False) as f:
            staging = Path(f.name)
        shutil.copy2(source, staging)
        if digest(source) != digest(staging):
            raise RuntimeError(f'checksum mismatch: {source}')
        if dest.exists():
            if digest(dest) != digest(staging):
                raise RuntimeError(f'conflicting destination: {dest}')
        else:
            ready = staging.with_name(staging.name + '.ready')
            os.replace(staging, ready)
            staging = ready
            try:
                os.link(staging, dest)
            except FileExistsError:
                if digest(dest) != digest(staging):
                    raise RuntimeError(f'conflicting destination: {dest}')
        if identity(source) != before:
            raise RuntimeError(f'source changed: {source}')
        if root is not None:
            (root / '.cold-tier.json').write_text('{"schema": 1}\n', encoding='utf-8')
        # 同一內容重新抓過：mtime 係「幾時抓」，要留最新嗰個
        if source.stat().st_mtime_ns > dest.stat().st_mtime_ns:
            shutil.copystat(source, dest)
        # 先改名再核對先刪：改名同刪除之間有人寫新版，新版會喺原名，唔會畀我哋刪走
        held = source.with_name(f'.cold-held-{os.getpid()}-{time.time_ns()}-{source.name}')
        os.rename(source, held)
        # 改咗名之後冇人再開得到，呢刻冇人開住就真係冇人寫
        if (check_open and in_use(held)) or identity(held) != before:
            try:
                os.link(held, source)           # 原名已有更新版就唔覆蓋，held 留低畀人睇
                held.unlink()
            except FileExistsError:
                pass
            raise RuntimeError(f'source changed: {source}')
        held.unlink()
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


def run(days: float, budget: float, dry_run: bool) -> int:
    reason = archive_ready(COLD_CACHE_ROOT)
    if reason:
        print(f'跳過冷層：{reason}')
        return 0
    start = time.monotonic()
    cutoff = time.time() - days * 86400
    count = size = errors = 0
    for tier in ('sportsbetform', 'espn_http'):
        root, store = cold_local_root(tier), (COLD_CACHE_ROOT / tier).resolve()
        if root == store or root in store.parents or store in root.parents:
            errors += 1
            print(f'錯誤：{tier} 本機同外置碟係同一個地方，唔搬', file=sys.stderr)
            continue
        for source in root.rglob('*'):
            if time.monotonic() - start >= budget:
                print('時間預算用完，留待下次')
                print(f'{count} files, {size / 1024**2:.2f} MiB, {errors} errors')
                return int(errors > 0)
            try:
                if source.is_symlink() or not source.is_file() or source.name.startswith('.'):
                    continue
                s = source.stat()
                if s.st_mtime >= cutoff or s.st_atime >= cutoff:
                    continue
                if not dry_run:
                    move_file(source, COLD_CACHE_ROOT / tier / source.relative_to(root), root)
                count += 1
                size += s.st_size
            except (OSError, RuntimeError) as exc:
                errors += 1
                print(f'錯誤：{exc}', file=sys.stderr)
    print(f'{count} files, {size / 1024**2:.2f} MiB, {errors} errors' + (' (dry-run)' if dry_run else ''))
    left = budget - (time.monotonic() - start)
    return int(errors > 0) | (move_chats(left, dry_run) if left > 0 else 0)


def move_chats(budget: float, dry_run: bool) -> int:
    start, cutoff = time.monotonic(), time.time() - CHAT_DAYS * 86400
    count = size = errors = 0
    for tool, (root, pattern) in CHATS.items():
        for source in sorted(root.glob(pattern)) if root.is_dir() else []:
            if time.monotonic() - start >= budget:
                break
            try:
                if source.is_symlink() or not source.is_file() or source.name.startswith('.'):
                    continue
                s = source.stat()
                if s.st_mtime >= cutoff or not CHAT_NAME.search(source.name):
                    continue
                # SQLite 仲有未寫入主檔嘅內容 = 有人開住
                if any(source.with_name(source.name + end).exists() for end in ('-wal', '-shm', '-journal')):
                    continue
                if not dry_run:
                    if in_use(source):
                        continue
                    dest = CHAT_ROOT / tool / source.relative_to(root)
                    if dest.is_file() and digest(dest) != digest(source):      # 搬返之後續寫過：舊版改名留低
                        os.link(dest, dest.with_name(f'{dest.stem}.{digest(dest)[:16]}-{time.time_ns()}{dest.suffix}'))
                        dest.unlink()
                    move_file(source, dest, None, check_open=True)
                count += 1
                size += s.st_size
            except (OSError, RuntimeError) as exc:
                errors += 1
                print(f'錯誤：{exc}', file=sys.stderr)
    print(f'舊 AI 對話 {count} 個，{size / 1024**2:.2f} MiB，{errors} errors' + (' (dry-run)' if dry_run else ''))
    return int(errors > 0)


def restore_chat(wanted: str) -> int:
    """抄返本機（外置碟嗰份留低）；更新時間，唔係今晚又會搬走。"""
    if len(wanted) < 8 or any(c in wanted for c in '/*?['):
        print('對話 ID 最少 8 個字', file=sys.stderr)
        return 2
    found = 0
    for tool, (root, pattern) in CHATS.items():
        base = CHAT_ROOT / tool
        for cold in base.glob(pattern):
            if wanted not in cold.name or not CHAT_NAME.search(cold.name):
                continue
            local = root / cold.relative_to(base)
            if local.exists():
                print(f'本機已有：{local}')
            else:
                local.parent.mkdir(parents=True, exist_ok=True)
                partial = local.with_name(f'.cold-restore-{os.getpid()}-{time.time_ns()}-{local.name}')
                try:
                    shutil.copy2(cold, partial)
                    if digest(partial) != digest(cold):
                        raise RuntimeError(f'checksum mismatch: {cold}')
                    os.utime(partial)
                    os.link(partial, local)         # app 啱啱開咗同名新檔就失敗，唔會覆蓋
                    print(f'已搬返：{local}')
                except FileExistsError:
                    print(f'本機已有：{local}')
                finally:
                    partial.unlink(missing_ok=True)
            found += 1
    if not found:
        print('搵唔到（外置碟有冇插？）', file=sys.stderr)
    return int(not found)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--days', type=float, default=45)
    parser.add_argument('--time-budget', type=float, default=900)
    parser.add_argument('--restore-chat', metavar='ID')
    args = parser.parse_args()
    if args.days < 0 or args.time_budget <= 0:
        parser.error('days must be nonnegative and time budget positive')
    if args.dry_run:
        return run(args.days, args.time_budget, True)
    lockpath = Path(tempfile.gettempdir()) / 'wongchoi-cold-tier.lock'
    with lockpath.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('冷層搬移已在運行，跳過')
            return int(bool(args.restore_chat))
        if args.restore_chat:
            return restore_chat(args.restore_chat)
        return run(args.days, args.time_budget, False)


if __name__ == '__main__':
    raise SystemExit(main())
