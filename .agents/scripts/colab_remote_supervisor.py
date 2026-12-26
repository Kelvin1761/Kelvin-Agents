"""喺 Colab 部機度行嘅看守程式（只用標準庫；由 `colab_detached.py` 傳上去，唔好喺本機直接行）。

`run`：開研究程式做獨立程序，隔一排寫心跳，夠鐘自己停，最後一次過（atomic）寫低結束碼同每個結果檔嘅大細／sha256。
`fuse`：保險絲，同 `run` 分開兩個程序。冇開工、完咗冇人嚟收、或者看守死咗，夠鐘就叫 Colab 收返部機。

時間全部用部機自己嘅 monotonic 鐘，本機同雲端嘅時鐘差幾多都冇關係。
"""
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time

LOG_KEEP = 5 * 1024 * 1024
KILL_GRACE = 20


def write_json(path, obj):
    tmp = f'{path}.tmp-{os.getpid()}'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def tail(path, size):
    try:
        with open(path, 'rb') as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - size))
            return f.read()
    except OSError:
        return b''


def describe(path):
    """結果檔嘅大細同 sha256；冇檔、連結或者特殊檔一律當冇。"""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return {'remote': path, 'missing': True}
        digest, size = hashlib.sha256(), 0
        with open(path, 'rb') as f:
            for block in iter(lambda: f.read(1024 * 1024), b''):
                digest.update(block)
                size += len(block)
        return {'remote': path, 'bytes': size, 'sha256': digest.hexdigest()}
    except OSError:
        return {'remote': path, 'missing': True}


def kill_group(pid, sig):
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def supervise(base, cfg):
    status_path, log = f'{base}/status.json', f'{base}/stdout.log'
    started = time.monotonic()
    status = {'run_id': cfg['run_id'], 'phase': 'running', 'beat': 0}

    def beat():
        status.update(beat=status['beat'] + 1, elapsed=round(time.monotonic() - started, 1),
                      tail=tail(log, 2000).decode('utf-8', 'replace'))
        try:
            write_json(status_path, status)
        except OSError as exc:            # 碟滿之類：唔好連看守都死埋
            print('heartbeat write failed:', exc, flush=True)

    with open(f'{base}/pid', 'w') as f:
        f.write(str(os.getpid()))
    final = {'exit_code': None, 'timed_out': False, 'outputs': []}
    child = None
    try:
        command = [sys.executable, '-u', f'{base}/wrapper.py']
        guard = shutil.which('timeout')
        if guard:                         # 看守自己死咗，研究程式都有第二個人計時停佢
            command = [guard, '-k', str(KILL_GRACE), str(cfg['timeout'] + 120), *command]
        with open(log, 'ab') as out:
            child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                     cwd=cfg.get('cwd', '/content'), start_new_session=True,
                                     env={**os.environ, 'MPLBACKEND': 'Agg'})
        while True:
            beat()
            left = cfg['timeout'] - (time.monotonic() - started)
            try:
                final['exit_code'] = child.wait(timeout=max(0.01, min(cfg['beat_seconds'], left)))
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() - started < cfg['timeout']:
                    continue
            final['timed_out'] = True
            kill_group(child.pid, signal.SIGTERM)
            try:
                final['exit_code'] = child.wait(timeout=KILL_GRACE)
            except subprocess.TimeoutExpired:
                kill_group(child.pid, signal.SIGKILL)
                final['exit_code'] = child.wait()
            break
        kill_group(child.pid, signal.SIGKILL)     # 留低嘅子程序可能仲寫緊結果；停晒先計 sha256
        kept = f'{base}/stdout-tail.log'
        with open(kept, 'wb') as f:
            f.write(tail(log, LOG_KEEP))
        final['log'] = describe(kept)
        final['outputs'] = [describe(p) for p in cfg['outputs']]
    except Exception as exc:  # noqa: BLE001 - 無論點都要寫低結局
        final['error'] = f'{type(exc).__name__}: {exc}'[:500]
        if child is not None:
            kill_group(child.pid, signal.SIGKILL)
    # 結束碼同清單同一次 atomic 寫入：本機見到 finished 就一定係成份齊。
    status.update(final, phase='finished')
    for _ in range(20):
        beat()
        try:
            with open(status_path, encoding='utf-8') as f:
                if json.load(f)['phase'] == 'finished':
                    return
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(cfg['beat_seconds'])


def release():
    """叫 Colab 收返部機（官方 `google.colab.runtime.unassign`）。回傳空字串 = 已經叫咗。"""
    try:
        from google.colab import runtime
    except Exception as exc:  # noqa: BLE001
        return f'{type(exc).__name__}: {exc}'
    try:
        runtime.unassign()
    except Exception as exc:  # noqa: BLE001 - 唔喺 notebook 入面，之後嗰句 JS 可能會拋錯；叫唔叫得成由重試兜底
        return f'{type(exc).__name__}: {exc}'
    return ''


def fuse(base, cfg):
    armed = time.monotonic()
    with open(f'{base}/fuse.pid', 'w', encoding='utf-8') as stream:
        stream.write(str(os.getpid()))
    launched = finished = None
    while True:
        now = time.monotonic()
        if launched is None and os.path.isdir(f'{base}/launched'):
            launched = now
        if finished is None and launched is not None:
            try:
                with open(f'{base}/status.json', encoding='utf-8') as f:
                    finished = now if json.load(f)['phase'] == 'finished' else None
            except (OSError, ValueError, KeyError):
                pass
        if ((launched is None and now - armed >= cfg['prelaunch_seconds'])
                or (finished is not None and now - finished >= cfg['hold_seconds'])
                or (launched is not None and now - launched >= cfg['timeout'] + 900 + cfg['hold_seconds'])):
            break
        time.sleep(cfg['beat_seconds'])
    for _ in range(12):
        print('release:', release() or 'requested', flush=True)
        time.sleep(cfg.get('release_retry_seconds', 600))


if __name__ == '__main__':
    BASE = os.path.dirname(os.path.abspath(__file__))
    with open(f'{BASE}/run.json', encoding='utf-8') as config:
        CFG = json.load(config)
    {'run': supervise, 'fuse': fuse}[sys.argv[1]](BASE, CFG)
