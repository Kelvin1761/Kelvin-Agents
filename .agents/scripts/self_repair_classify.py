"""E2 diagnostic classifier. Returns proposals only; performs no recovery.

Logs must have an ISO-8601 timestamp with an explicit offset on each line.
Unattributed lines and logs without a complete run window are ignored. Structured
lock observations are supplied by the caller; this module never probes locks.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import re

import job_freshness
import self_repair_triage

_TIMESTAMP = re.compile(r'^\s*(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d))')
_AUTH = re.compile(r'\b(?:invalid_grant|unauthorized_client|unauthorized|not logged in|credentials? (?:expired|invalid)|authentication failed|permission denied by (?:account|cloudflare))\b', re.I)
_TIMEOUT = re.compile(r'\b(?:timeout|timed out|429|5\d\d)\b', re.I)
_DISK = re.compile(r'\b(?:ENOSPC|no space left on device)\b', re.I)
_GAP = re.compile(r'\b(?:publication_rejected|missing required (?:input|data))\b', re.I)
_CODE = re.compile(r'\b(?:Traceback \(most recent call last\)|[A-Za-z_][\w.]*(?:Error|Exception))\b')
_ACTION = {'benign': 'wait', 'lock_busy': 'wait', 'lock_stale': 'archive_holder',
           'source_timeout': 'recover_slot', 'deploy_transient': 'retry_deployment',
           'disk_full': 'clean_temp'}


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return dt.timestamp() if dt.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _current_log(manifest, log):
    start, end = _time(manifest.get('started_at')), _time(manifest.get('completed_at'))
    if start is None or end is None or end < start or not isinstance(log, str):
        return ''
    lines = []
    for line in log.splitlines():
        match = _TIMESTAMP.match(line)
        stamp = _time(match.group(1)) if match else None
        if stamp is not None and start <= stamp <= end:
            lines.append(line)
    return '\n'.join(lines)


def classify(label: str, manifest: dict, log: str = '', *, resource: str = '',
             lock: dict | None = None, disk: dict | None = None) -> dict:
    """Classify one run. `lock`/`disk` are independently observed facts.

    lock_stale requires expired holder, dead PID and exclusive flock on the
    original inode; live flock always wins. Never use a proposal as permission
    to execute: action gates and revalidation belong to later PRs.
    """
    if not isinstance(manifest, dict):
        raise TypeError('manifest must be a dict')
    operation = str(manifest.get('operation') or '')
    if not operation:
        ops = manifest.get('operations')
        if isinstance(ops, list) and len(ops) == 1 and isinstance(ops[0], dict):
            operation = str(ops[0].get('operation') or '')
    resource = str(resource or '')
    text = json.dumps(manifest, ensure_ascii=False, default=str) + '\n' + _current_log(manifest, log)
    lock = lock if isinstance(lock, dict) else {}
    disk = disk if isinstance(disk, dict) else {}
    step = manifest.get('failed_step')
    step = step if isinstance(step, dict) else {}
    step_text = json.dumps(step, ensure_ascii=False, default=str)
    step_kind = step.get('kind')
    # Explicit target identity is required for any proposed resource action.
    cls, evidence = 'unknown', ['insufficient or conflicting evidence']
    if (manifest.get('exit_code') == 77 and (operation == 'deploy' or step_kind == 'deploy')) or _AUTH.search(text):
        cls, evidence = 'auth', ['authentication or account rejection in run']
    elif _GAP.search(text) or self_repair_triage._has_publication_rejected(manifest):
        cls, evidence = 'data_gap', ['required data missing or publication rejected']
    elif lock.get('flock_held') is True:
        cls, evidence = 'lock_busy', ['exclusive flock held']
    elif (resource and lock.get('holder_expired') is True and lock.get('pid_alive') is False
          and lock.get('original_inode_locked') is True and lock.get('flock_held') is False):
        cls, evidence = 'lock_stale', ['expired holder, dead PID and original inode exclusively locked']
    elif _DISK.search(text) or (disk.get('volume') and isinstance(disk.get('free_bytes'), int)
                               and disk['free_bytes'] < 10 * 1024**3):
        cls, evidence = 'disk_full', ['ENOSPC or measured volume below 10 GiB']
        # A volume is required for a future targeted cleanup proposal.
        if not resource:
            resource = str(disk.get('volume') or '')
    elif step_kind in {'source', 'deploy'} and _TIMEOUT.search(step_text):
        cls = 'source_timeout' if step_kind == 'source' else 'deploy_transient'
        evidence = [f'{step_kind} step reports timeout, 429 or 5xx']
    elif _CODE.search(text):
        cls, evidence = 'code_error', ['program exception in run']
    elif _TIMEOUT.search(text):
        cls, evidence = 'unknown', ['timeout not attributed to a source or deployment step']
    elif job_freshness.benign_failure(label, manifest):
        cls, evidence = 'benign', ['job_freshness benign failure']
    elif (str(manifest.get('state') or manifest.get('status') or '').lower() == 'partial'
          and self_repair_triage.known_cause(manifest) is not None
          and self_repair_triage.known_cause(manifest)[0] == 'benign'):
        cls, evidence = 'benign', ['triage retryable defer']
    fingerprint = hashlib.sha256(json.dumps([label, operation, cls, resource], ensure_ascii=False,
                                             separators=(',', ':')).encode()).hexdigest()
    action = _ACTION.get(cls, 'report')
    if action in {'archive_holder', 'recover_slot', 'retry_deployment', 'clean_temp'} and (not label or not operation or not resource):
        action = 'report'
    return {'class': cls, 'evidence': evidence, 'allowed_action': action, 'fingerprint': fingerprint}
