"""Observe local snapshot manifest bytes; never alter the snapshots."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
import wongchoi_paths as paths
import hypothesis_judge
from learning_chain import Chain

def manifests(data_root=None):
    if data_root is None and os.environ.get('PYTEST_CURRENT_TEST'):
        raise ValueError('tests must inject data_root')
    base = Path(data_root) if data_root is not None else paths.DATA_ROOT
    homes = {'au': base / 'Wong Choi Horse Race Analysis' / 'AU_Racing',
             'hkjc': base / 'Wong Choi Horse Race Analysis' / 'HK_Racing',
             'nba': base / 'Wong Choi NBA Analysis'}
    if data_root is None: homes = {'au': paths.AU_RACING, 'hkjc': paths.HK_RACING, 'nba': paths.NBA_ANALYSIS}
    for domain, home in homes.items():
        if not home.is_dir(): raise FileNotFoundError('snapshot source root missing: ' + str(home))
        for dirname in (('_prediction_snapshots', 'Prediction_Snapshots') if domain != 'nba' else ('_prediction_snapshots',)):
            for folder in home.rglob(dirname):
                if not folder.is_dir() or folder.is_symlink(): continue
                if domain != 'nba':
                    # Never follow an offload marker, even when the archive is online.
                    if paths.snapshot_offload_marker(folder.parent, dirname).exists(): continue
                    if paths.prediction_snapshot_dir(folder.parent, dirname) != folder: continue
                for path in sorted(folder.glob('*/manifest.json')):
                    if path.is_file() and not path.is_symlink():
                        try: relative = path.relative_to(base)
                        except ValueError: raise ValueError('snapshot outside data root: ' + str(path))
                        yield domain, path, relative.as_posix()

def observe(*, root=None, data_root=None, now=None):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    chain = Chain(root, 'snapshot_observations')
    with chain.locked():
        rows = chain.verify()
        seen = {(r.get('domain'), r.get('path'), r.get('manifest_sha256')) for r in rows}
        paths_seen = {(r.get('domain'), r.get('path')) for r in rows}
        count = 0
        for domain, path, relative in manifests(data_root):
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
            key = (domain, relative, sha)
            if key in seen: continue
            event = 'conflict' if (domain, relative) in paths_seen else 'observe'
            chain.append(rows, {'event': event, 'domain': domain, 'path': relative, 'manifest_sha256': sha, 'observed_at': at, 'at': at})
            seen.add(key); paths_seen.add((domain, relative)); count += 1
        chain.checkpoint(rows)  # heartbeat even when nothing new
        return count

def observed_before(domain, manifest_sha256, event_start, *, root=None):
    from learning_arm_dsl import _utc
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    try:
        start = _utc(event_start) if isinstance(event_start, str) else event_start.astimezone(timezone.utc)
        chain = Chain(root, 'snapshot_observations')
        with chain.locked(): rows = chain.verify()
        # A modified manifest is never upgraded to independently observed evidence.
        return any(r.get('event') == 'observe' and r.get('domain') == domain and r.get('manifest_sha256') == manifest_sha256 and _utc(r['observed_at']) < start for r in rows)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False

def main():
    p = argparse.ArgumentParser(); p.add_argument('command', choices=['observe']); p.parse_args()
    print(observe())
if __name__ == '__main__': main()
