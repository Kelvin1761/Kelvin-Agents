"""Immutable, content-addressed copies of NBA results briefs."""
import fcntl
import hashlib
import json
import os
import re
import tempfile
import warnings
from pathlib import Path

EVIDENCE_ARCHIVE_FROM = '2026-12-17'


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def results_brief_bytes_by_sha(folder, sha):
    folder = Path(folder)
    if not re.fullmatch(r"[0-9a-f]{64}", str(sha)):
        return None
    paths = [*sorted(folder.glob('Results_Brief_*.json')), folder / '_results_brief_versions' / f'{sha}.json']
    read_error = None
    for path in paths:
        try:
            raw = path.read_bytes()
            if _sha(raw) == sha:
                return path, raw
        except FileNotFoundError:
            continue
        except OSError as exc:
            read_error = exc
    if read_error:
        raise read_error
    return None


def results_brief_by_sha(folder, sha):
    match = results_brief_bytes_by_sha(folder, sha)
    return match[0] if match else None


def archived_results(folder):
    """Verified prior source bytes. Never treat an archive filename as proof."""
    directory = Path(folder) / '_results_brief_versions'
    if directory.is_symlink():
        raise ValueError('invalid results archive directory')
    if not directory.exists():
        return {}
    versions = {}
    for path in directory.iterdir():
        if path.suffix != '.json':
            continue
        if (path.is_symlink() or not path.is_file() or not re.fullmatch(r'[0-9a-f]{64}', path.stem)):
            raise ValueError('invalid results archive entry')
        data = path.read_bytes()
        if _sha(data) != path.stem:
            raise ValueError('corrupt results archive')
        versions[path.stem] = data
    return versions


def _archive(folder, raw):
    versions = folder / '_results_brief_versions'
    versions.mkdir(exist_ok=True)
    target = versions / f'{_sha(raw)}.json'
    fd, name = tempfile.mkstemp(prefix='.brief-', dir=versions)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(name, target)
        except FileExistsError:
            if target.read_bytes() != raw:
                raise ValueError(f'corrupt results archive: {target}')
    finally:
        os.unlink(name)


def write_results_brief(path, brief):
    path = Path(path)
    raw = json.dumps(brief, ensure_ascii=False, indent=2).encode('utf-8')
    # Serialize competing writers, including the old-version read.
    with (path.parent / '.results_brief.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.exists():
            old = path.read_bytes()
            if old != raw:
                try:
                    _archive(path.parent, old)
                except (OSError, ValueError) as exc:
                    warnings.warn(f"NBA results archive failed: {exc}", RuntimeWarning)
        try:
            _archive(path.parent, raw)
        except (OSError, ValueError) as exc:
            warnings.warn(f"NBA results archive failed: {exc}", RuntimeWarning)
        fd, name = tempfile.mkstemp(prefix='.results-brief-', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
