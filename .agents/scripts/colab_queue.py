#!/usr/bin/env python3
"""Bounded, file-backed Colab queue; all execution goes through colab_job."""
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import fcntl
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time
from types import SimpleNamespace
import uuid
from zoneinfo import ZoneInfo

import colab_job
import codex_delegate

# L4 and CPU measured 2026-12-22; remaining rates are conservative estimates.
RATES = {'none': .08, 'T4': 1.5, 'L4': 2.8, 'G4': 5., 'A100': 8.}
STATES = ('pending', 'running', 'done', 'failed')
DEFAULTS = dict(input=[], input_dir=[], split_input_dirs=False, repo_bundle=[], allow_dirty=False,
                allow_unscanned=False, workdir='/content/repo', holdout_after=colab_job.DEFAULT_HOLDOUT_AFTER.isoformat(),
                holdout_dates=[], allow_post_holdout=False, hkjc_static_metadata=False,
                output=[], gpu='none', gpu_fallbacks=[], no_t4_fallback=False, timeout=3600,
                pip=[], dry_run=False)


def today():
    return datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()


def split_charge(start, end, cu, gpu):
    zone = ZoneInfo('Australia/Sydney')
    if end <= start:
        end = start + 0.000001
    parts = []
    current = start
    while current < end:
        day = datetime.fromtimestamp(current, zone).date()
        midnight = datetime.combine(day + timedelta(days=1), datetime.min.time(), zone).timestamp()
        finish = min(end, midnight)
        parts.append({'day': day.isoformat(), 'seconds': finish - current, 'gpu': gpu,
                      'cu': cu * (finish - current) / (end - start)})
        current = finish
    return parts


def process_start(pid):
    try:
        p = subprocess.run(['ps', '-p', str(pid), '-o', 'lstart='], capture_output=True, text=True, timeout=5)
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()
        if p.returncode == 1 and not p.stderr.strip():
            return None
        raise RuntimeError('cannot inspect process start time')
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError('cannot inspect process start time') from exc


def atomic(path, obj):
    tmp = path.with_name('.' + path.name + '.' + uuid.uuid4().hex)
    try:
        with tmp.open('x', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def hashes(args):
    paths = [Path(args['script']), *(Path(p) for p in args.get('input', []))]
    for item in args.get('input_dir', []):
        root = Path(item)
        if root.is_symlink() or not root.is_dir():
            raise ValueError('input directory missing or symlink')
        for p in sorted(root.rglob('*')):
            if p.is_symlink():
                raise ValueError('symlink in input directory')
            if p.is_file():
                paths.append(p)
    return [colab_job.inspect_file(p) for p in paths]


def validate_job(args, title, priority, est_cu, max_attempts):
    if (not isinstance(args, dict) or not isinstance(title, str) or not title.strip()
            or type(priority) is not int or type(max_attempts) is not int or max_attempts < 1
            or type(est_cu) not in (int, float) or not math.isfinite(est_cu) or est_cu <= 0):
        raise ValueError('invalid title, estimate or attempts')
    unknown = set(args) - (set(DEFAULTS) | {'script', 'upload_chunk_bytes', 'title'})
    if unknown or not args.get('script'):
        raise ValueError('invalid or missing job arguments')
    args = {**DEFAULTS, **args, 'title': title}
    for key, default in DEFAULTS.items():
        value = args[key]
        if type(value) is not type(default):
            raise ValueError('invalid type: ' + key)
        if isinstance(value, list) and any(type(v) is not str for v in value):
            raise ValueError('invalid list: ' + key)
    if type(args['script']) is not str or not args['script']:
        raise ValueError('invalid script')
    if Path(args['script']).suffix.lower() != '.py' or args['input_dir'] or args['split_input_dirs'] or args['allow_dirty'] or len(args['input']) > 20:
        raise ValueError('queue accepts only Python script, up to 20 files, and clean repo paths')
    for path in [args['script'], *args['input']]:
        p = Path(path).expanduser()
        if p.is_symlink() or not p.is_file():
            raise ValueError('input must be a regular non-symlink file')
    if date.fromisoformat(args['holdout_after']) > colab_job.DEFAULT_HOLDOUT_AFTER:
        raise ValueError('queue cutoff cannot be later than default')
    if any(colab_job.input_kind(p) == 'unknown' for p in args['input']):
        raise ValueError('unsupported queue input format')
    names = []
    for remote in args['output']:
        p = Path(remote)
        if not remote.startswith('/content/') or ':' in remote or '..' in p.parts or p.name in ('', '.', '..') or remote.endswith('/'):
            raise ValueError('output must be a remote file under /content')
        names.append(colab_job.output_key(p.name))
    if len(names) != len(set(names)):
        raise ValueError('duplicate output filename')
    if args['repo_bundle']:
        repo = Path(colab_job.git(Path.cwd(), 'rev-parse', '--show-toplevel').decode().strip())
        for item in args['repo_bundle']:
            p = Path(item)
            if p.is_absolute() or '..' in p.parts or str(p) in ('', '.') or any(x in item.lower() for x in colab_job.BLOCKED):
                raise ValueError('invalid repo path')
            if not colab_job.git(repo, 'ls-files', '-z', '--', item) or colab_job.git(repo, 'status', '--porcelain', '--untracked-files=normal', '--', item):
                raise ValueError('repo path must be tracked and clean')
    if 'upload_chunk_bytes' in args and (type(args['upload_chunk_bytes']) is not int or args['upload_chunk_bytes'] <= 0):
        raise ValueError('invalid chunk size')
    if args['allow_unscanned'] or args['allow_post_holdout'] or args['timeout'] <= 0:
        raise ValueError('unsafe override or timeout')
    if args['gpu'] not in colab_job.GPU_CHOICES or any(g not in colab_job.GPU_FALLBACK_CHOICES for g in args['gpu_fallbacks']) or args['dry_run']:

        raise ValueError('invalid GPU or dry run')
    est_cu = max(est_cu, (args['timeout'] + 600) / 3600 * max(RATES[g] for g in [args['gpu'], *args['gpu_fallbacks'], *(['T4'] if args['gpu'] != 'none' and not args['no_t4_fallback'] else [])]))
    return args, est_cu


class Queue:
    def __init__(self, root=None, runner=None, job_runner=None):
        self.root = (Path(root) if root else codex_delegate.control_root() / 'colab_queue').resolve()
        self.runner = runner or subprocess.run
        self.job_runner = job_runner or colab_job.run_job
        self.root.mkdir(parents=True, exist_ok=True)
        for state in STATES:
            (self.root / state).mkdir(exist_ok=True)

    @contextmanager
    def lock(self):
        with (self.root / '.lock').open('a') as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def items(self, state):
        return [(p, json.loads(p.read_text())) for p in sorted((self.root / state).glob('*.json'))]

    def move(self, path, state, item):
        atomic(path, item)
        os.replace(path, self.root / state / path.name)

    def add(self, args, title, priority, est_cu, max_attempts, ident=None):
        args, est_cu = validate_job(args, title, priority, est_cu, max_attempts)
        ident = ident or uuid.uuid4().hex
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', ident):
            raise ValueError('invalid id')
        if any((self.root / s / (ident + '.json')).exists() for s in STATES):
            raise ValueError('duplicate id')
        item = dict(id=ident, args=args, title=title, priority=priority, est_cu=est_cu,
                    max_attempts=max_attempts, attempts=0, capacity_retries=0,
                    hashes=hashes(args), charges=[],
                    attempt_outputs=[remote + ':' + str(self.root / 'results' / ident / 'attempt-1' / Path(remote).name)
                                     for remote in args['output']])
        atomic(self.root / 'pending' / (ident + '.json'), item)
        return ident

    def usage(self):
        # Require an explicit active count; the shared helper defaults missing counts to zero.
        try:
            p = self.runner(['colab', 'usage'], capture_output=True, text=True, timeout=15)
            out = (p.stdout or '') + '\n' + (p.stderr or '')
            bal = re.search(r'Current balance:\s*([\d.]+)\s*compute units', out, re.I)
            active = re.search(r'Active assignments:\s*(\d+)', out, re.I)
            if p.returncode or not bal or not active:
                return None
            return {'balance': float(bal.group(1)), 'active': int(active.group(1))}
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def sessions(self):
        try:
            p = self.runner(['colab', 'sessions'], capture_output=True, text=True, timeout=30)
            if p.returncode:
                return None
            lines = (p.stdout or '').strip().splitlines()
            names = []
            for line in lines:
                m = re.match(r'^\[([^]]+)\]\s+.+\s\|\sHardware:', line)
                if m:
                    names.append(m.group(1))
                elif line.strip() and line.strip() != '[colab] No active sessions found on server.':
                    return None
            return names
        except (OSError, subprocess.SubprocessError):
            return None

    def verify(self, name, other_running, owned=False):
        names = self.sessions()
        usage = self.usage()
        if names is None or usage is None:
            return 'unverified'
        if name in names:
            if not owned:
                return 'unverified'
            try:
                self.runner(['colab', 'stop', '-s', name], capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.SubprocessError):
                pass
            names = self.sessions()
            usage = self.usage()
            if names is None or usage is None:
                return 'unverified'
            if name in names:
                return 'leaked'
        if usage['active'] > len(names):
            return 'unverified'
        return 'stopped'

    def block(self, reason, name, owned=False):
        path = self.root / 'blocked.json'
        existing = json.loads(path.read_text()).get('incidents', []) if path.exists() else []
        existing = [x for x in existing if x['session_name'] != name]
        existing.append({'reason': reason, 'session_name': name, 'owned': owned, 'time': time.time()})
        atomic(path, {'incidents': existing})

    def total(self, day=None):
        day = day or today()
        total = 0.
        for state in STATES:
            for _, item in self.items(state):
                total += sum(c['cu'] for c in item.get('charges', []) if c['day'] == day)
                if state == 'running' and day in {x['day'] for x in split_charge(item['started'], item['started'] + item['args']['timeout'] + 600, item['est_cu'], item['args']['gpu'])}:
                    total += item['est_cu']
        return total

    def execute(self, item):
        args = SimpleNamespace(**{**item['args'], 'output': item['attempt_outputs']}, session_name=item['session_name'], queue_strict=True,
                               result_dir=self.root / 'results' / item['id'] / f"attempt-{item['attempt_serial']}")
        def persist_ownership(name, ts):
            if name != item['session_name']:
                raise ValueError('ownership session mismatch')
            item['ownership'] = {'session_name': name, 'time': ts}
            atomic(self.root / 'running' / (item['id'] + '.json'), item)
        args.ownership_callback = persist_ownership
        start = time.monotonic()
        try:
            code = self.job_runner(args)
            error = getattr(args, 'result_record', {}).get('error') or ''
        except Exception as exc:
            code, error = 1, f'{type(exc).__name__}: {exc}'
        return code, error, time.monotonic() - start, args.gpu, getattr(args, 'result_record', {})

    def run_once(self, limit=2):
        if not 1 <= limit <= 2:
            raise ValueError('limit must be 1 or 2')
        with self.lock():
            if (self.root / 'blocked.json').exists() or self.items('running'):
                return 3
            futures = {}
            attempted = set()
            result = 0
            with ThreadPoolExecutor(max_workers=limit) as pool:
                while True:
                    while len(futures) < limit and not (self.root / 'blocked.json').exists():
                        pending = sorted(self.items('pending'), key=lambda x: (-x[1]['priority'], x[1]['id']))
                        pending = [(p, j) for p, j in pending if j['id'] not in attempted and j.get('next_try_at', 0) <= time.time()]
                        if not pending:
                            break
                        path, job = pending[0]
                        attempted.add(job['id'])
                        try:
                            job['args'], job['est_cu'] = validate_job(job['args'], job['title'], job['priority'], job['est_cu'], job['max_attempts'])
                        except (ValueError, TypeError, KeyError) as exc:
                            job['error'] = f'invalid job: {exc}'
                            self.move(path, 'failed', job)
                            result = 1
                            continue
                        try:
                            valid = hashes(job['args']) == job['hashes']
                        except (OSError, ValueError):
                            valid = False
                        if not valid:
                            job['error'] = 'input sha256 changed or unavailable'
                            self.move(path, 'failed', job)
                            result = 1
                            continue
                        usage = self.usage()
                        days = {x['day'] for x in split_charge(time.time(), time.time() + job['args']['timeout'] + 600, job['est_cu'], job['args']['gpu'])}
                        if not usage or usage['balance'] < 20 or usage['active'] + len(futures) >= 3 or any(self.total(day) + job['est_cu'] > 12 for day in days):
                            continue
                        start = process_start(os.getpid())
                        if not start:
                            result = 1
                            break
                        for key in ('exit_code', 'error', 'shutdown', 'next_try_at'):
                            job.pop(key, None)
                        job.update(pid=os.getpid(), process_start=start, started=time.time(), reserved_day=today(),
                                   session_name='wcq-' + job['id'] + '-' + uuid.uuid4().hex[:8], attempts=job['attempts'] + 1)
                        serial = job.get('attempt_serial', 0) + 1
                        job['attempt_serial'] = serial
                        dest = self.root / 'results' / job['id'] / f'attempt-{serial}'
                        if dest.resolve() != dest:
                            raise ValueError('result directory contains a symlink')
                        dest.mkdir(parents=True, exist_ok=False)
                        job['attempt_outputs'] = [remote + ':' + str(dest / Path(remote).name) for remote in job['args']['output']]
                        self.move(path, 'running', job)
                        futures[pool.submit(self.execute, job)] = job
                    if not futures:
                        break
                    completed, _ = wait(futures, return_when=FIRST_COMPLETED)
                    for future in completed:
                        job = futures.pop(future)
                        code, error, seconds, gpu, record = future.result()
                        job['charges'].extend(split_charge(job['started'], job['started'] + seconds, seconds / 3600 * RATES[gpu], gpu))
                        job.update(error=error, exit_code=code)
                        path = self.root / 'running' / (job['id'] + '.json')
                        atomic(path, job)  # Save charge before checking shutdown.
                        status = ('unverified' if record.get('unverified') else
                                  self.verify(job['session_name'], len(futures), owned=record.get('owned', False)))
                        job['shutdown'] = status
                        if status != 'stopped':
                            self.block(status, job['session_name'], record.get('owned', False))
                            result = 3
                        capacity = record.get('error_stage') == 'new' and bool(re.search(r'too many active sessions|\b503\b', error, re.I))
                        if capacity:
                            job['attempts'] -= 1
                            job['capacity_retries'] += 1
                            job['next_try_at'] = time.time() + min(7200, 60 * 2 ** min(job['capacity_retries'] - 1, 7))
                        outputs_ok = self.outputs_ok(job, record)
                        execution_ok = record.get('execution_ok', code == 0) and outputs_ok
                        if execution_ok:
                            target = 'done'
                        elif status != 'stopped':
                            target = 'failed'
                        elif (capacity and job['capacity_retries'] < 20) or (not capacity and job['attempts'] < job['max_attempts']):
                            target = 'pending'
                        else:
                            target = 'failed'
                        self.move(path, target, job)
                        if code and not execution_ok and (not capacity or job['capacity_retries'] >= 20) and result != 3:
                            result = 1
            return result

    def outputs_ok(self, job, record):
        try:
            expected = [x.partition(':')[2] for x in job.get('attempt_outputs', job['args']['output'])]
            outputs = record.get('outputs', [])
            result_root = self.root / 'results' / job['id']
            for p in expected:
                path = Path(p)
                if not path.is_absolute() or path.resolve() != path or path.parent.parent != result_root or not re.fullmatch(r'attempt-[1-9][0-9]*', path.parent.name):
                    return False
            return (len(outputs) == len(expected) and all(
                colab_job.normalize_output_path(o['path']) == colab_job.normalize_output_path(p)
                and colab_job.inspect_result(p, path.parent)['sha256'] == o['sha256']
                for o, p in zip(outputs, expected)))
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def recover(self, unblock=False):
        with self.lock():
            blocked = self.root / 'blocked.json'
            manually_cleared = set()
            if unblock and blocked.exists():
                b = json.loads(blocked.read_text())
                for incident in b['incidents']:
                    status = self.verify(incident['session_name'], len(self.items('running')), owned=incident.get('owned', False))
                    if status != 'stopped':
                        self.block(status, incident['session_name'], incident.get('owned', False))
                        return 3
                    manually_cleared.add(incident['session_name'])
                blocked.unlink()
            for path, job in self.items('running'):
                if process_start(job['pid']) == job['process_start']:
                    continue
                record = None
                ledger = codex_delegate.control_root() / 'colab_jobs.jsonl'
                if ledger.exists():
                    with ledger.open() as stream:
                        for line in stream:
                            try:
                                candidate = json.loads(line)
                                if candidate.get('session_name') == job['session_name']:
                                    record = candidate
                            except (ValueError, AttributeError):
                                continue
                evidence = job.get('ownership', {})
                owned = bool((record and record.get('owned')) or
                             (evidence.get('session_name') == job['session_name'] and isinstance(evidence.get('time'), (int, float))))
                status = ('unverified' if not owned and job['session_name'] not in manually_cleared else
                          self.verify(job['session_name'], len(self.items('running')) - 1, owned=owned))
                if status != 'stopped':
                    self.block(status, job['session_name'], owned)
                # If no result was saved, conservatively retain its full reservation.
                if 'exit_code' not in job:
                    job['charges'].extend(split_charge(job['started'], max(time.time(), job['started'] + 1), job['est_cu'], job['args']['gpu']))
                outputs_ok = bool(record and (record.get('execution_ok') is True or record.get('ok') is True)
                                  and self.outputs_ok(job, record))
                if outputs_ok:
                    target = 'done'
                elif status != 'stopped':
                    return 3
                else:
                    job['error'] = job.get('error') or 'worker died; reservation retained'
                    target = 'failed' if job['attempts'] >= job['max_attempts'] else 'pending'
                job['shutdown'] = status
                self.move(path, target, job)
            return 3 if blocked.exists() else 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    add = sub.add_parser('add')
    add.add_argument('--job-json', required=True, help='JSON file containing colab_job arguments')
    add.add_argument('--title', required=True)
    add.add_argument('--priority', type=int, default=0)
    add.add_argument('--est-cu', type=float, required=True)
    add.add_argument('--max-attempts', type=int, default=2)
    add.add_argument('--id')
    run = sub.add_parser('run-once')
    run.add_argument('--limit', type=int, default=2)
    recover = sub.add_parser('recover')
    recover.add_argument('--unblock', action='store_true')
    sub.add_parser('list')
    sub.add_parser('stats')
    a = p.parse_args(argv)
    q = Queue()
    try:
        if a.command == 'add':
            with q.lock():
                print(q.add(json.loads(Path(a.job_json).read_text()), a.title, a.priority, a.est_cu, a.max_attempts, a.id))
        elif a.command == 'run-once':
            return q.run_once(a.limit)
        elif a.command == 'recover':
            return q.recover(a.unblock)
        else:
            with q.lock():
                data = {s: [j for _, j in q.items(s)] for s in STATES}
                print(json.dumps(data if a.command == 'list' else {'day': today(), 'cu': q.total(), 'counts': {k: len(v) for k, v in data.items()}}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(f'queue error: {exc}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
