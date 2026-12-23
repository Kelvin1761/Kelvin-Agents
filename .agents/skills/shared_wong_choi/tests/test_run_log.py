import json
import os
import stat
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills'))
from shared_wong_choi import run_log  # noqa: E402
from shared_wong_choi.adapters import create_adapter  # noqa: E402
from shared_wong_choi.contracts import Domain, Operation, RunIdentity, RunRequest  # noqa: E402

REQUEST = RunRequest(identity=RunIdentity(Domain.AU, 'evening', date(2026, 12, 22), '22:30', 1), operation=Operation.PREDICT)


def _run(tmp_path, runner):
    result = create_adapter(Domain.AU, ROOT, tmp_path, runner=runner).execute(REQUEST)
    return result, Path(result.artifacts[0])


@pytest.mark.parametrize('code, kept', [(1, True), (75, True), (0, False)])
def test_only_unsuccessful_runs_keep_their_own_output(tmp_path, code, kept):
    out = 'step A\n{"status": "complete"}\n'
    result, manifest = _run(tmp_path, lambda command: subprocess.CompletedProcess(command, code, out, 'KeyError: 7\n'))
    assert run_log.log_path(manifest).exists() is kept
    if kept:
        text = run_log.tail(manifest)
        assert 'step A' in text and 'KeyError: 7' in text
        assert result.detail['run_log'] == str(run_log.log_path(manifest))
        assert stat.S_IMODE(run_log.log_path(manifest).stat().st_mode) == 0o600


def test_timeout_keeps_partial_bytes(tmp_path):
    def runner(command):
        raise subprocess.TimeoutExpired(command, 5, output='做緊第 3 場'.encode(), stderr=None)
    result, manifest = _run(tmp_path, runner)
    assert result.status == 'adapter_timeout' and '做緊第 3 場' in run_log.tail(manifest)


def test_log_failure_never_changes_the_run(tmp_path, monkeypatch):
    monkeypatch.setattr(run_log.os, 'open', lambda *a, **k: (_ for _ in ()).throw(OSError('disk full')))
    result, manifest = _run(tmp_path, lambda command: subprocess.CompletedProcess(command, 75, '{"status": "temporary_failure"}', ''))
    assert result.status == 'temporary_failure' and result.detail['run_log'] is None and manifest.exists()


def test_secrets_are_removed(monkeypatch):
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_TOKEN', 'plain-env-value')
    text = run_log.redact('url/bot1234567:ABCDEFGHIJKLMNOPQRSTUVWXYZabcd token=abc123 "password": "hunter2" '
                          'plain-env-value ok\nAuthorization: Bearer xyz987')
    for secret in ('ABCDEFGHIJ', 'abc123', 'hunter2', 'xyz987', 'plain-env-value'):
        assert secret not in text
    assert ' ok\n' in text


def test_old_logs_are_pruned_but_manifests_stay(tmp_path):
    old = tmp_path / 'runs/au/2026-11-01/evening/22%3A30'
    old.mkdir(parents=True)
    for name in ('attempt-1.log', 'attempt-1.json'):
        (old / name).write_text('x')
        os.utime(old / name, (time.time() - 20 * 86400,) * 2)
    new = tmp_path / 'runs/au/2026-12-22/evening/22%3A30/attempt-1.json'
    new.parent.mkdir(parents=True)
    assert run_log.save(new, 'a', 'b')
    assert not (old / 'attempt-1.log').exists() and (old / 'attempt-1.json').exists()


@pytest.mark.parametrize('text', [
    '{"Authorization": "Bearer example123"}', 'Authorization: Basic example123', 'Cookie: a=ok; session=example123',
    '--password example123', "--api-key='example123'", 'password="two example123"', '{\\"token\\": \\"example123\\"}',
    'https://user:example123@host/x', 'Cookie: "abc"; session=example123', "['tool', '--password', 'example123']",
    "Command '['tool', '--api-key', 'example123']' timed out", 'GOOGLE_API_KEY=example123', 'sent Bearer example123'])
def test_common_secret_shapes(text):
    assert 'example123' not in run_log.redact(text)


def test_ordinary_text_is_untouched():
    text = "KeyError: 'spin' max_tokens: 500 mapping: ok at 12:30:05 https://host/x?a=1"
    assert run_log.redact(text) == text


def test_manifest_fields_are_redacted_too(tmp_path):
    result, manifest = _run(tmp_path, lambda c: subprocess.CompletedProcess(c, 1, 'token=example123', 'ValueError: password=example123'))
    assert 'example123' not in manifest.read_text() and 'example123' not in str(result.detail)
    assert 'ValueError' in result.detail['error']


def test_nested_values_and_secret_named_keys():
    out = run_log.redact_all({'token': 'example123', 'errors': [{'error': 'token=example123'}], 'pid': 7, 'ok': None})
    assert out == {'token': '[redacted]', 'errors': [{'error': 'token=[redacted]'}], 'pid': 7, 'ok': None}


def test_structured_payload_and_argv_are_redacted(tmp_path):
    out = json.dumps({'status': 'failed', 'error': 'token=example123', 'count': 3})
    result, manifest = _run(tmp_path, lambda c: subprocess.CompletedProcess(c, 1, out, ''))
    assert 'example123' not in manifest.read_text() and 'example123' not in str(result.detail)
    assert result.detail['source_payload']['count'] == 3
    assert run_log.redact_all(['tool', '--password', 'example123', '--mode', 'x']) == ['tool', '--password', '[redacted]', '--mode', 'x']


@pytest.mark.parametrize('unit', ['A', 'a.', 'a-', '1', ' ', 'token', 'token ', '--a', '"', 'token="', 'x:', '{"a":', '[', '\\\\"', 'token=\\\\"', '--token ', '://a:', 'Bearer '])
def test_long_output_cannot_stall_a_run(unit):
    text = unit * (800_000 // len(unit))
    started = time.monotonic()
    run_log.clip(text, run_log.MAX_CHARS)
    assert time.monotonic() - started < 5


@pytest.mark.parametrize('value', [
    ['tool', '--password=abc,example123'], ['tool', '--password=abc example123'], {'token': ['example123']},
    {'credentials_token': {'a': 'example123'}}, {'password': 'ab" example123'}])
def test_whole_secret_value_is_hidden_in_structures_and_json_logs(value):
    assert 'example123' not in json.dumps(run_log.redact_all(value))
    assert 'example123' not in run_log.clip('before\n' + json.dumps({'x': value, 'n': 3}) + '\nafter', 2000)


def test_json_secret_with_escaped_quote_inside_ordinary_text():
    assert 'example123' not in run_log.redact('sent {"password": "ab\\" example123", "n": 3} ok')


def test_reviewer_counterexamples(tmp_path):
    out, err = 'x' * 8100, json.dumps({'token': ['example123'], 'error': 'ValueError: bad'})
    result, manifest = _run(tmp_path, lambda c: subprocess.CompletedProcess(c, 1, 'plain', err))
    assert 'example123' not in manifest.read_text() and 'ValueError' in result.detail['error']
    assert 'example123' not in run_log.clip(json.dumps({'a': out, 'token': ['example123']}) + '\nafter', 2000)
    assert 'after' in run_log.clip(json.dumps({'a': out, 'token': ['example123']}) + '\nafter', 2000)
    assert run_log.redact_all(['--key=example123']) == ['--key=[redacted]']


def test_timeout_message_hides_secret_arguments(tmp_path, monkeypatch):
    adapter = create_adapter(Domain.AU, ROOT, tmp_path, runner=lambda c: (_ for _ in ()).throw(subprocess.TimeoutExpired(c, 5)))
    build = adapter.command
    monkeypatch.setattr(adapter, 'command', lambda *a, **k: [*build(*a, **k), '--password=abc example123'])
    result = adapter.execute(REQUEST)
    assert result.status == 'adapter_timeout'
    assert 'example123' not in Path(result.artifacts[0]).read_text() + str(result.detail)
