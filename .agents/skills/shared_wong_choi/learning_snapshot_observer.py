"""Observe local snapshot manifest bytes; never alter the snapshots."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone, timedelta
from contextvars import ContextVar
from contextlib import contextmanager
import json
import hashlib
import os
from pathlib import Path
import sys
import re
import stat
from contextlib import ExitStack

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
import wongchoi_paths as paths
import hypothesis_judge
from learning_chain import Chain, atomic_replace, canonical
from learning_racing_time import valid_witness
from immutable_snapshot import bounded_regular_read

class WitnessChanged(Exception):
    """Witness changed during a decision; retry from scratch."""

class WitnessOffline(OSError):
    """Witness chain cannot be verified; do not treat it as an absent observation."""

_FIXED_ROWS = ContextVar("fixed_witness_rows", default=None)
_BATCH_ROWS = ContextVar("batch_witness_rows", default=None)
_BATCH_NBA = ContextVar("batch_used_nba", default=None)

WITNESS_ROOT = Path.home() / "WongChoiData" / "WongChoiControl"
SCHEDULER_ROOT = Path.home() / 'wongchoi-scheduler'

def _witness_root(root):
    if root is not None and Path(root).resolve() != WITNESS_ROOT.resolve():
        raise ValueError("untrusted witness root")
    return WITNESS_ROOT

def _live_inventory(live):
    """Read through pinned descriptors; reject symlinks and renamed ancestors."""
    live = Path(os.path.abspath(live))
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        def opened(name, parent=None, owner=stack):
            fd = os.open(name, flags, dir_fd=parent)
            owner.callback(os.close, fd)
            return fd
        root = opened('/')
        links = []
        current = root
        for part in live.parts[1:]:
            child = opened(part, current); links.append((current, part, child)); current = child
        def check(chain):
            for parent, name, fd in chain:
                actual = os.stat(name, dir_fd=parent, follow_symlinks=False)
                held = os.fstat(fd)
                if not stat.S_ISDIR(actual.st_mode) or (actual.st_dev, actual.st_ino) != (held.st_dev, held.st_ino):
                    raise OSError('snapshot directory changed: ' + name)
        def entries(fd):
            with os.scandir(fd) as it: return sorted((e.name for e in it))
        result = []
        for day in entries(current):
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2} NBA Analysis', day): continue
            with ExitStack() as day_stack:
                dayfd = opened(day, current, day_stack)
                chain = links + [(current, day, dayfd)]
                try: folderfd = opened('_prediction_snapshots', dayfd, day_stack)
                except FileNotFoundError: continue
                chain += [(dayfd, '_prediction_snapshots', folderfd)]
                for stamp in entries(folderfd):
                    if stamp.startswith('.') or stamp.endswith('.tmp'): continue
                    mode = os.stat(stamp, dir_fd=folderfd, follow_symlinks=False).st_mode
                    if not stat.S_ISDIR(mode) and not stat.S_ISLNK(mode): continue
                    with ExitStack() as stamp_stack:
                        stampfd = opened(stamp, folderfd, stamp_stack)
                        subchain = chain + [(folderfd, stamp, stampfd)]
                        try: fd = os.open('manifest.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=stampfd)
                        except FileNotFoundError: continue
                        try:
                            before = os.fstat(fd)
                            if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= 32 * 1024 * 1024:
                                raise ValueError('expected bounded regular manifest')
                            chunks = []
                            while True:
                                chunk = os.read(fd, 1024 * 1024)
                                if not chunk: break
                                chunks.append(chunk)
                                if sum(map(len, chunks)) > 32 * 1024 * 1024: raise ValueError('manifest too large')
                            after = os.fstat(fd)
                            published = os.stat('manifest.json', dir_fd=stampfd, follow_symlinks=False)
                            identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_mode)
                            if identity(before) != identity(after) or identity(after) != identity(published):
                                raise OSError('snapshot manifest changed')
                            check(subchain)
                            relative = f'scheduler/{day}/_prediction_snapshots/{stamp}/manifest.json'
                            result.append(('nba', relative, hashlib.sha256(b''.join(chunks)).hexdigest()))
                        finally: os.close(fd)
        check(links)
        return result

def manifests(data_root=None, scheduler_root=None, optional=(), missing=None, only=None):
    if data_root is None and os.environ.get('PYTEST_CURRENT_TEST'):
        raise ValueError('tests must inject data_root')
    base = Path(data_root) if data_root is not None else paths.DATA_ROOT
    homes = {'au': base / 'Wong Choi Horse Race Analysis' / 'AU_Racing',
             'hkjc': base / 'Wong Choi Horse Race Analysis' / 'HK_Racing',
             'nba': base / 'Wong Choi NBA Analysis',
             'tennis': paths.tennis_analysis_root(base)}
    if data_root is None: homes = {'au': paths.AU_RACING, 'hkjc': paths.HK_RACING, 'nba': paths.NBA_ANALYSIS, 'tennis': paths.tennis_analysis_root()}
    for domain, home in homes.items():
        if only is not None and domain not in only: continue
        if not home.is_dir():
            if domain in optional:
                # Optional domain offline: report it, keep the other domains' witness running.
                if missing is not None: missing.append(domain)
                continue
            raise FileNotFoundError('snapshot source root missing: ' + str(home))
        names = (('Learning_Snapshots',) if domain == 'tennis' else
                 ('_prediction_snapshots',) if domain == 'nba' else
                 ('_prediction_snapshots', 'Prediction_Snapshots'))
        def scan_error(exc): raise exc
        for parent, dirs, _ in os.walk(home, onerror=scan_error, followlinks=False):
            candidates = [name for name in dirs if not name.startswith('.')
                          and not name.endswith('.tmp') and not (Path(parent) / name).is_symlink()]
            # Snapshot folders are handled below, never recursively traversed by walk.
            dirs[:] = [name for name in candidates if name not in names]
            for dirname in sorted(set(candidates) & set(names)):
                folder = Path(parent) / dirname
                if domain in ('au', 'hkjc'):
                    # Never follow an offload marker, even when the archive is online.
                    if paths.snapshot_offload_marker(folder.parent, dirname).exists(): continue
                    if paths.prediction_snapshot_dir(folder.parent, dirname) != folder: continue
                with os.scandir(folder) as entries:
                    snapshots = sorted((Path(entry.path) for entry in entries if entry.is_dir(follow_symlinks=False)), key=str)
                if domain == 'tennis':
                    snapshots = [version for run in snapshots if not run.name.startswith('.') and not run.name.endswith('.tmp')
                                 for version in sorted(run.iterdir()) if version.is_dir() and not version.is_symlink()]
                for snapshot in snapshots:
                    if snapshot.name.startswith('.') or snapshot.name.endswith('.tmp'): continue
                    path = snapshot / 'manifest.json'
                    if path.is_file() and not path.is_symlink():
                        try: relative = path.relative_to(base)
                        except ValueError:
                            if domain != 'tennis':
                                raise ValueError('snapshot outside data root: ' + str(path))
                            # Preserve the external root in the witness identity.
                            relative = path.absolute()
                        yield domain, path, relative.as_posix()

def observe(*, root=None, data_root=None, scheduler_root=None, now=None):
    root = _witness_root(root)
    chain = Chain(root, 'snapshot_observations')
    with chain.locked():
        atomic_replace(chain.dir / 'snapshot_observer_status.json', (canonical({'state': 'in_progress'}) + '\n').encode())
        rows = chain.verify(repair_head=True)
        seen = {(r.get('domain'), r.get('path'), r.get('manifest_sha256')) for r in rows}
        paths_seen = {(r.get('domain'), r.get('path')) for r in rows}
        count = 0
        # Read the whole inventory before appending: an unreadable source is offline.
        missing = []
        others = ('au', 'hkjc', 'tennis')
        archive = [(domain, relative, hashlib.sha256(bounded_regular_read(path)).hexdigest())
                   for domain, path, relative in manifests(data_root, only=others)]
        nba_error = None
        try:
            # Scan and read NBA separately: any NBA archive error pauses NBA only.
            archive += [(domain, relative, hashlib.sha256(bounded_regular_read(path)).hexdigest())
                        for domain, path, relative in manifests(data_root, optional=('nba',), missing=missing, only=('nba',))]
        except (OSError, ValueError) as exc:
            nba_error = exc
        live = Path(scheduler_root) if scheduler_root is not None else (SCHEDULER_ROOT if data_root is None else None)
        nba_status = {'state': 'succeeded'}
        try:
            if 'nba' in missing: raise FileNotFoundError('NBA archive root missing')
            if nba_error is not None: raise nba_error
            inventory = (_live_inventory(live) if live is not None else []) + archive
        except (OSError, ValueError) as exc:
            inventory = [item for item in archive if item[0] != 'nba']
            nba_status = {'state': 'offline', 'reason': str(exc)}
        def counterpart(path):
            prefix = 'Wong Choi NBA Analysis/'
            if path.startswith('scheduler/'): return prefix + path[len('scheduler/'):]
            if path.startswith(prefix): return 'scheduler/' + path[len(prefix):]
            return None
        for domain, relative, sha in inventory:
            at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
            key = (domain, relative, sha)
            if key in seen: continue
            paired = counterpart(relative) if domain == 'nba' else None
            event = ('conflict' if (domain, relative) in paths_seen else
                     'alias' if paired and (domain, paired, sha) in seen else 'observe')
            chain.append(rows, {'event': event, 'domain': domain, 'path': relative, 'manifest_sha256': sha, 'observed_at': at, 'at': at})
            seen.add(key); paths_seen.add((domain, relative)); count += event != 'alias'
        chain.checkpoint(rows)  # heartbeat even when nothing new
        status = {'state': 'succeeded', 'completed_at': (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(), 'count': count, 'rows': len(rows), 'nba_live': nba_status}
        atomic_replace(chain.dir / 'snapshot_observer_status.json', (canonical(status) + '\n').encode())
        return count

def _check_heartbeat(chain):
    status = json.loads(bounded_regular_read(chain.dir / "snapshot_observer_status.json"))
    completed = datetime.fromisoformat(status["completed_at"].replace("Z", "+00:00"))
    now = datetime.now(timezone.utc)
    if status.get("state") != "succeeded" or completed.utcoffset() is None or not timedelta(0) <= now - completed <= timedelta(minutes=30):
        raise WitnessOffline("witness heartbeat stale")


def verified_observations(*, root=None):
    try:
        chain = Chain(_witness_root(root), 'snapshot_observations')
        if not chain.head.is_file() or not chain.backup.is_file():
            raise WitnessOffline('witness chain unavailable')
        rows = chain.verify()
        _check_heartbeat(chain)
        return rows
    except Exception as exc:
        raise WitnessOffline('witness chain unavailable') from exc

@contextmanager
def fixed_observations(*, root=None):
    rows = verified_observations(root=root)
    token = _FIXED_ROWS.set(rows)
    try:
        yield
    finally:
        _FIXED_ROWS.reset(token)

@contextmanager
def observation_batch():
    """Fix the first verified witness inventory for the whole read batch."""
    if _BATCH_ROWS.get() is not None or _FIXED_ROWS.get() is not None:
        yield
        return
    token = _BATCH_ROWS.set([])
    nba_token = _BATCH_NBA.set([])
    try:
        yield
        batch = _BATCH_ROWS.get()
        if batch:
            current = verified_observations()  # Check availability again; retain the fixed inventory.
            if _BATCH_NBA.get():
                status = json.loads(bounded_regular_read(Chain(_witness_root(None), 'snapshot_observations').dir / 'snapshot_observer_status.json'))
                if status.get('nba_live', {}).get('state') != 'succeeded':
                    raise WitnessChanged('NBA live witness went offline during batch')
                if status.get('rows') != len(current):
                    raise WitnessChanged('witness chain moved while the batch closed')
            def conflicts(rows):
                paths = {(r.get('domain'), r.get('path')) for r in rows if r.get('event') == 'conflict'}
                # Every SHA ever seen at a conflicted path is quarantined, including later versions.
                return {(r.get('domain'), r.get('path'), r.get('manifest_sha256')) for r in rows
                        if (r.get('domain'), r.get('path')) in paths}
            if conflicts(current) - conflicts(batch[0]):
                # 讀緊期間出現新衝突：成批作廢，下次重試，唔接受舊見證。
                raise WitnessChanged('witness conflict appeared during batch')
    finally:
        _BATCH_ROWS.reset(token)
        _BATCH_NBA.reset(nba_token)

@contextmanager
def unchanged_observations():
    """Hold the observer lock through the irreversible write."""
    chain = Chain(_witness_root(None), 'snapshot_observations')
    with chain.locked():
        rows = verified_observations()
        if _FIXED_ROWS.get() is None or rows != _FIXED_ROWS.get():
            raise WitnessChanged('witness chain changed')
        yield

def first_observation(domain, manifest_sha256, event_start, *, decision_at=None, root=None):
    from learning_arm_dsl import _utc
    try:
        root = _witness_root(root)
        def nba_live_ok(used=None):
            status = json.loads(bounded_regular_read(Chain(root, 'snapshot_observations').dir / 'snapshot_observer_status.json'))
            if status.get('nba_live', {}).get('state') != 'succeeded':
                raise WitnessOffline('NBA live witness offline')
            # The live status must describe the same chain version the rows came from.
            if used is not None and status.get('rows') != len(used):
                raise WitnessOffline('NBA live status does not match witness rows')
        if domain == 'nba':
            nba_live_ok()
            if _BATCH_NBA.get() is not None: _BATCH_NBA.get().append(True)
        start = _utc(event_start) if isinstance(event_start, str) else event_start.astimezone(timezone.utc)
        rows = _FIXED_ROWS.get()
        if rows is not None:
            if domain == 'nba':
                # NBA runner checks the heartbeat per leg and re-verifies the chain before sealing.
                _check_heartbeat(Chain(root, 'snapshot_observations'))
            else:
                verified_observations(root=root)  # AU／HKJC unchanged: full chain check per decision.
        else:
            batch = _BATCH_ROWS.get()
            if batch is not None:
                if not batch:
                    batch.append(verified_observations(root=root))
                rows = batch[0]
            else:
                rows = verified_observations(root=root)
        matches = [r for r in rows if r.get('event') == 'observe' and r.get('domain') == domain
                   and r.get('manifest_sha256') == manifest_sha256]
        # A conflicting path quarantines both versions, including the original.
        conflicts = {(r.get('domain'), r.get('path')) for r in rows if r.get('event') == 'conflict'}
        matches = [r for r in matches if (domain, r.get('path')) not in conflicts]
        if domain == 'nba':
            # Live and archive copies share bytes but not names: a SHA quarantined at any path stays quarantined.
            quarantined = {r.get('manifest_sha256') for r in rows
                           if r.get('domain') == 'nba' and ('nba', r.get('path')) in conflicts}
            nba_live_ok(rows)  # status may have gone offline, or moved on, while rows were read
            if manifest_sha256 in quarantined: return None
        if not matches: return None
        observed = min(_utc(r['observed_at']) for r in matches)
        decision = _utc(decision_at) if isinstance(decision_at, str) else decision_at
        if decision is None:
            if observed >= start: return None
        elif not valid_witness(decision, observed, start): return None
        return observed
    except Exception as exc:
        raise WitnessOffline('witness chain unavailable') from exc

def observed_before(domain, manifest_sha256, event_start, *, root=None):
    return first_observation(domain, manifest_sha256, event_start, root=root) is not None

def main():
    p = argparse.ArgumentParser(); p.add_argument('command', choices=['observe']); p.parse_args()
    print(observe())
if __name__ == '__main__': main()
