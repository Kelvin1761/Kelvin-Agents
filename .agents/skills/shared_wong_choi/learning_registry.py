"""Explicit, immutable L4 arm registration; no tracker or ledger mutation."""
from __future__ import annotations
import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from zoneinfo import ZoneInfo
import hypothesis_judge
import learning_arm_dsl as dsl
import learning_quota
from learning_chain import Chain, canonical, fsync_dir

SHA = re.compile(r'^[0-9a-f]{64}$')
SAFE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$')

def register(obj, hypothesis_id, package, *, root=None, now=None, quota=False):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo('Australia/Sydney')).date()
    # read_family and validate_dsl currently obtain the root through this function.
    old = dsl.control_root
    try:
        dsl.control_root = lambda: root
        ok, errors = dsl.validate_dsl(obj, registered_on=today, families=None)
        if not ok: raise ValueError('invalid DSL: ' + ', '.join(errors))
        family = dsl.read_family(obj['family'], obj['domain'], today)
    finally:
        dsl.control_root = old
    entries = [dsl.load_dsl_json(line) for line in (root / 'learning' / 'hypotheses.jsonl').read_text().splitlines() if line.strip()]
    matches = [h for h in entries if h.get('id') == hypothesis_id]
    if len(matches) != 1: raise ValueError('hypothesis missing or duplicated')
    h = matches[0]
    if any(h.get(k) != obj[k] for k in ('domain', 'cohort', 'direction')): raise ValueError('hypothesis mechanism mismatch')
    born = date.fromisoformat(h['born'])
    if born > today: raise ValueError('hypothesis born in future')
    if not isinstance(package, dict): raise ValueError('invalid registration package')
    signoff = package.get('signoff')
    if not isinstance(signoff, dict) or set(signoff) != {'reviewer_model', 'review_sha256', 'verdict', 'signed_at'} or signoff['verdict'] != 'SHIP' or not isinstance(signoff['reviewer_model'], str) or not re.search(r'(?i)(?:^|[-_ ])sol(?:$|[-_ ])', signoff['reviewer_model']) or not isinstance(signoff['review_sha256'], str) or not SHA.fullmatch(signoff['review_sha256']):
        raise ValueError('invalid SHIP signoff')
    signed = dsl._utc(signoff['signed_at'])
    if signed > now.astimezone(timezone.utc): raise ValueError('future signoff')
    metadata = package.get('metadata')
    required = {'arm_id', 'baseline', 'source_atomic_sha256', 'fit_cutoff', 'sample_unit', 'ordering', 'cutoff_rule'}
    if not isinstance(metadata, dict) or set(metadata) != required or any(not isinstance(metadata[k], str) or not metadata[k].strip() for k in required): raise ValueError('missing registration metadata')
    arm_id = metadata['arm_id']
    if not SAFE.fullmatch(arm_id) or not SHA.fullmatch(metadata['source_atomic_sha256']): raise ValueError('invalid arm ID or source hash')
    if metadata['source_atomic_sha256'] != hashlib.sha256(dsl.ATOMS_PATH.read_bytes()).hexdigest(): raise ValueError('atomic catalogue hash mismatch')
    if date.fromisoformat(metadata['fit_cutoff']) >= born: raise ValueError('fit cutoff must be before born')
    content = {'dsl': obj, 'hypothesis_id': hypothesis_id, 'born': born.isoformat(), 'family_id': obj['family'], 'family_digest': family['sha256'], 'baseline': metadata['baseline'], 'template': obj['template_id'], 'ruler': obj['ruler'], 'params': obj['params'], 'source_atomic_sha256': metadata['source_atomic_sha256'], 'fit_cutoff': metadata['fit_cutoff'], 'sample_unit': metadata['sample_unit'], 'ordering': metadata['ordering'], 'cutoff_rule': metadata['cutoff_rule'], 'power_report': None, 'signoff': signoff, 'arm_id': arm_id}
    chain = Chain(root, 'registrations')
    with chain.locked():
        rows = chain.verify(repair_head=True)
        registered = [r for r in rows if r.get('arm_id') == arm_id]
        if len(registered) > 1: raise ValueError('duplicate arm ID')
        folder = root / 'learning' / 'arms' / arm_id
        if registered and not folder.is_dir(): raise ValueError('registered manifest missing')
        folder.mkdir(parents=True, exist_ok=True)
        month = today.strftime('%Y-%m')
        reservations = learning_quota.slots(root) if quota else []
        reserved = next((r for r in reservations if r['month'] == month and r['domain'] == obj['domain'] and r['arm_id'] == arm_id), None)
        existing = list(folder.glob('*.json'))
        if existing:
            if len(existing) != 1: raise ValueError('conflicting arm manifests')
            if registered and existing[0].stem != registered[0].get('manifest_sha256'):
                raise ValueError('arm ID conflict with registered manifest')
            raw = existing[0].read_bytes()
            if hashlib.sha256(raw).hexdigest() != existing[0].stem: raise ValueError('manifest hash mismatch')
            prior = dsl.load_dsl_json(raw.decode())
            registered_at = prior.pop('registered_at', None)
            if prior != content or not registered_at: raise ValueError('arm ID conflict')
            sha = existing[0].stem
            if quota:
                learning_quota.reserve(root, month, obj['domain'], arm_id, sha, registered_at)
            if not registered:
                # Synchronize every directory entry, including a link left by a failed attempt.
                for directory in (folder, folder.parent, folder.parent.parent, root): fsync_dir(directory)
                chain.append(rows, {'event': 'register', 'arm_id': arm_id, 'manifest_sha256': sha, 'at': registered_at})
            return sha
        if registered: raise ValueError('registered manifest missing')
        content['registered_at'] = reserved['registered_at'] if reserved else now.astimezone(timezone.utc).isoformat()
        raw = canonical(content).encode()
        sha = hashlib.sha256(raw).hexdigest()
        fresh = learning_quota.reserve(root, month, obj['domain'], arm_id, sha, content['registered_at']) if quota else False
        try:
            return _write_registration(folder, root, chain, rows, content, sha, raw)
        except Exception:
            # If an append may have reached disk, retain the reservation for recovery.
            if fresh and not any(r.get('arm_id') == arm_id for r in chain.verify(repair_head=True)):
                learning_quota.release(root, month, obj['domain'], arm_id, sha)
            raise

def _write_registration(folder, root, chain, rows, content, sha, raw):
        arm_id = content['arm_id']
        fd, tmp = tempfile.mkstemp(dir=folder, prefix='.manifest-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(raw); f.flush(); os.fsync(f.fileno())
            os.link(tmp, folder / (sha + '.json'))
            for directory in (folder, folder.parent, folder.parent.parent, root): fsync_dir(directory)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
        chain.append(rows, {'event': 'register', 'arm_id': arm_id, 'manifest_sha256': sha, 'at': content['registered_at']})
        return sha

def verify(root=None):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    chain = Chain(root, 'registrations')
    with chain.locked():
        rows = chain.verify()
        seen = set()
        for row in rows:
            arm, sha = row.get('arm_id'), row.get('manifest_sha256')
            if not isinstance(arm, str) or not SAFE.fullmatch(arm) or not isinstance(sha, str) or not SHA.fullmatch(sha) or arm in seen or row.get('event') != 'register': raise ValueError('invalid registration event')
            seen.add(arm)
            folder = root / 'learning' / 'arms' / arm
            files = list(folder.glob('*.json'))
            if len(files) != 1 or files[0].name != sha + '.json' or hashlib.sha256(files[0].read_bytes()).hexdigest() != sha: raise ValueError('manifest hash mismatch or conflict')
        return rows

def orphan_reservations(root=None):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    registered = {(r['arm_id'], r['manifest_sha256']) for r in verify(root)}
    return [s for s in learning_quota.slots(root) if (s['arm_id'], s['manifest_sha256']) not in registered]

def main():
    p = argparse.ArgumentParser(); sub = p.add_subparsers(dest='command', required=True)
    reg = sub.add_parser('register'); reg.add_argument('--dsl', required=True); reg.add_argument('--hypothesis', required=True); reg.add_argument('--signoff', required=True); reg.add_argument('--quota', action='store_true')
    sub.add_parser('verify'); sub.add_parser('list')
    a = p.parse_args()
    if a.command == 'register': print(register(dsl.load_dsl_json(Path(a.dsl).read_text()), a.hypothesis, dsl.load_dsl_json(Path(a.signoff).read_text()), quota=a.quota))
    else: print(json.dumps({'registrations': verify(), 'orphan_reservations': orphan_reservations()}, ensure_ascii=False, indent=2))
if __name__ == '__main__': main()
