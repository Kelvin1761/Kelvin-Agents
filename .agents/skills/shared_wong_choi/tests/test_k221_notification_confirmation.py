"""K221：共用 notify_once 三態（unsent／pending／sent）、共用傳輸、field_health_sports 搬遷。"""
import io
import json
import sys
import threading
import urllib.error
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILLS))
sys.path.insert(0, str(SKILLS / 'shared_racing' / 'scripts'))
import racing_telegram as telegram  # noqa: E402

CONFIRMED = {'ok': True, 'status': 'sent', 'sent_parts': 1, 'total_parts': 1, 'sent_targets': 1}


@pytest.fixture(autouse=True)
def _state_root(tmp_path, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path / 'control'))


@pytest.fixture
def transport(monkeypatch):
    """假 send_message：replies 逐次決定結果，用完一律確認送達。"""
    sent, replies = [], []

    def send(text, **kw):
        sent.append((text, kw))
        out = replies.pop(0) if replies else dict(CONFIRMED)
        if isinstance(out, BaseException):
            raise out
        return out
    monkeypatch.setattr(telegram, 'send_message', send)
    return sent, replies


@pytest.fixture
def wire(monkeypatch):
    """真 send_message／send_document，只換 urlopen。"""
    monkeypatch.setattr(telegram, 'telegram_credentials', lambda: ('token', 'chat'))
    monkeypatch.setattr(telegram, 'telegram_targets', lambda audience='primary': ['chat'])
    monkeypatch.setattr(telegram, '_record_notice', lambda *args: None)
    monkeypatch.setattr(telegram.time, 'sleep', lambda s: None)
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    calls = []

    def install(*outcomes):
        queue = list(outcomes)

        def urlopen(request, timeout=0):
            calls.append(request)
            out = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(out, BaseException):
                if isinstance(out, urllib.error.URLError) and isinstance(out.reason, (OSError,)):
                    out.reason._telegram_connect_failure = True
                raise out
            return Response(json.dumps(out).encode() if isinstance(out, dict) else out)
        monkeypatch.setattr(telegram, '_open_post', urlopen)
    return calls, install


class Response:
    def __init__(self, body): self.body = body
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self): return self.body


# ── notify_once 核心三態 ──────────────────────────────────────────────────
def test_notify_once_sent_only_once(transport):
    sent, _ = transport
    assert telegram.notify_once('k', 'hello', audience='primary') == 'sent'
    assert telegram.notify_once('k', 'hello', audience='primary') == 'sent'
    assert len(sent) == 1
    assert sent[0][1]['retry_on_uncertain'] is False       # 共用入口永遠唔自動重試結果不明
    assert telegram.notice_status('k') == 'sent'


@pytest.mark.parametrize('status', ['disabled', 'dry_run', 'not_configured', 'rejected', 'empty_message'])
def test_definitely_unsent_is_retried_next_time(transport, status):
    sent, replies = transport
    replies.append({'ok': status in ('disabled', 'dry_run'), 'status': status, 'sent_parts': 0})
    assert telegram.notify_once('k', 'hello', audience='primary') == 'unsent'
    assert telegram.notice_status('k') == 'unsent'
    assert telegram.notify_once('k', 'hello', audience='primary') == 'sent'
    assert len(sent) == 2


@pytest.mark.parametrize('reply', [
    {'ok': False, 'status': 'request_failed', 'error': 'timed out'},
    {'ok': False, 'status': 'partial_failure', 'sent_parts': 1, 'total_parts': 2, 'sent_targets': 1},
    {'ok': True, 'status': 'sent', 'sent_parts': 1, 'total_parts': 2, 'sent_targets': 1},   # 自相矛盾
    {'ok': False, 'status': 'something_new'},                                                 # 唔識嘅狀態
    TimeoutError('boom'),                                                                     # 傳輸自己爆
])
def test_uncertain_stays_pending_and_is_not_resent(transport, reply):
    sent, replies = transport
    replies.append(reply)
    assert telegram.notify_once('k', 'hello', audience='primary') == 'pending'
    assert telegram.notify_once('k', 'hello', audience='primary') == 'pending'
    assert len(sent) == 1
    assert [p['key'] for p in telegram.pending_notices()] == ['k']


def test_real_dry_run_is_unsent(monkeypatch):
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    assert telegram.notify_once('k', 'hello', audience='primary', dry_run=True) == 'unsent'


def test_real_disabled_is_unsent(monkeypatch):
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', '1')
    assert telegram.notify_once('k', 'hello', audience='primary') == 'unsent'
    assert telegram.notice_status('k') == 'unsent'


def test_interrupted_send_leaves_pending(transport):
    """程序喺發送中途死（KeyboardInterrupt 之類）：檔案停喺 pending，下次唔會盲目重發。"""
    sent, replies = transport
    replies.append(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        telegram.notify_once('k', 'hello', audience='primary')
    assert telegram.notify_once('k', 'hello', audience='primary') == 'pending'
    assert len(sent) == 1


def test_legacy_marker_counts_as_sent(transport):
    sent, _ = transport
    assert telegram.notify_once('k', 'hello', audience='primary', legacy_sent=True) == 'sent'
    assert sent == []
    # 已經有狀態檔就唔再理舊標記
    sent2, replies = transport
    replies.append({'ok': False, 'status': 'rejected'})
    assert telegram.notify_once('k2', 'x', audience='primary') == 'unsent'
    assert telegram.notify_once('k2', 'x', audience='primary', legacy_sent=True) == 'sent'
    assert len(sent) == 2


def test_resolve_pending_by_hand(transport):
    sent, replies = transport
    replies.append({'ok': False, 'status': 'request_failed'})
    assert telegram.notify_once('k', 'hello', audience='primary') == 'pending'
    telegram.resolve_notice('k', 'unsent', note='Kelvin 話冇收到')
    assert telegram.notify_once('k', 'hello', audience='primary') == 'sent'
    assert len(sent) == 2
    assert telegram.pending_notices() == []


def test_corrupt_state_file_is_treated_as_pending(transport):
    sent, _ = transport
    path = telegram._notice_path('k')
    path.parent.mkdir(parents=True)
    path.write_text('{爛')
    assert telegram.notify_once('k', 'hello', audience='primary') == 'pending'
    assert sent == []


def test_state_file_per_key_and_atomic(transport):
    telegram.notify_once('a/b c', 'x', audience='primary')
    telegram.notify_once('a_b_c', 'x', audience='primary')          # 清理後同名都唔會撞
    files = sorted(p.name for p in telegram.notice_state_dir().glob('*.json'))
    assert len(files) == 2
    assert not list(telegram.notice_state_dir().glob('.*.tmp'))
    record = json.loads(telegram._notice_path('a/b c').read_text())
    assert record['key'] == 'a/b c' and record['state'] == 'sent' and 'text_sha256' in record


def test_concurrent_callers_send_once(monkeypatch):
    """兩條 thread 同時發同一個 key：鎖住讀寫，只傳輸一次。"""
    gate = threading.Event()
    sent = []

    def slow(text, **kw):
        sent.append(text)
        gate.wait(2)
        return dict(CONFIRMED)
    monkeypatch.setattr(telegram, 'send_message', slow)
    results = []
    threads = [threading.Thread(target=lambda: results.append(telegram.notify_once('k', 'x', audience='primary')))
               for _ in range(2)]
    for t in threads:
        t.start()
    gate.set()
    for t in threads:
        t.join(5)
    assert results == ['sent', 'sent'] and len(sent) == 1


# ── 共用傳輸：文字同文件同一套重試 ────────────────────────────────────────
def test_confirm_actual_transport_response():
    assert telegram.confirmed_sent(CONFIRMED)
    assert not telegram.confirmed_sent({'ok': True, 'status': 'disabled', 'sent_parts': 0})
    assert not telegram.confirmed_sent({'ok': True, 'status': 'sent', 'sent_parts': 1, 'total_parts': 2, 'sent_targets': 1})
    assert not telegram.confirmed_sent({**CONFIRMED, 'sent_targets': 2})
    assert not telegram.confirmed_sent({**CONFIRMED, 'failed_targets': 1})
    assert not telegram.confirmed_sent({**CONFIRMED, 'error': 'failed'})


@pytest.mark.parametrize('error, expected', [
    (urllib.error.HTTPError('u', 400, 'bad', {}, None), 'rejected'),
    (urllib.error.HTTPError('u', 429, 'slow', {}, None), 'rejected'),
    (urllib.error.HTTPError('u', 502, 'gw', {}, None), 'request_failed'),
    (urllib.error.URLError(__import__('socket').gaierror(-2, 'dns')), 'rejected'),
    (urllib.error.URLError(ConnectionRefusedError()), 'rejected'),
    (TimeoutError('timed out'), 'request_failed'),
    (__import__('http.client').client.IncompleteRead(b'partial'), 'request_failed'),
], ids=['400', '429', '502', 'dns', 'refused', 'timeout', 'incomplete'])
def test_text_classification_single_attempt(wire, error, expected):
    calls, install = wire
    install(error)
    assert telegram.send_message('test')['status'] == expected
    retryable = (isinstance(error, urllib.error.HTTPError) and error.code == 429) or (
        isinstance(error, urllib.error.URLError) and isinstance(error.reason, (OSError,)))
    assert len(calls) == (telegram.SEND_ATTEMPTS if retryable else 1)


@pytest.mark.parametrize('body', [b'{}', b'{"ok":"false"}', b'\xff'])
def test_malformed_reply_is_uncertain(wire, body):
    _, install = wire
    install(body)
    assert telegram.send_message('test')['status'] == 'request_failed'


def _doc(tmp_path):
    doc = tmp_path / 'r.txt'
    doc.write_text('report')
    return doc


def test_document_uses_same_classification(wire, tmp_path):
    calls, install = wire
    install(TimeoutError('timed out'))
    result = telegram.send_document(_doc(tmp_path))
    assert result['status'] == 'request_failed' and len(calls) == 1     # 以前會自動重發 4 次
    install(urllib.error.HTTPError('u', 400, 'bad', {}, None))
    assert telegram.send_document(_doc(tmp_path))['status'] == 'rejected'
    install({'ok': True})
    assert telegram.confirmed_sent(telegram.send_document(_doc(tmp_path)))


@pytest.mark.parametrize('sender', ['text', 'document'])
def test_retry_on_uncertain_option_applies_to_both(wire, tmp_path, sender):
    calls, install = wire
    install(TimeoutError('t'), TimeoutError('t'), {'ok': True})
    send = (lambda **kw: telegram.send_message('x', **kw)) if sender == 'text' else \
        (lambda **kw: telegram.send_document(_doc(tmp_path), **kw))
    assert send(retry_on_uncertain=True)['status'] == 'sent'
    assert len(calls) == 3


@pytest.mark.parametrize('argv, expected', [
    ([], False), (['--no-retry-uncertain'], False), (['--retry-uncertain'], True)])
def test_cli_retry_flags_apply_to_text_and_document(monkeypatch, tmp_path, argv, expected):
    seen = []
    monkeypatch.setattr(telegram, 'send_message', lambda *a, **k: seen.append(k['retry_on_uncertain']) or CONFIRMED)
    monkeypatch.setattr(telegram, 'send_document', lambda *a, **k: seen.append(k['retry_on_uncertain']) or CONFIRMED)
    telegram.main(['--message', 'x', '--json'] + argv)
    telegram.main(['--document', str(_doc(tmp_path)), '--json'] + argv)
    assert seen == [expected, expected]


def test_cli_pending_notices_and_resolve(transport, capsys):
    _, replies = transport
    assert telegram.main(['--pending-notices']) == 0
    replies.append({'ok': False, 'status': 'request_failed'})
    telegram.notify_once('hkjc-racecard:2026-09-06|ShaTin', 'x', audience='primary')
    assert telegram.main(['--pending-notices']) == telegram.PENDING_EXIT
    assert 'hkjc-racecard:2026-09-06|ShaTin' in capsys.readouterr().out
    assert telegram.main(['--resolve-notice', 'hkjc-racecard:2026-09-06|ShaTin', '--as', 'sent']) == 0
    assert telegram.main(['--pending-notices']) == 0


# ── field_health_sports 三態 ─────────────────────────────────────────────
A = {'field': 'A', 'kind': 'dead', 'detail': 'x'}
B = {'field': 'B', 'kind': 'dead', 'detail': 'y'}


@pytest.fixture
def field(monkeypatch):
    from shared_wong_choi import field_health_sports as F
    found = {'value': [A]}
    monkeypatch.setattr(F, 'tennis_rows', lambda day: [])
    monkeypatch.setattr(F, 'alerts', lambda domain, day, history=None: list(found['value']))
    return F, found


def test_field_sent_once_then_cooldown(field, transport):
    F, _ = field
    sent, _ = transport
    assert F.run_day('tennis', '2026-12-20', telegram=True)['sent'] == 1
    assert F.run_day('tennis', '2026-12-21', telegram=True)['sent'] == 0     # 7 日冷卻
    assert len(sent) == 1


def test_field_unsent_is_retried(field, transport):
    F, _ = field
    sent, replies = transport
    replies.append({'ok': True, 'status': 'disabled', 'sent_parts': 0})
    assert F.run_day('tennis', '2026-12-20', telegram=True)['notice'] == 'unsent'
    assert F.run_day('tennis', '2026-12-20', telegram=True)['sent'] == 1
    assert len(sent) == 2


def test_field_pending_resolved_unsent_retries_same_day(field, transport):
    F, _ = field
    sent, replies = transport
    replies.append({'ok': False, 'status': 'request_failed'})
    assert F.run_day('tennis', '2026-12-20', telegram=True)['notice'] == 'pending'
    telegram.resolve_notice(telegram.pending_notices()[0]['key'], 'unsent')
    assert F.run_day('tennis', '2026-12-20', telegram=True)['sent'] == 1
    assert len(sent) == 2


def test_field_pending_blocks_only_its_own_alerts(field, transport):
    """結果不明：A 唔重發；之後新出 B 照發，翌日只剩 B 都照發（覆核甲 6）。"""
    F, found = field
    sent, replies = transport
    replies.append({'ok': False, 'status': 'request_failed'})
    assert F.run_day('tennis', '2026-12-20', telegram=True)['notice'] == 'pending'
    assert F.run_day('tennis', '2026-12-20', telegram=True).get('notice') is None   # A 待核對：唔再發
    found['value'] = [A, B]
    assert F.run_day('tennis', '2026-12-20', telegram=True)['sent'] == 1
    assert 'B' in sent[-1][0] and '・A' not in sent[-1][0]
    assert len(sent) == 2
    assert [p['meta']['alerts'] for p in telegram.pending_notices(prefix='field-health:tennis:')] == [['A|dead']]
    # 冷卻過咗、A 仍然待核對：照樣唔重發（等人核實）
    found['value'] = [A]
    assert F.run_day('tennis', '2026-12-29', telegram=True).get('notice') is None
    assert len(sent) == 2
    telegram.resolve_notice(telegram.pending_notices()[0]['key'], 'unsent')
    assert F.run_day('tennis', '2026-12-29', telegram=True)['sent'] == 1


def test_field_legacy_batch_marker_counts_as_sent(field, transport):
    F, _ = field
    sent, _ = transport
    state = F._state_path('tennis')
    state.parent.mkdir(parents=True, exist_ok=True)
    state.with_suffix(f".{F._batch_digest('2026-12-20', [A])}.telegram-pending").write_text('pending')
    (state.parent / f'{state.stem}.unrelated.telegram-pending').write_text('pending')   # 認唔出嘅舊檔唔封 domain
    assert F.run_day('tennis', '2026-12-20', telegram=True)['sent'] == 0
    assert sent == []


def test_field_legacy_alert_marker_counts_as_sent(field, transport):
    F, found = field
    sent, _ = transport
    found['value'] = [A, B]
    marker = F._legacy_alert_marker('tennis', A)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text('pending')
    assert F.run_day('tennis', '2026-12-20', telegram=True)['sent'] == 1
    assert len(sent) == 1 and '・A' not in sent[0][0]


def test_field_resolved_sent_preserves_original_cooldown(field, transport):
    F, found = field
    sent, replies = transport
    replies.append({'ok': False, 'status': 'request_failed'})
    F.run_day('tennis', '2026-12-20', telegram=True)
    telegram.resolve_notice(telegram.pending_notices()[0]['key'], 'sent')
    found['value'] = [A, B]
    assert F.run_day('tennis', '2026-12-21', telegram=True)['sent'] == 1
    assert len(sent) == 2 and '・A' not in sent[-1][0] and 'B' in sent[-1][0]


def test_field_manual_confirm_during_scan_does_not_resend(field, transport, monkeypatch):
    """覆核甲 5：昨日 A 逾時；今日重跑讀完通知帳之後，人手即刻核實 A 已收到 → 今日唔可以再發 A。"""
    from datetime import date, timedelta
    F, _ = field
    sent, replies = transport
    today = date.today()
    yesterday, today = (today - timedelta(days=1)).isoformat(), today.isoformat()
    replies.append({'ok': False, 'status': 'request_failed'})
    assert F.run_day('tennis', yesterday, telegram=True)['notice'] == 'pending'
    key = telegram.pending_notices()[0]['key']
    real = telegram.notices

    def notices_then_confirm(**kw):
        rows = real(**kw)
        if telegram.notice_status(key) == 'pending':
            telegram.resolve_notice(key, 'sent')        # 掃描完即刻有人核實
        return rows
    monkeypatch.setattr(telegram, 'notices', notices_then_confirm)
    F.run_day('tennis', today, telegram=True)
    assert len(sent) == 1
    monkeypatch.setattr(telegram, 'notices', real)
    assert F.run_day('tennis', today, telegram=True)['sent'] == 0   # 下一輪按原通知日補冷卻
    assert len(sent) == 1


def test_field_resolved_sent_cooldown_expires_on_seventh_day(field, transport):
    F, _ = field
    sent, replies = transport
    replies.append({'ok': False, 'status': 'request_failed'})
    F.run_day('tennis', '2026-12-20', telegram=True)
    telegram.resolve_notice(telegram.pending_notices()[0]['key'], 'sent')
    assert F.run_day('tennis', '2026-12-26', telegram=True)['sent'] == 0
    assert F.run_day('tennis', '2026-12-27', telegram=True)['sent'] == 1
    assert len(sent) == 2


def test_legacy_alert_marker_does_not_restart_cooldown(field, transport):
    from datetime import date, timedelta
    F, found = field
    found['value'] = [A]
    sent, _ = transport
    marker = F._legacy_alert_marker('tennis', A)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text('pending')
    day = date.today()
    assert F.run_day('tennis', day.isoformat(), telegram=True)['sent'] == 0
    assert F.run_day('tennis', (day + timedelta(days=7)).isoformat(), telegram=True)['sent'] == 1
    assert len(sent) == 1
