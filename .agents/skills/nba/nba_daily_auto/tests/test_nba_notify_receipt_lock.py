"""NBA notify_once 收據（telegram_notifications.json）跨程序鎖＋原子換檔。

排程同 forward tracker 背景程序都經 nba_daily_schedule.notify_once 讀寫同一份收據；
鎖加喺呢個源頭函數，所以兩邊自動受惠。flock 鎖係跟「開檔」行，同一程序另開一次都會互斥，
所以用 thread＋另開鎖檔就模擬到另一個程序。
"""
import fcntl
import json
import sys
import threading
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1]))
import nba_daily_schedule as schedule  # noqa: E402

# 傳輸確認全部送達（共用三態 notify_once 只認呢種先當 sent）
SENT = {'ok': True, 'status': 'sent', 'sent_parts': 1, 'total_parts': 1, 'sent_targets': 1}


@pytest.fixture
def receipts(tmp_path, monkeypatch):
    path = tmp_path / 'state' / 'telegram_notifications.json'
    monkeypatch.setattr(schedule, 'NOTIFICATION_STATE', path)
    return path


def _keys(path):
    return set(json.loads(path.read_text(encoding='utf-8')))


def test_lock_is_separate_file_next_to_receipts(receipts):
    assert schedule._receipt_lock_path(receipts) == receipts.with_name('telegram_notifications.json.lock')


def test_concurrent_writer_waits_and_neither_receipt_is_lost(receipts, monkeypatch):
    """A 發緊（持鎖）時 B 要等；B 之後重讀再寫，兩張收據都喺度（舊版會互相蓋）。"""
    events, b_thread = [], {}

    def send(text, **kw):
        events.append(('send', text))
        if text == 'a':
            thread = threading.Thread(target=lambda: schedule.notify_once('key-b', 'b'))
            b_thread['t'] = thread
            thread.start()
            time.sleep(0.3)
            assert ('send', 'b') not in events          # B 被鎖住，未發
        return SENT

    monkeypatch.setattr(schedule, 'send_message', send)
    assert schedule.notify_once('key-a', 'a')['status'] == 'sent'
    b_thread['t'].join(5)
    assert not b_thread['t'].is_alive()
    assert events == [('send', 'a'), ('send', 'b')]
    assert _keys(receipts) == {'key-a', 'key-b'}


def test_same_key_from_two_writers_sends_once(receipts, monkeypatch):
    calls = []
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: (calls.append(text), time.sleep(0.05))[0] or SENT)
    threads = [threading.Thread(target=lambda: schedule.notify_once('same', 'x')) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert calls == ['x']
    assert _keys(receipts) == {'same'}


def test_lock_wait_is_bounded_and_still_sends(receipts, monkeypatch):
    """鎖畀人霸住：等夠上限就照發（唔可以令出單失敗），唔寫收據，避免蓋走其他人嘅。"""
    monkeypatch.setattr(schedule, 'NOTIFICATION_LOCK_WAIT_SECONDS', 0.3)
    monkeypatch.setattr(schedule, 'NOTIFICATION_LOCK_POLL_SECONDS', 0.05)
    receipts.parent.mkdir(parents=True)
    receipts.write_text(json.dumps({'other': {'status': 'sent'}}))
    sent = []
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: sent.append(text) or SENT)
    with open(schedule._receipt_lock_path(receipts), 'a') as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        started = time.monotonic()
        result = schedule.notify_once('mine', 'hello')
        waited = time.monotonic() - started
    assert sent == ['hello']
    assert result['status'] == 'sent' and result['receipt_lock'] == 'unlocked'
    assert 0.25 <= waited < 5
    assert _keys(receipts) == {'other'}


def test_unopenable_lock_file_never_blocks_sending(receipts, monkeypatch):
    receipts.parent.mkdir(parents=True)
    blocker = receipts.parent / 'lock-is-a-dir'
    blocker.mkdir()
    monkeypatch.setattr(schedule, '_receipt_lock_path', lambda path: blocker)
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: SENT)
    result = schedule.notify_once('k', 'hello')
    assert result['status'] == 'sent' and result['receipt_lock'] == 'unlocked'
    assert not receipts.exists()


def test_receipt_write_is_atomic_and_failure_does_not_raise(receipts, monkeypatch):
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: SENT)
    assert schedule.notify_once('k1', 'x')['status'] == 'sent'
    leftovers = [p.name for p in receipts.parent.iterdir() if p.name.endswith('.tmp')]
    assert leftovers == []

    def broken_replace(src, dst):
        raise OSError('disk full')
    with monkeypatch.context() as m:
        m.setattr(schedule.os, 'replace', broken_replace)
        result = schedule.notify_once('k2', 'y')
    assert result['status'] == 'sent' and result['receipt_error'] == 'OSError'
    assert _keys(receipts) == {'k1'}                          # 舊收據完整，冇半截檔
    assert [p.name for p in receipts.parent.iterdir() if p.name.endswith('.tmp')] == []


def test_failed_send_leaves_no_receipt_and_releases_lock(receipts, monkeypatch):
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: {'ok': False, 'status': 'rejected'})
    assert schedule.notify_once('k', 'x')['status'] == 'rejected'
    assert not receipts.exists()
    with open(schedule._receipt_lock_path(receipts), 'a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 已放鎖，即刻攞到
        fcntl.flock(handle, fcntl.LOCK_UN)


def test_send_exception_releases_lock(receipts, monkeypatch):
    """K221：傳輸 raise＝唔知送咗未 → pending（唔再 raise、唔自動重發），鎖照放。"""
    def boom(text, **kw):
        raise RuntimeError('transport')
    monkeypatch.setattr(schedule, 'send_message', boom)
    result = schedule.notify_once('k', 'x')
    assert result['ok'] is False and result['status'] == 'pending_unconfirmed'
    with open(schedule._receipt_lock_path(receipts), 'a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(handle, fcntl.LOCK_UN)


def test_second_read_error_does_not_erase_existing_receipts(receipts, monkeypatch):
    receipts.parent.mkdir(parents=True)
    receipts.write_text(json.dumps({'old': {'status': 'sent'}}))
    original = schedule._read_json
    calls = []

    def read(path, default):
        calls.append(path)
        return original(path, default) if len(calls) == 1 else default

    monkeypatch.setattr(schedule, '_read_json', read)
    monkeypatch.setattr(schedule, 'send_message', lambda *a, **kw: SENT)
    result = schedule.notify_once('new', 'hello')
    assert result['status'] == 'sent'
    assert _keys(receipts) == {'old', 'new'}


@pytest.mark.parametrize('raw', [b'{"old": {"status": "sent"}', b'\xff\xfe\x00not-utf8', b'["old"]'])
def test_corrupt_receipt_blocks_send_and_keeps_file(receipts, monkeypatch, capsys, raw):
    """收據存在但讀壞：舊版當 {} → 重發 key 兼覆寫蓋走歷史。而家唔發、唔寫、stderr 報錯。"""
    receipts.parent.mkdir(parents=True)
    receipts.write_bytes(raw)
    sent = []
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: sent.append(text) or SENT)
    result = schedule.notify_once('old', 'hello')
    assert result['ok'] is False and result['status'] == 'receipt_unreadable'
    assert sent == []
    assert receipts.read_bytes() == raw
    assert 'receipt unreadable' in capsys.readouterr().err


def test_missing_receipt_still_sends_and_creates_file(receipts, monkeypatch):
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: SENT)
    assert schedule.notify_once('k', 'hello')['status'] == 'sent'
    assert _keys(receipts) == {'k'}


def test_corrupt_snapshot_manifest_raises_not_empty(tmp_path):
    """manifest 讀壞舊版當 {} → partial 快照被當完整、角色當冇。而家 raise；唔存在照回 {}。"""
    snapshot = tmp_path / 'snap'
    snapshot.mkdir()
    assert schedule.snapshot_manifest(snapshot) == {}
    (snapshot / 'manifest.json').write_text('{"completeness": "partial"', encoding='utf-8')
    with pytest.raises(schedule.StateFileUnreadable):
        schedule.snapshot_is_partial(snapshot)
    with pytest.raises(schedule.StateFileUnreadable):  # 唔可以被 card_firewall 嘅 except ValueError 吞走
        schedule.card_firewall(snapshot)


def test_unlocked_sender_does_not_overwrite_locked_writer(receipts, monkeypatch):
    monkeypatch.setattr(schedule, 'NOTIFICATION_LOCK_WAIT_SECONDS', 0)
    receipts.parent.mkdir(parents=True)
    receipts.write_text(json.dumps({'old': {}}))
    monkeypatch.setattr(schedule, 'send_message', lambda *a, **kw: SENT)
    with open(schedule._receipt_lock_path(receipts), 'a') as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        result = schedule.notify_once('unlocked', 'hello')
        assert result['receipt_lock'] == 'unlocked'
        assert _keys(receipts) == {'old'}
        receipts.write_text(json.dumps({'old': {}, 'locked': {}}))
    assert _keys(receipts) == {'old', 'locked'}
