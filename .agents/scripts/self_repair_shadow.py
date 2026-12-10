#!/usr/bin/env python3
"""Append-only, observation-only E2 shadow ledger. Never runs a repair."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import fcntl
import glob
import hashlib
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import job_freshness
import self_repair_classify

SYDNEY = ZoneInfo('Australia/Sydney')
SUCCESS = {'ok', 'success', 'succeeded', 'completed'}
FAILURE = {'failed', 'failure', 'error', 'partial'}
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills'))
from shared_wong_choi.control_plane import primary_operation, Domain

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
    with path.open('rb') as f:
        for line in f:
            if not line.endswith(b'\n'):
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or row.get('type') not in ('candidate', 'outcome'):
                    continue
                if not isinstance(row.get('event_key'), str) or not row['event_key']:
                    continue
                if row['type'] == 'candidate' and not (
                        all(isinstance(row.get(k), str) and row[k]
                            for k in ('fingerprint', 'label', 'at', 'sydney_day', 'class', 'candidate_action'))
                        and isinstance(row.get('operation', ''), str)):
                    continue
                if row['type'] == 'outcome' and row.get('natural_recovered') not in (True, False, None):
                    continue
                rows.append(row)
            except (ValueError, UnicodeError):
                continue
    return rows


def append(fd, row):
    payload = (json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n').encode('utf-8')
    if os.write(fd, payload) != len(payload):
        raise OSError('short shadow ledger write')
    os.fsync(fd)


def expected_operation(label, registry):
    # Registry paths are the trusted label-to-domain/mode mapping; use the
    # control plane's canonical operation, never the observed manifest itself.
    pairs = set()
    for pattern in registry.get(label, ([], 0))[0]:
        parts = Path(pattern).parts
        for i, part in enumerate(parts):
            if part == 'runs' and len(parts) > i + 3 and parts[i + 2] == '*':
                pairs.add((parts[i + 1], parts[i + 3]))
    if len(pairs) != 1:
        return None
    try:
        domain, mode = next(iter(pairs))
        return primary_operation(Domain(domain), mode).value
    except ValueError:
        return None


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
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        rows = ledger_rows(ledger)
        fd = os.open(ledger, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            if os.lseek(fd, 0, os.SEEK_END):
                os.lseek(fd, -1, os.SEEK_END)
                if os.read(fd, 1) != b'\n':
                    if os.write(fd, b'\n') != 1:
                        raise OSError('short shadow separator write')
                    os.fsync(fd)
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
                outcome, proof = natural_result(candidate, registry, paths_by_label[label], now)
                if previous is None and outcome is None and proof is None:
                    continue  # still open: nothing to record yet
                if previous is None or previous.get('natural_recovered') != outcome:
                    row = {'type': 'outcome', 'at': now.isoformat(), 'event_key': candidate['event_key'], 'natural_recovered': outcome, 'evidence_path': proof}
                    append(fd, row)
                    rows.append(row)
            for label, path in observations:
                fresh = job_freshness.check(label, now=now.timestamp()) if label in registry else {}
                # Only the label's current (latest) manifest; age is bounded by the 24h window below,
                # not by the job's freshness threshold (a 2h-old failure is still worth recording).
                if fresh.get('manifest_path') != str(path):
                    continue
                m = read_manifest(path)
                end = timestamp(m.get('completed_at')) if m else None
                if not end or not timedelta(0) <= now - end <= timedelta(hours=24):
                    continue
                if not m or str(m.get('state') or m.get('status') or '').lower() not in FAILURE:
                    continue
                result = self_repair_classify.classify(label, m, resource=str(m.get('resource') or ''), now=now.isoformat(),
                                                       expected_operation=expected_operation(label, registry))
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
                       'simulated_limit': limit, 'deadline': (end + timedelta(hours=24)).isoformat(), 'rule_version': 'e2-shadow-2'}
                append(fd, row)
                rows.append(row)
        finally:
            os.close(fd)
    return True


def natural_result(candidate, registry, paths, now):
    slot, end = candidate.get('slot'), timestamp(candidate.get('completed_at'))
    if not end:
        start = timestamp(candidate.get('at'))
        # No completion time: close as undetermined only once 24h after first observation have passed.
        return (None, 'closed:no_completion_time') if start and now >= start + timedelta(hours=24) else (None, None)
    deadline = end + timedelta(hours=24)
    if not slot or candidate['label'] not in registry:
        # Cannot be attributed to a slot: close as undetermined once the window has passed.
        return (None, 'closed:no_slot') if now >= deadline else (None, None)
    fresh = job_freshness.check(candidate['label'], now=now.timestamp())
    for path in paths:
        m = read_manifest(path)
        if not m or identity(m) != slot or operation(m) != candidate.get('operation'):
            continue
        other_end = timestamp(m.get('completed_at'))
        if not other_end or not end < other_end <= min(now, deadline) or m.get('run_id') == candidate['run_id']:
            continue
        if str(m.get('state') or m.get('status') or '').lower() in SUCCESS:
            current = read_manifest(Path(fresh['manifest_path'])) if fresh.get('manifest_path') else None
            current_end = timestamp(current.get('completed_at')) if current else None
            if fresh.get('manifest_path') != str(path) and current_end and current_end > other_end:
                return True, str(path)  # a run that completed later superseded it; the success itself stands
            if (fresh.get('manifest_path') == str(path) and fresh.get('fresh_manifest')
                    and fresh.get('fresh') and fresh.get('current_run_evidence')):
                return True, str(path)  # freshness flags describe this success only when it is the current manifest
    return (False, None) if now >= deadline else (None, None)


def summarize(path):
    rows = ledger_rows(Path(path))
    outcomes = {r['event_key']: r.get('natural_recovered') for r in rows if r['type'] == 'outcome'}
    candidates = [r for r in rows if r['type'] == 'candidate']
    groups = {}
    for field in ('class', 'candidate_action', 'operation'):
        result = {}
        for value in sorted({str(r.get(field) or '') for r in candidates}):
            subset = [r for r in candidates if str(r.get(field) or '') == value]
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
