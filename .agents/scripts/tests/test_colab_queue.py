import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import colab_queue as cq


class Fake:
    def __init__(self):
        self.names = set()
        self.balance = 100
        self.extra = 0
        self.stop_works = True
        self.fail_list = False
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        out = ''
        rc = 0
        if cmd[1] == 'usage':
            out = f'Current balance: {self.balance} compute units\nActive assignments: {len(self.names) + self.extra}'
        elif cmd[1] == 'sessions':
            rc = int(self.fail_list)
            out = '\n'.join(f'[{n}] endpoint | Hardware: CPU' for n in self.names) or '[colab] No active sessions found on server.'
        elif cmd[1] == 'stop' and self.stop_works:
            self.names.discard(cmd[3])
        return SimpleNamespace(returncode=rc, stdout=out, stderr='')


def marked(cmd, code=0, rc=None, nonce=None):
    """模擬遠端包裝程式：exec 輸出 `WC_DONE <nonce> <退出碼>`（nonce 由包裝檔讀）。"""
    nonce = nonce or re.search(r'WC_DONE ([0-9a-f]{32})', Path(cmd[cmd.index('-f') + 1]).read_text()).group(1)
    return SimpleNamespace(returncode=int(code != 0) if rc is None else rc, stdout=f'log\nWC_DONE {nonce} {code}\n', stderr='')


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path / 'control'))
    monkeypatch.setattr(cq, "process_start", lambda pid: "test-start")
    script = tmp_path / 'job.py'
    script.write_text('print(1)')
    fake = Fake()
    q = cq.Queue(tmp_path / 'queue', fake, clock=lambda: datetime(2026, 6, 1, 12, tzinfo=ZoneInfo('Australia/Sydney')))
    def add(ident, est=1):
        q.add({'script': str(script)}, ident, 0, est, 2, ident)
    return q, fake, script, add


def test_parallel_and_budget(env):
    q, fake, _, add = env
    for i in range(2):
        add(str(i), 5)
    active = 0
    peak = 0
    lock = threading.Lock()
    barrier = threading.Barrier(2)
    def job(args):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(active, peak)
        barrier.wait(timeout=3)
        time.sleep(.03)
        with lock:
            active -= 1
        args.result_record = {}
        return 0
    q.job_runner = job
    assert q.run_once() == 0
    assert peak == 2
    assert len(q.items('done')) == 2
    assert len(q.items('pending')) == 0
    assert q.total() < 1


def test_gates_and_sha(env):
    q, fake, script, add = env
    add('one')
    fake.balance = 19
    assert q.run_once() == 0
    assert len(q.items('pending')) == 1
    fake.balance = 100
    script.write_text('changed')
    assert q.run_once() == 1
    assert len(q.items('failed')) == 1


def test_capacity_retry(env):
    q, _, _, add = env
    add('one')
    def job(args):
        args.result_record = {'error': '503 unavailable', 'error_stage': 'new'}
        return 1
    q.job_runner = job
    assert q.run_once() == 0
    job = q.items('pending')[0][1]
    assert (job['attempts'], job['capacity_retries']) == (0, 1)
    assert len(job['charges']) == 1


@pytest.mark.parametrize('message', ['Allocation refused', 'precondition failed'])
def test_new_capacity_three_retries_then_success(env, message):
    q, _, _, add = env
    add('one')
    calls = []
    def run(args):
        calls.append(1)
        args.result_record = {'error': message, 'error_stage': 'new'} if len(calls) <= 3 else {}
        return int(len(calls) <= 3)
    q.job_runner = run
    for _ in range(3):
        assert q.run_once() == 0
        path, item = q.items('pending')[0]
        assert item['attempts'] == 0
        item['next_try_at'] = 0
        cq.atomic(path, item)
    assert q.run_once() == 0
    assert q.items('done')[0][1]['attempts'] == 1


@pytest.mark.parametrize('message', ['Allocation refused', 'precondition failed'])
def test_capacity_message_only_at_new(env, message):
    q, _, _, add = env
    add('one')
    def run(args):
        args.result_record = {'error': message, 'error_stage': 'exec'}
        return 1
    q.job_runner = run
    assert q.run_once() == 1
    assert q.items('pending')[0][1]['attempts'] == 1


@pytest.mark.parametrize('month', [1, 6])
def test_reserved_window_boundaries(month):
    zone = ZoneInfo('Australia/Sydney')
    assert not cq.touches_reserved(datetime(2026, month, 5, 19, 54, 59, tzinfo=zone), 3600)
    assert cq.touches_reserved(datetime(2026, month, 5, 19, 55, tzinfo=zone), 3600)
    assert cq.touches_reserved(datetime(2026, month, 5, 20, 50, tzinfo=zone), 3600)
    assert cq.touches_reserved(datetime(2026, month, 6, 2, 59, 59, tzinfo=zone), 1)
    assert not cq.touches_reserved(datetime(2026, month, 6, 3, 0, tzinfo=zone), 1)
    assert not cq.touches_reserved(datetime(2026, month, 6, 6, 24, 59, tzinfo=zone), 3600)   # 朝早正式更
    assert cq.touches_reserved(datetime(2026, month, 6, 6, 25, tzinfo=zone), 3600)
    assert cq.touches_reserved(datetime(2026, month, 6, 11, 44, 59, tzinfo=zone), 1)
    assert not cq.touches_reserved(datetime(2026, month, 6, 11, 45, tzinfo=zone), 1)


@pytest.mark.parametrize('hour,gpu,runs', [(22, 'T4', False), (22, 'none', True), (9, 'T4', False), (12, 'T4', True)])
def test_research_gpu_never_holds_production_hours(env, hour, gpu, runs):
    q, _, script, _ = env
    q.add({'script': str(script), 'gpu': gpu}, 'one', 0, 1, 2, 'one')
    q.clock = lambda: datetime(2026, 6, 1, hour, tzinfo=ZoneInfo('Australia/Sydney'))
    q.job_runner = lambda args: 0
    assert q.run_once() == 0
    assert bool(q.items('done')) == runs and bool(q.items('pending')) != runs


def test_clock_change_nights_stay_reserved_until_three():
    zone, utc = ZoneInfo('Australia/Sydney'), ZoneInfo('UTC')
    second_two = datetime(2026, 4, 4, 16, 15, tzinfo=utc)      # 回撥後第二次 02:15
    assert second_two.astimezone(zone).hour == 2 and cq.touches_reserved(second_two, 1)
    assert not cq.touches_reserved(datetime(2026, 10, 3, 16, 0, tzinfo=utc), 1)      # 跳鐘日 03:00


def test_cpu_job_with_gpu_fallback_counts_as_gpu(env):
    q, _, script, _ = env
    q.add({'script': str(script), 'gpu_fallbacks': ['T4']}, 'one', 0, 1, 2, 'one')
    q.clock = lambda: datetime(2026, 6, 1, 22, tzinfo=ZoneInfo('Australia/Sydney'))
    q.job_runner = lambda args: pytest.fail('GPU 可能喺正式時段開咗')
    assert q.run_once() == 0 and q.items('pending')


def test_gpu_job_starts_in_same_round_once_window_ends(env, monkeypatch):
    q, _, script, _ = env
    q.add({'script': str(script)}, 'cpu', 5, 1, 2, 'cpu')
    q.add({'script': str(script), 'gpu': 'T4'}, 'gpu', 0, 1, 2, 'gpu')
    real, hour, release = cq.wait, [11], threading.Event()
    q.clock = lambda: datetime(2026, 6, 1, hour[0], tzinfo=ZoneInfo('Australia/Sydney'))
    def tick(futures, timeout, return_when):
        done = real(futures, timeout=.05, return_when=return_when)
        hour[0] = 12
        return done
    monkeypatch.setattr(cq, 'wait', tick)
    def job(args):
        if args.gpu == 'none':
            assert release.wait(10)                             # CPU 單未完，GPU 單都要開到
        else:
            release.set()
        return 0
    q.job_runner = job
    assert q.run_once() == 0 and len(q.items('done')) == 2


def test_long_job_waiting_for_a_slot_does_not_block_a_shorter_one(env, monkeypatch):
    """2026-12-27：長 CPU 單掂到朝早保留時段只得一部，排喺後面、夠短嘅單要照開到第二部。"""
    q, _, script, _ = env
    for ident, timeout, gpu, priority in (('long1', 14000, 'none', 9), ('long2', 14000, 'none', 8), ('short', 3600, 'T4', 0)):
        q.add({'script': str(script), 'timeout': timeout, 'gpu': gpu}, ident, priority, 1, 2, ident)
    release, order = threading.Event(), []
    q.clock = lambda: datetime(2026, 6, 1, 4, tzinfo=ZoneInfo('Australia/Sydney'))
    real = cq.wait
    monkeypatch.setattr(cq, 'wait', lambda futures, timeout, return_when: real(futures, timeout=.05, return_when=return_when))

    def job(args):
        order.append(args.gpu)
        if len(order) == 1:
            assert release.wait(10)                            # 第一張長單未完，短單都要開到
        elif args.gpu == 'T4':
            release.set()
        return 0
    q.job_runner = job
    assert q.run_once() == 0
    assert order[1] == 'T4' and len(q.items('done')) == 3


def test_production_job_never_starts_after_its_limit(env):
    q, _, _, add = env
    add('one')
    q.job_runner = lambda args: pytest.fail('過咗時限仍然開機')
    assert cq.run_job(q, 'one', 0) == 0 and cq.run_job(q, 'one', -5) == 0 and q.items('pending')


@pytest.mark.parametrize('bad', ['3600', None])
def test_broken_gpu_job_fails_without_blocking_others(env, bad):
    q, _, script, add = env
    q.add({'script': str(script), 'gpu': 'T4'}, 'bad', 9, 1, 2, 'bad')
    add('good')
    path, item = next((p, j) for p, j in q.items('pending') if j['id'] == 'bad')
    item['args']['timeout'] = bad
    cq.atomic(path, item)
    q.job_runner = lambda args: 0
    q.run_once()
    assert [j['id'] for _, j in q.items('failed')] == ['bad'] and [j['id'] for _, j in q.items('done')] == ['good']


def test_production_job_never_runs_other_pending(env):
    q, _, _, add = env
    add('old')
    add('new')
    q.job_runner = lambda args: 0
    assert cq.run_job(q, 'new', 60, lambda s: None) == 0
    assert [j['id'] for _, j in q.items('done')] == ['new'] and [j['id'] for _, j in q.items('pending')] == ['old']


def test_research_gpu_jobs_run_one_at_a_time_beside_cpu(env):
    q, _, script, _ = env
    for name, gpu in (('g1', 'T4'), ('g2', 'T4'), ('c1', 'none')):
        q.add({'script': str(script), 'gpu': gpu}, name, 0, 1, 2, name)
    lock, live, peak, both = threading.Lock(), [], [], []
    def job(args):
        with lock:
            live.append(args.gpu)
            peak.append(live.count('T4'))
            both.append(len(live))
        time.sleep(0.2)
        with lock:
            live.remove(args.gpu)
        return 0
    q.job_runner = job
    assert q.run_once() == 0
    assert len(q.items('done')) == 3 and max(peak) == 1 and max(both) == 2


def test_production_job_waits_for_a_machine(env, monkeypatch):
    q, _, _, add = env
    add('one')
    now, calls, naps = [1000.0], [], []
    monkeypatch.setattr(cq, 'PRERACE_CATEGORIES', ('',))
    monkeypatch.setattr(cq.time, 'monotonic', lambda: now[0])
    def job(args):
        calls.append(1)
        args.result_record = {'error': 'Allocation refused', 'error_stage': 'new'} if len(calls) < 3 else {}
        return int(len(calls) < 3)
    q.job_runner = job
    def sleep(seconds):
        naps.append(seconds)
        now[0] += seconds
        path, item = q.items('pending')[0]
        item['next_try_at'] = 0
        cq.atomic(path, item)
    assert cq.run_job(q, 'one', 600, sleep) == 0
    assert q.items('done') and len(calls) == 3 and all(0 < n <= cq.CAPACITY_POLL for n in naps)


def test_production_wait_is_bounded(env):
    q, _, _, add = env
    add('one')
    def job(args):
        args.result_record = {'error': 'Allocation refused', 'error_stage': 'new'}
        return 1
    q.job_runner = job
    assert cq.run_job(q, 'one', 5, lambda s: pytest.fail('waited past the limit')) == 0
    assert q.items('pending')


@pytest.mark.parametrize('active,expected', [(1, 1), (2, 0)])
def test_external_capacity(env, active, expected):
    q, fake, _, add = env
    fake.names.update(f'external-{n}' for n in range(active))
    add('one')
    q.job_runner = lambda args: 0
    assert q.run_once() == 0
    assert len(q.items('done')) == expected


def test_reserved_capacity_keeps_pending(env):
    q, fake, _, add = env
    q.clock = lambda: datetime(2026, 6, 1, 21, 0, tzinfo=ZoneInfo('Australia/Sydney'))
    fake.names.add('external')
    add('one')
    q.job_runner = lambda args: pytest.fail('reserved slot used')
    assert q.run_once() == 0
    assert q.items('pending')[0][1]['attempts'] == 0


@pytest.mark.parametrize('category', [cq.colab_job.TABICL_CATEGORY, cq.colab_job.AU_TABICL_CATEGORY])
def test_prerace_exempt_from_reserved_slot(env, monkeypatch, category):
    q, fake, _, add = env
    add('one')
    path, item = q.items('pending')[0]
    item['args']['job_category'] = category
    cq.atomic(path, item)
    monkeypatch.setattr(cq, 'validate_job', lambda args, title, priority, est, attempts, clock=None, **kwargs: (args, est))
    q.clock = lambda: datetime(2026, 6, 1, 21, 30, tzinfo=ZoneInfo('Australia/Sydney'))
    fake.names.add('external')
    q.job_runner = lambda args: 0
    assert q.run_once() == 0 and q.items('done')


def test_running_session_counted_once(env):
    q, fake, _, add = env
    add('one')
    add('two')
    first_started = threading.Event()
    second_started = threading.Event()
    original_sessions = q.sessions
    def sessions():
        assert first_started.wait(3)
        return original_sessions()
    q.sessions = sessions
    def run(args):
        fake.names.add(args.session_name)
        first_started.set()
        if len(fake.names) == 2:
            second_started.set()
        assert second_started.wait(3)
        fake.names.discard(args.session_name)
        return 0
    q.job_runner = run
    assert q.run_once() == 0 and len(q.items('done')) == 2


@pytest.mark.parametrize('change', ['add', 'modify', 'rename', 'symlink'])
def test_directory_changes_refused(env, tmp_path, change):
    q, _, script, _ = env
    root = tmp_path / 'data'
    root.mkdir()
    source = root / 'a.csv'
    source.write_text('date,value\n2024-01-01,1\n')
    q.add({'script': str(script), 'input_dir': [str(root)]}, 'test', 0, 1, 2, 'one')
    if change == 'add':
        (root / 'b.csv').write_text('date,value\n2024-01-01,2\n')
    elif change == 'modify':
        source.write_text('date,value\n2024-01-01,3\n')
    elif change == 'rename':
        source.rename(root / 'b.csv')
    else:
        (root / 'link').symlink_to(source)
    q.job_runner = lambda args: pytest.fail('changed directory dispatched')
    assert q.run_once() == 1
    assert q.items('failed')


def test_directory_validation_and_dispatch(env, tmp_path):
    q, _, script, _ = env
    root = tmp_path / 'data'
    root.mkdir()
    source = root / 'a.csv'
    source.write_text('date,value\n2024-01-01,1\n')
    q.add({'script': str(script), 'input_dir': [str(root)]}, 'test', 0, 1, 2, 'one')
    item = q.items('pending')[0][1]
    assert all('relative_path' not in x for x in item['hashes'])
    assert q.expected_hashes(item)[-1]['relative_path'] == 'a.csv'
    q.job_runner = lambda args: 0
    assert q.run_once() == 0 and q.items('done')
    source.write_text('date,value\n2025-01-01,1\n')
    with pytest.raises(ValueError):
        q.add({'script': str(script), 'input_dir': [str(root)]}, 'test', 0, 1, 2, 'two')


def test_directory_rejects_blocked_and_secret_and_symlink(env, tmp_path):
    q, _, script, _ = env
    root = tmp_path / 'data'
    root.mkdir()
    source = root / 'secret.csv'
    source.write_text('date,value\n2024-01-01,1\n')
    with pytest.raises(ValueError):
        q.add({'script': str(script), 'input_dir': [str(root)]}, 'test', 0, 1, 2)
    source.rename(root / 'a.csv')
    source = root / 'a.csv'
    source.write_text('date,value\n2024-01-01,1\npassword=supersecretpassword\n')
    with pytest.raises(ValueError):
        q.add({'script': str(script), 'input_dir': [str(root)]}, 'test', 0, 1, 2)
    source.unlink()
    (root / 'link').symlink_to(script)
    with pytest.raises(ValueError):
        q.add({'script': str(script), 'input_dir': [str(root)]}, 'test', 0, 1, 2)


def test_directory_count_limit(env, tmp_path):
    q, _, script, _ = env
    roots = []
    for i in range(6):
        root = tmp_path / f'data{i}'
        root.mkdir()
        roots.append(str(root))
    with pytest.raises(ValueError):
        q.add({'script': str(script), 'input_dir': roots}, 'test', 0, 1, 2)


def test_leak_and_unblock(env):
    q, fake, _, add = env
    add('one')
    fake.stop_works = False
    def job(args):
        fake.names.add(args.session_name)
        args.result_record = {'owned': True}
        return 0
    q.job_runner = job
    assert q.run_once() == 3
    assert q.run_once() == 3
    assert q.recover(unblock=True) == 3
    assert all(c[3].startswith('wcq-one-') for c in fake.calls if c[1] == 'stop')
    fake.stop_works = True
    assert q.recover(unblock=True) == 0
    assert not (q.root / 'blocked.json').exists()


def test_unverified_and_manual_session(env):
    q, fake, _, _ = env
    fake.extra = 1
    assert q.verify('wcq-one', 0) == 'unverified'
    fake.names.add('manual')
    assert q.verify('wcq-one', 0) == 'unverified'
    fake.extra = 0
    assert q.verify('wcq-one', 0) == 'stopped'
    fake.fail_list = True
    assert q.verify('wcq-one', 0) == 'unverified'


def test_recover_crash_and_duplicate(env, monkeypatch):
    q, _, _, add = env
    add('one')
    with pytest.raises(ValueError):
        add('one')
    p, job = q.items('pending')[0]
    job.update(pid=123, process_start='old', started=time.time(), reserved_day=cq.today(), session_name='wcq-one', attempts=1, ownership={'session_name': 'wcq-one', 'time': time.time()})
    q.move(p, 'running', job)
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    assert q.recover() == 0
    assert q.items('pending')[0][1]['charges'][0]['cu'] == 1
    assert q.total() == 1


def test_sessions_failure_blocks(env):
    q, fake, _, add = env
    add('one')
    q.job_runner = lambda args: 0
    fake.fail_list = True
    assert q.run_once() == 3
    assert json.loads((q.root / 'blocked.json').read_text())['incidents'][0]['reason'] == 'unverified'


def test_two_big_jobs_both_start_and_retry(env):
    q, _, _, add = env
    add('a', 11)
    add('b', 2)
    started = threading.Event()
    release = threading.Event()
    def job(args):
        started.set()
        assert release.wait(2)
        args.result_record = {'error': 'other failure'}
        return 1
    q.job_runner = job
    timer = threading.Timer(.1, release.set)
    timer.start()
    try:
        assert q.run_once() == 1
    finally:
        timer.cancel()
    assert started.is_set()
    pending = {item['id']: item for _, item in q.items('pending')}
    assert pending['a']['attempts'] == 1
    assert pending['b']['attempts'] == 1       # 冇單日上限，大單唔會擋住第二單


@pytest.mark.parametrize('balance,ran', [(20, 1), (19.9, 0)])
def test_no_daily_cap_only_balance_floor(env, monkeypatch, balance, ran):
    q, fake, _, add = env
    add('a', 3)
    fake.balance = balance
    monkeypatch.setattr(q, 'total', lambda day=None, snapshot=None: 500)

    def job(args):
        args.result_record = {}
        return 0
    q.job_runner = job
    q.run_once()
    assert len(q.items('done')) == ran and len(q.items('pending')) == 1 - ran


def test_recovered_completed_job_not_reexecuted(env, monkeypatch):
    q, _, _, add = env
    add('one')
    p, job = q.items('pending')[0]
    job.update(pid=123, process_start='old', started=time.time(), reserved_day=cq.today(),
               session_name='wcq-one', attempts=1, exit_code=0, ownership={'session_name': 'wcq-one', 'time': time.time()})
    q.move(p, 'running', job)
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    assert q.recover() == 0
    assert len(q.items('pending')) == 1  # A saved exit code alone is not a ledger.


def test_review_schema_rejects_unsafe_and_unknown(env):
    q, _, script, _ = env
    for extra in ({'allow_post_holdout': 'false'}, {'allow_unscanned': True}, {'unknown': 1}, {'timeout': True}):
        with pytest.raises(ValueError):
            q.add({'script': str(script), **extra}, 'test', 0, 1, 2)


def test_review_fallback_choices(env):
    q, _, script, _ = env
    with pytest.raises(ValueError):
        q.add({'script': str(script), 'gpu_fallbacks': ['bad']}, 'test', 0, 1, 2)


def test_review_budget_minimum(env):
    q, _, script, _ = env
    q.add({'script': str(script), 'gpu': 'A100', 'timeout': 3600}, 'test', 0, 1, 2)
    assert q.items('pending')[0][1]['est_cu'] >= 8 * 4200 / 3600


def test_review_unknown_active(env):
    q, fake, _, _ = env
    fake.names.add('manual')
    fake.extra = 1
    assert q.verify('missing', 0) == 'unverified'


def test_review_exec_503_is_not_capacity(env):
    q, _, _, add = env
    add('one')
    def job(args):
        args.result_record = {'error': 'exec 失敗：HTTP 503'}
        return 1
    q.job_runner = job
    assert q.run_once() == 1
    assert q.items('pending')[0][1]['attempts'] == 1


def test_review_unique_session_and_no_stop_on_validation(env):
    q, fake, _, add = env
    add('one')
    fake.names.add('wcq-one')
    seen = []
    def job(args):
        seen.append(args.session_name)
        return 2
    q.job_runner = job
    q.run_once()
    assert seen[0].startswith('wcq-one-') and len(seen[0].rsplit('-', 1)[-1]) == 8
    assert not [c for c in fake.calls if c[1] == 'stop']


def test_review_clears_previous_exit(env):
    q, _, _, add = env
    add('one')
    p, job = q.items('pending')[0]
    job['exit_code'] = 1
    cq.atomic(p, job)
    def run(args):
        current = q.items('running')[0][1]
        assert 'exit_code' not in current
        return 0
    q.job_runner = run
    assert q.run_once() == 0
    assert len(q.items('done')) == 1


def test_review_recover_ledger_success(env, monkeypatch):
    q, _, _, add = env
    add('one')
    p, job = q.items('pending')[0]
    job.update(pid=123, process_start='old', started=time.time(), reserved_day=cq.today(), session_name='wcq-one-12345678', attempts=1)
    q.move(p, 'running', job)
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    (q.root / 'colab_jobs.jsonl').write_text(json.dumps({'session_name': job['session_name'], 'ok': True, 'owned': True, 'outputs': []}) + '\n')
    assert q.recover() == 0
    assert len(q.items('done')) == 1


def test_capacity_backoff_and_cap(env):
    q, _, _, add = env
    add('one')
    p, item = q.items('pending')[0]
    item['capacity_retries'] = 19
    cq.atomic(p, item)
    def job(args):
        args.result_record = {'error': '503', 'error_stage': 'new'}
        return 1
    q.job_runner = job
    assert q.run_once() == 1
    failed = q.items('failed')[0][1]
    assert failed['capacity_retries'] == 20
    assert 0 < failed['next_try_at'] - time.time() <= 7200


def test_sydney_midnight_charge_allocation():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    zone = ZoneInfo('Australia/Sydney')
    start = datetime(2026, 12, 21, 23, 30, tzinfo=zone).timestamp()
    parts = cq.split_charge(start, start + 3600, 8, 'A100')
    assert [(p['day'], p['cu']) for p in parts] == [('2026-12-21', 4), ('2026-12-22', 4)]


def test_recover_rejects_changed_output(env, monkeypatch):
    q, _, script, add = env
    add('one')
    p, job = q.items('pending')[0]
    job['args']['output'] = ['/content/out:' + str(script)]
    job.update(pid=123, process_start='old', started=time.time(), reserved_day=cq.today(), session_name='wcq-one-12345678', attempts=1)
    q.move(p, 'running', job)
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    (q.root / 'colab_jobs.jsonl').write_text(json.dumps({'session_name': job['session_name'], 'ok': True, 'owned': True, 'outputs': [{'path': str(script), 'sha256': 'wrong'}]}) + '\n')
    assert q.recover() == 0
    assert len(q.items('pending')) == 1


@pytest.mark.parametrize('key,value', [('allow_post_holdout', 'false'), ('gpu_fallbacks', ['bad'])])
def test_legacy_pending_validation(env, key, value):
    q, fake, _, add = env
    add('one')
    path, item = q.items('pending')[0]
    item['args'][key] = value
    q.job_runner = lambda args: pytest.fail('invalid job dispatched')
    cq.atomic(path, item)
    assert q.run_once() == 1
    assert q.items('failed')[0][1]['error']
    assert not q.items('running') and not fake.calls


def test_recover_normalizes_output_path(env, monkeypatch):
    q, _, script, _ = env
    q.add({'script': str(script), 'output': ['/content/out']}, 'test', 0, 1, 2, 'one')
    path, item = q.items('pending')[0]
    dest = q.root / 'results/one/attempt-1/out'
    dest.parent.mkdir(parents=True)
    dest.write_text('saved')
    item.update(pid=123, process_start='old', started=time.time(), session_name='wcq-one', attempts=1)
    q.move(path, 'running', item)
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    (q.root / 'colab_jobs.jsonl').write_text(json.dumps({'session_name': item['session_name'], 'ok': True, 'owned': True, 'outputs': [cq.colab_job.inspect_file(dest)]}) + '\n')
    assert q.recover() == 0 and len(q.items('done')) == 1


def test_recover_stops_only_persisted_ownership(env, monkeypatch):
    q, fake, _, add = env
    add('one')
    path, item = q.items('pending')[0]
    item.update(pid=123, process_start='old', started=time.time(), session_name='wcq-one', attempts=1,
                ownership={'session_name': 'wcq-one', 'time': time.time()})
    q.move(path, 'running', item)
    fake.names.add('wcq-one')
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    assert q.recover() == 0
    assert [c for c in fake.calls if c[1] == 'stop'] == [['colab', 'stop', '-s', 'wcq-one']]
    assert len(q.items('pending')) == 1


def test_recover_without_ownership_requires_manual_unblock(env, monkeypatch):
    q, fake, _, add = env
    add('one')
    path, item = q.items('pending')[0]
    item.update(pid=123, process_start='old', started=time.time(), session_name='wcq-one', attempts=1)
    q.move(path, 'running', item)
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    assert q.recover() == 3
    assert (q.root / 'blocked.json').exists()
    assert not any(c[1] == 'stop' for c in fake.calls)
    assert q.recover(unblock=True) == 0
    assert len(q.items('pending')) == 1


def test_timeout_blocks_even_if_session_not_listed(env):
    q, fake, _, add = env
    add('one')
    def run(args):
        args.result_record = {'owned': False, 'unverified': True, 'error_stage': 'new', 'error': 'timeout'}
        return 1
    q.job_runner = run
    assert q.run_once() == 3
    assert json.loads((q.root / 'blocked.json').read_text())['incidents'][0]['reason'] == 'unverified'
    assert not any(c[1] == 'stop' for c in fake.calls)


def test_callback_persists_ownership_in_running_file(env):
    q, _, _, add = env
    add('one')
    def run(args):
        args.ownership_callback(args.session_name, 123.0)
        item = q.items('running')[0][1]
        assert item['ownership'] == {'session_name': args.session_name, 'time': 123.0}
        args.result_record = {'owned': True}
        return 0
    q.job_runner = run
    assert q.run_once() == 0


def test_review_queue_narrow_inputs_and_outputs(env):
    q, _, script, _ = env
    for extra in ({'allow_dirty': True},
                  {'input': [str(script)] * 21}, {'output': ['/content/x:/tmp/x']},
                  {'repo_bundle': ['../outside']}):
        with pytest.raises(ValueError):
            q.add({'script': str(script), **extra}, 'test', 0, 1, 2)
    with pytest.raises(ValueError):
        q.add({'script': str(script), 'output': ['/content/a/x', '/content/b/x']}, 'test', 0, 1, 2)


def test_review_attempt_output_and_shutdown(env):
    q, fake, script, _ = env
    q.add({'script': str(script), 'output': ['/content/result.json']}, 'test', 0, 1, 2, 'x')
    seen = []
    def run(args):
        seen.extend(args.output)
        output = Path(args.output[0].partition(':')[2])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text('result')
        args.result_record = {'execution_ok': True, 'owned': True, 'error': 'stop timeout',
                              'outputs': [cq.colab_job.inspect_file(output)]}
        return 1
    q.job_runner = run
    assert q.run_once() == 0
    assert len(q.items('done')) == 1
    assert seen == ['/content/result.json:' + str(q.root.resolve() / 'results/x/attempt-1/result.json')]
    assert not (q.root / 'blocked.json').exists()


def test_review_done_blocked_when_shutdown_unverified(env):
    q, fake, script, _ = env
    q.add({'script': str(script), 'output': ['/content/result.json']}, 'test', 0, 1, 2, 'x')
    fake.fail_list = True
    def run(args):
        output = Path(args.output[0].partition(':')[2])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text('result')
        args.result_record = {'execution_ok': True, 'owned': True, 'outputs': [cq.colab_job.inspect_file(output)]}
        return 1
    q.job_runner = run
    assert q.run_once() == 3
    # 研究單停機未核實：留喺 running 等 recover 核實，唔准即刻當 failed
    assert not q.items('done') and not q.items('failed') and len(q.items('running')) == 1 and (q.root / 'blocked.json').exists()


def test_review_recovery_success_with_unverified_shutdown(env, monkeypatch):
    q, fake, script, _ = env
    q.add({'script': str(script), 'output': ['/content/out.json']}, 'test', 0, 1, 2, 'x')
    path, item = q.items('pending')[0]
    dest = q.root / 'results/x/attempt-1/out.json'
    dest.parent.mkdir(parents=True)
    dest.write_text('saved')
    item.update(pid=123, process_start='old', started=time.time(), session_name='wcq-x', attempts=1,
                attempt_outputs=['/content/out.json:' + str(dest)], ownership={'session_name': 'wcq-x', 'time': time.time()})
    q.move(path, 'running', item)
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    (q.root / 'colab_jobs.jsonl').write_text(json.dumps({'session_name': 'wcq-x', 'execution_ok': True, 'owned': True,
                                                        'outputs': [cq.colab_job.inspect_file(dest)]}) + '\n')
    fake.fail_list = True
    assert q.recover() == 3
    assert not q.items('done') and len(q.items('running')) == 1 and (q.root / 'blocked.json').exists()


def test_review_retries_keep_previous_attempt(env):
    q, _, script, _ = env
    q.add({'script': str(script), 'output': ['/content/result.json']}, 'test', 0, 1, 2, 'x')
    def run(args):
        output = Path(args.output[0].partition(':')[2])
        output.write_text('attempt-' + output.parent.name)
        if output.parent.name == 'attempt-1':
            args.result_record = {'error': 'synthetic failure'}
            return 1
        args.result_record = {'execution_ok': True, 'outputs': [cq.colab_job.inspect_file(output)]}
        return 0
    q.job_runner = run
    assert q.run_once() == 1
    assert q.run_once() == 0
    assert (q.root / 'results/x/attempt-1/result.json').read_text() == 'attempt-attempt-1'
    assert (q.root / 'results/x/attempt-2/result.json').read_text() == 'attempt-attempt-2'


def test_r6_default_result_path_end_to_end(tmp_path, monkeypatch):
    root = tmp_path / 'WongChoiData/WongChoiControl/colab_queue'
    script = tmp_path / 'run.py'
    script.write_text('pass')
    fake = Fake()
    monkeypatch.setattr(cq, 'process_start', lambda pid: 'test')
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: root.parent)
    monkeypatch.setattr(cq.colab_job.delegate, 'read_colab_usage', lambda runner=None: None)
    def runner(cmd, **kwargs):
        if cmd[1] == 'download':
            Path(cmd[-1]).write_text('result')
        if cmd[1] == 'exec':
            return marked(cmd)
        return fake(cmd, **kwargs)
    q = cq.Queue(root, runner, lambda args: cq.colab_job.run_job(args, runner))
    q.add({'script': str(script), 'output': ['/content/out.json'], 'gpu': 'none'}, 'test', 0, 1, 2, 'r6')
    assert q.run_once() == 0
    assert len(q.items('done')) == 1
    assert (root / 'results/r6/attempt-1/out.json').read_text() == 'result'


@pytest.mark.parametrize('names', [('/content/a/X.json', '/content/b/x.json'), ('/content/a/é.json', '/content/b/e\u0301.json')])
def test_r6_output_collisions(env, names):
    q, _, script, _ = env
    with pytest.raises(ValueError):
        q.add({'script': str(script), 'output': list(names)}, 'test', 0, 1, 2)


@pytest.mark.parametrize('cutoff', ['2024-08-01', '2099-01-01', 'invalid'])
def test_r6_cutoff_cannot_be_relaxed(env, cutoff):
    q, _, script, _ = env
    with pytest.raises(ValueError):
        q.add({'script': str(script), 'holdout_after': cutoff}, 'test', 0, 1, 2)


def test_r6_unknown_input_format_rejected(env, tmp_path):
    q, _, script, _ = env
    source = tmp_path / 'input.bin'
    source.write_text('data')
    with pytest.raises(ValueError):
        q.add({'script': str(script), 'input': [str(source)]}, 'test', 0, 1, 2)


def test_r6_recover_in_default_result_path(tmp_path, monkeypatch):
    root = tmp_path / 'WongChoiData/WongChoiControl/colab_queue'
    script = tmp_path / 'run.py'
    script.write_text('pass')
    q = cq.Queue(root, Fake())
    q.add({'script': str(script), 'output': ['/content/out']}, 'test', 0, 1, 2, 'one')
    path, item = q.items('pending')[0]
    dest = root / 'results/one/attempt-1/out'
    dest.parent.mkdir(parents=True)
    dest.write_text('saved')
    item.update(pid=123, process_start='old', started=time.time(), session_name='wcq-one', attempts=1)
    q.move(path, 'running', item)
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: root)
    record = {'session_name': 'wcq-one', 'ok': True, 'owned': True, 'outputs': [cq.colab_job.inspect_result(dest, dest.parent)]}
    (root / 'colab_jobs.jsonl').write_text(json.dumps(record) + '\n')
    assert q.recover() == 0
    assert len(q.items('done')) == 1


def _tick(q):
    sent = []
    rc = cq.tick(q, lambda text: sent.append(text) or True)
    return rc, sent, json.loads((q.root / 'latest.json').read_text())


def test_tick_idle_does_not_touch_colab(env):
    q, fake, _, _ = env
    rc, sent, doc = _tick(q)
    assert (rc, sent, doc['state'], fake.calls) == (0, [], 'ok', [])
    assert doc['work_started'] is None


def test_tick_runs_pending_and_reports_once(env):
    q, _, _, add = env
    _tick(q)                                                    # 裝好之後第一轉
    add('good'); add('bad')
    def job(args):
        args.result_record = {'error': 'boom'}
        return int('bad' in args.session_name)
    q.job_runner = job
    rc, sent, doc = _tick(q)
    assert doc['work_started'] > 0
    assert doc['reported'] == ['good'] and doc['pending'] == 1       # bad 仲有一次機會
    assert rc == 1 and 'boom' in doc['error']
    assert len(sent) == 1 and '✅ good' in sent[0]
    rc, sent, doc = _tick(q)
    assert doc['state'] == 'failed' and len(sent) == 1 and '❌ bad：boom' in sent[0]
    assert 'boom' in doc['error']
    assert _tick(q)[1] == []


def test_tick_error_excludes_old_unreported_failure(env):
    """I248：latest.json 嘅 error 只寫今轉新失敗，唔混入之前未通知嘅舊單。"""
    q, _, _, add = env
    _tick(q)
    add('old')
    q.job_runner = lambda args: setattr(args, 'result_record', {'error': 'stale'}) or 1
    cq.tick(q, lambda text: False)
    cq.tick(q, lambda text: False)
    add('bad')
    q.job_runner = lambda args: setattr(args, 'result_record', {'error': 'boom'}) or 1
    cq.tick(q, lambda text: False)
    rc, sent, doc = _tick(q)
    assert rc == 1 and 'boom' in doc['error'] and 'stale' not in doc['error']
    assert 'stale' in sent[0] and 'boom' in sent[0]


def test_tick_retains_long_error_on_retry_and_failure(env):
    """I248：長錯誤（例如 timeout 指令）重試同最終失敗都完整寫入 latest.json。"""
    q, _, _, add = env
    add('long')
    message = 'command ' + 'x' * 200 + ' timed out after 5460 seconds'
    q.job_runner = lambda args: setattr(args, 'result_record', {'error': message}) or 1
    for _ in range(2):
        rc, _, doc = _tick(q)
        assert rc == 1 and message in doc['error']


def test_tick_unreadable_or_low_balance_warns_once_a_day(env):
    q, fake, _, add = env
    add('wait')
    fake.balance = 10
    rc, sent, doc = _tick(q)
    assert doc['state'] == 'dormant' and '只剩 10 點' in sent[0]
    fake.balance = 9                                            # 數字變咗都唔好再推
    assert _tick(q)[1] == []
    fake.balance = 100
    q.job_runner = lambda args: setattr(args, 'result_record', {}) or 0
    assert '✅ wait' in _tick(q)[1][0]


def test_tick_unblocks_only_after_verified_stop(env):
    q, fake, _, add = env
    add('next')
    q.job_runner = lambda args: setattr(args, 'result_record', {}) or 0
    q.block('unverified', 'wcq-old', False)
    fake.names.add('wcq-old')
    rc, sent, doc = _tick(q)
    assert rc == 3 and doc['state'] == 'blocked' and doc['pending'] == 1 and '隊列停咗' in sent[0]
    assert not any(c[1] == 'stop' for c in fake.calls)          # 唔係自己開嘅機唔准停
    fake.names.clear()
    assert '✅ next' in _tick(q)[1][0]


def test_tick_leaves_a_manual_run_alone(env, monkeypatch):
    q, _, _, add = env
    add('x')
    monkeypatch.setattr(cq, 'TICK_LOCK_GRACE', .3)
    with q.lock():
        rc, sent, doc = _tick(q)
    assert (rc, sent, doc['state'], doc.get('done')) == (0, [], 'dormant', None)


def test_tick_waits_briefly_for_worker_finish_lock(env):
    q, _, _, add = env
    add('x')
    q.job_runner = lambda args: 0
    held = threading.Event()
    def worker_finish():                   # worker 收尾核實停機：短暫揸住隊列鎖
        with q.lock(wait=True):
            held.set()
            time.sleep(1)
    t = threading.Thread(target=worker_finish)
    t.start()
    try:
        assert held.wait(3)
        rc, _, doc = _tick(q)
    finally:
        t.join(5)
    assert (rc, doc['state']) == (0, 'ok') and [j['id'] for _, j in q.items('done')] == ['x']


def test_renew_handoff_still_refreshes_reports(env, monkeypatch):
    refreshed = []
    def renewing_tick(q, *args, **kwargs):
        q.renew = True
        return 0
    monkeypatch.setattr(cq, 'tick', renewing_tick)
    monkeypatch.setattr(cq, 'refresh_reports', lambda q, send=None: refreshed.append(q.root))
    assert cq.main(['tick']) == 75 and len(refreshed) == 1


def test_tick_resends_after_telegram_failure(env):
    q, _, _, add = env
    _tick(q)
    add('x')
    q.job_runner = lambda args: setattr(args, 'result_record', {}) or 0
    cq.tick(q, lambda text: False)
    assert '✅ x' in _tick(q)[1][0]
    assert _tick(q)[1] == []


def test_tick_reports_corrupt_queue_file(env):
    q, _, _, _ = env
    (q.root / 'pending' / 'bad.json').write_text('{')
    rc, sent, doc = _tick(q)
    assert rc == 1 and doc['state'] == 'failed' and '壞單，已隔離' in sent[0]
    assert (q.root / 'quarantine' / 'bad.json').read_text() == '{' and not (q.root / 'pending' / 'bad.json').exists()


def test_tick_unreadable_usage_is_failed(env, monkeypatch):
    q, _, _, add = env
    add('x')
    monkeypatch.setattr(q, 'usage', lambda: None)
    rc, sent, doc = _tick(q)
    assert (rc, doc['state']) == (1, 'failed') and '重新登入' in sent[0]


def test_tick_heartbeat_while_running(env, monkeypatch):
    q, _, _, add = env
    monkeypatch.setattr(cq, 'HEARTBEAT', .02)
    add('x')
    seen = []
    def job(args):
        time.sleep(.15)
        seen.append(json.loads((q.root / 'latest.json').read_text()))
        args.result_record = {}
        return 0
    q.job_runner = job
    _tick(q)
    assert seen[0]['state'] == 'running' and seen[0]['heartbeat'] >= seen[0]['started']


@pytest.mark.parametrize('body', ['null', '[]', '{"warned": 1}'])
def test_tick_survives_odd_status_file(env, body):
    q, _, _, _ = env
    (q.root / 'latest.json').write_text(body)
    assert _tick(q)[2]['state'] == 'ok'


def test_notify_disabled_is_not_sent(monkeypatch):
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)     # 測 sender 回 disabled 嗰條路
    fake = SimpleNamespace(send_message=lambda text, audience: {'ok': True, 'status': 'disabled'})
    monkeypatch.setitem(sys.modules, 'racing_telegram', fake)
    assert cq.notify('x') is False


def test_notify_disable_flag_never_reaches_sender(monkeypatch):
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', '1')
    fake = SimpleNamespace(send_message=lambda *a, **k: pytest.fail('real notify reached'))
    monkeypatch.setitem(sys.modules, 'racing_telegram', fake)
    assert cq.notify('x') is False


def test_recover_reserved_session_without_ownership_stops_only_exact_match(env, monkeypatch):
    q, fake, _, add = env
    add('one')
    path, item = q.items('pending')[0]
    item.update(pid=123, process_start='old', started=time.time(), reserved_day=cq.today(),
                session_name='wcq-one-a1b2c3d4', session_reserved=True, attempts=1)
    q.move(path, 'running', item)
    fake.names.update({'wcq-one-a1b2c3d4', 'manual-other'})
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    assert q.recover() == 0
    assert [c for c in fake.calls if c[1] == 'stop'] == [['colab', 'stop', '-s', 'wcq-one-a1b2c3d4']]
    assert 'manual-other' in fake.names
    assert len(q.items('pending')) == 1


def test_recover_unblock_stops_failed_reserved_session_only(env, monkeypatch):
    q, fake, _, add = env
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    add('two')
    def run(args):
        fake.names.update({args.session_name, 'unrelated-session'})
        args.result_record = {'owned': False, 'unverified': True, 'error_stage': 'new', 'error': 'timeout'}
        return 1
    q.job_runner = run
    assert q.run_once() == 3
    held = q.items('running')[0][1]          # 研究單停機未核實留喺 running
    assert held['session_reserved'] is True and not q.items('failed')
    target = held['session_name']
    assert q.recover(unblock=True) == 0
    assert q.items('pending') and not q.items('running')
    assert [c for c in fake.calls if c[1] == 'stop'] == [['colab', 'stop', '-s', target]]
    assert 'unrelated-session' in fake.names
    assert not (q.root / 'blocked.json').exists()

@pytest.mark.parametrize('name', ['data.yaml', 'data.yml', 'data.toml', 'data.txt'])
@pytest.mark.parametrize('directory', [False, True])
def test_queue_rejects_unscanned_formats(env, tmp_path, name, directory):
    q, _, script, _ = env
    root = tmp_path / 'data'
    root.mkdir()
    source = root / name
    source.write_text('date: 2025-01-01\n')
    upload = {'input_dir': [str(root)]} if directory else {'input': [str(source)]}
    with pytest.raises(ValueError, match='未掃日期'):
        q.add({'script': str(script), **upload}, 'test', 0, 1, 1)


def test_directory_tar_rejected_and_python_scanner_consistent(env, tmp_path):
    import tarfile
    q, _, script, _ = env
    root = tmp_path / 'data'
    root.mkdir()
    source = root / 'data.tar.gz'
    with tarfile.open(source, 'w:gz'):
        pass
    with pytest.raises(ValueError, match='格式'):
        q.add({'script': str(script), 'input_dir': [str(root)]}, 'test', 0, 1, 1)
    source.unlink()
    source = root / 'code.py'
    source.write_text('sorted(rows, key=lambda x:x)\n')
    q.add({'script': str(script), 'input_dir': [str(root)]}, 'test', 0, 1, 1, 'ok')
    source.write_text('passwd="testonly"\n')
    with pytest.raises(ValueError):
        q.add({'script': str(script), 'input_dir': [str(root)]}, 'test', 0, 1, 1, 'bad')


def test_corrupt_gzip_does_not_block_next_job(env, tmp_path):
    import gzip
    q, _, script, add = env
    root = tmp_path / 'data'
    root.mkdir()
    source = root / 'a.csv.gz'
    with gzip.open(source, 'wt') as f:
        f.write('date,value\n2024-01-01,1\n')
    q.add({'script': str(script), 'input_dir': [str(root)]}, 'bad', 0, 1, 1, 'a')
    add('b')
    source.write_bytes(b'not gzip')
    ran = []
    q.job_runner = lambda args: ran.append(args.session_name) or 0
    assert q.run_once(limit=1) == 1
    assert q.items('failed')[0][1]['error']
    assert len(q.items('done')) == 1 and len(ran) == 1


def test_queue_detects_change_during_usage_before_launch(env, tmp_path):
    q, fake, script, _ = env
    root = tmp_path / 'data'
    root.mkdir()
    source = root / 'a.csv'
    source.write_text('date,value\n2024-01-01,1\n')
    q.add({'script': str(script), 'input_dir': [str(root)]}, 'test', 0, 1, 1, 'a')
    usage = q.usage
    def change_then_usage():
        source.write_text('date,value\n2024-01-01,2\n')
        return usage()
    q.usage = change_then_usage
    q.job_runner = lambda args: cq.colab_job.run_job(args, fake)
    assert q.run_once(limit=1) == 1
    assert q.items('failed')
    assert not any(call[1] == 'new' for call in fake.calls)


def test_home_relative_input_is_accepted(env, tmp_path, monkeypatch):
    _, _, script, _ = env
    monkeypatch.setenv('HOME', str(tmp_path))
    (tmp_path / 'home.csv').write_text('date,value\n2024-01-01,1\n')
    args, _ = cq.validate_job({'script': str(script), 'input': ['~/home.csv']}, 'home', 0, 1, 1)
    assert args['input'] == ['~/home.csv']
    assert cq.hashes(args)


def test_manifest_tamper_fails_closed(env, tmp_path):
    q, _, script, _ = env
    root = tmp_path / 'data'
    root.mkdir()
    (root / 'a.csv').write_text('date,value\n2024-01-01,1\n')
    q.add({'script': str(script), 'input_dir': [str(root)]}, 'manifest', 0, 1, 2, 'm')
    item = q.items('pending')[0][1]
    (q.root / 'manifests' / (item['dir_manifest']['sha256'] + '.json')).write_text('[]')
    q.job_runner = lambda args: pytest.fail('tampered manifest dispatched')
    assert q.run_once() == 1
    assert 'manifest' in q.items('failed')[0][1]['error']


def test_legacy_embedded_manifest(env, tmp_path):
    q, _, script, _ = env
    root = tmp_path / 'data'
    root.mkdir()
    (root / 'a.csv').write_text('date,value\n2024-01-01,1\n')
    q.add({'script': str(script), 'input_dir': [str(root)]}, 'old', 0, 1, 2, 'old')
    path, item = q.items('pending')[0]
    item['hashes'] = q.expected_hashes(item)
    del item['dir_manifest']
    item['args'].pop('repo_commit')
    cq.atomic(path, item)
    q.job_runner = lambda args: 0
    assert q.run_once() == 0
    assert q.items('done')


def test_add_while_worker_running(env, monkeypatch):
    q, _, _, add = env
    add('first')
    entered, release = threading.Event(), threading.Event()
    def run(args):
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
        return 0
    q.job_runner = run
    thread = threading.Thread(target=q.run_once, kwargs={'limit': 2})
    thread.start()
    assert entered.wait(5)
    add('second')
    release.set()
    thread.join(5)
    assert not thread.is_alive()
    assert {j['id'] for _, j in q.items('done')} == {'first', 'second'}


def test_two_jobs_keep_pinned_code_after_head_moves(env, tmp_path, monkeypatch):
    import subprocess
    import tarfile
    q, _, script, _ = env
    repo = tmp_path / 'repo'
    repo.mkdir()
    def git(*argv, data=None):
        return subprocess.check_output(['git', '-C', str(repo), *argv], input=data).decode().strip()
    git('init')
    (repo / 'code').mkdir()
    source = repo / 'code' / 'run.py'
    source.write_text('version = 1')
    git('add', 'code')
    def snapshot(message):
        tree = git('write-tree')
        raw = (f'tree {tree}\nauthor Test <test@example.invalid> 1700000000 +0000\n'
               f'committer Test <test@example.invalid> 1700000000 +0000\n\n{message}\n')
        sha = git('hash-object', '-t', 'commit', '-w', '--stdin', data=raw.encode())
        git('update-ref', 'HEAD', sha)
        return sha
    first = snapshot('first')
    monkeypatch.chdir(repo)
    for ident in ('a', 'b'):
        q.add({'script': str(script), 'repo_bundle': ['code']}, ident, 0, 1, 2, ident)
    source.write_text('version = 2')
    git('add', 'code')
    snapshot('second')
    observed = []
    def run(args):
        archive = tmp_path / (args.session_name + '.tar.gz')
        sha, _ = cq.colab_job.build_bundle(repo, args.repo_bundle, archive, False, args.repo_commit)
        with tarfile.open(archive) as f:
            observed.append((sha, f.extractfile('code/run.py').read()))
        return 0
    q.job_runner = run
    assert q.run_once() == 0
    assert observed == [(first, b'version = 1')] * 2


def test_recover_before_attempt_directory_does_not_charge_or_block(env, monkeypatch):
    q, fake, _, add = env
    add('one')
    path, item = q.items('pending')[0]
    item.update(pid=123, process_start='old', started=time.time(), session_name='wcq-one',
                attempts=1, attempt_serial=1, session_reserved=False)
    q.move(path, 'running', item)
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    assert q.recover() == 0
    restored = q.items('pending')[0][1]
    assert restored['attempt_serial'] == 1 and restored['charges'] == []
    assert not (q.root / 'blocked.json').exists()
    assert not fake.calls


def test_old_unpinned_bundle_is_failed_before_dispatch(env):
    q, fake, _, add = env
    add('one')
    path, item = q.items('pending')[0]
    item['args']['repo_bundle'] = ['some/path']
    cq.atomic(path, item)
    assert q.run_once() == 1
    assert '舊單冇固定 code 版本' in q.items('failed')[0][1]['error']
    assert not fake.calls


def test_existing_attempt_directory_fails_without_reuse(env):
    q, _, _, add = env
    add('one')
    old = q.root / 'results' / 'one' / 'attempt-1'
    old.mkdir(parents=True)
    (old / 'old-result').write_text('old')
    assert q.run_once() == 1
    item = q.items('pending')[0][1]
    assert item['attempt_serial'] == 1 and item['session_reserved'] is False
    assert item['charges'] == [] and (old / 'old-result').read_text() == 'old'
    q.job_runner = lambda args: 0
    assert q.run_once() == 0
    assert q.items('done')[0][1]['attempt_serial'] == 2


HEAD = {'au': ('race_id,date,z_wt_x', '{0}|{0} Randwick Race 1-8|1,{0},1'), 'nba': ('game_id,date,z_rest_x', '401,{0},1'), 'tennis': ('match_id,date,tour,z_h2h_n', '9,{0},ATP,1')}


def _domain_csv(tmp_path, domain, day='2026-11-10', header='', cell=''):
    head, row = HEAD[domain]
    path = tmp_path / 'rows.csv'
    path.write_text(head + (',' + header if header else '') + '\n' + row.format(day) + (',' + cell if header else '') + '\n')
    return str(path)


def _add(env, source, domain, **extra):
    q, _, script, _ = env
    q.add({'script': str(script), 'input': [source], 'domain': domain, **extra}, 'test', 0, 1, 2)
    return q.items('pending')[0][1]['args']


@pytest.mark.parametrize('domain,day', [('au', '2026-11-23'), ('nba', '2026-11-30'), ('tennis', '2026-11-30')])
def test_domain_job_uses_own_dev_end(env, tmp_path, domain, day):
    args = _add(env, _domain_csv(tmp_path, domain, day), domain)
    assert args['holdout_after'] == day
    assert ('2026-10-29' in args['holdout_dates']) == (domain == 'nba')
    assert cq.validate_job(args, 'test', 0, 1, 2)[0] == args   # 開工前再驗結果一樣


@pytest.mark.parametrize('domain,day', [('au', '2026-11-24'), ('au', '2026-08-04'), ('nba', '2026-12-01'), ('nba', '2026-10-29'),
                                        ('tennis', '2026-12-01'), ('au', ''), ('au', '24/11/2026')])
def test_domain_job_rejects_non_dev_day(env, tmp_path, domain, day):
    with pytest.raises(ValueError):
        _add(env, _domain_csv(tmp_path, domain, day), domain)


@pytest.mark.parametrize('header', ['sp', 'z_sp', 'z_winodds', 'winOdds', 'z_moneyline', 'B365W', 'z_b365w', 'BFSP', 'z_bfsp', '赔率', '賠率',
                                    'z_market_prob', 'z_fair', 'z_spread', 'z_handicap', 'line', 'z_bf_win', 'z_sb_place', 'z_ltp', 'z_back', 'z_lay', 'f_bf_win', 'm_ltp', 'f_bf_win_score', 'f_ltp_score', 'f_unregistered_score', 'z_wt_market', 'z_note', 'horse', 'z_wt_x', 'date'])
def test_domain_job_rejects_price_unknown_and_duplicate_columns(env, tmp_path, header):
    with pytest.raises(ValueError):
        _add(env, _domain_csv(tmp_path, 'au', header=header, cell='1'), 'au')


@pytest.mark.parametrize('domain,cell', [('nba', '2026-10-29'), ('nba', '29/10/2026'), ('nba', '20261029'), ('nba', '2026-11-31'), ('au', '2026-12-01'), ('au', 'HKJC_ST'), ('au', '沙田')])
def test_domain_job_scans_every_cell(env, tmp_path, domain, cell):
    with pytest.raises(ValueError):
        _add(env, _domain_csv(tmp_path, domain, header='z_wt_note' if domain == 'au' else 'z_rest_note', cell=cell), domain)


@pytest.mark.parametrize('source,label', [('nba', 'tennis'), ('nba', 'au'), ('tennis', 'nba'), ('tennis', 'au'), ('au', 'nba'), ('au', 'hkjc')])
def test_domain_job_rejects_mislabelled_file(env, tmp_path, source, label):
    with pytest.raises(ValueError):
        _add(env, _domain_csv(tmp_path, source), label)


@pytest.mark.parametrize('extra', [{'holdout_after': '2026-11-24'}, {'holdout_after': '2024-07-31'}, {'input': []}, {'input_dir': ['/tmp']},
                                   {'repo_bundle': ['x.py']}, {'job_category': 'au_tabicl_prerace'}, {'allow_post_holdout': True}, {'allow_unscanned': True}])
def test_domain_job_cannot_widen(env, tmp_path, extra):
    with pytest.raises(ValueError):
        _add(env, _domain_csv(tmp_path, 'au'), 'au', **extra)


def test_domain_cutoff_not_available_without_domain(env, tmp_path):
    with pytest.raises(ValueError):
        _add(env, _domain_csv(tmp_path, 'au'), '')


@pytest.mark.parametrize('ident', ['2026-11-10|3', '2026-11-10|3|1', '2026-11-09|Randwick|1', '2026-11-10|Happy Valley|1'])
def test_au_job_needs_meeting_in_race_id(env, tmp_path, ident):
    path = tmp_path / 'rows.csv'
    path.write_text(f'race_id,date,z_wt_x\n{ident},2026-11-10,1\n')
    with pytest.raises(ValueError):
        _add(env, str(path), 'au')


@pytest.mark.parametrize('ident', ['2026-10-29', '20261029', 'abc'])
def test_nba_identity_cannot_hide_a_date(env, tmp_path, ident):
    with pytest.raises(ValueError):
        _add(env, _domain_csv(tmp_path, 'nba', header='player_id', cell=ident), 'nba')


def test_other_guards_use_columns_that_are_otherwise_allowed(env, tmp_path):
    """上面嘅反例要因為日期／編號被攔，唔係因為欄名本身唔收。"""
    assert _add(env, _domain_csv(tmp_path, 'nba', header='z_rest_note', cell='3'), 'nba')
    assert _add((env[0], env[1], env[2], env[3]), _domain_csv(tmp_path, 'au', header='z_wt_note', cell='1.5'), 'au')


def test_au_leaf_columns_match_engine_registry():
    """引擎加減 leaf 時呢度會紅，提醒同步名單。"""
    scripts = Path(__file__).resolve().parents[2] / 'skills/au_racing/au_wong_choi_auto/scripts'
    sys.path.insert(0, str(scripts))
    try:
        from au_racing_engine import dimensions
    finally:
        sys.path.remove(str(scripts))
    pattern = cq.DOMAIN_COLUMNS['au'][1]
    assert all(cq.re.fullmatch(pattern, 'f_' + spec.key) for spec in dimensions.LEAF_SPECS)
    assert all(cq.re.fullmatch(pattern, 'm_' + spec.key) for spec in dimensions.DIMENSION_SPECS)


def test_one_slot_window_drains_whole_queue_and_judges_each_job(env):
    """夜晚只准一部機：一轉要逐張做晒，唔好做完一張就收工；每完一張即刻判。"""
    q, fake, _, add = env
    q.clock = lambda: datetime(2026, 6, 1, 21, 0, tzinfo=ZoneInfo('Australia/Sydney'))
    for i in range(3):
        add(str(i))
    judged = []

    def boom():
        judged.append(len(q.items('done')))
        raise RuntimeError('judge broke')
    q.after_job = boom

    def job(args):
        args.result_record = {}
        return 0
    q.job_runner = job
    assert q.run_once() == 0
    assert len(q.items('done')) == 3 and judged == [1, 2, 3]


def test_updated_code_stops_taking_new_jobs(env, monkeypatch):
    q, fake, _, add = env
    add('one')
    add('two')
    versions = ['old']
    monkeypatch.setattr(cq, 'code_version', lambda: versions[-1])

    def job(args):
        versions.append('new')
        args.result_record = {}
        return 0
    q.job_runner = job
    q.run_once(limit=1)
    assert len(q.items('done')) == 1 and len(q.items('pending')) == 1 and not q.items('failed')


def test_code_updated_during_validation_keeps_job_pending(env, monkeypatch):
    q, fake, _, add = env
    add('one')
    versions = ['old']
    monkeypatch.setattr(cq, 'code_version', lambda: versions[-1])

    def reject(*a, **k):
        versions.append('new')
        raise ValueError('old rules')
    monkeypatch.setattr(cq, 'validate_job', reject)
    q.run_once()
    assert len(q.items('pending')) == 1 and not q.items('failed')


def test_unreadable_code_counts_as_changed(monkeypatch):
    monkeypatch.setattr(cq.Path, 'read_bytes', lambda self: (_ for _ in ()).throw(FileNotFoundError()))
    assert cq.code_version() != cq.code_version()


def test_tick_stops_taking_jobs_after_time_budget(env, monkeypatch):
    q, fake, _, add = env
    add('one')
    add('two')

    def job(args):
        clock[0] += 4 * 3600
        args.result_record = {}
        return 0
    clock, real = [0], time.monotonic
    monkeypatch.setattr(cq.time, 'monotonic', lambda: real() + clock[0])
    q.job_runner = job
    q.run_once(limit=1)
    assert len(q.items('done')) == 1 and len(q.items('pending')) == 1


LOST = '│ ❱ 305 │ raise RuntimeError("Connection was lost.") │\n╰──────╯\nRuntimeError: Connection was lost.\n'


def lose(stage='exec', error=LOST, outcome='infra'):
    # 研究單淨係信 colab_job 分好嘅 outcome；錯誤文字只係正式單先用
    def run(args):
        args.result_record = {'error': error, 'error_stage': stage, 'owned': True, 'outcome': outcome}
        return 1
    return run


@pytest.mark.parametrize('stage', ['install', 'exec'])
def test_disconnect_does_not_use_attempts_but_is_capped(env, stage):
    q, _, _, add = env
    add('one')
    q.job_runner = lose(stage)
    for n in range(1, 2):
        now = time.time()
        assert q.run_once() == 0
        path, job = q.items('pending')[0]
        assert (job['attempts'], job['disconnect_retries']) == (0, n)
        assert job['next_try_at'] >= now + 300 * 2 ** (n - 1)
        assert len(job['charges']) == n                 # 點數照計，唔准當冇用過
        job['next_try_at'] = 0
        cq.atomic(path, job)
    for left in ('pending', 'failed'):                  # 夠上限之後照計嘗試次數（呢度上限 2 次）
        assert q.run_once() == 1
        assert len(q.items(left)) == 1
    assert q.items('failed')[0][1]['attempts'] == 2


@pytest.mark.parametrize('stage,error,outcome', [
    ('exec', 'ValueError: bad data\nRuntimeError: Connection was lost.\n', 'research'),
    ('exec', LOST.replace('Connection was lost', 'Something else'), 'research'),
    ('download', LOST, None),
    ('exec', LOST, None),          # 研究單：淨係錯誤文字似斷線，唔准當基建錯豁免
    ('exec', LOST, 'research'),    # 見標記而退出碼非零：研究錯，文字點似斷線都照計次數
])
def test_other_errors_still_use_attempts(env, stage, error, outcome):
    q, _, _, add = env
    add('one')
    q.job_runner = lose(stage, error, outcome)
    assert q.run_once() == 1
    job = q.items('pending')[0][1]
    assert job['attempts'] == 1 and 'disconnect_retries' not in job


def write_lost_record(q, job):
    (q.root / 'colab_jobs.jsonl').write_text(json.dumps(
        {'session_name': job['session_name'], 'ok': False, 'owned': True, 'error': LOST, 'error_stage': 'exec',
         'outcome': 'infra'}) + '\n')                   # 研究單帳簿一定有 colab_job 分好嘅類


@pytest.mark.parametrize('ledger', [True, False])      # 帳簿寫唔到都唔准扣次數
def test_disconnect_with_unverified_stop_requeues_after_unblock(env, monkeypatch, ledger):
    q, fake, _, add = env
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    add('one')
    fake.stop_works = False

    def run(args):
        fake.names.add(args.session_name)
        return lose()(args)
    q.job_runner = run
    assert q.run_once() == 3
    if ledger:
        write_lost_record(q, q.items('running')[0][1])
    assert not q.items('failed')                        # 入 failed 會俾下游寫死做失敗、重試成功又唔報
    assert q.recover(unblock=True) == 3                 # 部機仲喺度：唔准排返隊
    assert not q.items('pending') and not q.items('failed')
    charges = len(q.items('running')[0][1]['charges'])
    fake.stop_works = True
    assert q.recover(unblock=True) == 0
    job = q.items('pending')[0][1]
    assert (job['attempts'], job['disconnect_retries'], job['shutdown']) == (0, 1, 'stopped')
    assert job['next_try_at'] > time.time() and len(job['charges']) == charges and 'disconnected' not in job
    assert not q.items('running') and not q.items('failed')


@pytest.mark.parametrize('saved_result', [True, False])
def test_crash_between_saving_and_moving_counts_disconnect_once(env, monkeypatch, saved_result):
    """寫完 running 未搬檔就死機：復原只照搬，次數、點數都唔准再計。"""
    q, _, _, add = env
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    add('one')
    path, job = q.items('pending')[0]
    now = time.time()
    job.update(pid=1, process_start='dead', started=now - 60, session_name='wcq-one-x', session_reserved=True, attempts=1,
               error=LOST, **({'exit_code': 1} if saved_result else {}))
    cq.atomic(q.root / 'running' / path.name, job)
    path.unlink()
    write_lost_record(q, job)
    real = cq.os.replace

    def crash(src, dst):
        if Path(src).parent.name == 'running' and Path(dst).parent.name == 'pending':
            raise KeyboardInterrupt
        return real(src, dst)
    monkeypatch.setattr(cq.os, 'replace', crash)
    with pytest.raises(KeyboardInterrupt):
        q.recover()
    before = q.items('running')[0][1]
    monkeypatch.setattr(cq.os, 'replace', real)
    assert q.recover() == 0
    after = q.items('pending')[0][1]
    for key in ('attempts', 'disconnect_retries', 'charges'):
        assert after[key] == before[key]
    assert after['attempts'] == 0 and after['disconnect_retries'] == 1 and not q.items('running')


def test_retried_job_is_not_mistaken_for_an_unfinished_move(env, monkeypatch):
    """重試跑緊嗰陣死機：上一轉搬去 pending 嘅標記唔准留低，否則會當佢已經排返隊。"""
    q, _, _, add = env
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    add('one')
    path, job = q.items('pending')[0]
    cq.atomic(path, {**job, 'move_to': 'pending', 'disconnected': True})
    seen = []

    def run(args):
        seen.append(q.items('running')[0][1])
        return 0
    q.job_runner = run
    q.run_once()
    assert seen and seen[0].get('move_to', 'running') == 'running' and 'disconnected' not in seen[0]


def test_crash_while_checking_shutdown_still_remembers_disconnect(env, monkeypatch):
    """帳簿寫唔到，又喺核實停機期間死機：復原照樣唔扣次數。"""
    q, _, _, add = env
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    add('one')
    monkeypatch.setattr(q, 'execute', lambda item: (1, LOST, 60, 'T4', {
        'error_stage': 'exec', 'error': LOST, 'owned': True, 'execution_ok': False, 'outcome': 'infra'}))
    real = q.verify

    def die(*args, **kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr(q, 'verify', die)
    with pytest.raises(KeyboardInterrupt):
        q.run_once()
    path, job = q.items('running')[0]
    assert job['disconnected'] is True
    cq.atomic(path, {**job, 'process_start': 'dead'})
    monkeypatch.setattr(q, 'verify', real)
    assert q.recover() == 0
    after = q.items('pending')[0][1]
    assert after['attempts'] == 0 and after['disconnect_retries'] == 1 and 'disconnected' not in after


def test_crash_before_claim_move_does_not_use_a_second_attempt(env, monkeypatch):
    q, _, _, add = env
    add('one')
    path, job = q.items('pending')[0]
    cq.atomic(path, {**job, 'attempts': 1, 'move_to': 'running'})
    seen = []
    q.job_runner = lambda args: seen.append(q.items('running')[0][1]['attempts']) or 0
    q.run_once()
    assert seen == [1]


def test_charged_job_waiting_to_move_is_not_counted_twice(env):
    q, _, _, add = env
    add('one')
    path, job = q.items('pending')[0]
    now = time.time()
    charged = {**job, 'started': now, 'charges': [{'day': cq.today(), 'cu': 1.0}], 'move_to': 'pending'}
    cq.atomic(q.root / 'running' / path.name, charged)
    path.unlink()
    assert q.total() == 1.0


def test_worker_death_after_disconnect_does_not_use_attempt(env, monkeypatch):
    q, _, _, add = env
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    add('one')
    path, job = q.items('pending')[0]
    now = time.time()
    job.update(pid=1, process_start='dead', started=now - 60, session_name='wcq-one-x', session_reserved=True, attempts=1,
               exit_code=1, error=LOST)
    q.move(path, 'running', job)
    write_lost_record(q, job)
    assert q.recover() == 0
    job = q.items('pending')[0][1]
    assert (job['attempts'], job['disconnect_retries']) == (0, 1) and job['next_try_at'] > now


LONGEST_GPU = 9 * 3600 + 1800 - 1200          # 11:45 至 21:15，扣 20 分鐘開機收機


def test_longest_gpu_timeout_agrees_with_the_reserved_check():
    """上限同真正嘅時段判斷要一致：最多嗰個秒數有位開得到，再多一秒就全日冇位。"""
    zone = ZoneInfo('Australia/Sydney')
    assert cq.longest_gpu_window() == 9.5 * 3600
    for month in (1, 6):
        starts = [datetime(2026, month, 5, h, m, tzinfo=zone) for h in range(24) for m in range(60)]
        assert any(not cq.touches_reserved(t, LONGEST_GPU - 1) for t in starts)
        assert all(cq.touches_reserved(t, LONGEST_GPU) for t in starts)
    assert not cq.gpu_limit_problem({'gpu': 'T4', 'timeout': LONGEST_GPU - 1})
    assert cq.gpu_limit_problem({'gpu': 'T4', 'timeout': LONGEST_GPU})


def test_add_refuses_a_gpu_job_that_can_never_run(env):
    q, _, script, _ = env
    for extra in ({'gpu': 'T4'}, {'gpu': 'none', 'gpu_fallbacks': ['L4']}):
        with pytest.raises(ValueError, match='32999'):
            q.add({'script': str(script), 'timeout': LONGEST_GPU, **extra}, 'long', 0, 1, 2)
    assert q.items('pending') == []
    q.add({'script': str(script), 'gpu': 'T4', 'timeout': LONGEST_GPU - 1}, 'fits', 0, 1, 2)
    q.add({'script': str(script), 'timeout': 12 * 3600}, 'cpu', 0, 1, 2)       # CPU 單唔使避時段


@pytest.mark.parametrize('hour', [12, 22])
def test_queued_gpu_job_that_can_never_run_fails_with_the_reason(env, hour):
    q, _, script, add = env
    q.clock = lambda: datetime(2026, 6, 1, hour, tzinfo=ZoneInfo('Australia/Sydney'))
    q.add({'script': str(script), 'gpu': 'T4'}, 'long', 9, 1, 2, 'long')
    add('good')
    path, item = next((p, j) for p, j in q.items('pending') if j['id'] == 'long')
    item['args']['timeout'] = LONGEST_GPU
    cq.atomic(path, item)
    q.job_runner = lambda args: 0
    assert q.run_once() == 1
    [(_, failed)] = q.items('failed')
    assert failed['id'] == 'long' and '永遠排唔到' in failed['error'] and failed['attempts'] == 0
    assert [j['id'] for _, j in q.items('done')] == ['good']


def test_prerace_jobs_are_not_limited_by_the_research_window():
    assert cq.gpu_limit_problem({'gpu': 'T4', 'timeout': 12 * 3600, 'job_category': cq.PRERACE_CATEGORIES[0]}) == ''


@pytest.mark.parametrize('change', [{'priority': '5'}, {'priority': None}, {'next_try_at': None}, {'args': ['invalid']}, {'charges': 'x'},
                                    {'id': 'other'}, {'est_cu': float('nan')}, 'drop-priority', 'drop-id', 'text', 'list', 'bytes'])
def test_bad_pending_job_is_quarantined_and_others_run(env, change):
    q, _, _, add = env
    add('bad')
    add('good')
    path = q.root / 'pending' / 'bad.json'
    item = json.loads(path.read_text())
    if isinstance(change, dict):
        path.write_text(json.dumps({**item, **change}))
    elif change.startswith('drop-'):
        item.pop(change[5:])
        path.write_text(json.dumps(item))
    else:
        path.write_bytes({'text': b'{', 'list': b'[]', 'bytes': b'\xff\xfe'}[change])
    raw = path.read_bytes()
    q.job_runner = lambda args: 0
    rc, sent, doc = _tick(q)
    assert [j['id'] for _, j in q.items('done')] == ['good'] and not q.items('pending')
    assert [j['id'] for _, j in q.items('failed')] == ['bad'] and (q.root / 'quarantine' / 'bad.json').read_bytes() == raw
    assert rc == 1 and doc['state'] == 'failed' and '壞單' in sent[0] and 'good' in sent[0]
    assert _tick(q)[1] == []                       # 只通知一次


def test_quarantine_keeps_spent_cu_and_never_overwrites_old_failure(env):
    q, _, _, add = env
    add('bad')
    path = q.root / 'pending' / 'bad.json'
    item = json.loads(path.read_text())
    cq.atomic(q.root / 'failed' / 'bad.json', {**item, 'error': 'old'})
    item.update(priority='x', charges=[{'day': cq.today(), 'cu': 2.5}])
    path.write_text(json.dumps(item))
    assert len(q.quarantine()) == 1
    assert json.loads((q.root / 'failed' / 'bad.json').read_text())['error'] == 'old'
    assert len(q.items('failed')) == 2 and q.total() == 2.5


def test_unreadable_usage_retries_while_another_job_runs(env, monkeypatch, capsys):
    q, _, _, add = env
    add('one')
    add('two')
    real, answers = q.usage, []
    def usage():
        answers.append(1)
        return None if len(answers) == 2 else real()
    monkeypatch.setattr(q, 'usage', usage)
    q.job_runner = lambda args: 0
    q.run_once()
    assert len(q.items('done')) == 2 and '讀唔到 Colab 用量' in capsys.readouterr().out


@pytest.mark.parametrize('how', ['cancel', 'edit'])
def test_job_changed_while_checking_is_not_started_as_was(env, monkeypatch, how):
    q, _, _, add = env
    add('one')
    path, real, ran, hits = q.root / 'pending' / 'one.json', cq.hashes, [], []
    def slow(args):
        if not hits:
            hits.append(1)
            if how == 'cancel':
                path.unlink()
            else:
                cq.atomic(path, {**json.loads(path.read_text()), 'title': 'new'})
        return real(args)
    monkeypatch.setattr(cq, 'hashes', slow)
    q.job_runner = lambda args: ran.append(args.session_name) or 0
    q.run_once()
    assert len(ran) == (how == 'edit') and not q.items('running')
    assert [j['title'] for _, j in q.items('done')] == (['new'] if how == 'edit' else [])


def test_input_is_scanned_once_per_round_but_again_after_it_changes(env, monkeypatch):
    q, _, script, add = env
    add('one')
    add('two')
    real_hashes, real_usage, scans, asked = cq.hashes, q.usage, [], []
    monkeypatch.setattr(cq, 'hashes', lambda args: scans.append(1) or real_hashes(args))
    def usage():
        asked.append(1)
        return None if len(asked) == 2 else real_usage()
    monkeypatch.setattr(q, 'usage', usage)
    q.job_runner = lambda args: 0
    q.run_once()
    assert len(scans) == 2 and len(q.items('done')) == 2
    add('three')
    add('four')
    asked.clear()
    def tamper():
        asked.append(1)
        if len(asked) == 2:
            script.write_text('print(22)')
            return None
        return real_usage()
    monkeypatch.setattr(q, 'usage', tamper)
    q.run_once()
    assert len(q.items('failed')) == 1 and 'sha256' in q.items('failed')[0][1]['error']


@pytest.mark.parametrize('change', [{'attempt_serial': '1'}, {'disconnect_retries': 'x'}, {'title': '\ud800'}, {'est_cu': 10 ** 400}, {'deep': 1}])
def test_more_shapes_of_bad_job_do_not_block_the_round(env, change):
    q, _, _, add = env
    add('bad')
    add('good')
    path = q.root / 'pending' / 'bad.json'
    text = json.dumps({**json.loads(path.read_text()), **change})
    path.write_text(text.replace('"deep": 1', '"deep": ' + '[' * 900 + ']' * 900))
    q.job_runner = lambda args: 0
    rc, sent, doc = _tick(q)
    assert [j['id'] for _, j in q.items('done')] == ['good'] and [j['id'] for _, j in q.items('failed')] == ['bad']
    assert not q.items('pending') and doc['state'] == 'failed' and 'good' in sent[0]


@pytest.mark.parametrize('timeout', [float('nan'), float('inf'), 10 ** 400])
def test_broken_gpu_timeout_does_not_block_others(env, timeout):
    q, _, script, add = env
    q.add({'script': str(script), 'gpu': 'T4'}, 'bad', 9, 1, 2, 'bad')
    add('good')
    path = q.root / 'pending' / 'bad.json'
    item = json.loads(path.read_text())
    item['args']['timeout'] = timeout
    path.write_text(json.dumps(item))
    q.job_runner = lambda args: 0
    assert q.run_once() == 1
    assert [j['id'] for _, j in q.items('done')] == ['good'] and [j['id'] for _, j in q.items('failed')] == ['bad']


def test_someone_elses_bad_job_does_not_fail_the_production_job(env):
    q, _, _, add = env
    add('prod')
    (q.root / 'pending' / 'research.json').write_text('{')
    q.job_runner = lambda args: 0
    assert cq.run_job(q, 'prod', 60) == 0 and len(q.items('done')) == 1
    assert [j['id'] for _, j in q.items('failed')] == ['research']
    (q.root / 'pending' / 'prod2.json').write_text('{')
    assert cq.run_job(q, 'prod2', 60) == 1                  # 自己張單壞咗就一定要報失敗
    (q.root / 'pending' / 'prod2.json').write_text('{')     # 同名舊失敗記錄喺度，都一樣要報
    assert cq.run_job(q, 'prod2', 60) == 1


def test_killed_between_record_and_move_is_not_reported_or_charged_twice(env, monkeypatch):
    q, _, _, add = env
    add('bad')
    path = q.root / 'pending' / 'bad.json'
    path.write_text(json.dumps({**json.loads(path.read_text()), 'priority': 'x', 'charges': [{'day': cq.today(), 'cu': 2.5}]}))
    real = cq.os.replace
    def die(a, b):
        if Path(b).parent.name == 'quarantine':
            raise KeyboardInterrupt
        return real(a, b)
    monkeypatch.setattr(cq.os, 'replace', die)
    with pytest.raises(KeyboardInterrupt):
        q.quarantine()
    monkeypatch.setattr(cq.os, 'replace', real)
    assert q.quarantine() == ['bad']
    assert [j['id'] for _, j in q.items('failed')] == ['bad'] and q.total() == 2.5
    assert (q.root / 'quarantine' / 'bad.json').exists() and not path.exists()


def test_low_balance_does_not_rescan_the_same_job_every_minute(env, monkeypatch):
    q, fake, _, add = env
    add('one')
    add('two')
    real_hashes, real_wait, scans, release, rounds = cq.hashes, cq.wait, [], threading.Event(), []
    monkeypatch.setattr(cq, 'input_signature', lambda args: None)            # 資料夾輸入每次都要重新掃
    monkeypatch.setattr(cq, 'hashes', lambda args: scans.append(1) or real_hashes(args))
    def wait(futures, timeout, return_when):
        fake.balance = 5
        rounds.append(1)
        if len(rounds) > 5:
            release.set()
        return real_wait(futures, timeout=.05 if len(rounds) <= 5 else 10, return_when=return_when)
    monkeypatch.setattr(cq, 'wait', wait)
    def usage(real=q.usage):
        fake.balance = 5 if len(scans) > 1 else 100
        return real()
    monkeypatch.setattr(q, 'usage', usage)
    q.job_runner = lambda args: 0 if release.wait(10) else 1
    q.run_once()
    assert len(scans) == 2 and len(q.items('done')) == 1 and len(q.items('pending')) == 1


def test_production_job_is_always_checked_again(env):
    _, _, script, _ = env
    assert cq.input_signature({'script': str(script), 'input': []})
    assert cq.input_signature({'script': str(script), 'input': [], 'job_category': 'tabicl_prerace'}) is None


def test_broken_finished_record_names_the_file(env):
    q, _, _, _ = env
    (q.root / 'done' / 'odd.json').write_text('{')
    rc, sent, _ = _tick(q)
    assert rc == 1 and 'done/odd.json' in sent[0]


@pytest.mark.parametrize('path', ['bad\x00path', '~nonexistent_user_xyz/file'])
def test_signature_bad_path_does_not_crash(path):
    assert cq.input_signature({'script': path, 'input': []}) is None


def test_quarantine_collision_resume_and_unsafe_charge(env, monkeypatch):
    q, _, _, add = env
    add('bad')
    p = q.root / 'pending/bad.json'
    item = json.loads(p.read_text())
    cq.atomic(q.root / 'failed/bad.json', {**item, 'error': 'old'})
    item.update(priority='x', charges=[{'day': cq.today(), 'cu': 2.5, 'gpu': '\ud800'}])
    p.write_text(json.dumps(item))
    real = cq.os.replace
    def crash(src, dst):
        if Path(src) == p:
            raise OSError('interrupted')
        return real(src, dst)
    monkeypatch.setattr(cq.os, 'replace', crash)
    with pytest.raises(OSError):
        q.quarantine()
    monkeypatch.setattr(cq.os, 'replace', real)
    q.quarantine()
    assert q.total() == 2.5 and len(q.items('failed')) == 2


def test_validation_failure_does_not_overwrite_changed_job(env, monkeypatch):
    q, _, _, add = env
    add('one')
    p = q.root / 'pending/one.json'
    def changed(*args, **kwargs):
        item = json.loads(p.read_text())
        item['title'] = 'corrected'
        cq.atomic(p, item)
        raise ValueError('old invalid')
    monkeypatch.setattr(cq, 'validate_job', changed)
    q.run_once()
    assert json.loads(p.read_text())['title'] == 'corrected'
    assert not list((q.root / 'failed').glob('*.json'))


def test_other_bad_id_does_not_fail_only_job(env):
    q, _, _, add = env
    add('prod')
    add('prod-bad-test')
    p = q.root / 'pending/prod-bad-test.json'
    item = json.loads(p.read_text())
    item['priority'] = 'bad'
    p.write_text(json.dumps(item))
    q.job_runner = lambda args: 0
    assert q.run_once(only='prod') == 0
    assert (q.root / 'done/prod.json').exists()


def test_move_rejects_json_type_changed_since_validation(env):
    q, _, _, add = env
    add('one')
    p = q.root / 'pending/one.json'
    item = json.loads(p.read_text())
    item['args']['timeout'] = 120.0
    before = json.dumps(item, sort_keys=True)
    item['args']['timeout'] = 120
    cq.atomic(p, item)
    assert not q.move(p, 'failed', item, expected=before)
    assert p.exists()


def test_quarantine_same_name_recovery_checks_hash(env):
    q, _, _, add = env
    add('bad')
    p = q.root / 'pending/bad.json'
    item = json.loads(p.read_text())
    item.update(priority='x', charges=[{'day': cq.today(), 'cu': 0.1}])
    cq.atomic(p, item)
    cq.atomic(q.root / 'failed/bad.json', {'id': 'bad', 'quarantined': True, 'original_id': 'bad', 'quarantine_hash': 'old', 'charges': [{'day': cq.today(), 'cu': 2.5}]})
    q.quarantine()
    assert len(q.items('failed')) == 2
    assert q.total() == 2.6


def test_pending_items_use_the_validated_read(env, monkeypatch):
    q, _, _, add = env
    add('one')
    original = Path.read_text
    reads = []
    def changing(path, *args, **kwargs):
        if path.name == 'one.json' and path.parent.name == 'pending':
            reads.append(1)
            if len(reads) > 1:
                return '{"id":"one"}'
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', changing)
    items = q.items('pending')
    assert len(reads) == 1 and items[0][1]['priority'] == 0


def test_tick_first_run_notifies_new_collision_not_old(env):
    q, _, _, add = env
    add('bad')
    p = q.root / 'pending/bad.json'
    item = json.loads(p.read_text())
    cq.atomic(q.root / 'failed/bad.json', {**item, 'title': 'old failure'})
    item.update(priority='bad', title='new broken')
    cq.atomic(p, item)
    rc, sent, _ = _tick(q)
    assert rc == 1 and any('new broken' in msg for msg in sent)
    assert all('old failure' not in msg for msg in sent)


def test_move_records_terminal_time(env):
    q, _, _, add = env
    add('one')
    p = q.root / 'pending/one.json'
    item = json.loads(p.read_text())
    before = time.time()
    assert q.move(p, 'done', item)
    assert before <= json.loads((q.root / 'done/one.json').read_text())['finished_at'] <= time.time()


def test_pending_items_skip_unparseable_json(env):
    q, _, _, add = env
    add('good')
    (q.root / 'pending/bad.json').write_text('{')
    assert [item['id'] for _, item in q.items('pending')] == ['good']


def test_idle_usage_transient_failure_retries_and_starts(env, monkeypatch):
    q, _, _, add = env
    add('one')
    real, calls = q.usage, []
    def usage():
        calls.append(1)
        return None if len(calls) == 1 else real()
    monkeypatch.setattr(q, 'usage', usage)
    q.job_runner = lambda args: 0
    assert q.run_once() == 0
    assert len(calls) >= 2 and len(q.items('done')) == 1


def test_exhausted_usage_retries_cannot_report_ok_after_recovery(env, monkeypatch):
    q, _, _, add = env
    add('one')
    real, calls = q.usage, []
    def usage():
        calls.append(1)
        return None if len(calls) <= 3 else real()
    monkeypatch.setattr(q, 'usage', usage)
    rc, _, doc = _tick(q)
    assert rc == 1 and doc['state'] == 'failed' and '用量' in doc['problem']
    assert len(calls) <= 4 and len(q.items('pending')) == 1


def test_formal_job_waits_after_usage_temporarily_unavailable(monkeypatch):
    class Queue:
        usage_unavailable = False
        calls = 0
        def run_once(self, *args, **kwargs):
            self.calls += 1
            self.usage_unavailable = self.calls == 1
            return 1 if self.calls == 1 else 0
        def items(self, state):
            return [(None, {'id': 'prod'})] if self.calls == 1 else []
    q = Queue()
    assert cq.run_job(q, 'prod', 600, sleep=lambda _: None) == 0
    assert q.calls == 2


def test_formal_deadline_includes_usage_retry(env, monkeypatch):
    q, fake, _, add = env
    add('deadline')
    clock = [0.0]
    monkeypatch.setattr(cq.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(cq.time, 'sleep', lambda n: clock.__setitem__(0, clock[0] + n))
    real = q.usage
    def usage():
        clock[0] += 15
        return None if clock[0] < 30 else real()
    monkeypatch.setattr(q, 'usage', usage)
    q.job_runner = lambda args: pytest.fail('started after deadline')
    cq.run_job(q, 'deadline', 25, sleep=lambda _: None)
    assert q.items('pending') and not q.items('running')


def test_usage_delay_rechecks_reserved_capacity(env, monkeypatch):
    q, fake, _, add = env
    add('one')
    fake.names.add('external')
    moment = [datetime(2026, 6, 1, 19, 54, 40, tzinfo=ZoneInfo('Australia/Sydney'))]
    q.clock = lambda: moment[0]
    real = q.usage
    def usage():
        moment[0] = moment[0].replace(minute=55, second=11)
        return real()
    monkeypatch.setattr(q, 'usage', usage)
    q.job_runner = lambda args: pytest.fail('started in reserved period')
    q.run_once()
    assert q.items('pending')


def test_deadline_checked_after_acquiring_move_lock(env, monkeypatch):
    q, _, _, add = env
    add('one')
    clock = [0.0]
    monkeypatch.setattr(cq.time, 'monotonic', lambda: clock[0])
    from contextlib import contextmanager
    original = q.add_lock
    @contextmanager
    def lock():
        with original():
            clock[0] = 34.0
            yield
    # Delay only the running transition, not quarantine.
    orig_move = q.move
    def move(path, state, item, **kwargs):
        if state == 'running':
            monkeypatch.setattr(q, 'add_lock', lock)
        return orig_move(path, state, item, **kwargs)
    monkeypatch.setattr(q, 'move', move)
    q.job_runner = lambda args: pytest.fail('started after deadline')
    q.run_once(deadline=33.0)
    assert q.items('pending')


def test_offline_stages_leave_queue_and_notifications_recoverable(env, tmp_path, monkeypatch):
    import weekly_scorecard as ws
    sys.path.insert(0, str(Path(cq.__file__).parents[1] / 'skills/shared_wong_choi'))
    import dimension_daily as dimension
    q, _, _, add = env
    add('one')
    control = tmp_path / 'control'
    cfg = tmp_path / 'round.json'
    cfg.write_text('{}')
    online = [False]
    monkeypatch.setattr(dimension.colab_queue, 'Queue', lambda: q)
    monkeypatch.setattr(dimension.colab_queue, 'notify', lambda text: online[0])
    monkeypatch.setattr(dimension, 'step', lambda *args: 'ok' if online[0] else (_ for _ in ()).throw(RuntimeError('dimension offline')))
    original_card = ws.domain_card
    monkeypatch.setattr(ws, 'domain_card', lambda *args: original_card(*args) if online[0] else (_ for _ in ()).throw(RuntimeError('card offline')))
    monkeypatch.setattr(ws, 'backup', lambda now: ([], False))
    now = datetime(2026, 12, 21, 11, tzinfo=ZoneInfo('Australia/Sydney'))
    real_usage = q.usage
    monkeypatch.setattr(q, 'usage', lambda: real_usage() if online[0] else None)
    monkeypatch.setattr(cq.time, 'sleep', lambda _: None)
    q.job_runner = lambda args: 0
    assert dimension.one(cfg, control) == 1
    with pytest.raises(RuntimeError):
        ws.step(control, lambda _: 'pending', lambda _: 'pending', now)
    assert cq.tick(q, send=lambda _: False) == 1
    assert q.items('pending')
    online[0] = True
    alerts, cards, queue_messages = [], [], []
    monkeypatch.setattr(dimension.colab_queue, 'notify', lambda text: alerts.append(text) or True)
    assert dimension.one(cfg, control) == 0
    ws.step(control, lambda text: cards.append(text) or 'sent', lambda text: alerts.append(text) or 'sent', now)
    assert cq.tick(q, send=lambda text: queue_messages.append(text) or True) == 0
    assert q.items('done') and not q.items('pending')
    assert len(cards) == 1 and len(alerts) == 2 and queue_messages


# ── Colab 斷網恢復：正式單基準、研究單三類（經正式 colab_job 執行路徑）──

FORMAL_BASELINE = {
    'lost': ({'error': LOST, 'error_stage': 'exec', 'owned': True}, 'pending'),
    'reset': ({'error': 'exec 失敗：ConnectionResetError: [Errno 54] Connection reset by peer', 'error_stage': 'exec', 'owned': True}, 'failed'),
    'error': ({'error': 'exec 失敗：ValueError: bad data', 'error_stage': 'exec', 'owned': True}, 'failed'),
    'ok-stop-unverified': ({'execution_ok': True, 'owned': True}, 'failed'),
    '503': ({'error': 'exec 失敗：HTTP 503', 'error_stage': 'exec', 'owned': True}, 'failed'),
}


@pytest.mark.parametrize('category', cq.PRERACE_CATEGORIES)
@pytest.mark.parametrize('case', list(FORMAL_BASELINE))
def test_formal_jobs_keep_baseline_outcomes(env, monkeypatch, category, case):
    """正式 TabICL 單行原有分支：五個基準情境結果固定；混入研究單 outcome 都唔准改判法。"""
    q, fake, script, _ = env
    q.add({'script': str(script)}, 'prod', 0, 1, 1, 'prod')
    path, item = q.items('pending')[0]
    item['args']['job_category'] = category
    cq.atomic(path, item)
    monkeypatch.setattr(cq, 'validate_job', lambda args, title, priority, est, attempts, clock=None, **kwargs: (args, est))
    record, expected = FORMAL_BASELINE[case]
    fake.stop_works = case != 'ok-stop-unverified'

    def run(args):
        fake.names.add(args.session_name)
        args.result_record = {**record, 'outcome': 'ok'}
        return 0 if record.get('execution_ok') else 1
    q.job_runner = run
    q.run_once()
    assert [j['id'] for _, j in q.items(expected)] == ['prod'] and not q.items('running')


def hang(text):
    """真 subprocess.TimeoutExpired：子程序印完嘢就卡死（POSIX 下已收到嘅輸出係 bytes）。"""
    return subprocess.run([sys.executable, '-c', f'import time; print({text!r}, flush=True); time.sleep(30)'],
                          capture_output=True, text=True, timeout=3)


def nonce_of(cmd):
    return re.search(r'WC_DONE ([0-9a-f]{32})', Path(cmd[cmd.index('-f') + 1]).read_text()).group(1)


def real_queue(tmp_path, monkeypatch, steps, outputs=('/content/out.json',), balance=None):
    """隊列經正式 colab_job.run_job 執行；steps 按 colab 子指令覆寫回應，其餘照 Fake。"""
    fake = Fake()
    monkeypatch.setattr(cq, 'process_start', lambda pid: 'test')
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(cq.colab_job.delegate, 'read_colab_usage',
                        lambda runner=None: None if balance is None else {'balance': balance, 'active': 0})

    def runner(cmd, **kwargs):
        if cmd[1] in steps:
            return steps[cmd[1]](cmd)
        if cmd[1] == 'download':
            Path(cmd[-1]).write_text('{"ok": 1}')
        return fake(cmd, **kwargs)
    script = tmp_path / 'run.py'
    script.write_text('pass')
    q = cq.Queue(tmp_path / 'queue', runner, lambda args: cq.colab_job.run_job(args, runner))
    q.add({'script': str(script), 'output': list(outputs)}, 'x', 0, 1, 2, 'x')
    return q, fake


def assert_outcome(q, expected):
    (_, job), = q.items('done' if expected == 'ok' else 'pending')
    if expected == 'research':
        assert job['attempts'] == 1 and 'disconnect_retries' not in job
    if expected == 'infra':
        assert job['attempts'] == 0 and job['disconnect_retries'] == 1 and job['next_try_at'] > time.time()
    ledger = (q.root.parent / 'colab_jobs.jsonl').read_text().splitlines()
    assert json.loads(ledger[-1])['outcome'] == expected


EXEC_CASES = {
    'marker-ok': (lambda c: marked(c), 'ok'),
    'marker-ok-cli-error': (lambda c: marked(c, 0, rc=1), 'ok'),                 # 只信標記，唔睇退出碼
    'script-error': (lambda c: marked(c, 3), 'research'),
    'no-marker': (lambda c: SimpleNamespace(returncode=1, stdout='Traceback\nValueError: bad data', stderr=''), 'infra'),
    'other-nonce': (lambda c: marked(c, 0, nonce='0' * 32), 'infra'),            # 矛盾：唔係今次嘅標記唔算
    'timeout-after-marker': (lambda c: hang(f'WC_DONE {nonce_of(c)} 0'), 'ok'),
    'timeout-script-error': (lambda c: hang(f'WC_DONE {nonce_of(c)} 2'), 'research'),
    'timeout-no-marker': (lambda c: hang('still running'), 'infra'),
}


@pytest.mark.parametrize('case', list(EXEC_CASES))
def test_research_exec_outcome_through_real_job_path(tmp_path, monkeypatch, case):
    step, expected = EXEC_CASES[case]
    q, _ = real_queue(tmp_path, monkeypatch, {'exec': step})
    q.run_once()
    assert_outcome(q, expected)


@pytest.mark.parametrize('steps,balance,expected', [
    ({'exec': marked, 'stop': lambda c: SimpleNamespace(returncode=1, stdout='', stderr='')}, None, 'infra'),   # 停機失敗
    ({'new': lambda c: SimpleNamespace(returncode=1, stdout='', stderr='socket closed')}, 100, 'infra'),
    ({'new': lambda c: SimpleNamespace(returncode=1, stdout='', stderr='socket closed')}, None, 'research'),    # 讀唔到用量（未登入）
    ({'new': lambda c: SimpleNamespace(returncode=1, stdout='', stderr='socket closed')}, 0, 'research'),       # 冇點數
])
def test_research_stage_failures_through_real_job_path(tmp_path, monkeypatch, steps, balance, expected):
    q, _ = real_queue(tmp_path, monkeypatch, steps, balance=balance)
    q.run_once()
    assert_outcome(q, expected)


@pytest.mark.parametrize('how', ['timeout', 'cli-error'])
def test_truncated_download_is_infra_and_rerun_succeeds(tmp_path, monkeypatch, how):
    tries = []

    def download(cmd):
        tries.append(cmd)
        if len(tries) > 1:
            Path(cmd[-1]).write_text('{"ok": 1}')
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        Path(cmd[-1]).write_bytes(b'{"o')                       # 斷網：只落咗半個檔
        return hang('') if how == 'timeout' else SimpleNamespace(returncode=1, stdout='', stderr='interrupted')
    q, _ = real_queue(tmp_path, monkeypatch, {'exec': marked, 'download': download})
    q.run_once()
    assert_outcome(q, 'infra')
    q.run_once()                                                 # 時間邊界：退避未到唔准重跑
    assert len(tries) == 1
    path, job = q.items('pending')[0]
    cq.atomic(path, {**job, 'next_try_at': 0})
    assert q.run_once() == 0
    (_, job), = q.items('done')
    good = q.root / 'results/x/attempt-2/out.json'
    assert (job['attempts'], job['disconnect_retries']) == (1, 1)
    assert [o['sha256'] for o in job['outputs']] == [cq.colab_job.inspect_file(good)['sha256']]
    assert (q.root / 'results/x/attempt-1/out.json').read_bytes() == b'{"o'


def test_uncaught_error_is_never_saved_as_success(tmp_path, monkeypatch):
    """exec 拋未預計例外：照停機，提早交出嘅結果唔准寫成功（以前會入 done）。"""
    def boom(cmd):
        raise TypeError('unexpected reply')
    q, fake = real_queue(tmp_path, monkeypatch, {'exec': boom}, outputs=())
    q.run_once()
    assert not q.items('done')
    (_, job), = q.items('pending')
    assert job['attempts'] == 1 and 'disconnect_retries' not in job
    assert any(c[1] == 'stop' for c in fake.calls)


def test_guard_error_with_unverified_stop_still_uses_attempt(env, monkeypatch):
    """未開工已拋錯（冇分類、有退出碼）＋停機未核實：recover 核實後同 run_once 一樣照計次數，唔准當基建錯豁免。"""
    q, fake, _, add = env
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    add('one')
    q.job_runner = lambda args: 2
    fake.fail_list = True
    assert q.run_once() == 3 and q.items('running')
    fake.fail_list = False
    assert q.recover(unblock=True) == 0
    (_, job), = q.items('pending')
    assert job['attempts'] == 1 and 'disconnect_retries' not in job


def test_recover_legacy_disconnect_at_attempt_limit(env, monkeypatch):
    q, fake, _, add = env
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    add('one')
    fake.fail_list = True
    q.job_runner = lose()
    assert q.run_once() == 3
    path, job = q.items('running')[0]
    job.update(attempts=job['max_attempts'], disconnected=True)
    job.pop('outcome', None)
    cq.atomic(path, job)
    fake.fail_list = False
    assert q.recover(unblock=True) == 0
    assert q.items('pending')[0][1]['disconnect_retries'] == 1


def test_capacity_crash_before_shutdown_verification(env, monkeypatch):
    q, _, _, add = env
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    add('one')
    path, job = q.items('pending')[0]
    job.update(capacity_retries=19, attempts=job['max_attempts'] - 1)
    cq.atomic(path, job)
    def run(args):
        args.result_record = {'error': 'allocation refused', 'error_stage': 'new', 'outcome': 'infra'}
        return 1
    q.job_runner = run
    verify = q.verify
    monkeypatch.setattr(q, 'verify', lambda *a, **kw: (_ for _ in ()).throw(RuntimeError('crash')))
    with pytest.raises(RuntimeError, match='crash'):
        q.run_once()
    monkeypatch.setattr(q, 'verify', verify)
    monkeypatch.setattr(cq, 'process_start', lambda pid: 'worker-gone')
    assert q.recover() == 0
    job = q.items('failed')[0][1]
    assert job['capacity_retries'] == 20 and not job.get('disconnect_retries')
    assert q.recover() == 0



def test_capacity_recovery_with_ledger_at_limit(env, monkeypatch):
    q, fake, _, add = env
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    add('one')
    path, job = q.items('pending')[0]
    job.update(capacity_retries=19, disconnect_retries=1, attempts=job['max_attempts'] - 1)
    cq.atomic(path, job)
    def run(args):
        args.result_record = {'error': 'allocation refused', 'error_stage': 'new', 'outcome': 'infra'}
        with (q.root / 'colab_jobs.jsonl').open('a') as stream:
            stream.write(json.dumps({**args.result_record, 'session_name': args.session_name, 'owned': True}) + '\n')
        return 1
    q.job_runner = run
    fake.fail_list = True
    assert q.run_once() == 3
    fake.fail_list = False
    assert q.recover(unblock=True) == 0
    assert q.items('failed')[0][1]['capacity_retries'] == 20
    assert not q.items('pending')
    assert q.recover() == 0

def test_capacity_recovery_when_interrupted_before_first_save(env, monkeypatch):
    """worker 已寫 outcome=infra，主程序未退次數就中斷：recover 要同正常路徑一樣當容量處理，且只退一次。"""
    q, fake, _, add = env
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    add('one')
    path, job = q.items('pending')[0]
    job.update(attempts=job['max_attempts'] - 1, disconnect_retries=1)
    cq.atomic(path, job)
    def run(args):
        args.result_record = {'error': 'HTTP 503', 'error_stage': 'new', 'outcome': 'infra',
                              'session_name': args.session_name, 'owned': True}
        with (q.root / 'colab_jobs.jsonl').open('a') as stream:
            stream.write(json.dumps(args.result_record) + '\n')
        return 1
    q.job_runner = run
    fake.fail_list = True
    assert q.run_once() == 3
    path, job = q.items('running')[0]
    job.update(attempts=job['max_attempts'], capacity_retries=0)     # 還原成「退次數前」嘅狀態
    job.pop('outcome', None)
    cq.atomic(path, job)
    fake.fail_list = False
    assert q.recover(unblock=True) == 0
    job = q.items('pending')[0][1]
    assert job['attempts'] == job['max_attempts'] - 1 and job['capacity_retries'] == 1


def test_recover_legacy_recorded_exec_failure_at_attempt_limit(env, monkeypatch):
    q, _, _, add = env
    add('one')
    path, job = q.items('pending')[0]
    job.update(pid=123, process_start='old', started=time.time(), session_name='wcq-legacy-12345678',
               attempts=job['max_attempts'], session_reserved=True)
    q.move(path, 'running', job)
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    (q.root / 'colab_jobs.jsonl').write_text(json.dumps({'session_name': job['session_name'], 'owned': True,
        'error_stage': 'exec', 'execution_ok': False, 'error': 'script error'}) + '\n')
    assert q.recover() == 0
    assert not q.items('pending')
    assert not q.items('failed')[0][1].get('disconnect_retries')
    assert q.recover() == 0


def test_research_failure_survives_interruption_during_stop(tmp_path, monkeypatch):
    def stop(cmd):
        raise KeyboardInterrupt()
    q, _ = real_queue(tmp_path, monkeypatch, {'exec': lambda c: marked(c, 1), 'stop': stop}, outputs=(), balance=100)
    path, item = q.items('pending')[0]
    item['max_attempts'] = 1
    cq.atomic(path, item)
    with pytest.raises(KeyboardInterrupt):
        q.run_once()
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    assert q.recover() == 0
    (_, item), = q.items('failed')
    assert item['outcome'] == 'research' and not item.get('disconnect_retries')


def test_research_infra_forgiveness_lifetime_limit():
    job = {'attempts': 1, 'max_attempts': 1, 'capacity_retries': 0}
    assert cq.research_target(job, False, True, False)[0] == 'pending'
    job['attempts'] += 1
    assert cq.research_target(job, False, True, False)[0] == 'failed'


def test_recovery_prefers_latest_ledger_outcome(env, monkeypatch):
    q, _, _, add = env
    add('one')
    path, job = q.items('pending')[0]
    job.update(pid=123, process_start='old', started=time.time(), session_name='wcq-one-12345678',
               attempts=job['max_attempts'], session_reserved=True, outcome='ok', outputs=[])
    q.move(path, 'running', job)
    monkeypatch.setattr(cq, 'process_start', lambda pid: None)
    monkeypatch.setattr(cq.codex_delegate, 'control_root', lambda: q.root)
    (q.root / 'colab_jobs.jsonl').write_text(json.dumps({'session_name': job['session_name'], 'owned': True,
        'outcome': 'infra', 'execution_ok': True, 'error': '停機失敗', 'outputs': []}) + '\n')
    assert q.recover() == 0
    assert q.items('pending') and not q.items('done')
    item = q.items('pending')[0][1]
    assert item['outcome'] == 'infra' and item['error'] == '停機失敗'


def test_upload_error_redacted_before_record(tmp_path, monkeypatch):
    def fail(cmd):
        return SimpleNamespace(returncode=1, stdout='', stderr='upload --colab-runtime-proxy-token=' + 'supersecret123' * 60 + ' failed')
    q, _ = real_queue(tmp_path, monkeypatch, {'upload': fail}, outputs=(), balance=100)
    q.run_once()
    assert 'supersecret123' not in (tmp_path / 'colab_jobs.jsonl').read_text()
    assert 'supersecret123' not in json.dumps([item for _, item in q.items('pending')])


def test_queue_error_persistence_redacts(tmp_path):
    path = tmp_path / 'job.json'
    secret = 'synthetic_password_123'
    cq.atomic(path, {'error': 'token=' + secret, 'title': 'ordinary'})
    assert secret not in path.read_text()
    assert json.loads(path.read_text())['title'] == 'ordinary'


def test_output_declaration_detects_provable_extra(env):
    q, _, script, _ = env
    script.write_text("open('/content/result.json', 'w').write('{}')\n")
    with pytest.raises(ValueError, match='output'):
        q.add({'script': str(script), 'output': ['/content/result.json', '/content/extra.json']}, 'test', 0, 1, 2)


def test_output_check_normal_unknown_and_repeat(env, capsys):
    q, _, script, _ = env
    script.write_text("open('/content/result.json', 'w').write('{}')\n")
    for ident in ('first', 'second'):
        q.add({'script': str(script), 'output': ['/content/result.json']}, 'test', 0, 1, 2, ident)
    script.write_text("name = '/content/result.json'\nopen(name, 'w').write('{}')\n")
    q.add({'script': str(script), 'output': ['/content/result.json', '/content/extra.json']}, 'test', 0, 1, 2, 'unknown')
    assert '未能靜態核實' in capsys.readouterr().err


def test_queue_error_redacts_cookie_and_proxy(tmp_path):
    path = tmp_path / 'job.json'
    secret = 'synthetic_password_123'
    cq.atomic(path, {'error': 'Cookie: session=' + secret + '\nproxy=http://user:' + secret + '@host:80'})
    assert secret not in path.read_text()


TENNIS_PHASE2 = ('z_switch_diff z_switch_surface_streak z_switch_n30_surface z_fatigue_days_gap z_fatigue_m30 z_fatigue_svg30 '
                 'z_fatigue_deciding30 z_extra_df_rate z_extra_hold_rate z_extra_break_rate z_extra_bp_conv z_extra_deciding '
                 'z_extra_comeback z_extra_rank_pts').split()


def test_tennis_phase2_columns_registered_exactly(env, tmp_path):
    """D25（Kelvin 2026-12-29）：只加呢 14 欄，唔係開放成個組。"""
    source = _domain_csv(tmp_path, 'tennis', header=','.join(TENNIS_PHASE2), cell=','.join('1' * 14))
    assert _add(env, source, 'tennis')['domain'] == 'tennis'


@pytest.mark.parametrize('header', ['z_switch_other', 'z_fatigue_minutes', 'z_extra_rank', 'z_extra_odds', 'z_extra_market', 'z_switch_diff_sp', 'z_extra_note'])
def test_tennis_phase2_rejects_unlisted_columns(env, tmp_path, header):
    with pytest.raises(ValueError):
        _add(env, _domain_csv(tmp_path, 'tennis', header=header, cell='1'), 'tennis')


def test_cloud_arguments_before_input(env, tmp_path, capsys):
    q, _, script, add = env
    marker = tmp_path / 'must-not-write'
    script.write_text("import argparse\nfrom pathlib import Path\n"
                      "def main():\n    parser = argparse.ArgumentParser()\n"
                      "    parser.parse_args()\n    Path(%r).write_text('ran')\n"
                      "if __name__ == '__main__':\n    main()\n" % str(marker))
    with pytest.raises(ValueError, match='-f'):
        add('bad')
    script.write_text(script.read_text().replace('parse_args()', 'parse_known_args()'))
    add('good')
    assert not marker.exists() and len(q.items('pending')) == 1


def test_admission_explains_reserved_boundary(env, capsys):
    q, _, script, _ = env
    zone = ZoneInfo('Australia/Sydney')
    for minute, timeout, expected in [(0, 3299, False), (0, 3300, True), (1, 3300, True)]:
        q.clock = lambda: datetime(2026, 6, 1, 20, minute, tzinfo=zone)
        q.add({'script': str(script), 'timeout': timeout}, 'clock', 0, 1, 2)
        assert ('保留' in capsys.readouterr().err) == expected


def test_second_dispatcher_counts_a_live_claim(env):
    q, fake, _, add = env
    add('old')
    started, release = threading.Event(), threading.Event()
    q.job_runner = lambda args: (started.set(), release.wait(10), 0)[-1]
    thread = threading.Thread(target=q.run_once, kwargs={'limit': 1})
    thread.start()
    try:
        assert started.wait(4)
        add('new')
        other = cq.Queue(q.root, fake, job_runner=lambda args: 0, clock=q.clock)
        assert other.recover(unblock=True) == 0
        assert other.run_once(limit=1) == 0
        assert [j['id'] for _, j in other.items('done')] == ['new']
        assert [j['id'] for _, j in other.items('running')] == ['old']
    finally:
        release.set()
        thread.join(5)


def test_account_capacity_across_formal_and_research_roots(env, monkeypatch, tmp_path):
    q, fake, script, add = env
    control = tmp_path / 'account'
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(control))
    formal = cq.Queue(control / 'au_model_blend/queue', fake, clock=q.clock)
    formal.add({'script': str(script)}, 'formal', 100, 1, 2, 'formal')
    add('a')
    add('b')
    entered, release = threading.Event(), threading.Event()
    formal.job_runner = lambda args: (entered.set(), release.wait(8), 0)[-1]
    t = threading.Thread(target=formal.run_once, kwargs={'only': 'formal'})
    t.start()
    try:
        assert entered.wait(3)
        observed = []
        def guarded(args):
            observed.append(len(q.items('running')) + len(formal.items('running')))
            time.sleep(.15)
            return 0
        q.job_runner = guarded
        assert q.run_once() == 0 and len(q.items('done')) == 2
        assert max(observed) == cq.MACHINE_CAP
    finally:
        release.set()
        t.join(4)


@pytest.fixture
def cloud_processes(tmp_path, monkeypatch):
    """Actual detached Python workers, filesystem-only Colab CLI. No service credentials."""
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    control = tmp_path / 'control'
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(control))
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', '1')       # worker 子程序自己判結果：notify 喺 sender 之前就截
    monkeypatch.setenv('PATH', str(bindir) + ':/usr/bin:/bin')
    # The managed macOS sandbox disallows ps. Simulate its PID/start contract.
    (bindir / 'ps').write_text(
        '#!' + sys.executable + '\nimport os, sys\npid = int(sys.argv[2])\n'
        'try: os.kill(pid, 0)\nexcept ProcessLookupError: sys.exit(1)\nprint("fixture-start", pid)\n')
    (bindir / 'colab').write_text('#!' + sys.executable + '\n' + r"""
import os, re, sys, time
from pathlib import Path
root = Path(os.environ['WONGCHOI_CONTROL_STATE_ROOT'])
cmd = sys.argv[1]
sessions = list(root.glob('wcq-*'))
if cmd == 'usage':
    print(f'Current balance: 100 compute units\nActive assignments: {len(sessions)}')
elif cmd == 'sessions':
    print('\n'.join(f'[{p.name}] endpoint | Hardware: CPU' for p in sessions)
          or '[colab] No active sessions found on server.')
else:
    session = root / sys.argv[sys.argv.index('-s') + 1]
    if cmd == 'new':
        session.touch(exist_ok=False)
    elif cmd == 'exec':
        (root / ('entered-' + session.name)).touch()
        limit = time.monotonic() + 20
        while session.name.startswith('wcq-long-') and not (root / 'release').exists():
            if time.monotonic() > limit or not session.exists(): sys.exit(1)
            time.sleep(.03)
        wrapper = Path(sys.argv[sys.argv.index('-f') + 1]).read_text()
        print(re.search(r'WC_DONE [0-9a-f]{32}', wrapper).group(), '0')
    elif cmd == 'download':
        Path(sys.argv[-1]).write_text('result')
    elif cmd == 'stop':
        session.unlink(missing_ok=True)
    elif cmd != 'upload':
        sys.exit(2)
""")
    for path in bindir.iterdir():
        path.chmod(0o700)
    q = cq.Queue(control / 'colab_queue', clock=lambda: datetime(2026, 6, 1, 12, tzinfo=ZoneInfo('Australia/Sydney')))
    script = tmp_path / 'cloud.py'
    script.write_text("open('/content/result.json', 'w').write('result')")
    def add(ident):
        q.add(dict(script=str(script), output=['/content/result.json']), ident, 0, 1, 2, ident)
    yield q, control, add
    (control / 'release').touch()


def until(predicate, seconds=10):
    end = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < end, 'timed out waiting for fake Colab'
        time.sleep(.04)


@pytest.mark.parametrize('renewal', ['version', 'time'])
def test_detached_rollover_and_two_ticks(cloud_processes, monkeypatch, renewal):
    q, control, add = cloud_processes
    version = ['old']
    monkeypatch.setattr(cq, 'code_version', lambda: version[0])
    if renewal == 'time':
        monkeypatch.setattr(cq, 'TICK_SECONDS', 3)
    add('long')
    reports = []
    old = threading.Thread(target=lambda: reports.append(cq.tick(q, lambda _: True, detached=True)))
    old.start()
    try:
        until(lambda: any(control.glob('entered-wcq-long-*')))
        old_pid = q.items('running')[0][1]['pid']
        assert old_pid != os.getpid()
        assert cq.tick(q, lambda _: True, detached=True) == 0  # racing tick cannot take same job
        if renewal == 'version':
            version[0] = 'new'
        old.join(7)
        assert not old.is_alive() and reports == [0] and q.renew
        assert q.recover(unblock=True) == 0
        add('short')
        assert cq.tick(q, lambda _: True, detached=True) == 0
        assert [(j['id'], j['pid']) for _, j in q.items('running')] == [('long', old_pid)]
        assert [j['id'] for _, j in q.items('done')] == ['short']
    finally:
        (control / 'release').touch()
        old.join(8)
    until(lambda: len(q.items('done')) == 2)
    for _, job in q.items('done'):
        assert job['attempt_serial'] == 1 and job['shutdown'] == 'stopped' and q.outputs_ok(job, job)
    assert len(list(control.glob('entered-*'))) == 2


def test_detached_worker_death_recovers_owned_attempt(cloud_processes):
    import signal
    q, control, add = cloud_processes
    add('long')
    rc = []
    thread = threading.Thread(target=lambda: rc.append(cq.tick(q, lambda _: True, detached=True)))
    thread.start()
    try:
        until(lambda: any(control.glob('entered-wcq-long-*')))
        job = q.items('running')[0][1]
        assert job['ownership']['session_name'] == job['session_name']
        os.killpg(job['pid'], signal.SIGKILL)  # group contains only the fake worker and fake CLI
        thread.join(8)
        assert not thread.is_alive() and rc[0] != 0
        assert q.recover(unblock=True) == 0 and q.recover(unblock=True) == 0
        (_, retry), = q.items('pending')
        assert retry['attempt_serial'] == 1 and len(retry['charges']) == 1
        assert not (control / job['session_name']).exists()
    finally:
        (control / 'release').touch()
        thread.join(8)


def test_multiple_literal_output_names(env, capsys):
    q, _, script, _ = env
    script.write_text("from pathlib import Path\nPath('/content/result.csv').write_text('a')\n"
                      "open('/content/model.bin','wb').write(b'x')\n")
    names = ['/content/result.csv', '/content/model.bin']
    q.add({'script': str(script), 'output': names}, 'both', 0, 1, 2)
    with pytest.raises(ValueError, match='model.json'):
        q.add({'script': str(script), 'output': names + ['/content/model.json']}, 'extra', 0, 1, 2)
    script.write_text("from pathlib import Path\nPath('/content/' + 'a').write_text('x')\n")
    q.add({'script': str(script), 'output': ['/content/a']}, 'dynamic', 0, 1, 2)
    assert '/content/a' in capsys.readouterr().err


def test_recover_never_stops_live_owner_with_conflicting_block(env):
    q, fake, _, add = env
    add('live')
    path, job = q.items('pending')[0]
    job.update(pid=os.getpid(), process_start='test-start', session_name='wcq-live-test', session_reserved=True)
    q.move(path, 'running', job)
    fake.names.add(job['session_name'])
    q.block('unverified', job['session_name'], owned=True)
    assert q.recover(unblock=True) == 3
    assert fake.names == {job['session_name']}
    assert not any(c[1] == 'stop' for c in fake.calls)


def test_probe_stops_at_data_access_and_detects_argv_failure(env, tmp_path):
    q, fake, script, add = env
    missing = tmp_path / 'missing.csv'
    prefix = "import sys\nif sys.argv[1] == '-f':\n    raise RuntimeError('unexpected kernel flag')\n"
    script.write_text(prefix + f"open({str(missing)!r}).read()\n")
    with pytest.raises(ValueError, match='unexpected kernel flag'):
        add('bad')
    script.write_text(f"open({str(missing)!r}).read()\n" + prefix)
    add('before-data')
    assert not fake.calls and [j['id'] for _, j in q.items('pending')] == ['before-data']


def test_probe_returns_from_taken_branch(env):
    q, _, script, add = env
    script.write_text("import argparse\nimport sys\ndef main():\n"
                      "    if sys.argv[1] == '-f':\n        return 0\n"
                      "    argparse.ArgumentParser().parse_args()\n"
                      "if __name__ == '__main__':\n    raise SystemExit(main())\n")
    add('normal')
    assert q.items('pending')


def test_concurrent_ticks_share_one_attempt_per_job(cloud_processes):
    q, control, add = cloud_processes
    for ident in ('a', 'b', 'c'):
        add(ident)
    other = cq.Queue(q.root, clock=q.clock)
    ready, codes = threading.Barrier(3), []
    def start(queue):
        ready.wait(4)
        codes.append(cq.tick(queue, lambda _: True, detached=True))
    threads = [threading.Thread(target=start, args=(queue,)) for queue in (q, other)]
    for thread in threads:
        thread.start()
    ready.wait(4)
    for thread in threads:
        thread.join(15)
    assert codes == [0, 0] and len(list(control.glob('entered-*'))) == 3
    assert len(q.items('done')) == 3 and all(j['attempt_serial'] == 1 for _, j in q.items('done'))


def test_dispatcher_killed_after_handoff(cloud_processes):
    q, control, add = cloud_processes
    add('long')
    program = ("import sys; from datetime import datetime; from zoneinfo import ZoneInfo; "
               "sys.path.insert(0, sys.argv[1]); import colab_queue as q; "
               "sys.exit(q.tick(q.Queue(sys.argv[2], clock=lambda: datetime(2026,6,1,12,"
               "tzinfo=ZoneInfo('Australia/Sydney'))), lambda _: True, detached=True))")
    parent = subprocess.Popen([sys.executable, '-c', program, str(Path(cq.__file__).parent), str(q.root)],
                              start_new_session=True)
    try:
        until(lambda: any(control.glob('entered-wcq-long-*')))
        parent.kill()
        parent.wait(timeout=5)
        assert q.recover(unblock=True) == 0 and q.items('running')
        add('short')
        assert cq.tick(q, lambda _: True, detached=True) == 0
        assert [j['id'] for _, j in q.items('done')] == ['short']
    finally:
        (control / 'release').touch()
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5)
    until(lambda: len(q.items('done')) == 2)
    assert len(list(control.glob('entered-*'))) == 2
    assert all(len(job['charges']) == job['attempt_serial'] == 1 for _, job in q.items('done'))


def test_worker_launch_failure_has_no_cloud_charge(env, monkeypatch):
    q, fake, _, add = env
    add('launch')
    def failed(job):
        raise OSError('no worker')
    monkeypatch.setattr(q, 'start_worker', failed)
    with pytest.raises(OSError, match='no worker'):
        q.run_once(detached=True)
    assert q.recover() == 0 and not q.items('pending')[0][1]['charges']
    assert not any(c[1] in ('new', 'stop') for c in fake.calls)


def test_cloud_only_setup_before_parser_reports_flag_compatibility(env, capsys):
    q, _, script, add = env
    script.write_text("import pandas as pd\nimport argparse\nGAP = pd.Timedelta(days=14)\n"
                      "def main(job):\n    p = argparse.ArgumentParser()\n"
                      "    p.add_argument('--days', type=int, default=job['days'])\n"
                      "    p.parse_known_args()\n"
                      "if __name__ == '__main__':\n    main({'days': 10})\n")
    add('compatible')
    assert '獨立預演接受 -f' in capsys.readouterr().err
    script.write_text(script.read_text().replace('parse_known_args()', 'parse_args()'))
    add('verify')
    assert '獨立預演拒絕 -f' in capsys.readouterr().err


def test_draining_worker_releases_dispatcher_output_pipe(cloud_processes):
    q, control, add = cloud_processes
    add('long')
    program = ("import sys; sys.path.insert(0, sys.argv[1]); import colab_queue as q; "
               "q.TICK_SECONDS = 3; sys.exit(q.tick(q.Queue(sys.argv[2]), lambda _: True, detached=True))")
    parent = subprocess.Popen([sys.executable, '-c', program, str(Path(cq.__file__).parent), str(q.root)],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        until(lambda: any(control.glob('entered-wcq-long-*')))
        parent.communicate(timeout=6)
        assert parent.returncode == 0 and q.items('running')
    finally:
        (control / 'release').touch()
        parent.communicate(timeout=8)
        until(lambda: bool(q.items('done')))


def test_formal_priority_and_existing_owner(env, monkeypatch):
    q, fake, _, add = env
    add('a-research')
    add('z-formal')
    path, formal = q.items('pending')[1]
    formal['args']['job_category'] = cq.colab_job.TABICL_CATEGORY
    cq.atomic(path, formal)
    validate = cq.validate_job
    def validate_fixture(args, title, priority, cost, attempts, **kwargs):
        if args['job_category'] == cq.colab_job.TABICL_CATEGORY:
            return args, cost  # frozen-script validation is covered by the prerace suite
        return validate(args, title, priority, cost, attempts, **kwargs)
    monkeypatch.setattr(cq, 'validate_job', validate_fixture)
    started, release = threading.Event(), threading.Event()
    order = []
    def run(args):
        order.append(args.title)
        if args.title == 'z-formal':
            started.set()
            assert release.wait(8)
        return 0
    q.job_runner = run
    t = threading.Thread(target=q.run_once, kwargs={'limit': 1})
    t.start()
    try:
        assert started.wait(4) and order == ['z-formal']
        other = cq.Queue(q.root, fake, job_runner=lambda _: pytest.fail('second owner'), clock=q.clock)
        def pause(_):
            release.set()
            t.join(4)
        assert cq.run_job(other, 'z-formal', 60, sleep=pause) == 0
        assert order == ['z-formal', 'a-research'] and len(q.items('done')) == 2
    finally:
        release.set()
        t.join(4)


def formal_job(q, add, monkeypatch, ident='formal'):
    add(ident)
    path, job = next((p, j) for p, j in q.items('pending') if j['id'] == ident)
    job['args']['job_category'] = cq.colab_job.TABICL_CATEGORY
    cq.atomic(path, job)
    validate = cq.validate_job
    def fixture(args, title, priority, cost, attempts, **kwargs):
        if args.get('job_category') == cq.colab_job.TABICL_CATEGORY:
            return args, cost  # frozen-script validation is covered by the prerace suite
        return validate(args, title, priority, cost, attempts, **kwargs)
    monkeypatch.setattr(cq, 'validate_job', fixture)
    q.job_runner = lambda args: 0


def research_root(tmp_path, fake, script, clock, session='wcq-long-live', ownership=True):
    """標準研究隊列：一張仍然生存嘅長單。"""
    research = cq.Queue(tmp_path / 'control' / 'colab_queue', fake, clock=clock)
    research.add({'script': str(script)}, 'long', 0, 1, 2, 'long')
    path, job = research.items('pending')[0]
    job.update(pid=os.getpid(), process_start='test-start', session_name=session, session_reserved=True,
               started=time.time(), attempts=1, attempt_serial=1)
    if ownership:
        job['ownership'] = {'session_name': session, 'time': time.time()}
    research.move(path, 'running', job)
    return research


@pytest.mark.parametrize('incident_alive, opened', [(False, True), (True, False)])
def test_research_incident_counts_only_when_cloud_lists_it(env, monkeypatch, tmp_path, incident_alive, opened):
    q, fake, script, add = env
    formal_job(q, add, monkeypatch)
    research = research_root(tmp_path, fake, script, q.clock)
    fake.names.add('wcq-long-live')
    research.block('unverified', 'wcq-done-gone', owned=True)   # 收尾核實逾時，雲端其實已停
    if incident_alive:
        fake.names.add('wcq-done-gone')
    assert q.run_once(1, only='formal') == 0
    assert bool(q.items('done')) == opened and bool(q.items('pending')) != opened


@pytest.mark.parametrize('owned, extra, opened', [(True, 0, True), (False, 1, False)])
def test_formal_job_survives_session_list_failure(env, monkeypatch, tmp_path, owned, extra, opened):
    q, fake, script, add = env
    formal_job(q, add, monkeypatch)
    research_root(tmp_path, fake, script, q.clock, ownership=owned)
    if owned:
        fake.names.add('wcq-long-live')
    fake.extra = extra
    failures = [None]                      # 只係開工前嗰次讀唔到
    monkeypatch.setattr(q, 'sessions', lambda: failures.pop() if failures else cq.Queue.sessions(q))
    assert q.run_once(1, only='formal') == 0
    assert not failures and bool(q.items('done')) == opened
    assert sum(c[1] == 'usage' for c in fake.calls) >= 1


def test_research_job_still_waits_when_session_list_fails(env, tmp_path):
    _, fake, script, _ = env
    research = research_root(tmp_path, fake, script, env[0].clock)
    fake.names.add('wcq-long-live')
    research.add({'script': str(script)}, 'next', 0, 1, 2, 'next')
    fake.fail_list = True
    assert research.run_once(1) == 0
    assert [j['id'] for _, j in research.items('pending')] == ['next']
    assert not any(c[1] == 'new' for c in fake.calls)


@pytest.mark.parametrize('broken, extra, opened', [('running/bad.json', 0, True), ('running/bad.json', 1, False),
                                                   ('blocked.json', 0, True)])
def test_unreadable_other_queue_counts_as_one_slot(env, monkeypatch, tmp_path, broken, extra, opened):
    q, fake, _, add = env
    formal_job(q, add, monkeypatch)
    bad = tmp_path / 'control' / 'colab_queue' / broken
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text('{broken')
    fake.extra = extra
    assert q.run_once(1, only='formal') == 0
    assert bool(q.items('done')) == opened


def test_unreadable_version_takes_no_job_without_error(env, monkeypatch):
    q, fake, _, add = env
    add('one')
    monkeypatch.setattr(cq, 'code_version', time.monotonic_ns)
    assert q.run_once() == 0 and not q.renew
    assert q.items('pending') and not fake.calls
    monkeypatch.setattr(cq, 'code_version', lambda: 'same')
    q.job_runner = lambda args: (setattr(args, 'result_record', {}), 0)[-1]
    assert q.run_once() == 0 and q.items('done')


def test_worker_dead_before_go_costs_nothing(env, monkeypatch):
    q, fake, _, add = env
    add('handoff')
    dead = []

    class Child:
        pid = 4194311
        returncode = 1

        def __init__(self, *args, **kwargs):
            self.stdin = self

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            dead.append(True)              # 未讀 go 就死

        def write(self, data):
            pass

        def poll(self):
            return 1

    real = q.start_worker
    def start(job):
        with monkeypatch.context() as m:
            m.setattr(cq.subprocess, 'Popen', Child)
            return real(job)
    monkeypatch.setattr(q, 'start_worker', start)
    monkeypatch.setattr(cq, 'process_start',
                        lambda pid: 'test-start' if pid == os.getpid() else (None if dead else 'child-start'))
    assert q.run_once(detached=True) == 3
    (_, row), = q.items('running')
    assert row['pid'] == Child.pid and row['session_reserved'] is False
    assert (q.root / 'workers' / 'handoff-attempt-1.log').is_file()
    assert not any(f.is_file() for f in (q.root / 'results' / 'handoff').rglob('*'))
    assert q.recover() == 0
    (_, retry), = q.items('pending')
    assert retry['charges'] == [] and retry['error'] == 'worker died before session reservation'
    assert not any(c[1] in ('new', 'stop') for c in fake.calls)


def test_worker_log_outside_results_keeps_judge_registration_open(cloud_processes, tmp_path):
    import colab_followup
    q, control, add = cloud_processes
    judge = tmp_path / 'judge.py'
    judge.write_text('print("判決：樣本分唔到")')
    add('long')
    thread = threading.Thread(target=cq.tick, args=(q, lambda _: True), kwargs={'detached': True})
    thread.start()
    try:
        until(lambda: any(control.glob('entered-wcq-long-*')))
        assert q.items('running')[0][1]['session_reserved'] is True     # 收到 go 先標
        assert (q.root / 'workers' / 'long-attempt-1.log').is_file()
        assert colab_followup.register(q.root, 'long', str(judge))['status'] == 'waiting'
    finally:
        (control / 'release').touch()
        thread.join(10)
    until(lambda: bool(q.items('done')))
    with pytest.raises(ValueError, match='事後揀尺'):      # 結果出咗照拒收，規則冇放寬
        colab_followup.register(q.root, 'long', str(judge))


def test_orphaned_worker_runs_followup(env, monkeypatch, tmp_path):
    import colab_followup
    calls = []
    monkeypatch.setattr(colab_followup, 'run', lambda root, send: calls.append(root))
    root = colab_followup.queue_root()
    assert not cq.followup_if_orphaned(root, os.getppid(), send=None) and not calls   # 派單程序仲喺度：佢自己判
    assert cq.followup_if_orphaned(root, -1, send=None) and calls == [root]
    assert not cq.followup_if_orphaned(tmp_path / 'private', -1, send=None) and calls == [root]
    monkeypatch.setattr(cq.os, 'getppid', lambda: 1)        # 開工時派單程序已經走咗：parent 已經係 launchd
    assert cq.followup_if_orphaned(root, 1, send=None) and calls == [root, root]


@pytest.mark.parametrize('route', ['finish', 'recover'])
@pytest.mark.parametrize('alive, opened', [(False, True), (True, False)])
def test_blocked_research_row_counts_as_incident_not_claim(env, monkeypatch, tmp_path, route, alive, opened):
    """研究單封住：running/<id>.json 同 blocked.json 同時存在。雲端已停就唔准霸正式評分機位。"""
    q, fake, script, add = env
    formal_job(q, add, monkeypatch)
    research = research_root(tmp_path, fake, script, q.clock, session='wcq-stuck')
    (_, job), = research.items('running')
    fake.fail_list = True                              # 收尾核實讀唔到雲端列表 → unverified
    if route == 'finish':
        assert research.finish_attempt(job, (0, '', 10, 'none', {'owned': True})) == 3
    else:
        job['process_start'] = 'ended'                 # worker 死咗，下一轉 recover 核實
        cq.atomic(research.root / 'running' / 'long.json', job)
        assert research.recover() == 3
    fake.fail_list = False
    assert research.items('running') and (research.root / 'blocked.json').exists()
    fake.names.add('external-live')
    if alive:
        fake.names.add('wcq-stuck')
    assert q.run_once(1, only='formal') == 0
    assert bool(q.items('done')) == opened


def test_capacity_registry_only_written_for_queues_under_control(env, tmp_path):
    q, fake, _, _ = env                                # q 喺 tmp_path/queue，唔喺 control 之下
    registry = tmp_path / 'control' / 'colab_capacity_roots.json'
    with q.account_capacity():
        pass
    assert not registry.exists()
    inside = cq.Queue(tmp_path / 'control' / 'colab_queue', fake, clock=q.clock)
    with inside.account_capacity():
        pass
    assert json.loads(registry.read_text()) == [str(inside.root)]


@pytest.mark.parametrize('body', ['{broken', '{"a": 1}', '[1]', '""'])
def test_broken_capacity_registry_counts_one_slot_then_heals(env, tmp_path, body):
    _, fake, _, _ = env
    inside = cq.Queue(tmp_path / 'control' / 'colab_queue', fake)
    registry = tmp_path / 'control' / 'colab_capacity_roots.json'
    registry.write_text(body)
    with inside.account_capacity() as account:
        assert len(account) == 1 and not account[0].get('incident')
    assert json.loads(registry.read_text()) == [str(inside.root)]
    with inside.account_capacity() as account:
        assert account == []


@pytest.mark.parametrize('where, validated', [('local', 0), ('cloud', 1)])
def test_full_slots_stop_before_validating_each_pending(env, monkeypatch, where, validated):
    q, fake, _, add = env
    if where == 'local':                               # 上一個派單程序留低兩個 detached worker，今轉 futures 係空
        for n in ('w1', 'w2'):
            add(n)
            path, job = next((p, j) for p, j in q.items('pending') if j['id'] == n)
            session = f'wcq-{n}-live'
            job.update(pid=os.getpid(), process_start='test-start', session_name=session, session_reserved=True,
                       started=time.time(), attempts=1, attempt_serial=1, ownership={'session_name': session, 'time': time.time()})
            q.move(path, 'running', job)
            fake.names.add(session)
    else:                                              # 兩部機喺雲端，本地冇認領
        fake.extra = 2
    add('a')
    add('b')
    calls = []
    real = cq.validate_job
    monkeypatch.setattr(cq, 'validate_job', lambda *a, **k: (calls.append(a[1]), real(*a, **k))[-1])
    q.job_runner = lambda args: pytest.fail('opened past machine cap')
    assert q.run_once(detached=True) == 0
    assert len(calls) == validated
    assert sorted(j['id'] for _, j in q.items('pending')) == ['a', 'b']


def test_reserved_head_job_retried_in_same_tick_after_release(env):
    q, fake, script, _ = env
    q.clock = lambda: datetime(2026, 6, 1, 19, 0, tzinfo=ZoneInfo('Australia/Sydney'))
    q.add({'script': str(script), 'timeout': 7200}, 'long', 5, 1, 2, 'long')   # 連開收機掂到 21:15 保留時段
    q.add({'script': str(script)}, 'short', 0, 1, 2, 'short')
    fake.names.add('external')
    order = []
    def job(args):
        order.append(args.title)
        if args.title == 'short':
            fake.names.discard('external')             # 外部機收咗：釋放一個位
        args.result_record = {}
        return 0
    q.job_runner = job
    assert q.run_once() == 0
    assert order == ['short', 'long'] and len(q.items('done')) == 2
