"""Detached, best-effort publication of today's Benter previews."""
import argparse
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from wongchoi_paths import control_state_root, AU_RACING, HK_RACING
sys.path.insert(0, str(Path(__file__).resolve().parent))
from racing_telegram import send_message
sys.path.insert(0, str(ROOT / 'Horse_Racing_Dashboard/backend'))

LOG = logging.getLogger(__name__)
DASHBOARD = ROOT / 'Horse_Racing_Dashboard'


def find_npx():
    """Find npx alongside a working Node >=20, preferring PATH over nvm."""
    candidates = []
    node = shutil.which('node')
    npx = shutil.which('npx')
    if node and npx:
        candidates.append((Path(node), Path(npx)))
    versions = Path.home() / '.nvm/versions/node'
    def version_key(path):
        match = re.fullmatch(r'v(\d+)\.(\d+)\.(\d+)', path.name)
        return tuple(map(int, match.groups())) if match else (0, 0, 0)
    for version in sorted(versions.glob('v*'), key=version_key, reverse=True):
        if version_key(version)[0] >= 20:
            candidates.append((version / 'bin/node', version / 'bin/npx'))
    for node_path, npx_path in candidates:
        if not os.access(node_path, os.X_OK) or not os.access(npx_path, os.X_OK):
            continue
        try:
            result = subprocess.run([str(node_path), '-p', 'process.versions.node.split(".")[0]'],
                                    capture_output=True, text=True, timeout=5, check=True)
            if int(result.stdout.strip()) >= 20:
                return str(npx_path), str(node_path.parent)
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    raise RuntimeError('Node >=20 and npx not found')


def wrangler_version():
    try:
        package = json.loads((DASHBOARD / 'package.json').read_text(encoding='utf-8'))
        version = package['devDependencies']['wrangler'].lstrip('^~')
        if not re.fullmatch(r'\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?', version):
            raise ValueError('invalid version')
        return version
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise RuntimeError('Pinned Wrangler version not found') from exc


def previews():
    """Yield per-venue projections, using each racing jurisdiction's local day."""
    for platform, root, zone in (('au', Path(AU_RACING), 'Australia/Sydney'),
                                 ('hkjc', Path(HK_RACING), 'Asia/Hong_Kong')):
        day = datetime.now(ZoneInfo(zone)).date().isoformat()
        paths = [root / 'AU_Benter_Preview.json'] if platform == 'au' else root.glob(f'{day}_*/HKJC_Benter_Preview.json')
        for path in paths:
            try:
                payload = json.loads(path.read_text(encoding='utf-8'))
                if payload.get('day') != day or not isinstance(payload.get('races'), list):
                    continue
                grouped = {}
                for row in payload['races']:
                    meeting = row.get('meeting', '')
                    if not isinstance(meeting, str) or not (meeting.startswith(day + '_') or meeting.startswith(day + ' ')):
                        continue
                    venue = re.sub(r'\s+Race\s+\d+.*$', '', meeting[11:], flags=re.I)
                    if platform == 'hkjc':
                        venue = {'沙田': 'ShaTin', 'Sha Tin': 'ShaTin', '跑馬地': 'HappyValley', 'Happy Valley': 'HappyValley'}.get(venue, venue)
                    if venue and ':' not in venue:
                        grouped.setdefault(venue, []).append(row)
                for venue, races in grouped.items():
                    yield platform, day, venue, dict(payload, races=races)
            except (OSError, ValueError, TypeError, AttributeError):
                continue



def save_state(path, state):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.benter-kv-')
    try:
        with os.fdopen(fd, 'w') as output:
            json.dump(state, output, ensure_ascii=False)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def notify(message):
    if os.environ.get('WC_TELEGRAM_DISABLE'):
        return False
    try:
        result = send_message(message, audience='primary')
        return result.get('ok', False) and result.get('status') == 'sent'
    except Exception as exc:
        LOG.warning('Benter KV notification failed: %s', type(exc).__name__)
        return False


def flush():
    if os.environ.get('WC_BENTER_KV_PUSH') != '1' or os.environ.get('WC_BENTER_KV_DISABLE') or os.environ.get('WC_TELEGRAM_DISABLE'):
        return
    try:
        path = control_state_root() / 'runtime_cache' / 'benter_kv_state.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.with_suffix('.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            state = json.loads(path.read_text()) if path.exists() else {}
            pending, sent = state.setdefault('pending', {}), state.setdefault('sent', {})
            # Pending entries are rebuilt from live previews; stale days cannot be sent.
            pending.clear()
            for platform, day, venue, payload in previews():
                key = f'benter:{platform}:{day}:{venue}'
                content = dict(payload)
                content.pop('pushed_at', None)
                content.pop('version', None)
                encoded = json.dumps(content, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
                digest = hashlib.sha256(encoded.encode()).hexdigest()
                if sent.get(key) != digest:
                    pending[key] = {'hash': digest, 'payload': content}
            now = time.time()
            day = datetime.now(timezone.utc).date().isoformat()
            if state.get('day') != day:
                state['day'], state['count'] = day, 0
            if pending and state['count'] >= 400:
                LOG.warning('Benter KV daily limit reached')
            elif pending and now >= state.get('next_retry_at', 0) and now >= state.get('last_attempt_at', 0) + 300:
                keys = sorted(pending)
                last = state.get('last_target', '')
                target = next((key for key in keys if key > last), keys[0])
                state['last_target'] = target
                item = pending[target]
                value = dict(item['payload'], version=item['hash'][:12], pushed_at=datetime.now(timezone.utc).isoformat())
                state['last_attempt_at'] = now
                state['count'] += 1
                save_state(path, state)
                try:
                    version = wrangler_version()
                    npx, node_dir = find_npx()
                    env = dict(os.environ, PATH=node_dir + os.pathsep + os.environ.get('PATH', ''))
                    subprocess.run([npx, '--yes', f'wrangler@{version}', 'kv', 'key', 'put', '--binding', 'WC_STATE', '--remote', target,
                                    json.dumps(value, ensure_ascii=False, separators=(',', ':'))],
                                   cwd=DASHBOARD, env=env, timeout=30, check=True, capture_output=True)
                except Exception as exc:
                    failures = min(state.get('failures', 0) + 1, 10)
                    state['failures'] = failures
                    state['next_retry_at'] = now + min(300 * 2 ** (failures - 1), 86400)
                    stderr = getattr(exc, 'stderr', None) or b''
                    if isinstance(stderr, bytes):
                        stderr = stderr.decode('utf-8', errors='replace')
                    state['last_stderr'] = str(stderr)[-500:]
                    missing = (isinstance(exc, FileNotFoundError) or
                               isinstance(exc, RuntimeError) and
                               ('not found' in str(exc).lower() or 'missing' in str(exc).lower()))
                    reason = ('missing_node_or_wrangler' if missing else
                              f'{type(exc).__name__}:{getattr(exc, "returncode", "")}')
                    state['last_failure_reason'] = reason
                    save_state(path, state)
                    alerts = state.setdefault('alert_days', {})
                    if (failures >= 3 or missing) and alerts.get(reason) != day:
                        if notify(f'⚠️ Benter KV 推送失敗（{reason}，連續 {failures} 次）。請檢查推送狀態。'):
                            alerts[reason] = day
                            state['alert_active'] = True
                    LOG.warning('Benter KV push failed: %s', type(exc).__name__)
                else:
                    sent[target] = item['hash']
                    del pending[target]
                    state['failures'] = 0
                    state['next_retry_at'] = 0
            if state.get('alert_active') and state.get('failures') == 0:
                if notify('✅ Benter KV 推送已恢復。'):
                    state['alert_active'] = False
            save_state(path, state)
    except Exception as exc:
        LOG.warning('Benter KV flush unavailable: %s', type(exc).__name__)


def spawn_flush():
    if os.environ.get('WC_BENTER_KV_PUSH') != '1' or os.environ.get('WC_BENTER_KV_DISABLE') or os.environ.get('WC_TELEGRAM_DISABLE'):
        return
    try:
        subprocess.Popen([sys.executable, __file__, '--flush'], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        LOG.warning('Benter KV spawn unavailable: %s', type(exc).__name__)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--flush', action='store_true', required=True)
    parser.parse_args()
    flush()
