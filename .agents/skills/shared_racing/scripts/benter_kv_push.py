"""Detached, best-effort publication of today's Benter previews."""
import argparse
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from wongchoi_paths import control_state_root, AU_RACING, HK_RACING
sys.path.insert(0, str(ROOT / 'Horse_Racing_Dashboard/backend'))

LOG = logging.getLogger(__name__)
DASHBOARD = ROOT / 'Horse_Racing_Dashboard'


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
                    subprocess.run(['npx', 'wrangler', 'kv', 'key', 'put', '--binding', 'WC_STATE', '--remote', target,
                                    json.dumps(value, ensure_ascii=False, separators=(',', ':'))],
                                   cwd=DASHBOARD, timeout=30, check=True, capture_output=True)
                except Exception as exc:
                    failures = min(state.get('failures', 0) + 1, 10)
                    state['failures'] = failures
                    state['next_retry_at'] = now + min(300 * 2 ** (failures - 1), 86400)
                    LOG.warning('Benter KV push failed: %s', type(exc).__name__)
                else:
                    sent[target] = item['hash']
                    del pending[target]
                    state['failures'] = 0
                    state['next_retry_at'] = 0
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
