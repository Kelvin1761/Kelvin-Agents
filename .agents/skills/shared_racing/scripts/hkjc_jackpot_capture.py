"""One public HKJC meeting summary. No login, selections, pricing or settlement.

The server date is for the page, not an upstream timestamp for its content.
This is a local observation and cannot establish an independently witnessed quote.
"""
from __future__ import annotations

import hashlib
import json
from itertools import islice
import os
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from hkjc_jackpot_summary import parse_summary

SKILLS = Path(__file__).resolve().parents[2]
if str(SKILLS) not in sys.path:
    sys.path.insert(0, str(SKILLS))
from shared_wong_choi.immutable_snapshot import bounded_regular_read  # noqa: E402
from shared_wong_choi.learning_racing_time import parse_hkjc_card  # noqa: E402

URL = 'https://racing.hkjc.com/zh-hk/local/info/summary'
HK = ZoneInfo('Asia/Hong_Kong')
UTC = timezone.utc
MAX_BYTES = 256 * 1024
SCHEMA = 'hkjc-jackpot-observation/v1'
VENUE = {'ShaTin': '沙田', 'Sha Tin': '沙田', 'HappyValley': '跑馬地',
         'Happy Valley': '跑馬地', '沙田': '沙田', '跑馬地': '跑馬地'}


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError('duplicate key')
        out[key] = value
    return out


def _when(value):
    if isinstance(value, str):
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', value):
            raise ValueError('invalid timestamp format')
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError('aware time required')
    return value.astimezone(UTC)


def _folder(path):
    path = Path(path)
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError('expected direct absolute path')
    return path


def _meeting_identity(folder):
    folder = _folder(folder)
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2})[_ ](ShaTin|Sha Tin|HappyValley|Happy Valley|沙田|跑馬地)(?: \((?:Kelvin|Heison)\))?', folder.name)
    if not match:
        raise ValueError('unknown race meeting')
    return date.fromisoformat(match[1]), VENUE[match[2]]


def _schedule(folder):
    folder = _folder(folder)
    day, venue = _meeting_identity(folder)
    path = folder / 'Extraction_Readiness.json'
    source = bounded_regular_read(path, MAX_BYTES)
    check = json.loads(source, object_pairs_hook=_unique)
    count, rows = check['expected_races'], check['races']
    if (type(count) is not int or not 6 <= count <= 14 or not isinstance(rows, list)
            or len(rows) != count or check['meeting_date'].replace('/', '-') != day.isoformat()
            or any(not isinstance(x, dict) or type(x.get('race')) is not int
                   or x.get('racecard_ok') is not True for x in rows)
            or {x['race'] for x in rows} != set(range(1, count + 1))):
        raise ValueError('racecard inventory incomplete')
    cards = [folder / (day.strftime('%m-%d') + f' Race {i} 排位表.md') for i in range(1, count + 1)]
    if set(folder.glob('* Race * 排位表.md')) != set(cards):
        raise ValueError('ambiguous card list')
    starts = [parse_hkjc_card(bounded_regular_read(card, MAX_BYTES), f'{day.isoformat()}_{venue}', i)
              for i, card in enumerate(cards, 1)]
    if (any(a >= b for a, b in zip(starts, starts[1:]))
            or bounded_regular_read(path, MAX_BYTES) != source):
        raise ValueError('inconsistent schedule')
    return day, venue, starts


def _validate_impl(data, folder, now):
    now = _when(now)
    if (not isinstance(data, dict) or data.get('schema') != SCHEMA or data.get('url') != URL
            or type(data.get('status')) is not int or data['status'] != 200 or data.get('independent_time_proof') is not False
            or not isinstance(data.get('body'), str) or data.get('sha256') != _sha(data['body'].encode())):
        raise ValueError('unverified source')
    if len(data['body'].encode('utf-8')) > MAX_BYTES:
        raise ValueError('oversized body')
    day, venue, starts = _schedule(folder)
    before, observed = _when(data['requested_at']), _when(data['observed_at'])
    server_text = data['server_date']
    if not isinstance(server_text, str):
        raise ValueError('invalid server date')
    server = _when(parsedate_to_datetime(server_text))
    if format_datetime(server, usegmt=True) != server_text:
        raise ValueError('invalid server date')
    if (not before <= observed <= now or observed >= starts[0] or observed - before > timedelta(seconds=75)
            or not before - timedelta(seconds=5) <= server <= observed + timedelta(seconds=5)
            or before.astimezone(HK).date() != day or now.astimezone(HK).date() != day):
        raise ValueError('not a race-day pre-start observation')
    summary = parse_summary(data['body'], day=day.isoformat(), venue=venue, races=len(starts))
    if _when(summary['first_race_at']) != starts[0]:
        raise ValueError('first start disagrees with racecard')
    return {**summary, 'observed_at': observed.isoformat(), 'pre_race_observation': True,
            'starts': {str(i): int(start.timestamp()) for i, start in enumerate(starts, 1)}}


def _validate(data, folder, now):
    """Untrusted receipt and schedule errors have one fail-closed contract."""
    try:
        return _validate_impl(data, folder, now)
    except (KeyError, TypeError, AttributeError, OverflowError, UnicodeError, OSError) as exc:
        raise ValueError('invalid receipt or meeting') from exc


def _archive(root, folder):
    day, venue = _meeting_identity(folder)
    return _folder(_folder(root) / 'hkjc_jackpots' / f'{day.isoformat()}_{venue}')


def _stamp(obs):
    return _when(obs).strftime('%Y%m%dT%H%M%S%fZ')


def save_observation(folder, data, *, root, now):
    """Create an immutable receipt. Never silently replace a previous observation."""
    folder = Path(folder)
    summary = _validate(data, folder, now)
    base = _archive(root, folder)
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    if len(raw) > MAX_BYTES:
        raise ValueError('oversized response')
    name = _stamp(data['observed_at']) + '-' + _sha(raw) + '.json'
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    _folder(base)
    with tempfile.NamedTemporaryFile(dir=base, suffix='.tmp', delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            try:
                os.link(temp, base / name)
            except FileExistsError:
                if bounded_regular_read(base / name, MAX_BYTES) != raw:
                    raise ValueError('receipt conflict')
        finally:
            temp.unlink(missing_ok=True)
    return summary


def _read_summary(folder, *, root, now):
    """Recheck the current meeting against the latest receipt. No fallback to stale amounts."""
    folder = Path(folder)
    _when(now)
    base = _archive(root, folder)
    if not base.is_dir():
        return None

    def newest():
        names = sorted(islice(base.glob('*.json'), 65), reverse=True)
        if not names:
            return None
        if (len(names) > 64 or any(not re.fullmatch(r'[0-9]{8}T[0-9]{12}Z-[0-9a-f]{64}\.json', n.name)
                                  or n.is_symlink() for n in names)
                or len(names) > 1 and names[0].name[:22] == names[1].name[:22]):
            raise ValueError('ambiguous observations')
        return names[0]

    latest = newest()
    if latest is None:
        return None
    raw = bounded_regular_read(latest, MAX_BYTES)
    data = json.loads(raw, object_pairs_hook=_unique)
    if latest.name != _stamp(data['observed_at']) + '-' + _sha(raw) + '.json':
        raise ValueError('observation changed')
    summary = _validate(data, folder, now)
    if newest() != latest or bounded_regular_read(latest, MAX_BYTES) != raw:
        raise ValueError('concurrent change')
    return summary


def read_summary(folder, *, root, now):
    """Recheck latest receipt; malformed newest receipts never fall back."""
    try:
        return _read_summary(folder, root=root, now=now)
    except (KeyError, TypeError, AttributeError, OverflowError, UnicodeError, OSError) as exc:
        raise ValueError('invalid receipt or meeting') from exc


def capture(folder, *, root):
    """One isolated, public site visit in Hong Kong time."""
    from playwright.sync_api import sync_playwright

    def allow(route):
        address = urlsplit(route.request.url)
        if (address.scheme == 'https' and (address.hostname or '').endswith('.hkjc.com')
                and route.request.resource_type in {'document', 'script', 'xhr', 'fetch', 'stylesheet', 'font'}):
            route.continue_()
        else:
            route.abort()

    folder = Path(folder)
    day, _, starts = _schedule(folder)
    now = datetime.now(UTC)
    if now.astimezone(HK).date() != day or now >= starts[0]:
        raise ValueError('outside capture window')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(locale='zh-HK', timezone_id='Asia/Hong_Kong', service_workers='block')
            ctx.route('**/*', allow)
            page = ctx.new_page()
            start = datetime.now(UTC)
            resp = page.goto(URL, wait_until='domcontentloaded', timeout=30_000)
            if not resp or resp.status != 200 or resp.url != URL or page.url != URL:
                raise ValueError('unexpected summary response')
            page.get_by_text('預計派彩', exact=True).first.wait_for(timeout=18_000)
            body = page.locator('body').inner_text(timeout=4000)
            if page.url != URL:
                raise ValueError('summary redirected')
            data = dict(schema=SCHEMA, requested_at=start.isoformat(), observed_at=datetime.now(UTC).isoformat(),
                        url=page.url, sha256=_sha(body.encode()), body=body, status=resp.status,
                        server_date=resp.header_value('date'), independent_time_proof=False)
        finally:
            browser.close()
    return save_observation(folder, data, root=root, now=datetime.now(UTC))


def _guard_capture_group(owner, limit):
    """The isolated worker must not outlive a killed lineup process."""
    import signal
    import threading
    import time
    pid = os.getpid()
    if (owner <= 1 or owner != os.getppid() or pid != os.getpgrp() or pid != os.getsid(0)
            or not 0 < limit <= 55):
        raise ValueError('invalid capture supervisor')
    deadline = time.monotonic() + limit

    def monitor():
        while os.getppid() == owner and time.monotonic() < deadline:
            time.sleep(0.25)
        # Never accept a process group from an argument or environment variable.
        if os.getpgrp() == pid and os.getsid(0) == pid:
            os.killpg(pid, signal.SIGKILL)

    threading.Thread(target=monitor, name='capture-deadline', daemon=True).start()


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--owner-pid', type=int)
    parser.add_argument('--limit', type=float, default=55)
    args = parser.parse_args()
    if args.owner_pid is not None:
        _guard_capture_group(args.owner_pid, args.limit)
    value = capture(args.folder, root=args.root)
    print(json.dumps({'observation': value['observed_at'],
                      'pools': {k: len(v) for k, v in value['pools'].items()}}, ensure_ascii=False))
