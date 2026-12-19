"""Offline, read-only wrapper around the existing control-result matcher.

A match is a narrow artifact association, not proof the source recovered or
that no later failed/running attempt exists. Never print inputs or raw data.
"""
import json
import os
import stat
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for folder in (ROOT / '.agents' / 'scripts', ROOT / '.agents' / 'skills'):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import job_freshness  # noqa: E402
from shared_wong_choi.contracts import Domain, RunIdentity  # noqa: E402
from shared_wong_choi.control import SCHEMA_VERSION, manifest_path  # noqa: E402


def probe(manifest, stdout, *, day, slot):
    """Explicitly selected paths only; reuse production 256-KiB tail matcher."""
    try:
        mpath, log = Path(manifest).absolute(), Path(stdout).absolute()
        if (not isinstance(day, str) or date.fromisoformat(day).isoformat() != day
                or slot != '18:00' or mpath.name == '' or not log.is_file() or log.is_symlink()):
            return {'code': 'invalid_selection'}
        if any(p.is_symlink() for p in (mpath, *list(mpath.parents)[:5])):
            return {'code': 'invalid_selection'}
        fd = os.open(str(mpath), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > 1024 * 1024:
                return {'code': 'invalid_selection'}
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                raw = stream.read(1024 * 1024 + 1)
                end = os.fstat(fd)
        finally:
            os.close(fd)
        if len(raw) > 1024 * 1024 or (st.st_size, st.st_mtime_ns, st.st_ino) != (end.st_size, end.st_mtime_ns, end.st_ino):
            return {'code': 'invalid_selection'}
        def unique(pairs):
            data = {}
            for key, value in pairs:
                if key in data:
                    raise ValueError('duplicate JSON key')
                data[key] = value
            return data
        row = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(row, dict) or row.get('schema_version') != SCHEMA_VERSION:
            return {'code': 'invalid_manifest'}
        attempt = row.get('attempt')
        if type(attempt) is not int or not 1 <= attempt <= 999999:
            return {'code': 'invalid_manifest'}
        identity = RunIdentity(Domain.TENNIS, 'daily', date.fromisoformat(day), slot, attempt)
        if (row.get('domain') != 'tennis' or row.get('mode') != 'daily'
                or row.get('target_date') != day or row.get('scheduled_slot') != slot
                or row.get('idempotency_key') != identity.idempotency_key or row.get('run_id') != identity.run_id
                or mpath.parents[4].name != 'runs' or mpath != manifest_path(mpath.parents[4], identity)):
            return {'code': 'identity_mismatch'}
        matched = job_freshness._matching_control_result(str(log), str(mpath), row)
        return {'code': 'latest_result_matches' if matched else 'unverified',
                'source_recovery_proven': False, 'current_run_proven': False}
    except (OSError, ValueError, TypeError, UnicodeError, IndexError, RecursionError):
        return {'code': 'invalid_selection'}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description='Read-only selected daily control-result probe')
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--stdout', required=True)
    parser.add_argument('--day', required=True)
    parser.add_argument('--slot', required=True)
    args = parser.parse_args(argv)
    print(json.dumps(probe(args.manifest, args.stdout, day=args.day, slot=args.slot), sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
