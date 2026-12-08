#!/usr/bin/env python3
"""Freeze date-only development splits without opening meeting data."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile

_AU_SCRIPTS = Path(__file__).resolve().parents[1] / 'au_racing' / 'au_wong_choi_auto' / 'scripts'
sys.path.insert(0, str(_AU_SCRIPTS))
from au_eval import HOLDOUT  # noqa: E402


def _dates(meeting_dirs):
    dates = set()
    for path in meeting_dirs:
        prefix = Path(path).name[:10]
        try:
            parsed = date.fromisoformat(prefix)
        except ValueError:
            continue
        if parsed.isoformat() == prefix:
            dates.add(prefix)
    return sorted(dates)


def au_dev_dates(meeting_dirs):
    dates = _dates(meeting_dirs)
    count = max(1, math.ceil(len(dates) * HOLDOUT))
    return dates[:-count]


def hkjc_dev_dates(meeting_dirs):
    return [d for d in _dates(meeting_dirs) if '2020-09-01' <= d <= '2024-07-31']


def _path(control_root, domain):
    if domain not in ('au', 'hkjc'):
        raise ValueError('unsupported domain')
    return Path(control_root) / 'learning' / 'splits' / f'{domain}.json'


def _keys_hash(keys):
    return hashlib.sha256(json.dumps(keys, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def freeze_split(control_root, domain, keys, rule, source_summary):
    target = _path(control_root, domain)
    sorted_keys = sorted(keys)
    manifest = {'domain': domain, 'rule': rule, 'keys': sorted_keys,
                'keys_sha256': _keys_hash(sorted_keys),
                'generator_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                'generated_at': datetime.now(timezone.utc).isoformat(),
                'source_summary': source_summary}
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent, delete=False) as f:
            tmp = f.name
            json.dump(manifest, f, ensure_ascii=False, indent=2)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.link(tmp, target)
    finally:
        if tmp is not None:
            os.unlink(tmp)
    return manifest


def read_split(control_root, domain):
    target = _path(control_root, domain)
    fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, encoding='utf-8') as f:
        manifest = json.load(f)
    if not isinstance(manifest, dict):
        raise ValueError('invalid split manifest')
    for field in ('rule', 'generated_at', 'source_summary'):
        if field not in manifest:
            raise ValueError('missing split manifest field: ' + field)
    keys = manifest['keys']
    if (manifest['domain'] != domain or not isinstance(keys, list)
            or not all(isinstance(key, str) for key in keys)
            or keys != sorted(keys) or manifest['keys_sha256'] != _keys_hash(keys)
            or not isinstance(manifest['generator_sha256'], str)
            or len(manifest['generator_sha256']) != 64
            or any(c not in '0123456789abcdef' for c in manifest['generator_sha256'])):
        raise ValueError('invalid split manifest')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    freeze = sub.add_parser('freeze')
    freeze.add_argument('--domain', choices=('au', 'hkjc'), required=True)
    freeze.add_argument('--control-root', type=Path, required=True)
    freeze.add_argument('--corpus-root', type=Path, required=True)
    freeze.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    meetings = [p for p in args.corpus_root.iterdir() if p.is_dir()]
    keys = (au_dev_dates if args.domain == 'au' else hkjc_dev_dates)(meetings)
    print(f'{args.domain}: {len(keys)} dev dates')
    if not args.dry_run:
        rule = (f'whole dates; last {HOLDOUT:.0%} holdout, rounded up' if args.domain == 'au'
                else '2020-09-01 through 2024-07-31 inclusive')
        freeze_split(args.control_root, args.domain, keys, rule,
                     {'corpus_root': str(args.corpus_root), 'meeting_directories': len(meetings)})


if __name__ == '__main__':
    main()
