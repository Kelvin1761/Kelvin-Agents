"""V2 dev-pack staging and queue triage; no model or holdout access.

The existing sealed racing exports are accepted only as inputs; a matched date
index does not establish race-level completeness or point-in-time provenance.
Consequently this module cannot issue dev_supported/dev_rejected verdicts yet.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import learning_split
import learning_specificity
from learning_chain import canonical, atomic_replace

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')


def racing_pack(root, domain):
    """Copy a verified sealed dev export, checking every frozen date is present."""
    if domain not in ('au', 'hkjc'):
        raise ValueError('racing pack unavailable for domain')
    split = learning_split.read_split(root, domain)
    rows, digest = learning_split.read_dev(root, domain, with_digest=True)
    expected = set(split['keys'])
    if not expected or {row.get('date') for row in rows} != expected:
        raise ValueError('sealed dev export does not cover every frozen dev date')
    identities = []
    for row in rows:
        meeting, race = row.get('meeting'), row.get('race')
        if not isinstance(meeting, str) or not meeting or race is None or isinstance(race, (dict, list, bool)):
            raise ValueError('missing racing identity')
        identities.append((row['date'], meeting, str(race)))
    if len(identities) != len(set(identities)):
        raise ValueError('duplicate racing identity')
    return {'schema_version': 2, 'domain': domain,
            'created_at': datetime.now(timezone.utc).isoformat(),
            'source': {'kind': 'sealed_dev_export', 'sha256': digest,
                       'split_manifest_sha256': split['manifest_sha256']},
            'coverage': 'all sealed dates present; race completeness and PIT provenance unverified',
            'records': rows}


def write_pack(root, domain):
    """Build from verified inputs and write once without altering older splits."""
    pack = racing_pack(root, domain)
    target = learning_split._reject_symlinks(Path(root) / 'learning' / 'splits_v2' / (domain + '.dev.json'))
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = (canonical(pack) + '\n').encode()
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        from learning_chain import fsync_dir
        fsync_dir(target.parent)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return hashlib.sha256(raw).hexdigest()


def triage(rows):
    """Preserve research drafts: neither unsupported packs nor drafts get judged."""
    seen = set()
    output = []
    for original in rows:
        row = dict(original)
        identity, domain = row.get('id'), row.get('domain')
        if not isinstance(identity, str) or not identity or identity in seen or domain not in DOMAINS:
            raise ValueError('invalid or duplicate queue identity/domain')
        seen.add(identity)
        if row.get('state') in ('pending_review', 'pending_pack'):
            if domain in ('nba', 'tennis'):
                row['state'] = 'pending_pack'
                row['dev_blocker'] = 'full historical dev pack builder unavailable'
            else:
                reason = learning_specificity.validate(row, domain)
                if reason is None:
                    row['state'] = 'queued'
                    row['dev_blocker'] = 'racing provenance, preregistration and paired evaluator unverified'
                else:
                    row['state'] = 'pending_review'
                    row['dev_blocker'] = 'specificity: ' + reason
        output.append(row)
    return output


def run_queue(path, *, dry_run=True, limit=None):
    path = Path(path)
    if not path.exists():
        return []
    # The factory and this writer share one lock; never truncate the lock file.
    def process():
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError('limit must be positive')
        count = len(rows) if limit is None else min(limit, len(rows))
        updated = triage(rows[:count])
        # Detect duplicate IDs across the entire queue before any write.
        ids = [r.get('id') for r in rows]
        if len(set(ids)) != len(ids):
            raise ValueError('duplicate queue identity')
        if not dry_run:
            atomic_replace(path, ''.join(canonical(r) + '\n' for r in updated + rows[count:]).encode())
        return updated
    if dry_run:
        return process()
    with path.with_name('hypothesis_queue.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return process()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--control-root', type=Path)
    parser.add_argument('--queue', type=Path, help='explicit queue path')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--build-pack', choices=('au', 'hkjc'))
    parser.add_argument('--apply', action='store_true', help='write pending states or pack; default is read-only')
    args = parser.parse_args(argv)
    if args.build_pack:
        if args.control_root is None:
            parser.error('--build-pack requires --control-root')
        pack = racing_pack(args.control_root, args.build_pack)
        summary = {k: v for k, v in pack.items() if k != 'records'}
        summary['record_count'] = len(pack['records'])
        if args.apply:
            summary['pack_sha256'] = write_pack(args.control_root, args.build_pack)
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    if args.queue is None and args.control_root is None:
        parser.error('provide --queue or --control-root')
    path = args.queue if args.queue is not None else args.control_root / 'learning' / 'hypothesis_queue.jsonl'
    if not path.exists():
        print(json.dumps({'error': 'queue missing', 'path': str(path)}))
        return 2
    print(json.dumps(run_queue(path, dry_run=not args.apply, limit=args.limit), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
