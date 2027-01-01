"""K221：NBA 排程 notify_once 改經共用三態 racing_telegram.notify_once。

舊版得「發咗／冇發」兩態：逾時（其實可能已送到）唔寫收據，下次照重發。
而家：sent＝確認送達；unsent＝肯定冇出街，下次補；pending＝結果不明，唔自動重發，要人核實。
舊收據（telegram_notifications.json）照讀照寫，鎖語意唔變（見 test_nba_notify_receipt_lock.py）。
"""
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1]))
import nba_daily_schedule as schedule  # noqa: E402

rt = schedule.racing_telegram
SENT = {'ok': True, 'status': 'sent', 'sent_parts': 1, 'total_parts': 1, 'sent_targets': 1}
TIMEOUT = {'ok': False, 'status': 'request_failed', 'sent_parts': 0, 'total_parts': 1, 'sent_targets': 0,
           'failed_targets': 1, 'error': 'timed out', 'errors': ['timed out'], 'connect_timeout': False}
PARTIAL = {'ok': False, 'status': 'partial_failure', 'sent_parts': 1, 'total_parts': 2, 'sent_targets': 1,
           'failed_targets': 1, 'error': 'timed out', 'errors': ['timed out'], 'connect_timeout': False}


@pytest.fixture
def receipts(tmp_path, monkeypatch):
    path = tmp_path / 'state' / 'telegram_notifications.json'
    monkeypatch.setattr(schedule, 'NOTIFICATION_STATE', path)
    return path


@pytest.fixture
def transport(monkeypatch):
    """calls：每次真正出街；queue：依次回傳，用完就回 SENT。"""
    calls, queue = [], []

    def send(text, **kw):
        calls.append((text, kw))
        return dict(queue.pop(0)) if queue else dict(SENT)

    monkeypatch.setattr(schedule, 'send_message', send)
    return calls, queue


def _keys(path):
    return set(json.loads(path.read_text(encoding='utf-8'))) if path.exists() else set()


@pytest.mark.parametrize('uncertain', [TIMEOUT, PARTIAL, {'ok': True, 'status': 'sent'}])
def test_uncertain_send_is_pending_and_never_resent(receipts, transport, uncertain):
    """逾時／部分送達／傳輸冇報齊份數：可能已送到 → pending，第二次唔重發（舊版會重發）。"""
    calls, queue = transport
    queue.append(uncertain)
    first = schedule.notify_once('k', 'hello')
    assert first['ok'] is False and first['status'] == 'pending_unconfirmed'
    assert first['transport_status'] == uncertain['status']
    second = schedule.notify_once('k', 'hello')
    assert second['status'] == 'pending_unconfirmed'
    assert len(calls) == 1
    assert rt.notice_status('k') == 'pending'
    assert _keys(receipts) == set()
    assert [n['key'] for n in rt.pending_notices()] == ['k']      # 健康檢查／--pending-notices 會列出


def test_pending_resolved_unsent_is_sent_next_run(receipts, transport):
    """人手核實冇收到（resolve unsent）→ 下一轉照補發，唔會漏。"""
    calls, queue = transport
    queue.append(TIMEOUT)
    schedule.notify_once('k', 'hello')
    rt.resolve_notice('k', 'unsent', note='checked chat')
    result = schedule.notify_once('k', 'hello')
    assert result['status'] == 'sent' and result['notice_state'] == 'sent'
    assert len(calls) == 2
    assert _keys(receipts) == {'k'}


def test_definitely_unsent_is_retried(receipts, transport):
    calls, queue = transport
    queue.append({'ok': True, 'status': 'disabled', 'sent_parts': 0})
    first = schedule.notify_once('k', 'hello')
    assert first['status'] == 'disabled' and first['notice_state'] == 'unsent'
    assert _keys(receipts) == set()
    assert schedule.notify_once('k', 'hello')['status'] == 'sent'
    assert schedule.notify_once('k', 'hello')['status'] == 'duplicate_skipped'
    assert len(calls) == 2
    assert rt.notice_status('k') == 'sent'


def test_legacy_receipt_still_counts_as_sent(receipts, transport):
    calls, _ = transport
    receipts.parent.mkdir(parents=True)
    receipts.write_text(json.dumps({'old': {'status': 'sent', 'sent_at': '2026-12-01T21:00:00+11:00'}}))
    assert schedule.notify_once('old', 'hello')['status'] == 'duplicate_skipped'
    assert calls == []
    assert rt.notice_status('old') is None                          # 唔會無端多開狀態檔


def test_shared_sent_without_legacy_receipt_is_not_resent_and_backfills(receipts, transport):
    """共用狀態已記 sent（例如上次舊收據寫唔到）：唔重發，補返舊收據畀 featured card 等讀。"""
    calls, _ = transport
    assert rt.notify_once('k', 'hello', audience='primary', legacy_sent=True) == 'sent'
    result = schedule.notify_once('k', 'hello')
    assert result['ok'] is True and result['status'] == 'duplicate_skipped'
    assert calls == []
    assert _keys(receipts) == {'k'}


@pytest.mark.parametrize('audience', ['primary', 'content'])
def test_audience_reaches_transport_and_both_records(receipts, transport, audience):
    calls, _ = transport
    kwargs = {} if audience == 'primary' else {'audience': audience}
    assert schedule.notify_once('k', 'hello', **kwargs)['status'] == 'sent'
    assert calls[0][1]['audience'] == audience
    assert [n['audience'] for n in rt.notices(state='sent')] == [audience]
    assert json.loads(receipts.read_text())['k']['audience'] == audience


def test_unwritable_notice_state_falls_back_and_still_sends(receipts, transport, tmp_path, monkeypatch):
    """控制根寫唔到（發送前就出事）：退返舊兩態照發，唔可以漏發；舊收據照擋重發。"""
    calls, _ = transport
    blocker = tmp_path / 'not-a-dir'
    blocker.write_text('x')
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(blocker))
    first = schedule.notify_once('k', 'hello')
    assert first['status'] == 'sent' and first['notice_state'] == 'unavailable'
    assert _keys(receipts) == {'k'}
    assert schedule.notify_once('k', 'hello')['status'] == 'duplicate_skipped'
    assert len(calls) == 1


def test_final_state_write_failure_after_send_never_resends(receipts, transport, monkeypatch):
    """已經送到先寫唔到最終狀態：唔可以退返舊路再發一次；照寫舊收據，共用狀態停喺 pending。"""
    calls, _ = transport
    original, writes = rt._write_notice, []

    def flaky(path, record):
        writes.append(record['state'])
        if len(writes) > 1:
            raise OSError('disk full')
        return original(path, record)

    monkeypatch.setattr(rt, '_write_notice', flaky)
    result = schedule.notify_once('k', 'hello')
    assert result['status'] == 'sent' and result['notice_state'] == 'sent'
    assert len(calls) == 1
    assert _keys(receipts) == {'k'}
    monkeypatch.setattr(rt, '_write_notice', original)
    assert schedule.notify_once('k', 'hello')['status'] == 'duplicate_skipped'
    assert len(calls) == 1
