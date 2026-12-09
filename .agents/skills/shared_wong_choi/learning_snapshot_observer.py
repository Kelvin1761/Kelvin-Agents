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

WITNESS_ROOT = Path.home() / "WongChoiData" / "WongChoiControl"
SCHEDULER_ROOT = Path.home() / 'wongchoi-scheduler'

def _witness_root(root):
    if root is not None and Path(root).resolve() != WITNESS_ROOT.resolve():
        raise ValueError("untrusted witness root")
    return WITNESS_ROOT

def manifests(data_root=None, scheduler_root=None):
    if data_root is None and os.environ.get('PYTEST_CURRENT_TEST'):
        raise ValueError('tests must inject data_root')
    base = Path(data_root) if data_root is not None else paths.DATA_ROOT
    live = Path(scheduler_root) if scheduler_root is not None else (SCHEDULER_ROOT if data_root is None else None)
    if live is not None:
        if not live.is_dir(): raise FileNotFoundError('snapshot scheduler root missing: ' + str(live))
        with os.scandir(live) as entries:
            days = sorted((Path(e.path) for e in entries if e.is_dir(follow_symlinks=False)
                           and re.fullmatch(r'\d{4}-\d{2}-\d{2} NBA Analysis', e.name)), key=str)
        for day in days:
            folder = day / '_prediction_snapshots'
            if folder.is_symlink() or not folder.exists(): continue
            with os.scandir(folder) as entries:
                snapshots = sorted((Path(e.path) for e in entries if e.is_dir(follow_symlinks=False)
                                    and not e.name.startswith('.') and not e.name.endswith('.tmp')), key=str)
            for snapshot in snapshots:
                path = snapshot / 'manifest.json'
                if path.is_file() and not path.is_symlink():
                    yield 'nba', path, 'scheduler/' + path.relative_to(live).as_posix()
    homes = {'au': base / 'Wong Choi Horse Race Analysis' / 'AU_Racing',
             'hkjc': base / 'Wong Choi Horse Race Analysis' / 'HK_Racing',
             'nba': base / 'Wong Choi NBA Analysis',
             'tennis': base / 'Wong Choi Tennis Analysis'}
    if data_root is None: homes = {'au': paths.AU_RACING, 'hkjc': paths.HK_RACING, 'nba': paths.NBA_ANALYSIS, 'tennis': paths.TENNIS_ANALYSIS}
    for domain, home in homes.items():
        if not home.is_dir(): raise FileNotFoundError('snapshot source root missing: ' + str(home))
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
                        except ValueError: raise ValueError('snapshot outside data root: ' + str(path))
                        yield domain, path, relative.as_posix()

def observe(*, root=None, data_root=None, scheduler_root=None, now=None):
    root = _witness_root(root)
    chain = Chain(root, 'snapshot_observations')
    with chain.locked():
        atomic_replace(chain.dir / 'snapshot_observer_status.json', (canonical({'state': 'in_progress'}) + '\n').encode())
        rows = chain.verify(repair_head=True)
        seen = {(r.get('domain'), r.get('path'), r.get('manifest_sha256')) for r in rows}
        paths_seen = {(r.get('domain'), r.get('path')) for r in rows}
        nba_hashes = {r.get('manifest_sha256') for r in rows if r.get('domain') == 'nba'}
        count = 0
        # Read the whole inventory before appending: an unreadable source is offline.
        source = manifests(data_root) if scheduler_root is None else manifests(data_root, scheduler_root)
        inventory = [(domain, relative, hashlib.sha256(bounded_regular_read(path)).hexdigest())
                     for domain, path, relative in source]
        for domain, relative, sha in inventory:
            at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
            key = (domain, relative, sha)
            if key in seen: continue
            if domain == 'nba' and sha in nba_hashes and (domain, relative) not in paths_seen: continue
            event = 'conflict' if (domain, relative) in paths_seen else 'observe'
            chain.append(rows, {'event': event, 'domain': domain, 'path': relative, 'manifest_sha256': sha, 'observed_at': at, 'at': at})
            seen.add(key); paths_seen.add((domain, relative)); count += 1
            if domain == 'nba': nba_hashes.add(sha)
        chain.checkpoint(rows)  # heartbeat even when nothing new
        status = {'state': 'succeeded', 'completed_at': (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(), 'count': count}
        atomic_replace(chain.dir / 'snapshot_observer_status.json', (canonical(status) + '\n').encode())
        return count

def verified_observations(*, root=None):
    try:
        chain = Chain(_witness_root(root), 'snapshot_observations')
        if not chain.head.is_file() or not chain.backup.is_file():
            raise WitnessOffline('witness chain unavailable')
        rows = chain.verify()
        status = json.loads(bounded_regular_read(chain.dir / "snapshot_observer_status.json"))
        completed = datetime.fromisoformat(status["completed_at"].replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        if status.get("state") != "succeeded" or completed.utcoffset() is None or not timedelta(0) <= now - completed <= timedelta(minutes=30):
            raise WitnessOffline("witness heartbeat stale")
        return rows
    except Exception as exc:
        raise WitnessOffline('witness chain unavailable') from exc

@contextmanager
def fixed_observations():
    rows = verified_observations()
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
    try:
        yield
        batch = _BATCH_ROWS.get()
        if batch:
            current = verified_observations()  # Check availability again; retain the fixed inventory.
            conflicts = lambda rows: {(r.get('domain'), r.get('path')) for r in rows if r.get('event') == 'conflict'}
            if conflicts(current) - conflicts(batch[0]):
                # 讀緊期間出現新衝突：成批作廢，下次重試，唔接受舊見證。
                raise WitnessChanged('witness conflict appeared during batch')
    finally:
        _BATCH_ROWS.reset(token)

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
        start = _utc(event_start) if isinstance(event_start, str) else event_start.astimezone(timezone.utc)
        rows = _FIXED_ROWS.get()
        if rows is not None:
            verified_observations(root=root)  # Existing fixed decisions require a live heartbeat.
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
