"""Ephemeral encrypted APFS scratch for large macOS backup operations.

Only a random passphrase is sent over stdin. The persistent backup key is
never used for temporary images. Do not recursively remove a mount point.
"""
from __future__ import annotations

import os
import plistlib
import secrets
import shutil
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

DISK = '/usr/sbin/diskutil'
IMAGE = '/usr/bin/hdiutil'


class ScratchError(RuntimeError):
    pass


def _disk(*args, secret=None):
    try:
        proc = subprocess.run([str(a) for a in args], input=secret or b'',
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        raise ScratchError('加密暫存工具無法完成') from None
    if proc.returncode:
        raise ScratchError('加密暫存工具執行失敗')
    return proc.stdout


def _info(*args, secret=None):
    try:
        result = plistlib.loads(_disk(*args, secret=secret))
        if isinstance(result, dict):
            return result
    except (plistlib.InvalidFileException, TypeError, ValueError):
        pass
    raise ScratchError('無法核實加密暫存裝置')


def _identity(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise ScratchError('暫存路徑已更換')
    return info.st_dev, info.st_ino


def _private(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700
            or info.st_uid != os.geteuid()):
        raise ScratchError('暫存目錄權限不安全')


@contextmanager
def encrypted_workspace(root: Path, estimate: int, verify_host):
    """Use only a new, verified image below the already checked scratch root."""
    if type(estimate) is not int or estimate <= 0:
        raise ScratchError('加密暫存大小無效')
    verify_host(root)
    capacity = max(512 * 1024**2, estimate + estimate // 4 + 256 * 1024**2)
    if shutil.disk_usage(root).free < capacity:
        raise ScratchError('加密暫存空間不足')
    base = Path(tempfile.mkdtemp(dir=root, prefix='offsite-private-'))
    base_id = _identity(base)
    image = base / 'work.asif'
    mount = base / 'volume'
    img_id = volume_id = None

    def host():
        verify_host(base)
        if _identity(base) != base_id or (img_id and _identity(image) != img_id):
            raise ScratchError('加密映像位置已更換')
        _private(base)

    def volume():
        host()
        if (volume_id is None or _identity(mount) != volume_id or not os.path.ismount(mount)
                or volume_id[0] == base_id[0]):
            raise ScratchError('加密暫存裝置已更換或卸載')

    try:
        host()
        secret = (secrets.token_hex(32) + '\n').encode('ascii')
        _disk(DISK, 'image', 'create', 'blank', '--encrypt', '--stdinpassphrase',
              '--format', 'ASIF', '--size', capacity, '--volumeName', 'WCPrivate',
              '--fs', 'APFS', image, secret=secret)
        host()
        img_id = _identity(image)
        if (not image.is_file() or img_id[0] != base_id[0]
                or _info(IMAGE, 'isencrypted', image, '-plist').get('encrypted') is not True):
            raise ScratchError('磁碟映像未確認加密')
        host()
        if os.path.lexists(mount):
            raise ScratchError('掛載點已被佔用')
        info = _info(DISK, 'image', 'attach', '--nobrowse', '--mountPoint', mount,
                     '--mountOptions', 'noexec,nosuid,nodev', '--stdinpassphrase', '--plist',
                     image, secret=secret)
        del secret
        matches = [item for item in info.get('system-entities', [])
                   if isinstance(item, dict) and item.get('mount-point') == str(mount)]
        if len(matches) != 1 or not os.path.ismount(mount):
            raise ScratchError('無法確認指定掛載點')
        volume_id = _identity(mount)
        volume()
        if shutil.disk_usage(mount).free < estimate:
            raise ScratchError('加密暫存可用容量不足')
        work = Path(tempfile.mkdtemp(dir=mount, prefix='private-'))
        work_id = _identity(work)

        def check():
            volume()
            if _identity(work) != work_id or work_id[0] != volume_id[0]:
                raise ScratchError('加密暫存目錄已更換')
            _private(work)

        check()
        yield work, check
    finally:
        host()
        if os.path.ismount(mount):
            # Never eject an unknown/replaced filesystem, including on timeout.
            volume()
            _disk(DISK, 'eject', mount)
            host()
        if os.path.ismount(mount) or mount.is_symlink():
            raise ScratchError('未能卸載加密暫存')
        if mount.is_dir():
            mount.rmdir()
        if img_id is not None and _identity(image) == img_id:
            image.unlink()
        base.rmdir()
