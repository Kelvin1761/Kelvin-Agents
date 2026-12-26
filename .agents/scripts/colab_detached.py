"""Colab 斷線續跑：程式喺部機背景行，本機只係隔一排連返去收結果。由 `colab_job.py run --detached` 入，預設關。

幾條規矩（改之前先睇 docs/plans/2026-12-25-colab-detached.md）：
- 每一步都係「先寫低打算做乜，再做」。本機喺任何一刻死，`resume` 都知道有冇部機要停。
- 遠端用 mkdir 做鎖：開工指令送多幾次，程式都只會行一次。
- 讀唔到 = 當斷線，繼續等；要清單同額度兩邊都講得通、連續兩次，先算部機冇咗。冇咗都唔會自動重跑。
- 結果逐個對大細同 sha256，對齊先停機。停唔到機就大聲講，張單唔准收。
- 判斷心跳停咗淨係睇計數有冇郁，唔比較兩邊時鐘。

回傳：0 成功；1 失敗（部機已停）；2 拒收；3 未完，之後 `resume`；4 之前已經做完；5 部機可能仲開緊。
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time
import uuid
from zoneinfo import ZoneInfo

import codex_delegate as delegate
import colab_job as job

OK, FAILED, REFUSED, PENDING, ALREADY, LEAK = range(6)
SUPERVISOR = Path(__file__).resolve().with_name('colab_remote_supervisor.py')
BEAT_SECONDS = 30
STALE_SECONDS = 300          # 心跳計數咁耐冇郁先去驗部機
STALE_LIMIT = 6              # 看守仲喺度但心跳一直唔郁，驗幾多次之後放棄
CONFIRM_SECONDS = 60         # 「部機冇咗」要隔咁耐再驗一次
PRELAUNCH_SECONDS = 3 * 3600  # 開咗機但一直冇開工，保險絲幾耐後收機
HOLD_CPU, HOLD_GPU, HOLD_MAX = 12 * 3600, 2 * 3600, 24 * 3600
LAUNCH_TRIES = 3
FETCH_LIMIT = 20             # 部機喺度但結果一直攞唔到／對唔上，幾多次之後放棄
_sleep, _mono = time.sleep, time.monotonic
SESSION_LINE = re.compile(r'^\[([^]]+)\]\s+(\S+)\s.*\|\sHardware:')


LOST = {'dead': '程式死咗，冇寫低結束碼', 'absent': '部機入面乜都冇晒（未開到工，或者俾 Colab 重設咗）'}


class Failed(Exception):
    """已經肯定唔成功；要停機兼記低。"""


# ── 單同狀態檔 ─────────────────────────────────────────────

def root():
    return delegate.control_root() / 'colab_detached'


def archive_digest(path):
    """封包內容指紋（gzip 檔頭有時間，直接 hash 封包每次都唔同）。"""
    digest = hashlib.sha256()
    with tarfile.open(path, 'r|gz') as archive:
        for member in archive:
            digest.update(json.dumps([member.name, member.size]).encode())
            if member.isfile():
                with archive.extractfile(member) as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b''):
                        digest.update(block)
    return digest.hexdigest()


@contextmanager
def locked(folder):
    """同一單同一刻只准一個本機程序跟；程序死咗，鎖由系統自動放。"""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / '.lock').open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def save(folder, st):
    tmp = folder / f'.state.{uuid.uuid4().hex}'
    try:
        with tmp.open('x', encoding='utf-8') as stream:
            json.dump(st, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, folder / 'state.json')
    finally:
        tmp.unlink(missing_ok=True)


def load(folder):
    path = folder / 'state.json'
    if not path.exists():
        return None
    st = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(st, dict) or st.get('key') != folder.name
            or st.get('phase') not in ('creating', 'preparing', 'launching', 'running', 'stopping', 'closed')
            or not isinstance(st.get('outputs'), list) or not st['outputs']
            or any(not isinstance(x, list) or len(x) != 2 or not all(isinstance(y, str) and y for y in x) for x in st['outputs'])
            or not all(k in st for k in ('run_id', 'session', 'record', 'outcome', 'error'))):
        raise ValueError('invalid state')
    if st['phase'] != 'closed':
        required = ('endpoint', 'suspects', 'before', 'timeout', 'beat', 'launch_tries', 'fetch_fails')
        if any(k not in st for k in required) or not isinstance(st['record'], dict) or 'ts' not in st['record']:
            raise ValueError('invalid active state')
    return st


def say(text, loud=False):
    print(text, file=sys.stderr if loud else sys.stdout, flush=True)


# ── 守門 ──────────────────────────────────────────────────

def hold_seconds(args):
    value = getattr(args, 'hold_seconds', None)
    if value is None:
        return HOLD_CPU if args.gpu == 'none' else HOLD_GPU
    return value


def validate_options(args):
    if getattr(args, 'allow_unscanned', False) or getattr(args, 'allow_post_holdout', False):
        raise ValueError('斷線續跑唔准放寬輸入掃描')
    if not args.output:
        raise ValueError('斷線續跑最少要指定一個結果')
    if getattr(args, 'job_category', ''):
        raise ValueError('正式賽前評分唔准用斷線續跑')
    if not 0 < args.timeout <= 86400 or not 0 <= hold_seconds(args) <= HOLD_MAX:
        raise ValueError('斷線續跑嘅 timeout 同 hold-seconds 要喺 24 個鐘內')
    if getattr(args, 'poll_seconds', None) is not None and args.poll_seconds < 10:
        raise ValueError('poll-seconds 最少 10 秒')
    for item in args.output:
        parent = Path(os.path.abspath(os.path.expanduser(item.partition(':')[2]))).parent
        if not args.dry_run and not os.access(parent, os.W_OK | os.X_OK):
            raise ValueError(f'結果資料夾唔存在或者寫唔到：{parent}')


def gpu_window_clash(args):
    """GPU 部機最耐可以留到 timeout＋hold，成段都唔准撞正式評分時段（時段定義喺隊列，唔另寫）。"""
    if args.gpu == 'none' and not getattr(args, 'gpu_fallbacks', None):
        return False
    import colab_queue
    now = (getattr(args, 'clock', None) or (lambda: datetime.now(ZoneInfo('Australia/Sydney'))))()
    return colab_queue.touches_reserved(now, PRELAUNCH_SECONDS + args.timeout + 900 + hold_seconds(args) + 12 * 600)


# ── Colab 嗰邊 ────────────────────────────────────────────

class Remote:
    def __init__(self, folder, st, runner):
        self.folder, self.st, self.runner = folder, st, runner
        self.base = f"/content/wc-detached-{st['run_id']}"

    def call(self, *cmd, timeout=120):
        """回傳 (rc, 輸出)；本機指令逾時或者開唔到，rc = None。"""
        try:
            p = (self.runner or subprocess.run)(['colab', *cmd], capture_output=True, text=True, timeout=timeout)
            return p.returncode, (p.stdout or '') + '\n' + (p.stderr or '')
        except (OSError, subprocess.SubprocessError) as exc:
            return None, type(exc).__name__

    def machines(self):
        """[(名, endpoint)]；讀唔到或者睇唔明 = None。"""
        rc, text = self.call('sessions', timeout=60)
        if rc != 0:
            return None
        found = [m.groups() for m in map(SESSION_LINE.match, text.splitlines()) if m]
        return found if found or 'No active sessions found on server' in text else None

    def active(self):
        rc, text = self.call('usage', timeout=60)
        m = re.search(r'Active assignments:\s*(\d+)', text) if rc == 0 else None
        return int(m.group(1)) if m else None

    def locate(self, stop_ok=False):
        """listed／orphan（部機喺度但本機登記冇咗）／suspect（多咗部唔知邊個嘅機）／gone／unknown。

        本機登入失敗嗰陣 `colab sessions` 都可以話「冇機」兼 rc 0，所以要用額度嗰邊嘅機數對返；
        只有停機指令成功咗（stop_ok）先可以淨係睇清單。
        """
        found = self.machines()
        if found is None:
            return 'unknown'
        endpoint = self.st.get('endpoint')
        for name, where in found:
            if name == self.st['session']:
                if endpoint != where:
                    self.st['endpoint'] = where
                    save(self.folder, self.st)
                return 'listed'
        if endpoint in [where for _, where in found]:
            return 'orphan'
        if endpoint is None:
            self.st['suspects'] = [where for name, where in found if name == '?' and where not in self.st['before']]
            if self.st['suspects']:
                return 'suspect'
        if stop_ok:
            return 'gone'
        count = self.active()
        return 'unknown' if count is None or count > len(found) else 'gone'

    def run_code(self, name, marker):
        """喺部機行一段細 code；見到記號先算成功。"""
        rc, text = self.call('exec', '-s', self.st['session'], '-f', str(self.folder / name), '--timeout', '120', timeout=240)
        return rc == 0 and marker in text, text

    def probe(self):
        """absent（從來未開工／部機清空咗）／finished（結局已經寫低）／alive／dead（死咗又冇結局）／unknown。"""
        ok, text = self.run_code('probe.py', 'WC-PROBE')
        m = re.search(r'WC-PROBE (\w+)', text) if ok else None
        return m.group(1) if m else 'unknown'

    def download(self, remote, dest, timeout=900):
        return self.call('download', '-s', self.st['session'], remote, str(dest), timeout=timeout)[0] == 0

    def status(self):
        part = self.folder / f'.status.{uuid.uuid4().hex}'
        try:
            if not self.download(self.base + '/status.json', part, timeout=120):
                return None
            doc = json.loads(part.read_text(encoding='utf-8'))
            if doc['run_id'] != self.st['run_id'] or doc['phase'] not in ('running', 'finished') or type(doc['beat']) is not int:
                return None
            return doc
        except (OSError, ValueError, KeyError, TypeError):
            return None                    # 甩線甩到一半：當讀唔到
        finally:
            part.unlink(missing_ok=True)


def write_remote_code(folder, st, wrapper):
    """三段送去部機行嘅細 code；留喺單嘅資料夾，本機重開都用得返。入面冇資料，淨係檔名同指紋。"""
    base = f"/content/wc-detached-{st['run_id']}"
    config = {'run_id': st['run_id'], 'timeout': st['timeout'], 'hold_seconds': st['hold'], 'prelaunch_seconds': PRELAUNCH_SECONDS,
              'beat_seconds': BEAT_SECONDS, 'outputs': [remote for remote, _ in st['outputs']], 'cwd': '/content'}
    files = {'supervisor.py': SUPERVISOR.read_text(encoding='utf-8'), 'wrapper.py': Path(wrapper).read_text(encoding='utf-8'),
             'run.json': json.dumps(config)}
    # mkdir 係原子操作：指令重覆送到，第二次只會見到「已經有」，唔會行兩次。
    once = """import os, subprocess, sys, time
base = {base!r}
def once(lock, mode):
    try:
        os.mkdir(base + '/' + lock)
    except FileExistsError:
        return
    with open(base + '/' + mode + '.log', 'ab') as log:
        subprocess.Popen([sys.executable, base + '/supervisor.py', mode], stdin=subprocess.DEVNULL,
                         stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
""".format(base=base)
    (folder / 'arm.py').write_text(once + f"""os.makedirs(base, exist_ok=True)
for name, text in {files!r}.items():
    if not os.path.isdir(base + '/fuse'):
        with open(base + '/' + name + '.tmp', 'w', encoding='utf-8') as f:
            f.write(text)
        os.replace(base + '/' + name + '.tmp', base + '/' + name)
once('fuse', 'fuse')
for _ in range(100):
    try:
        pid = int(open(base + '/fuse.pid').read())
        os.kill(pid, 0)
        if os.path.isdir('/proc/self') and base.encode() not in open('/proc/%d/cmdline' % pid, 'rb').read():
            raise RuntimeError('fuse process mismatch')
        break
    except (OSError, ValueError):
        time.sleep(.1)
else:
    raise RuntimeError('fuse not confirmed')
print('WC-ARMED')
""", encoding='utf-8')
    (folder / 'launch.py').write_text(once + """for name in ('supervisor.py', 'wrapper.py', 'run.json', 'fuse'):
    os.stat(base + '/' + name)
once('launched', 'run')
print('WC-LAUNCHED')
""", encoding='utf-8')
    (folder / 'probe.py').write_text(f"""import json, os
base = {base!r}
def state():
    if not os.path.isdir(base + '/launched'):
        return 'absent'
    try:
        if json.load(open(base + '/status.json'))['phase'] == 'finished':
            return 'finished'
    except (OSError, ValueError, KeyError):
        pass
    try:
        pid = int(open(base + '/pid').read())
        os.kill(pid, 0)
        if os.path.isdir('/proc/self'):
            return 'alive' if base.encode() in open('/proc/%d/cmdline' % pid, 'rb').read() else 'dead'
        return 'alive'
    except (OSError, ValueError):
        return 'dead'
print('WC-PROBE', state())
""", encoding='utf-8')


# ── 開工 ──────────────────────────────────────────────────

def start(args, runner, *, session, gpu_list, wrapper, outputs, steps, content, record):
    content = {**content, 'outputs': [remote for remote, _ in outputs]}
    key = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
    folder = root() / key
    # 舊版單號冇檔名；唔能夠安全區分，先叫人用原單號續跑。
    if isinstance(content.get('script'), list):
        legacy = {**content, 'script': content['script'][1]}
        old_key = hashlib.sha256(json.dumps(legacy, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
        if (root() / old_key / 'state.json').exists():
            say(f'⛔ 舊版單 {old_key} 無法安全辨認腳本檔名，請先用原單號處理', loud=True)
            return REFUSED
    with locked(folder) as mine:
        if not mine:
            say(f'⛔ 單 {key} 有另一個程序跟緊，唔會開多部機', loud=True)
            return PENDING
        try:
            st = load(folder)
        except (OSError, ValueError) as exc:
            say(f'⛔ 單 {key} 狀態損壞，唔會重新開機：{exc}', loud=True)
            return LEAK
        if st and st['phase'] != 'closed':
            say(f'單 {key} 之前已經開咗，認返部機（{st["session"]}），唔會重跑')
            if st['phase'] != 'stopping':       # 已經收咗貨就唔好改口話喺第二度
                st['outputs'] = [list(x) for x in outputs]
                save(folder, st)
            rc = follow(folder, st, runner, args)
            args.result_record = st['record'] if st['phase'] == 'closed' else {}
            return rc
        if st and st['outcome'] == 'ok' and not getattr(args, 'new_attempt', False):
            say(f'單 {key} 已經做完，結果喺：' + '、'.join(local for _, local in st['outputs']) + '。真係要重跑先加 --new-attempt', loud=True)
            return ALREADY
        if gpu_window_clash(args):
            say('⛔ GPU 部機最耐會留到撞正式評分時段；遲啲再開，或者縮短 timeout／hold-seconds', loud=True)
            return REFUSED
        st = {'key': key, 'run_id': f'{key}-{uuid.uuid4().hex[:8]}', 'session': session, 'phase': 'creating', 'outcome': None, 'error': None,
              'title': args.title, 'endpoint': None, 'before': [], 'suspects': [], 'timeout': args.timeout, 'hold': hold_seconds(args),
              'outputs': [list(x) for x in outputs], 'beat': None, 'launch_tries': 0, 'fetch_fails': 0, 'record': {**record, 'ts': time.time()}}
        remote = Remote(folder, st, runner)
        found = remote.machines()
        if found is None:
            say('⛔ 而家連唔到 Colab，未開機', loud=True)
            return FAILED
        st['before'] = [where for _, where in found]
        st['record']['cu_before'] = delegate.read_colab_usage(runner=runner)
        write_remote_code(folder, st, wrapper)
        save(folder, st)                   # 先寫低部機叫咩名，先開機
        try:
            error = prepare(folder, st, remote, args, gpu_list, steps, runner)
        except BaseException:              # Ctrl-C 之類：未開工就唔好留低部機
            if st['phase'] in ('creating', 'preparing'):
                fail(folder, st, remote, '開工之前俾人中止')
            raise
        rc = fail(folder, st, remote, error) if error else follow(folder, st, runner, args)
        args.result_record = st['record'] if st['phase'] == 'closed' else {}
        return rc


def prepare(folder, st, remote, args, gpu_list, steps, runner):
    """開機、裝保險絲、上載。回傳錯誤句；空 = 可以開工。"""
    call = runner or subprocess.run
    gpu_503 = st['record']['gpu_503'] = []
    stage = 'new'
    try:
        proc = job.open_machine(args, call, st['session'], gpu_list, gpu_503, runner)
        st['record']['gpu'] = args.gpu
        text = (proc.stderr or '') + (proc.stdout or '')
        if proc.returncode:
            # 明確拒絕（冇位、唔准開）先當冇開到；其他（尤其逾時）部機可能遲少少先出現
            st['refused'] = bool(re.search(r'\bHTTP\s+503\b|Allocation refused|Backend rejected|unsupported value', text, re.I))
            raise RuntimeError(text[-500:])
        st['phase'] = 'preparing'
        save(folder, st)
        callback = getattr(args, 'ownership_callback', None)
        if callback:
            callback(st['session'], time.time())
        remote.locate()                    # 記低 endpoint：本機登記冇咗都仲認得部機
        save(folder, st)
        stage = 'arm'
        for _ in range(LAUNCH_TRIES):
            armed, text = remote.run_code('arm.py', 'WC-ARMED')
            if armed:
                break
            _sleep(5)
        if not armed:
            raise RuntimeError('裝唔到自動收機保險絲，唔開工：' + text[-300:])
        for cmd in steps:
            stage = cmd[1]
            proc = job.run_step(cmd, call, args.timeout, runner)
            if proc.returncode:
                raise RuntimeError((proc.stderr or proc.stdout or '')[-500:])
        st['phase'] = 'launching'
        save(folder, st)
        return ''
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
        st['record']['error_stage'] = stage
        return f'{stage} 失敗：{exc}'


# ── 跟進 ──────────────────────────────────────────────────

def follow(folder, st, runner, args):
    remote = Remote(folder, st, runner)
    if st['phase'] == 'stopping':
        return close(folder, st, remote)
    if st['phase'] in ('creating', 'preparing'):
        return fail(folder, st, remote, '本機喺開工之前死咗，程式未行過')
    wait = getattr(args, 'wait_seconds', None)
    limit = _mono() + (st['timeout'] + 1800 if wait is None else wait)
    try:
        return watch(folder, st, remote, limit, max(10, getattr(args, 'poll_seconds', None) or 120))
    except Failed as exc:
        return fail(folder, st, remote, str(exc))


def watch(folder, st, remote, limit, poll):
    if st['phase'] == 'launching':
        launch(st, remote)
    beat_at = st.get('beat_at', _mono())
    if _mono() < beat_at:
        beat_at = _mono()
    stale, missed = st.get('stale', 0), st.get('missed', 0)
    gone_at = st.get('gone_at')
    gone = 0
    while True:
        doc, doubt = remote.status(), False
        if doc is not None:
            missed = gone = 0
            gone_at = None
            if st['phase'] == 'launching':
                st['phase'] = 'running'
                save(folder, st)
            if doc['phase'] == 'finished':
                if collect(folder, st, remote, doc):
                    return close(folder, st, remote)
            elif doc['beat'] != st['beat']:
                st['beat'], beat_at, stale = doc['beat'], _mono(), 0
                save(folder, st)
                if doc.get('elapsed', 0) > st['timeout'] + 900:
                    raise Failed('逾時都未停到程式，直接停機')
            elif not 0 <= _mono() - beat_at or _mono() - beat_at < STALE_SECONDS:
                doubt = True
            else:
                state = remote.probe()
                if state in LOST:
                    raise Failed(LOST[state])
                doubt = state == 'finished'            # 啱啱寫完：下一圈就讀到
                if state == 'alive':
                    stale, beat_at = stale + 1, _mono()
                    if stale >= STALE_LIMIT:
                        raise Failed('心跳一直唔郁，放棄')
        else:
            where = remote.locate()
            missed = missed + 1 if where == 'listed' else 0
            now = _mono()
            if where == 'gone':
                if gone_at is None or now < gone_at:
                    gone_at = now
                gone = 2 if now - gone_at >= CONFIRM_SECONDS else 1
            else:
                gone, gone_at = 0, None
            doubt = bool(gone) or where == 'listed'
            if gone >= 2:
                # 上次已經攞齊、未寫低就死機：本機檔對得上指紋就唔使部機
                if st.get('result') and collect(folder, st, remote, st['result']):
                    return close(folder, st, remote)
                raise Failed('部機已經俾 Colab 收返，攞唔到結果（唔會自動重跑）')
            if where == 'orphan':
                raise Failed('本機冇咗部機嘅登記，連唔返入去')
            if missed >= 2:
                state = remote.probe()
                if state == 'absent' and st['phase'] == 'launching' and st['launch_tries'] < LAUNCH_TRIES:
                    launch(st, remote)
                    missed = 0
                elif state in LOST:
                    if missed >= 4:                    # 啱啱開工、pid 未寫都會見到 dead，驗多兩次先算
                        raise Failed(LOST[state])
                else:
                    doubt = False
        st.update(beat_at=beat_at, stale=stale, missed=missed, gone_at=gone_at)
        save(folder, st)
        if _mono() >= limit:
            tail = (doc or {}).get('tail', '').strip().splitlines()[-1:]
            say(f"⏳ 單 {st['key']} 未收尾，部機（{st['session']}）" + ('仲開緊' if doc else '而家讀唔到，多數係斷線，唔當失敗') + (f'；最後輸出：{tail[0][:200]}' if tail else '')
                + f"。之後行：python3 .agents/scripts/colab_job.py resume --job {st['key']}")
            return PENDING
        _sleep(max(0, min(limit - _mono(), CONFIRM_SECONDS if gone else (min(poll, CONFIRM_SECONDS) if doubt else poll))))


def launch(st, remote):
    """送開工指令。收唔到回覆唔代表冇開到，一律由之後讀狀態決定；遠端有鎖，送多次都只行一次。"""
    st['launch_tries'] += 1
    save(remote.folder, st)
    remote.run_code('launch.py', 'WC-LAUNCHED')
    _sleep(5)


def collect(folder, st, remote, doc):
    """收結果。True = 全部對齊；False = 暫時攞唔到，下一轉再試。"""
    if st.get('result') is None:
        st['result'] = doc
        save(folder, st)
    log = doc.get('log') or {}
    if log.get('sha256') and not fetch(remote, log, folder / 'stdout.log'):
        say('⚠️ 程式輸出記錄未攞到', loud=True)
    if doc.get('error') or doc.get('timed_out') or doc.get('exit_code') != 0:
        last = (doc.get('tail') or '').strip()[-500:]
        raise Failed(('夠鐘未做完，已經停咗程式' if doc.get('timed_out') else
                      f"程式失敗（結束碼 {doc.get('exit_code')}{'；' + doc['error'] if doc.get('error') else ''}）") + (f'：{last}' if last else ''))
    manifest = {item['remote']: item for item in doc['outputs']}
    absent = [name for name, _ in st['outputs'] if not manifest.get(name, {}).get('sha256')]
    if absent:
        raise Failed('程式話成功，但冇寫到結果：' + '、'.join(absent))
    staged = []
    for _, local in st['outputs']:
        dest = Path(local)
        if dest.is_symlink() or (dest.exists() and not dest.is_file()):
            raise Failed(f'結果目的地唔係普通檔案：{dest}')
    try:
        for name, local in st['outputs']:
            dest = Path(local)
            part = dest.with_name(f'.{dest.name}.{st.get("run_id", "result")}.staged')
            try:
                existing = job.inspect_result(dest)
                if (existing['bytes'], existing['sha256']) == (manifest[name]['bytes'], manifest[name]['sha256']):
                    shutil.copyfile(dest, part)
            except (OSError, ValueError):
                pass
            if not fetch(remote, manifest[name], part):
                st['fetch_fails'] += remote.locate() == 'listed'       # 斷線唔計
                save(folder, st)
                if st['fetch_fails'] >= FETCH_LIMIT:
                    raise Failed(f'結果一直攞唔齊或者對唔上指紋：{name}')
                return False
            staged.append((part, dest))
        backups, replaced = [], []
        try:
            for _, dest in staged:
                backup = dest.with_name(f'.{dest.name}.{uuid.uuid4().hex}.backup') if dest.exists() else None
                if backup is not None:
                    shutil.copy2(dest, backup)
                backups.append((dest, backup))
            for part, dest in staged:
                os.replace(part, dest)
                replaced.append(dest)
        except OSError as exc:
            errors = []
            for dest, backup in reversed(backups):
                if dest in replaced:
                    try:
                        if backup is None:
                            dest.unlink(missing_ok=True)
                        else:
                            os.replace(backup, dest)
                    except OSError as rollback_error:
                        errors.append(f'{dest}: {rollback_error}，備份 {backup}')
            raise Failed(f'寫入結果失敗：{exc}' + ('；復原失敗：' + '；'.join(errors) if errors else '')) from exc
        finally:
            for dest, backup in backups:
                if backup is not None and backup.exists() and dest not in replaced:
                    backup.unlink(missing_ok=True)
        for _, backup in backups:
            if backup is not None:
                backup.unlink(missing_ok=True)
    finally:
        for _, local in st['outputs']:
            dest = Path(local)
            dest.with_name(f'.{dest.name}.{st.get("run_id", "result")}.staged').unlink(missing_ok=True)
    st['outcome'] = 'ok'
    return True


def fetch(remote, item, dest):
    """下載去旁邊嘅暫存檔，大細同 sha256 對齊先換上去；已經齊嘅唔會再攞。"""
    def matches(path):
        try:
            got = job.inspect_result(path)
        except (OSError, ValueError):
            return False
        return (got['bytes'], got['sha256']) == (item['bytes'], item['sha256'])

    if matches(dest):
        return True
    part = dest.with_name(f'.{dest.name}.{uuid.uuid4().hex}.part')
    try:
        if not remote.download(item['remote'], part, timeout=max(900, item['bytes'] // 20000)) or not matches(part):
            return False
        with part.open('rb') as stream:
            os.fsync(stream.fileno())
        os.replace(part, dest)
        return True
    except OSError as exc:
        say(f'⚠️ 寫唔到 {dest}：{exc}', loud=True)
        return False
    finally:
        part.unlink(missing_ok=True)


# ── 收尾 ──────────────────────────────────────────────────

def fail(folder, st, remote, error):
    st['error'] = st['error'] or error
    if st['phase'] == 'creating':
        # 開機嗰下斷咗：部機可能遲啲先出現。明確拒絕就睇一次；否則守到開機時限完（守過一次就唔使再守）。
        refused = st.get('refused', False)
        limit = _mono() + (0 if refused or st.get('settled') else job.NEW_TIMEOUT_MAX)
        while (where := remote.locate(stop_ok=refused)) not in ('listed', 'orphan') and _mono() < limit:
            _sleep(30)
        st['settled'] = where != 'unknown'
        if where in ('suspect', 'unknown'):
            save(folder, st)
            say(f"🚨 核實唔到開機嗰下有冇開咗部機（單 {st['key']}，名 {st['session']}）：{st['error']}", loud=True)
            warn_suspects(st)
            say(f"網絡返嚟再行：python3 .agents/scripts/colab_job.py resume --job {st['key']}", loud=True)
            return LEAK
        if where == 'gone':
            st['outcome'] = 'failed'
            return close(folder, st, remote)
    st['outcome'] = 'failed'
    return close(folder, st, remote)


def warn_suspects(st):
    for endpoint in st['suspects']:
        say(f'🚨 多咗一部認唔到嘅機，可能燒緊額度：colab stop -s {endpoint}（先確認唔係其他人用緊）', loud=True)


def close(folder, st, remote):
    """停機兼核實；核實到先收單同記帳。"""
    st['phase'] = 'stopping'
    save(folder, st)
    confirmations = 0
    stops = 0
    for attempt in range(5):
        if attempt:
            _sleep(CONFIRM_SECONDS)
        where = remote.locate()
        if where == 'gone':
            confirmations += 1
            if confirmations >= 2:
                break
            continue
        confirmations = 0
        if stops >= 3:
            break
        stops += 1
        target = st['endpoint'] if where == 'orphan' else st['session']
        remote.call('stop', '-s', target)
    if confirmations < 2:
        say(f"🚨 停機未核實：單 {st['key']}，部機 {st['session']}（{st.get('endpoint') or '編號不明'}）可能仲開緊、燒緊額度。", loud=True)
        say(f"網絡返嚟即刻行：python3 .agents/scripts/colab_job.py resume --job {st['key']}；或者 colab sessions／colab stop -s {st['session']}", loud=True)
        warn_suspects(st)
        return LEAK
    return settle(folder, st, remote.runner)


def settle(folder, st, runner):
    outputs = []
    if st['outcome'] == 'ok':
        done = {item['remote']: item for item in st['result']['outputs']}
        for name, local in st['outputs']:
            try:
                found = job.inspect_result(Path(local))
                if (found['bytes'], found['sha256']) != (done[name]['bytes'], done[name]['sha256']):
                    raise ValueError('result mismatch')
            except (OSError, ValueError, KeyError):
                say(f'⛔ 本機結果遺失或者已改動：{local}', loud=True)
                return FAILED
        outputs = [{'path': local, 'bytes': done[name]['bytes'], 'sha256': done[name]['sha256']} for name, local in st['outputs']]
    ok = st['outcome'] == 'ok'
    record = {'session_name': st['session'], 'owned': st['endpoint'] is not None, 'unverified': False, 'detached': st['key'], 'detached_attempt': st['run_id'], 'error_stage': None if ok else 'exec', 'gpu': None, 'gpu_503': [],
              **st['record'], 'seconds': round(time.time() - st['record']['ts'], 1), 'execution_ok': ok,
              'cu_after': delegate.read_colab_usage(runner=runner), 'ok': ok, 'error': st['error'], 'outputs': outputs}
    st['record'] = record
    try:
        job.append_ledger(record)
    except OSError as exc:
        say(f'⛔ 記帳失敗：{exc}', loud=True)
        return FAILED                      # 留喺 stopping，下次 resume 再記
    st['phase'] = 'closed'
    save(folder, st)
    say(f"完成：單 {st['key']}，部機已停" if ok else f"⛔ 單 {st['key']}：{st['error']}；部機已停", loud=not ok)
    return OK if ok else FAILED


# ── 指令 ──────────────────────────────────────────────────

def command(args, runner=None):
    if args.command == 'abandon' and not getattr(args, 'job', ''):
        say('⛔ 放棄必須指定單號', loud=True)
        return REFUSED
    if getattr(args, 'job', '') and not re.fullmatch(r'[0-9a-f]{16}', args.job):
        say('⛔ 單號唔啱格式', loud=True)
        return REFUSED
    folders = [root() / args.job] if getattr(args, 'job', '') else sorted(p.parent for p in root().glob('*/state.json'))
    if getattr(args, 'job', '') and not (folders[0] / 'state.json').exists():
        say(f'⛔ 冇呢張單：{args.job}', loud=True)
        return REFUSED
    if args.command == 'detached':
        worst = OK
        for folder in folders:
            try:
                st = load(folder)
                if not isinstance(st, dict) or 'title' not in st or st.get('phase') not in ('creating', 'preparing', 'launching', 'running', 'stopping', 'closed'):
                    raise ValueError('invalid state')
            except (OSError, ValueError) as exc:
                say(f'⛔ 單 {folder.name} 狀態損壞：{exc}', loud=True)
                worst = max(worst, LEAK)
                continue
            say(f"{st['key']}  {st['phase']}/{st['outcome'] or '-'}  {st['session']}  {st['title']}  {st['error'] or ''}")
        return worst
    worst = OK
    for folder in folders:
        with locked(folder) as mine:
            if not mine:
                say(f'單 {folder.name} 有另一個程序跟緊')
                worst = max(worst, PENDING)
                continue
            try:
                st = load(folder)
            except (OSError, ValueError) as exc:
                say(f'⛔ 單 {folder.name} 狀態損壞：{exc}', loud=True)
                worst = max(worst, LEAK)
                continue
            if st['phase'] == 'closed':
                if getattr(args, 'job', '') and st['outcome'] != 'ok':
                    worst = max(worst, FAILED)
                continue
            try:
                if args.command == 'abandon':
                    st.update(outcome='failed', error=st['error'] or '人手放棄')
                    rc = settle(folder, st, runner) if args.confirm_stopped else fail(folder, st, Remote(folder, st, runner), st['error'])
                else:
                    rc = follow(folder, st, runner, args)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                say(f'🚨 單 {folder.name} 處理失敗，部機狀態未核實：{exc}', loud=True)
                rc = LEAK
            worst = max(worst, rc)
    return worst
