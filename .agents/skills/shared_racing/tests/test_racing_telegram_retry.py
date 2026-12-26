"""Transport failures must not trigger an ambiguous automatic resend."""
import io
import json
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import racing_telegram as rt  # noqa: E402


class _Resp:
    def __init__(self, body):
        self._b = json.dumps(body).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _setup(monkeypatch, outcomes):
    calls = []

    def fake_urlopen(request, timeout=0):
        calls.append(request)
        out = outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return _Resp(out)

    monkeypatch.setattr(rt.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    monkeypatch.setattr(rt, "telegram_credentials", lambda: ("tok", "111"))
    monkeypatch.setattr(rt, "telegram_targets", lambda audience="primary": ["111"])
    monkeypatch.delenv("WC_TELEGRAM_DISABLE", raising=False)
    return calls


def test_connection_reset_is_unconfirmed(monkeypatch):
    calls = _setup(monkeypatch, [ConnectionResetError(54, "reset"), {"ok": True}])
    result = rt.send_message("hello")
    assert result["status"] == "request_failed" and len(calls) == 1


def test_unconfirmed_failure_reports_error_once(monkeypatch):
    calls = _setup(monkeypatch, [ConnectionResetError(54, "reset")] * rt.SEND_ATTEMPTS)
    result = rt.send_message("hello")
    assert result["status"] == "request_failed" and len(calls) == 1
    assert "reset" in result["errors"][0]


def test_client_error_is_not_retried(monkeypatch):
    err = urllib.error.HTTPError("u", 403, "Forbidden", {}, io.BytesIO(b"{}"))
    calls = _setup(monkeypatch, [err])
    result = rt.send_message("hello")
    assert result["status"] == "rejected" and len(calls) == 1


def test_rate_limit_retries(monkeypatch):
    err = urllib.error.HTTPError("u", 429, "Too Many", {}, io.BytesIO(b"{}"))
    calls = _setup(monkeypatch, [err, {"ok": True}])
    assert rt.send_message("hello")["status"] == "sent" and len(calls) == 2


def test_intake_primary_and_content_exclusion(monkeypatch):
    _setup(monkeypatch, [{'ok': True}, {'ok': True}])
    calls = []
    monkeypatch.setattr(rt, '_record_notice', lambda message, status: calls.append((message, status)))
    assert rt.send_message('hello')['status'] == 'sent'
    assert rt.send_message('content', audience='content')['status'] == 'sent'
    assert calls == [('hello', 'sent')]


def test_intake_error_does_not_change_send_result(monkeypatch):
    _setup(monkeypatch, [{'ok': True}])
    sys.path.insert(0, str(rt.PROJECT_ROOT / ".agents" / "skills"))
    from shared_wong_choi import notice_intake
    def fail(*args, **kwargs):
        raise RuntimeError('intake unavailable')
    monkeypatch.setattr(notice_intake, 'record', fail)
    assert rt.send_message('hello')['status'] == 'sent'


def test_rejected_notice_record_matches_transport_result(monkeypatch):
    err = urllib.error.HTTPError('u', 429, 'Too Many', {}, io.BytesIO(b'{}'))
    _setup(monkeypatch, [err] * rt.SEND_ATTEMPTS)
    recorded = []
    monkeypatch.setattr(rt, '_record_notice', lambda message, status: recorded.append(status))
    result = rt.send_message('hello')
    assert recorded == [result['status']] == ['rejected']


def test_safe_failures_retry_without_retrying_ambiguous(monkeypatch):
    import socket
    for failure in (urllib.error.HTTPError('u', 429, '', {}, None),
                    urllib.error.URLError(socket.gaierror('dns')), ConnectionRefusedError()):
        calls = _setup(monkeypatch, [failure, {'ok': True}])
        assert rt.send_message('hello')['status'] == 'sent'
        assert len(calls) == 2


def test_env_disable_loaded_before_send(monkeypatch):
    calls = _setup(monkeypatch, [{'ok': True}])
    monkeypatch.setattr(rt, 'load_env', lambda: monkeypatch.setenv('WC_TELEGRAM_DISABLE', '1'))
    assert rt.send_message('hello')['status'] == 'disabled'
    assert not calls


def test_resolve_only_pending_and_corrupt_by_listed_key(tmp_path):
    import pytest
    path = rt._notice_path('broken', tmp_path)
    path.write_text('{')
    row = rt.pending_notices(state_dir=tmp_path)[0]
    rt.resolve_notice(row['key'], 'unsent', state_dir=tmp_path)
    assert rt._read_notice(path)['state'] == 'unsent'
    with pytest.raises(ValueError):
        rt.resolve_notice(row['key'], 'sent', state_dir=tmp_path)


def test_unreachable_network_is_retried(monkeypatch):
    import errno
    for number in (errno.ENETUNREACH, errno.EHOSTUNREACH):
        calls = _setup(monkeypatch, [OSError(number, 'unreachable'), {'ok': True}])
        assert rt.send_message('hello')['status'] == 'sent'
        assert len(calls) == 2


def test_pre_connect_failures_are_definitely_unsent(monkeypatch):
    """網絡介面停用／主機停機／地址用唔到：連線都未建立，有限重試；全部失敗＝rejected（肯定未送出）。"""
    import errno
    monkeypatch.setattr(rt, '_record_notice', lambda *a: None)
    for number in (errno.ENETDOWN, errno.EHOSTDOWN, errno.EADDRNOTAVAIL):
        failure = urllib.error.URLError(OSError(number, 'down'))
        calls = _setup(monkeypatch, [failure, {'ok': True}])
        assert rt.send_message('hello')['status'] == 'sent' and len(calls) == 2
        _setup(monkeypatch, [failure] * rt.SEND_ATTEMPTS)
        assert rt.send_message('hello')['status'] == 'rejected'


def test_tls_certificate_failure_is_unsent_without_retry(monkeypatch):
    import ssl
    failure = urllib.error.URLError(ssl.SSLCertVerificationError(1, 'certificate verify failed'))
    calls = _setup(monkeypatch, [failure, {'ok': True}])
    monkeypatch.setattr(rt, '_record_notice', lambda *a: None)
    assert rt.send_message('hello')['status'] == 'rejected' and len(calls) == 1


def test_config_read_failure_is_unsent_and_notice_retries(monkeypatch, tmp_path):
    """讀設定檔 PermissionError：一個 POST 都未建立 → config_error → notify_once 記 unsent，恢復後補發。"""
    calls = _setup(monkeypatch, [{'ok': True}])
    monkeypatch.setattr(rt, '_record_notice', lambda *a: None)
    broken = [True]

    def load_env(path=None):
        if broken[0]:
            raise PermissionError(13, 'Permission denied')
    monkeypatch.setattr(rt, 'load_env', load_env)
    assert rt.send_message('hello')['status'] == 'config_error'
    assert rt.send_document(Path(__file__))['status'] == 'config_error'
    assert rt.notify_once('cfg', 'hello', audience='primary', state_dir=tmp_path) == 'unsent'
    assert calls == []
    broken[0] = False
    assert rt.notify_once('cfg', 'hello', audience='primary', state_dir=tmp_path) == 'sent'
    assert len(calls) == 1


def test_timeout_still_pending(monkeypatch, tmp_path):
    """真正逾時仍然係結果不明：保留 pending，唔重發。"""
    calls = _setup(monkeypatch, [urllib.error.URLError(TimeoutError('timed out')), {'ok': True}])
    monkeypatch.setattr(rt, '_record_notice', lambda *a: None)
    assert rt.notify_once('t', 'hello', audience='primary', state_dir=tmp_path) == 'pending'
    assert rt.notify_once('t', 'hello', audience='primary', state_dir=tmp_path) == 'pending'
    assert len(calls) == 1


def test_uncertain_then_rejected_stays_uncertain(monkeypatch):
    err = urllib.error.HTTPError('u', 403, 'Forbidden', {}, None)
    _setup(monkeypatch, [TimeoutError('timeout'), err])
    assert rt.send_message('hello', retry_on_uncertain=True)['status'] == 'request_failed'


def test_notice_does_not_persist_exception_details(tmp_path):
    def sender(*args, **kwargs):
        raise ValueError('/botDUMMY SECRET/sendMessage')
    assert rt.notify_once('secret', 'hello', audience='primary', state_dir=tmp_path, sender=sender) == 'pending'
    assert 'DUMMY SECRET' not in next(tmp_path.glob('*.json')).read_text()


def test_notice_hides_token_in_transport_error(tmp_path, monkeypatch):
    import http.client
    _setup(monkeypatch, [http.client.InvalidURL('/botDUMMY SECRET/sendMessage')])
    monkeypatch.setattr(rt, 'telegram_credentials', lambda: ('DUMMY SECRET', '111'))
    assert rt.notify_once('url-error', 'hello', audience='primary', state_dir=tmp_path) == 'pending'
    assert 'DUMMY SECRET' not in next(tmp_path.glob('*.json')).read_text()
