#!/usr/bin/env python3
"""Append-only, observation-only E2 shadow ledger. Never runs a repair."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import fcntl
import glob
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import job_freshness
import self_repair_classify

SYDNEY = ZoneInfo('Australia/Sydney')
SUCCESS = {'ok', 'success', 'succeeded', 'completed'}
FAILURE = {'failed', 'failure', 'error', 'partial'}
LIMITS = {'recover_slot': 2, 'archive_holder': 1, 'retry_deployment': 1, 'clean_temp': 1}


def timestamp(value):
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return dt if dt.tzinfo else None
    except (AttributeError, ValueError):
        return None


def read_manifest(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, UnicodeError):
        return None


def identity(m):
    # A slot needs all these fields to avoid attributing another run's success.
    keys = ('domain', 'target_date', 'mode', 'scheduled_slot')
    return {k: m[k] for k in keys} if all(isinstance(m.get(k), str) and m[k] for k in keys) else None


def operation(m):
    if isinstance(m.get('operation'), str):
        return m['operation']
    ops = m.get('operations')
    return str(ops[0].get('operation') or '') if isinstance(ops, list) and len(ops) == 1 and isinstance(ops[0], dict) else ''


def ledger_rows(path):
    if not path.exists():
        return []
    rows = []
    with path.open(encoding='utf-8') as f:
        for line in f:
            if not line.endswith('\n'):
                raise ValueError('incomplete shadow ledger row')
            row = json.loads(line)
            if not isinstance(row, dict) or row.get('type') not in ('candidate', 'outcome'):
                raise ValueError('invalid shadow ledger row')
            if not isinstance(row.get('event_key'), str) or not row['event_key']:
                raise ValueError('invalid shadow event key')
            if row['type'] == 'candidate' and not all(isinstance(row.get(k), str) and row[k]
                                                       for k in ('fingerprint', 'label', 'at', 'sydney_day')):
                raise ValueError('invalid shadow candidate')
            if row['type'] == 'outcome' and row.get('natural_recovered') not in (True, False, None):
                raise ValueError('invalid shadow outcome')
            rows.append(row)
    return rows


def append(f, row):
    f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n')
    f.flush()
    import os
    os.fsync(f.fileno())


def observe(control, observations, now=None, registry=None):
    """Observe selected manifests and reconcile older candidates; no external actions."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('aware now required')
    registry = job_freshness.REGISTRY if registry is None else registry
    root = Path(control) / 'self_repair'
    root.mkdir(parents=True, exist_ok=True)
    ledger = root / 'shadow_ledger.jsonl'
    with (root / 'shadow_ledger.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = ledger_rows(ledger)  # corrupted ledger freezes all writes
        with ledger.open('a', encoding='utf-8') as out:
            old_candidates = [r for r in rows if r['type'] == 'candidate']
            # Reconcile only candidates observed in a previous sweep.
            paths_by_label = {}
            for candidate in old_candidates:
                previous = next((r for r in reversed(rows) if r['type'] == 'outcome' and r.get('event_key') == candidate['event_key']), None)
                if previous and previous.get('natural_recovered') is True:
                    continue
                label = candidate['label']
                if label not in paths_by_label:
                    paths_by_label[label] = [p for pattern in registry.get(label, ([], 0))[0]
                                             for p in glob.iglob(pattern, recursive=True)]
                outcome, proof = natural_result(candidate, registry, paths_by_label[label])
                if previous is None or previous.get('natural_recovered') != outcome:
                    row = {'type': 'outcome', 'at': now.isoformat(), 'event_key': candidate['event_key'], 'natural_recovered': outcome, 'evidence_path': proof}
                    append(out, row)
                    rows.append(row)
            for label, path in observations:
                m = read_manifest(path)
                if not m or str(m.get('state') or m.get('status') or '').lower() not in FAILURE:
                    continue
                result = self_repair_classify.classify(label, m, resource=str(m.get('resource') or ''), now=now.isoformat())
                fingerprint = result.get('fingerprint')
                if not fingerprint:
                    continue
                run_id = m.get('run_id') or hashlib.sha256(json.dumps(m, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                key = hashlib.sha256(json.dumps([label, run_id, fingerprint], ensure_ascii=False).encode()).hexdigest()
                if any(r.get('event_key') == key and r['type'] == 'candidate' for r in rows):
                    continue
                day = now.astimezone(SYDNEY).date().isoformat()
                action = result['candidate_action']
                resource = str(m.get('resource') or '')
                used = sum(1 for r in rows if r['type'] == 'candidate' and r.get('sydney_day') == day
                           and (r.get('fingerprint') == fingerprint if action != 'clean_temp' else
                                r.get('candidate_action') == action and r.get('resource') == resource)
                           and r.get('simulated_reservation'))
                limit = LIMITS.get(action)
                prior = [timestamp(r.get('at')) for r in rows if r['type'] == 'candidate'
                         and r.get('fingerprint') == fingerprint and r.get('simulated_reservation')]
                prior = [at for at in prior if at is not None]
                cooldown = action == 'recover_slot' and prior and (now - max(prior)).total_seconds() < 1800
                row = {'type': 'candidate', 'at': now.isoformat(), 'sydney_day': day, 'label': label,
                       'operation': operation(m), 'run_id': str(run_id), 'manifest_path': str(path),
                       'slot': identity(m), 'completed_at': m.get('completed_at'), 'fingerprint': fingerprint, 'resource': resource,
                       'class': result['class'], 'candidate_action': action, 'evidence': result['evidence'],
                       'event_key': key, 'simulated_reservation': bool(limit and used < limit and not cooldown),
                       'simulated_limit': limit, 'deadline': None, 'rule_version': 'e2-shadow-1'}
                append(out, row)
                rows.append(row)


def natural_result(candidate, registry, paths):
    slot, end = candidate.get('slot'), timestamp(candidate.get('completed_at'))
    if not slot or not end or candidate['label'] not in registry:
        return None, None
    failure_path = None
    for path in paths:
        m = read_manifest(path)
        if not m or identity(m) != slot or operation(m) != candidate['operation']:
            continue
        other_end = timestamp(m.get('completed_at'))
        if not other_end or other_end <= end or (m.get('run_id') and m['run_id'] == candidate['run_id']):
            continue
        state = str(m.get('state') or m.get('status') or '').lower()
        if state in SUCCESS:
            return True, str(path)
        if state in FAILURE:
            failure_path = str(path)
    return (False, failure_path) if failure_path else (None, None)


def summarize(path):
    rows = ledger_rows(Path(path))
    outcomes = {r['event_key']: r.get('natural_recovered') for r in rows if r['type'] == 'outcome'}
    candidates = [r for r in rows if r['type'] == 'candidate']
    groups = {}
    for field in ('class', 'candidate_action', 'operation'):
        result = {}
        for value in sorted({r.get(field, '') for r in candidates}):
            subset = [r for r in candidates if r.get(field, '') == value]
            vals = [outcomes.get(r['event_key']) for r in subset]
            known = sum(v is not None for v in vals)
            counts = Counter(r['fingerprint'] for r in subset)
            result[value or '(unknown)'] = {'candidates': len(subset), 'natural_recovered': sum(v is True for v in vals),
                'known': known, 'natural_recovery_rate': sum(v is True for v in vals) / known if known else None,
                'unknown': len(vals) - known, 'duplicate_fingerprints': sum(n - 1 for n in counts.values())}
        groups[field] = result
    return {'candidates': len(candidates), 'groups': groups}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['summary'])
    parser.add_argument('--control', type=Path, default=job_freshness.control_root())
    args = parser.parse_args()
    print(json.dumps(summarize(args.control / 'self_repair' / 'shadow_ledger.jsonl'), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
