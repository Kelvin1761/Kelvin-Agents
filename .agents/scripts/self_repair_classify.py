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
import self_repair
import self_repair_triage

_TIMESTAMP = re.compile(r'^\s*(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d))')
_AUTH = re.compile(r'\b(?:invalid_grant|unauthorized_client|unauthorized|not logged in|credentials? (?:expired|invalid)|authentication failed|permission denied by (?:account|cloudflare))\b', re.I)
_TIMEOUT = re.compile(r'\b(?:timeout|timed out)\b', re.I)
_HTTP = re.compile(r'\b(?:HTTP(?:\s+status)?[\s:=]+)(429|5\d\d)\b', re.I)
_DISK = re.compile(r'\b(?:ENOSPC|no space left on device)\b', re.I)
_GAP = re.compile(r'\b(?:publication_rejected|missing required (?:input|data))\b', re.I)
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


_EXC = re.compile(r'\b([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception))\b')
_ANY_HTTP = re.compile(r'\b(?:HTTP/\d(?:\.\d)?\s+|HTTP(?:\s+status)?[\s:=]+|status(?:_code)?[\s:=]+)(\d{3})\b'
                       r'|\b(\d{3})\s+(?:Client|Server) Error\b', re.I)


def _only_transient(text, status):
    """Whitelist: every HTTP status seen is 429/5xx and every exception is a timeout."""
    if status not in (None, '') and not re.fullmatch(r'\s*(?:429|5\d\d)\s*', str(status)):
        return False
    for m in _ANY_HTTP.finditer(text):
        code = m.group(1) or m.group(2)
        if not (code == '429' or code.startswith('5')):
            return False
    # Fail safe: any bare 4xx number (other than 429) anywhere blocks a retry proposal.
    if any(code != '429' for code in re.findall(r'(?<![\d.])(4\d\d)(?![\d.])', text)):
        return False
    return all('timeout' in name.rsplit('.', 1)[-1].lower() for name in _EXC.findall(text))


# Text heuristics above may only *label* a run. An action is proposed only when strict,
# structured evidence proves it; anything unproven is reported (fail safe).
_GATED = {'archive_holder', 'recover_slot', 'retry_deployment', 'clean_temp'}
_TRANSIENT_STATUS = {429, 500, 502, 503, 504}
_TIMEOUT_EXC = {'TimeoutError', 'socket.timeout', 'ReadTimeout', 'ConnectTimeout', 'TimeoutExpired',
                'requests.ReadTimeout', 'requests.ConnectTimeout', 'requests.exceptions.ReadTimeout',
                'requests.exceptions.ConnectTimeout', 'subprocess.TimeoutExpired',
                'urllib3.exceptions.ReadTimeoutError', 'ReadTimeoutError'}
_FRESH_SECONDS = 15 * 60
_FAILED = {'failed', 'error'}
_VETO = re.compile(r'auth|credential|forbidden|unauthori[sz]ed|permission|denied|not logged in', re.I)
_NAMES = re.compile(r'\b((?:[A-Za-z_][\w.]*)?(?:Error|Exception|Interrupt|Exit|Iteration|Timeout|timeout|Expired|Warning))\b')


def _fresh(observed_at, now):
    t, n = _time(observed_at), _time(now)
    return t is not None and n is not None and 0 <= n - t <= _FRESH_SECONDS


def _str(value):
    return value if isinstance(value, str) and value.strip() == value and value else None


def _positive_int(value):
    return type(value) is int and value > 0


_TIMEOUT_TEXT = re.compile(r'(?:(?:request|read|connect|upstream|source|deploy(?:ment)?)\s+)?(?:timed out|timeout)'
                           r'(?:\s+after\s+\d+(?:\.\d+)?\s*s(?:econds)?)?\.?', re.I)
_ID_KEYS = {'label', 'resource', 'operation', 'target', 'volume'}
_TIME_KEYS = {'started_at', 'completed_at', 'observed_at', 'created_at'}
_RETRY_MAX_AGE = 6 * 3600


def _identity_consistent(resource, *trees):
    """Every target/resource/volume field anywhere (any type, any depth) equals the resource string."""
    def walk(value):
        if isinstance(value, dict):
            for k, v in value.items():
                if k in {'target', 'resource', 'volume'} and v != resource:
                    return False
                if not walk(v):
                    return False
        elif isinstance(value, (list, tuple)):
            return all(walk(v) for v in value)
        return True
    return all(walk(t) for t in trees)


_ISO = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)')
_TIMEOUT_EXACT = {'timed out', 'timeout', 'request timed out', 'read timed out', 'connect timed out'}
_TIMEOUT_FULLNAMES = {'TimeoutError', 'socket.timeout', 'requests.exceptions.ReadTimeout',
                      'requests.exceptions.ConnectTimeout', 'subprocess.TimeoutExpired'}
_FIELD_SHAPES = {'run_id': re.compile(r'[A-Za-z0-9_.:-]{1,80}'), 'slot': re.compile(r'\d\d:\d\d|[a-z_]{1,32}'),
                 'date': re.compile(r'\d{4}-\d\d-\d\d')}


def _retry_input_whitelisted(manifest, step, log, operation, resource):
    """Fail closed: the whole run must match the known transient shape, nothing else."""
    if not (isinstance(log, str) and log == ''):
        return False  # log-based retries are not supported; free text could hide any cause
    allowed_top = {'label', 'resource', 'operation', 'state', 'status', 'started_at', 'completed_at',
                   'failed_step', 'run_id', 'slot', 'date'}
    if set(manifest) - allowed_top:
        return False
    for key, shape in _FIELD_SHAPES.items():
        if key in manifest and not (isinstance(manifest[key], str) and shape.fullmatch(manifest[key])):
            return False
    if not all(isinstance(manifest.get(k), str) and _ISO.fullmatch(manifest[k]) for k in ('started_at', 'completed_at')):
        return False
    if not isinstance(step, dict) or set(step) - {'kind', 'target', 'http_status', 'exception', 'error'}:
        return False
    if any(isinstance(v, (dict, list, tuple)) for v in step.values()):
        return False
    if step.get('kind') != {'deploy': 'deploy'}.get(operation, 'source') or step.get('target') != resource:
        return False  # deploy operations retry deploy steps only; everything else recovers source steps
    if 'error' in step and not (isinstance(step['error'], str) and step['error'].strip().lower() in _TIMEOUT_EXACT):
        return False
    status, exc = step.get('http_status'), step.get('exception')
    if 'http_status' in step and not (type(status) is int and status in _TRANSIENT_STATUS):
        return False
    if 'exception' in step and exc not in _TIMEOUT_FULLNAMES:
        return False
    return 'http_status' in step or 'exception' in step


def _action_permitted(action, label, operation, resource, manifest, step, text, lock, disk, now, log='',
                      expected_operation=None):
    """Positive structured proof only; every gap, conflict or unknown shape means 'report'."""
    if not (_str(label) and _str(operation) and _str(resource) and _str(expected_operation)):
        return False
    if operation != expected_operation:
        return False
    if manifest.get('label') != label or manifest.get('resource') != resource or manifest.get('operation') != operation:
        return False  # identity must be stated by the run itself, never filled in by the caller
    if not _identity_consistent(resource, manifest, {k: v for k, v in disk.items()},
                                {k: v for k, v in lock.items()}):
        return False
    if action == 'clean_temp':
        free = disk.get('free_bytes')
        return (type(free) is int and 0 <= free < 10 * 1024**3 and disk.get('volume') == resource
                and _fresh(disk.get('observed_at'), now))
    if action == 'archive_holder':
        return (lock.get('target') == resource and _positive_int(lock.get('inode'))
                and _positive_int(lock.get('original_inode')) and lock['inode'] == lock['original_inode']
                and _positive_int(lock.get('device')) and _positive_int(lock.get('original_device'))
                and lock['device'] == lock['original_device'] and _fresh(lock.get('observed_at'), now))
    # recover_slot / retry_deployment: a recent, explicitly failed run of the exact known transient shape.
    start, end, n = _time(manifest.get('started_at')), _time(manifest.get('completed_at')), _time(now)
    if start is None or end is None or n is None or not start <= end <= n or n - end > _RETRY_MAX_AGE:
        return False
    states = [manifest.get(k) for k in ('state', 'status') if k in manifest]
    if not states or any(not isinstance(v, str) or v.lower() not in _FAILED for v in states):
        return False
    return _retry_input_whitelisted(manifest, step, log, operation, resource)


def _classify(label: str, manifest: dict, log: str = '', *, resource: str = '',
             lock: dict | None = None, disk: dict | None = None, now: str | None = None,
             expected_operation: str | None = None) -> dict:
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
    requested = resource  # raw caller target (never coerced) for the action gate
    resource = str(resource or '')  # the caller's target; the disk branch below may relabel `resource`
    current_log = _current_log(manifest, log)
    lock = lock if isinstance(lock, dict) else {}
    disk = disk if isinstance(disk, dict) else {}
    step = manifest.get('failed_step')
    step = step if isinstance(step, dict) else {}
    def error_text(obj):
        values = [obj.get('error'), obj.get('errors')]
        return '\n'.join(str(v) for v in values if isinstance(v, (str, list)))

    text = '\n'.join((error_text(manifest), error_text(step), current_log))
    step_text = error_text(step)
    step_kind = step.get('kind') if isinstance(step.get('kind'), str) else None
    deployment = manifest.get('cloudflare_deployment')
    deployment = deployment if isinstance(deployment, dict) else {}
    structured_auth = (str(deployment.get('error_class') or '').lower() == 'auth'
                       or str(deployment.get('status') or '').lower() == 'auth'
                       or deployment.get('exit_code') == 77
                       or str(manifest.get('error_class') or '').lower() == 'auth'
                       or str(step.get('error_class') or '').lower() == 'auth')
    status = step.get('http_status')
    status = status if isinstance(status, (int, str)) and not isinstance(status, bool) else None
    http_auth = str(status).strip() in ('401', '403') or bool(
        re.search(r'\b(?:401|403)\b', text) and re.search(r'http|forbidden|unauthori[sz]ed|client error', text, re.I)
    ) or bool(re.search(r'\b(?:forbidden|unauthori[sz]ed)\b', text, re.I))
    other_4xx = bool(re.search(r'\b(?:HTTP/\d(?:\.\d)?\s+|HTTP(?:\s+status)?[\s:=]+)?4(?!29)\d\d\s+(?:client error|[A-Z][a-z]+)', text))
    succeeded = any(str(manifest.get(k) or '').lower() in {'success', 'succeeded', 'ok', 'completed'}
                    for k in ('state', 'status'))
    transient = (bool(_TIMEOUT.search(step_text) or _HTTP.search(step_text))
                 or bool(re.fullmatch(r'\s*(?:429|5\d\d)\s*', step_text))
                 or (type(status) is int and (status == 429 or 500 <= status <= 599)))
    exception = self_repair.error_class(text)
    # Any non-timeout program exception or a non-429 4xx means a retry cannot help: report only.
    clean_transient = transient and _only_transient(text, status)
    mismatch = False
    # Explicit target identity is required for any proposed resource action.
    cls, evidence = 'unknown', ['insufficient or conflicting evidence']
    if structured_auth or http_auth or (manifest.get('exit_code') == 77 and (operation == 'deploy' or step_kind == 'deploy')) or _AUTH.search(text):
        cls, evidence = 'auth', ['authentication or account rejection in run']
    elif _GAP.search(text) or self_repair_triage._has_publication_rejected(manifest):
        cls, evidence = 'data_gap', ['required data missing or publication rejected']
    elif lock.get('flock_held') is True:
        cls, evidence = 'lock_busy', ['exclusive flock held']
    elif (resource and lock.get('holder_expired') is True and lock.get('pid_alive') is False
          and lock.get('original_inode_locked') is True and lock.get('flock_held') is False):
        cls, evidence = 'lock_stale', ['expired holder, dead PID and original inode exclusively locked']
    elif _DISK.search(text) or (disk.get('volume') and type(disk.get('free_bytes')) is int
                               and disk['free_bytes'] < 10 * 1024**3):
        volume = disk.get('volume') if isinstance(disk.get('volume'), str) else ''
        low = type(disk.get('free_bytes')) is int and disk['free_bytes'] < 10 * 1024**3
        # Cleaning is proposed only for a volume measured low right now; an ENOSPC that
        # cannot be tied to a measured-low volume is reported, never acted on.
        mismatch = bool(not resource or not volume or resource != volume or not low)
        cls, evidence = 'disk_full', [f'ENOSPC or low space; volume: {volume or "unverified"}']
        # Never bind a disk observation to a different target.
        resource = volume
    elif succeeded:
        # A finished, successful run needs nothing: leftover step errors are history.
        cls, evidence = 'benign', ['run succeeded']
    elif step_kind in {'source', 'deploy'} and clean_transient:
        cls = 'source_timeout' if step_kind == 'source' else 'deploy_transient'
        evidence = [f'{step_kind} step reports timeout, 429 or 5xx']
    elif _TIMEOUT.search(text) or _HTTP.search(text) or 'timeout' in exception.lower():
        cls, evidence = 'unknown', ['timeout not attributed to a source or deployment step']
    elif exception != 'none':
        cls, evidence = 'code_error', [f'program exception in run: {exception}']
    elif job_freshness.benign_failure(label, manifest):
        cls, evidence = 'benign', ['job_freshness benign failure']
    elif (str(manifest.get('state') or manifest.get('status') or '').lower() == 'partial'
          and self_repair_triage.known_cause(manifest) is not None
          and self_repair_triage.known_cause(manifest)[0] == 'benign'):
        cls, evidence = 'benign', ['triage retryable defer']
    fingerprint = hashlib.sha256(json.dumps([label, operation, cls, resource], ensure_ascii=False,
                                             separators=(',', ':')).encode()).hexdigest()
    action = _ACTION.get(cls, 'report')
    if action in _GATED and not _action_permitted(action, label, operation, requested, manifest, step, text,
                                                  lock, disk, now, log, expected_operation):
        action = 'report'
    return {'class': cls, 'evidence': evidence, 'candidate_action': action, 'fingerprint': fingerprint}


def classify(label, manifest, log='', **kwargs):
    """Shadow-only classification (E2 PR1, Opus 12-10 decision).

    `candidate_action` is what a later, separately reviewed executor *might* do; it is a
    measurement for the shadow ledger, never a permission. `allowed_action` is therefore
    always 'report' or 'wait': PR1 can never authorise a repair. Malformed input of any
    shape yields class 'unknown' instead of raising.
    """
    unknown = {'class': 'unknown', 'evidence': ['unclassifiable input'],
               'candidate_action': 'report', 'allowed_action': 'report', 'fingerprint': None}
    if any(kwargs.get(k) is not None and not isinstance(kwargs.get(k), dict) for k in ('lock', 'disk')):
        return dict(unknown, evidence=['lock/disk observation is not a mapping'])
    try:
        out = _classify(label, manifest, log, **kwargs)
    except BaseException as exc:  # noqa: BLE001 - classification must never break the sweep
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return dict(unknown)
    out['allowed_action'] = 'wait' if out['candidate_action'] == 'wait' else 'report'
    return out
