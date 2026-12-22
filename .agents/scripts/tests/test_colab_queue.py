import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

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


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(cq, "process_start", lambda pid: "test-start")
    script = tmp_path / 'job.py'
    script.write_text('print(1)')
    fake = Fake()
    q = cq.Queue(tmp_path / 'queue', fake)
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


def test_reservation_budget_and_retry(env):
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
    assert pending['b']['attempts'] == 0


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
    for extra in ({'input_dir': [str(script.parent)]}, {'allow_dirty': True},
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
    assert not q.items('done') and len(q.items('failed')) == 1 and (q.root / 'blocked.json').exists()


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


def test_tick_runs_pending_and_reports_once(env):
    q, _, _, add = env
    _tick(q)                                                    # 裝好之後第一轉
    add('good'); add('bad')
    def job(args):
        args.result_record = {'error': 'boom'}
        return int('bad' in args.session_name)
    q.job_runner = job
    rc, sent, doc = _tick(q)
    assert doc['reported'] == ['good'] and doc['pending'] == 1       # bad 仲有一次機會
    assert len(sent) == 1 and '✅ good' in sent[0]
    rc, sent, doc = _tick(q)
    assert doc['state'] == 'failed' and len(sent) == 1 and '❌ bad：boom' in sent[0]
    assert _tick(q)[1] == []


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


def test_tick_leaves_a_manual_run_alone(env):
    q, _, _, add = env
    add('x')
    with q.lock():
        rc, sent, doc = _tick(q)
    assert (rc, sent, doc['state'], doc.get('done')) == (0, [], 'dormant', None)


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
    assert rc == 1 and doc['state'] == 'failed' and '隊列出錯' in sent[0]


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
    fake = SimpleNamespace(send_message=lambda text, audience: {'ok': True, 'status': 'disabled'})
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
    add('two')
    def run(args):
        fake.names.update({args.session_name, 'unrelated-session'})
        args.result_record = {'owned': False, 'unverified': True, 'error_stage': 'new', 'error': 'timeout'}
        return 1
    q.job_runner = run
    assert q.run_once() == 3
    failed = q.items('failed')[0][1]
    assert failed['session_reserved'] is True
    target = failed['session_name']
    assert q.recover(unblock=True) == 0
    assert [c for c in fake.calls if c[1] == 'stop'] == [['colab', 'stop', '-s', target]]
    assert 'unrelated-session' in fake.names
    assert not (q.root / 'blocked.json').exists()
