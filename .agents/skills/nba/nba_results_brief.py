"""Immutable, content-addressed copies of NBA results briefs."""
import fcntl
import hashlib
import json
import os
import re
import tempfile
import warnings
from pathlib import Path
from datetime import datetime, timezone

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
    if versions.is_symlink():
        raise ValueError('invalid results archive directory')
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
            if target.is_symlink() or not target.is_file() or target.read_bytes() != raw:
                raise ValueError(f'corrupt results archive: {target}')
    finally:
        os.unlink(name)


def _observe(folder, raw):
    """Record the first completed observation of these exact bytes."""
    directory = folder / '_results_brief_observations'
    directory.mkdir(exist_ok=True)
    if directory.is_symlink():
        raise ValueError('invalid observations directory')
    sha = _sha(raw)
    target = directory / (sha + '.json')
    data = json.dumps({'sha256': sha, 'observed_at': datetime.now(timezone.utc).isoformat()}).encode()
    fd, name = tempfile.mkstemp(prefix='.observation-', dir=directory)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(name, target)
        except FileExistsError:
            # Validate the existing record; never replace the earliest observation.
            observations(folder)
    finally:
        os.unlink(name)


def observations(folder):
    directory = Path(folder) / '_results_brief_observations'
    if directory.is_symlink():
        raise ValueError('invalid observations directory')
    if not directory.exists():
        return {}
    result = {}
    for path in directory.iterdir():
        if path.suffix != '.json':
            continue
        if path.is_symlink() or not path.is_file() or not re.fullmatch(r'[0-9a-f]{64}', path.stem):
            raise ValueError('invalid observation entry')
        record = json.loads(path.read_bytes())
        if not isinstance(record, dict) or record.get('sha256') != path.stem:
            raise ValueError('invalid observation digest')
        try:
            at = datetime.fromisoformat(record['observed_at'].replace('Z', '+00:00'))
            if at.tzinfo is None or at.utcoffset().total_seconds() != 0:
                raise ValueError('observation must be UTC')
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise ValueError('invalid observation time') from exc
        result[path.stem] = at.isoformat()
    return result


def partial_index_marker(path):
    """Blocks use of the current brief if a failed fetch cannot publish its partial flag."""
    return Path(path).with_suffix('.index-partial')


def current_brief_bytes(path):
    """None while the current scoreboard is marked partial, even if its file is missing."""
    marker = partial_index_marker(path)
    if marker.exists():
        return None
    raw = Path(path).read_bytes()
    return None if marker.exists() else raw


def write_results_brief(path, brief):
    path = Path(path)
    raw = json.dumps(brief, ensure_ascii=False, indent=2).encode('utf-8')
    # Serialize competing writers, including the old-version read.
    with (path.parent / '.results_brief.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        marker = partial_index_marker(path)
        if brief.get('index_partial'):
            marker.touch()
        if path.exists():
            old = path.read_bytes()
            if old != raw:
                try:
                    _archive(path.parent, old)
                except (OSError, ValueError) as exc:
                    raise RuntimeError(f"Cannot archive previous NBA results brief {path}: {exc}") from exc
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
            marker.unlink(missing_ok=True)  # The published bytes now carry the index status.
            try:
                _observe(path.parent, raw)
            except (OSError, ValueError) as exc:
                warnings.warn(f"NBA results observation failed: {exc}", RuntimeWarning)
        finally:
            if os.path.exists(name):
                os.unlink(name)
