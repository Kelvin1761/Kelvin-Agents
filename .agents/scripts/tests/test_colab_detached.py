"""斷線續跑：假 Colab（真係開程序行遠端看守），唔掂真 CLI。"""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import textwrap
import time

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import colab_detached as cd
import colab_job as job

# 假 colab：vm/ 當 /content；cfg.json 控制斷線、壞檔、停唔到機等等。錯誤字眼跟 google-colab-cli 0.8.1。
FAKE = r'''
import json, os, shutil, subprocess, sys, time
from pathlib import Path
here = Path(__file__).parent
vm = here / 'vm'
cmd, args = sys.argv[1], sys.argv[2:]
def read(name, default):
    p = here / name
    return json.loads(p.read_text()) if p.exists() else default
cfg = read('cfg.json', {})
server, local = read('server.json', []), read('local.json', {})
def put(name, value):
    (here / name).write_text(json.dumps(value))
def bump(key):
    n = cfg.get(key, 0)
    if n:
        cfg[key] = n - 1
        put('cfg.json', cfg)
    return n
with (here / 'calls.log').open('a') as f:
    f.write(json.dumps([cmd, *args]) + '\n')
def die(text, rc=1):
    print(text)
    sys.exit(rc)
if cfg.get('offline'):
    die("HTTPSConnectionPool: Max retries exceeded (Name or service not known)")
if cmd == 'usage':
    if cfg.get('logged_out'):
        die('[colab] Warning: failed to fetch compute-unit info')
    die(f'Current balance: 100.00 compute units\nUsage rate: 0.00/hr\nActive assignments: {len(server)}', 0)
if cmd == 'sessions':
    if cfg.get('logged_out') or not server:
        die('[colab] No active sessions found on server.', 0)
    names = {v: k for k, v in local.items()}
    for e in server:
        print(f"[{names.get(e, '?')}] {e} | Hardware: CPU | Shape: S | Variant: DEFAULT")
    sys.exit(0)
name = args[args.index('-s') + 1]
if cmd == 'new':
    mode = cfg.get('new', '')
    if mode == '503':
        die('[colab] Backend returned HTTP 503 while allocating CPU.')
    endpoint = 'ep-' + name
    put('server.json', server + [endpoint])
    vm.mkdir(exist_ok=True)
    (here / 'allocated').write_text('')
    if mode == 'lost-reply':
        die('[colab] Allocation request for CPU timed out.')
    if mode == 'slow':
        time.sleep(1.5)
    put('local.json', {**read('local.json', {}), name: endpoint})
    die('[colab] Session READY.', 0)
endpoint = local.get(name)
if cmd == 'stop':
    if cfg.get('stop_fails'):
        die('Traceback: unassign failed')
    endpoint = endpoint or (name if name in server else None)
    if not endpoint:
        die(f"[colab] Session '{name}' not found.")
    subprocess.run(['pkill', '-9', '-f', str(vm) + '/'])
    shutil.rmtree(vm, ignore_errors=True)
    put('server.json', [e for e in server if e != endpoint])
    put('local.json', {k: v for k, v in local.items() if v != endpoint})
    die('[colab] Session terminated.', 0)
if endpoint not in server:
    die(f"[colab] Session '{name}' not found.")
def there(p):
    return Path(p.replace('/content', str(vm), 1))
if cmd == 'install':
    sys.exit(0)
if cmd == 'upload':
    if bump('bad_uploads'):
        die('[colab] Upload failed: timed out')
    shutil.copyfile(args[-2], there(args[-1]))
elif cmd == 'download':
    src = there(args[-2])
    if not src.is_file():
        die(f'[colab] Download failed: File or directory not found: {args[-2]}')
    data = src.read_bytes()
    if args[-2].endswith('status.json'):
        data = data.replace(str(vm).encode(), b'/content')
    elif bump('cut_downloads'):
        data = data[:len(data) // 2]
    Path(args[-1]).write_bytes(data)
elif cmd == 'exec':
    code = Path(args[args.index('-f') + 1]).read_text().replace('/content', str(vm))
    p = subprocess.run([sys.executable, '-c', code], cwd=vm, capture_output=True, text=True)
    if 'launch.py' in args[args.index('-f') + 1] and cfg.get('launch_reply_lost'):
        die('RuntimeError: Connection was lost.')
    if 'launch.py' in args[args.index('-f') + 1] and cfg.get('launch_hangs'):
        (here / 'launch-sent').write_text('')
        time.sleep(60)
    print(p.stdout + p.stderr)
    sys.exit(p.returncode)
'''


class Fake:
    def __init__(self, root):
        self.dir = root / 'cloud'
        self.dir.mkdir()
        self.vm = self.dir / 'vm'
        self.script = self.dir / 'colab'
        self.script.write_text(f'#!{sys.executable}\n' + FAKE)
        self.script.chmod(0o755)

    def __call__(self, cmd, **kwargs):
        return subprocess.run([str(self.script), *cmd[1:]], **kwargs)

    def set(self, **values):
        path = self.dir / 'cfg.json'
        old = json.loads(path.read_text()) if path.exists() else {}
        path.write_text(json.dumps({**old, **values}))

    def calls(self, name=None):
        path = self.dir / 'calls.log'
        rows = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        return [r for r in rows if name is None or r[0] == name]

    def server(self):
        path = self.dir / 'server.json'
        return json.loads(path.read_text()) if path.exists() else []

    def base(self):
        return next(self.vm.glob('wc-detached-*'))

    def kill_all(self):
        subprocess.run(['pkill', '-9', '-f', str(self.vm) + '/'])

    def reclaim(self):
        import shutil
        self.kill_all()
        shutil.rmtree(self.vm)
        (self.dir / 'server.json').write_text('[]')


FAST = dict(BEAT_SECONDS=.1, STALE_SECONDS=1.2, CONFIRM_SECONDS=.2)


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    fake = Fake(tmp_path)
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path / 'control'))
    for name, value in FAST.items():
        monkeypatch.setattr(cd, name, value)
    monkeypatch.setattr(cd, '_sleep', lambda s: time.sleep(min(s, .2)))
    monkeypatch.setattr(job, 'NEW_TIMEOUT_MAX', 3)
    yield fake
    fake.kill_all()


def make(tmp_path, body="open('../out.csv', 'w').write('a,b\\n' * 1000)", **kw):
    script = tmp_path / 'study.py'
    script.write_text("open('../ran', 'a').write('x')\n" + textwrap.dedent(body) + '\n')
    values = dict(script=str(script), input=[], input_dir=[], repo_bundle=[], allow_dirty=False, workdir='/content/repo',
                  holdout_after='2024-07-31', allow_post_holdout=False, split_input_dirs=False, allow_unscanned=False, output=['/content/out.csv:' + str(tmp_path / 'out.csv')],
                  gpu='none', timeout=30, title='測試', pip=[], dry_run=False, detached=True, wait_seconds=20)
    return argparse.Namespace(**{**values, **kw})


def resume(fake, wait=20, command='resume', job_id='', **kw):
    return cd.command(argparse.Namespace(command=command, job=job_id, poll_seconds=120, wait_seconds=wait, **kw), fake)


def state(tmp_path):
    path = next((tmp_path / 'control' / 'colab_detached').glob('*/state.json'))
    return json.loads(path.read_text())


def ledger(tmp_path):
    path = tmp_path / 'control' / 'colab_jobs.jsonl'
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def wait_for(test, seconds=15):
    end = time.monotonic() + seconds
    while not test():
        assert time.monotonic() < end, 'timed out waiting'
        time.sleep(.05)


def finished(fake):
    def check():
        try:
            return json.loads((fake.base() / 'status.json').read_text())['phase'] == 'finished'
        except (OSError, ValueError, StopIteration):
            return False
    return check


SLOW = "import os, time\nwhile not os.path.exists('../go'): time.sleep(.05)\nopen('../out.csv', 'w').write('done')"


def test_collects_verified_results_then_stops_once(tmp_path, cloud):
    a = make(tmp_path)
    assert job.run_job(a, cloud) == cd.OK
    assert (tmp_path / 'out.csv').read_text() == 'a,b\n' * 1000
    order = [c[0] for c in cloud.calls()]
    assert order.count('new') == order.count('stop') == 1
    assert max(i for i, c in enumerate(order) if c == 'download') < order.index('stop')
    assert cloud.server() == [] and state(tmp_path)['phase'] == 'closed'
    entry, = ledger(tmp_path)
    assert entry['ok'] and entry['execution_ok'] and entry['owned'] and entry['detached']
    assert entry['outputs'][0]['sha256'] == job.inspect_result(tmp_path / 'out.csv')['sha256']
    assert a.result_record['ok'] and not list(tmp_path.glob('.out.csv*'))


def test_state_is_saved_before_the_machine_exists(tmp_path, cloud):
    seen = []
    def spy(cmd, **kw):
        if cmd[1] == 'new':
            st = state(tmp_path)
            seen.append((st['phase'], st['session'] == cmd[3]))
        return cloud(cmd, **kw)
    assert job.run_job(make(tmp_path), spy) == cd.OK
    assert seen == [('creating', True)]


def test_launch_and_leave_then_resume_and_never_run_twice(tmp_path, cloud, capsys):
    assert job.run_job(make(tmp_path, SLOW, wait_seconds=0), cloud) == cd.PENDING
    assert 'resume --job' in capsys.readouterr().out
    assert job.run_job(make(tmp_path, SLOW, wait_seconds=0), cloud) == cd.PENDING      # 同一單再叫一次 = 認返
    assert resume(cloud, 0) == cd.PENDING
    (cloud.vm / 'go').touch()
    ran = []
    wait_for(finished(cloud))
    ran.append((cloud.vm / 'ran').read_text())
    assert resume(cloud) == cd.OK
    assert ran == ['x'] and len(cloud.calls('new')) == 1 and (tmp_path / 'out.csv').read_text() == 'done'
    # 完咗：唔重跑；明講先重跑
    assert job.run_job(make(tmp_path, SLOW), cloud) == cd.ALREADY
    assert len(cloud.calls('new')) == 1
    assert job.run_job(make(tmp_path, SLOW, new_attempt=True, wait_seconds=0), cloud) == cd.PENDING
    assert len(cloud.calls('new')) == 2


def test_same_folder_repacked_later_is_the_same_job(tmp_path, cloud):
    """封包檔頭有時間，同一批資料遲一秒打包都要認得係同一單。"""
    data = tmp_path / 'data'
    data.mkdir()
    (data / 'a.csv').write_text('date,x\n2024-01-01,1\n')
    assert job.run_job(make(tmp_path, SLOW, input_dir=[str(data)], wait_seconds=0), cloud) == cd.PENDING
    time.sleep(1.1)
    assert job.run_job(make(tmp_path, SLOW, input_dir=[str(data)], wait_seconds=0), cloud) == cd.PENDING
    assert len(cloud.calls('new')) == 1
    (data / 'a.csv').write_text('date,x\n2024-01-01,2\n')
    assert job.run_job(make(tmp_path, SLOW, input_dir=[str(data)], wait_seconds=0), cloud) == cd.PENDING
    assert len(cloud.calls('new')) == 2


def test_offline_is_not_failure(tmp_path, cloud, capsys):
    assert job.run_job(make(tmp_path, SLOW, wait_seconds=0), cloud) == cd.PENDING
    cloud.set(offline=True)
    (cloud.vm / 'go').touch()
    assert resume(cloud, 2) == cd.PENDING
    assert '斷線' in capsys.readouterr().out
    assert not cloud.calls('stop') and ledger(tmp_path) == []
    cloud.set(offline=False)
    assert resume(cloud) == cd.OK
    assert len(cloud.calls('new')) == 1


def test_reclaimed_machine_fails_without_relaunch(tmp_path, cloud):
    assert job.run_job(make(tmp_path, SLOW, wait_seconds=0), cloud) == cd.PENDING
    cloud.reclaim()
    assert resume(cloud, 0) == cd.FAILED
    assert '收返' in ledger(tmp_path)[0]['error']
    assert len(cloud.calls('new')) == 1 and state(tmp_path)['phase'] == 'closed'


def test_logged_out_cli_saying_no_sessions_is_not_proof(tmp_path, cloud):
    """本機登入失敗時 `colab sessions` 會話冇機兼 rc 0；當真就會漏低部機。"""
    assert job.run_job(make(tmp_path, SLOW, wait_seconds=0), cloud) == cd.PENDING
    (cloud.dir / 'local.json').rename(cloud.dir / 'saved')
    cloud.set(logged_out=True)
    assert resume(cloud, 1) == cd.PENDING
    assert ledger(tmp_path) == []
    (cloud.dir / 'saved').rename(cloud.dir / 'local.json')
    cloud.set(logged_out=False)
    (cloud.vm / 'go').touch()
    assert resume(cloud) == cd.OK


def test_supervisor_killed_leaves_no_exit_code(tmp_path, cloud):
    assert job.run_job(make(tmp_path, SLOW, wait_seconds=0), cloud) == cd.PENDING
    os.kill(int((cloud.base() / 'pid').read_text()), signal.SIGKILL)
    assert resume(cloud, 4) == cd.FAILED
    assert '死咗' in ledger(tmp_path)[0]['error'] and cloud.server() == []


@pytest.mark.skipif(not Path('/proc/self').exists(), reason='needs /proc')
def test_frozen_heartbeat_with_live_program_is_not_dead(tmp_path, cloud):
    assert job.run_job(make(tmp_path, SLOW, wait_seconds=0), cloud) == cd.PENDING
    pid = int((cloud.base() / 'pid').read_text())
    os.kill(pid, signal.SIGSTOP)
    assert resume(cloud, 2) == cd.PENDING
    os.kill(pid, signal.SIGCONT)
    (cloud.vm / 'go').touch()
    assert resume(cloud) == cd.OK


def test_heartbeat_never_uses_wall_clock(tmp_path, cloud, monkeypatch):
    assert job.run_job(make(tmp_path, SLOW, wait_seconds=0), cloud) == cd.PENDING
    doc = json.loads((cloud.base() / 'status.json').read_text())
    assert set(doc) == {'run_id', 'phase', 'beat', 'elapsed', 'tail'} and doc['elapsed'] < 1000
    monkeypatch.setattr(cd.time, 'time', lambda real=time.time: real() + 86400)      # 本機鐘突然快一日
    assert resume(cloud, 1) == cd.PENDING


def test_remote_stops_itself_on_timeout_with_nobody_watching(tmp_path, cloud):
    body = ("import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', \"import time\\nwhile 1: open('../late','a').write('x'); time.sleep(.05)\"])\n"
            "time.sleep(60)")
    assert job.run_job(make(tmp_path, body, timeout=2, wait_seconds=0), cloud) == cd.PENDING
    wait_for(finished(cloud))
    size = (cloud.vm / 'late').stat().st_size
    time.sleep(.4)
    assert (cloud.vm / 'late').stat().st_size == size       # 子程序都停埋
    assert resume(cloud) == cd.FAILED
    assert '夠鐘' in ledger(tmp_path)[0]['error'] and cloud.server() == []


def test_leftover_child_cannot_change_results_after_hashing(tmp_path, cloud):
    body = ("import subprocess, sys\nopen('../out.csv', 'w').write('done')\n"
            "subprocess.Popen([sys.executable, '-c', \"import time\\nwhile 1: open('../out.csv','a').write('x'); time.sleep(.05)\"])")
    assert job.run_job(make(tmp_path, body, wait_seconds=0), cloud) in (cd.PENDING, cd.OK)
    if cloud.server():
        wait_for(finished(cloud))
        size = (cloud.vm / 'out.csv').stat().st_size
        time.sleep(.3)
        assert (cloud.vm / 'out.csv').stat().st_size == size
        assert resume(cloud) == cd.OK


@pytest.mark.parametrize('body,why', [("open('../out.csv','w').write('half'); raise SystemExit(3)", '結束碼 3'), ('pass', '冇寫到結果')])
def test_bad_run_never_reaches_the_destination(tmp_path, cloud, body, why):
    assert job.run_job(make(tmp_path, body), cloud) == cd.FAILED
    assert why in ledger(tmp_path)[0]['error'] and not (tmp_path / 'out.csv').exists() and cloud.server() == []


def test_cut_download_is_refetched_before_stop(tmp_path, cloud):
    cloud.set(cut_downloads=3)
    assert job.run_job(make(tmp_path), cloud) == cd.OK
    assert (tmp_path / 'out.csv').read_text() == 'a,b\n' * 1000


def test_always_corrupt_download_gives_up_and_stops(tmp_path, cloud, monkeypatch):
    monkeypatch.setattr(cd, 'FETCH_LIMIT', 3)
    cloud.set(cut_downloads=99)
    assert job.run_job(make(tmp_path), cloud) == cd.FAILED
    assert not (tmp_path / 'out.csv').exists() and not list(tmp_path.glob('.out.csv*')) and cloud.server() == []


def test_stop_failure_is_loud_and_retried_later(tmp_path, cloud, capsys):
    cloud.set(stop_fails=True)
    assert job.run_job(make(tmp_path), cloud) == cd.LEAK
    assert '🚨 停機未核實' in capsys.readouterr().err
    assert state(tmp_path)['phase'] == 'stopping' and ledger(tmp_path) == []
    assert resume(cloud, 0) == cd.LEAK
    cloud.set(stop_fails=False)
    assert resume(cloud, 0) == cd.OK
    assert cloud.server() == [] and len(ledger(tmp_path)) == 1 and (tmp_path / 'out.csv').exists()
    assert resume(cloud, 0) == cd.OK and len(ledger(tmp_path)) == 1


def test_new_503_is_a_clean_failure(tmp_path, cloud):
    cloud.set(new='503')
    a = make(tmp_path)
    assert job.run_job(a, cloud) == cd.FAILED
    assert a.result_record['error_stage'] == 'new' and '503' in a.result_record['error'] and not a.result_record['owned']
    cloud.set(new='')
    assert job.run_job(make(tmp_path), cloud) == cd.OK          # 失敗嘅單可以再試


def test_lost_reply_from_new_reports_the_unknown_machine(tmp_path, cloud, capsys):
    cloud.set(new='lost-reply')
    assert job.run_job(make(tmp_path), cloud) == cd.LEAK
    err = capsys.readouterr().err
    assert 'colab stop -s ep-wc-' in err and not cloud.calls('stop')      # 認唔到就唔亂停人哋部機
    assert state(tmp_path)['phase'] == 'creating'
    assert job.run_job(make(tmp_path), cloud) == cd.LEAK and len(cloud.calls('new')) == 1
    cloud([None, 'stop', '-s', cloud.server()[0]])
    assert resume(cloud, 0) == cd.FAILED and state(tmp_path)['phase'] == 'closed'


def test_upload_failure_stops_machine(tmp_path, cloud):
    cloud.set(bad_uploads=99)
    assert job.run_job(make(tmp_path), cloud) == cd.FAILED
    assert cloud.server() == [] and ledger(tmp_path)[0]['error_stage'] == 'upload'


def test_lost_launch_reply_still_runs_once(tmp_path, cloud):
    cloud.set(launch_reply_lost=True)
    ran = []
    def spy(cmd, **kw):
        if cmd[1] == 'stop':
            ran.append((cloud.vm / 'ran').read_text())
        return cloud(cmd, **kw)
    assert job.run_job(make(tmp_path), spy) == cd.OK
    assert ran == ['x']


def test_local_registration_lost_stops_by_endpoint(tmp_path, cloud):
    assert job.run_job(make(tmp_path, SLOW, wait_seconds=0), cloud) == cd.PENDING
    (cloud.dir / 'local.json').write_text('{}')
    assert resume(cloud, 0) == cd.FAILED
    assert cloud.calls('stop')[-1][-1].startswith('ep-') and cloud.server() == []


def test_results_already_verified_survive_a_reclaimed_machine(tmp_path, cloud):
    cloud.set(stop_fails=True)
    assert job.run_job(make(tmp_path), cloud) == cd.LEAK
    path, = (tmp_path / 'control' / 'colab_detached').glob('*/state.json')
    path.write_text(json.dumps({**state(tmp_path), 'phase': 'running', 'outcome': None}))   # 攞齊之後、寫低之前死機
    cloud.reclaim()
    assert resume(cloud, 0) == cd.OK


def test_abandon_stops_without_collecting(tmp_path, cloud):
    assert job.run_job(make(tmp_path, SLOW, wait_seconds=0), cloud) == cd.PENDING
    key = state(tmp_path)['key']
    assert resume(cloud, command='abandon', job_id=key, confirm_stopped=False) == cd.FAILED
    assert cloud.server() == [] and '放棄' in ledger(tmp_path)[0]['error']
    assert resume(cloud, job_id='../../etc') == cd.REFUSED and resume(cloud, job_id='0' * 16) == cd.REFUSED


def test_second_local_process_is_locked_out(tmp_path, cloud):
    assert job.run_job(make(tmp_path, SLOW, wait_seconds=0), cloud) == cd.PENDING
    before = len(cloud.calls())
    with cd.locked(cd.root() / state(tmp_path)['key']) as mine:
        assert mine
        assert resume(cloud, 0) == cd.PENDING
        assert job.run_job(make(tmp_path, SLOW), cloud) == cd.PENDING
    assert len(cloud.calls()) == before


# ── 真 SIGKILL 本機程序 ──

DRIVER = '''
import sys, time
sys.path.insert(0, {scripts!r})
import colab_detached as cd, colab_job as job
for k, v in {fast!r}.items(): setattr(cd, k, v)
cd._sleep = lambda s: time.sleep(min(s, .2))
sys.exit(job.main({argv!r}))
'''


def spawn(tmp_path, fake, script):
    argv = ['run', '--detached', '--script', script, '--output', '/content/out.csv:' + str(tmp_path / 'out.csv'), '--timeout', '30', '--title', '測試']
    return subprocess.Popen([sys.executable, '-c', DRIVER.format(scripts=str(SCRIPTS), fast=FAST, argv=argv)],
                            env={**os.environ, 'PATH': f'{fake.dir}:' + os.environ['PATH']})


def test_sigkill_during_new_does_not_leak_the_machine(tmp_path, cloud):
    """本機死咗，但 colab new 仲行緊，之後先登記到部機。"""
    cloud.set(new='slow')
    p = spawn(tmp_path, cloud, make(tmp_path).script)
    wait_for((cloud.dir / 'allocated').exists)
    p.kill()
    p.wait()
    assert state(tmp_path)['phase'] == 'creating' and len(cloud.server()) == 1
    assert resume(cloud, 0) == cd.FAILED
    assert cloud.server() == [] and '開工之前' in ledger(tmp_path)[0]['error']


def test_sigkill_between_launch_and_recording_it(tmp_path, cloud):
    cloud.set(launch_hangs=True)
    p = spawn(tmp_path, cloud, make(tmp_path, SLOW).script)
    wait_for((cloud.dir / 'launch-sent').exists)
    p.kill()
    p.wait()
    assert state(tmp_path)['phase'] == 'launching'
    cloud.set(launch_hangs=False)
    assert resume(cloud, 1) == cd.PENDING
    time.sleep(.5)                                     # 有第二個程序嘅話，夠時間現形
    ran = (cloud.vm / 'ran').read_text()
    (cloud.vm / 'go').touch()
    assert (resume(cloud), ran, len(cloud.calls('new'))) == (cd.OK, 'x', 1)
    assert len([c for c in cloud.calls('exec') if 'launch.py' in ' '.join(c)]) == 2    # 開工指令送咗兩次，只行一次


# ── 部機自己嘅保險絲 ──

@pytest.mark.parametrize('case', ['never-launched', 'nobody-collects', 'supervisor-dead'])
def test_fuse_releases_the_machine(tmp_path, case):
    import shutil
    base = tmp_path / 'vm'
    fake_google = tmp_path / 'lib' / 'google' / 'colab'
    fake_google.mkdir(parents=True)
    (fake_google / '__init__.py').write_text('')
    (fake_google / 'runtime.py').write_text(f"def unassign(): open({str(tmp_path / 'released')!r}, 'a').write('x')")
    base.mkdir()
    shutil.copy(cd.SUPERVISOR, base / 'supervisor.py')
    cfg = dict(run_id='r', timeout=0, hold_seconds=.5, prelaunch_seconds=.5, beat_seconds=.05, outputs=[], release_retry_seconds=30)
    if case != 'never-launched':
        cfg['prelaunch_seconds'] = 999
        (base / 'launched').mkdir()
    if case == 'nobody-collects':
        (base / 'status.json').write_text('{"phase": "finished"}')
    if case == 'supervisor-dead':
        cfg['timeout'] = -900
        (base / 'status.json').write_text('{"phase": "running"}')
    (base / 'run.json').write_text(json.dumps(cfg))
    p = subprocess.Popen([sys.executable, str(base / 'supervisor.py'), 'fuse'], env={**os.environ, 'PYTHONPATH': str(tmp_path / 'lib')}, stdout=subprocess.DEVNULL)
    try:
        time.sleep(.25)
        assert not (tmp_path / 'released').exists()
        wait_for((tmp_path / 'released').exists)
    finally:
        p.kill()
        p.wait()


def test_fuse_must_be_armed_before_any_upload(tmp_path, cloud):
    assert job.run_job(make(tmp_path), cloud) == cd.OK
    order = [' '.join(c) for c in cloud.calls()]
    assert next(i for i, c in enumerate(order) if 'arm.py' in c) < next(i for i, c in enumerate(order) if c.startswith('upload'))
    assert order.index(next(c for c in order if 'launch.py' in c)) > max(i for i, c in enumerate(order) if c.startswith('upload'))


# ── 守門照舊 ──

def test_guards_run_before_touching_colab(tmp_path, cloud, capsys):
    late = tmp_path / 'late.csv'
    late.write_text('date,x\n2025-01-01,1\n')
    odds = tmp_path / 'betfair.csv'
    odds.write_text('x\n1\n')
    for bad in (dict(input=[str(late)]), dict(input=[str(odds)]), dict(job_category=job.TABICL_CATEGORY), dict(hold_seconds=cd.HOLD_MAX + 1),
                dict(timeout=0), dict(poll_seconds=1), dict(output=['/content/out.csv:' + str(tmp_path / 'nowhere' / 'x')])):
        assert job.run_job(make(tmp_path, **bad), cloud) == cd.REFUSED, bad
    assert cloud.calls() == []
    assert job.run_job(make(tmp_path, dry_run=True), cloud) == 0 and cloud.calls() == []


@pytest.mark.parametrize('hour,ok', [(12, True), (18, False), (4, False)])
def test_gpu_reserved_windows_cover_the_whole_hold(tmp_path, cloud, hour, ok):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    clock = lambda: datetime(2026, 12, 25, hour, 0, tzinfo=ZoneInfo('Australia/Sydney'))
    rc = job.run_job(make(tmp_path, gpu='T4', timeout=5400, clock=clock), cloud)
    assert rc == (cd.OK if ok else cd.REFUSED)
    assert bool(cloud.calls('new')) == ok
    assert not cd.gpu_window_clash(make(tmp_path, gpu='none', timeout=5400, clock=clock))


def test_start_while_offline_opens_nothing(tmp_path, cloud):
    cloud.set(offline=True)
    assert job.run_job(make(tmp_path), cloud) == cd.FAILED
    assert not cloud.calls('new') and not list((tmp_path / 'control').glob('colab_detached/*/state.json'))


def test_flag_off_never_enters_detached(tmp_path, cloud, monkeypatch):
    monkeypatch.setattr(cd, 'start', lambda *a, **k: pytest.fail('detached'))
    a = make(tmp_path, detached=False)
    job.run_job(a, cloud)
    assert [c[0] for c in cloud.calls()] == ['usage', 'new', 'upload', 'exec', 'download', 'stop', 'usage']
