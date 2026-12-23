#!/usr/bin/env python3
"""Offload old, unused HTTP cache files after copying and verifying them."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from wongchoi_paths import COLD_CACHE_ROOT, cold_local_root  # noqa: E402
from offload_prediction_snapshots import archive_ready  # noqa: E402


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def identity(path: Path) -> tuple[int, ...]:
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns     # 冇 ctime：改名都會變


def move_file(source: Path, dest: Path, root: Path) -> None:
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
        (root / '.cold-tier.json').write_text('{"schema": 1}\n', encoding='utf-8')
        # 同一內容重新抓過：mtime 係「幾時抓」，要留最新嗰個
        if source.stat().st_mtime_ns > dest.stat().st_mtime_ns:
            shutil.copystat(source, dest)
        # 先改名再核對先刪：改名同刪除之間有人寫新版，新版會喺原名，唔會畀我哋刪走
        held = source.with_name(f'.cold-held-{os.getpid()}-{time.time_ns()}-{source.name}')
        os.rename(source, held)
        if identity(held) != before:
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
    return int(errors > 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--days', type=float, default=45)
    parser.add_argument('--time-budget', type=float, default=900)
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
            return 0
        return run(args.days, args.time_budget, False)


if __name__ == '__main__':
    raise SystemExit(main())
