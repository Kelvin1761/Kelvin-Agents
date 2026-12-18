import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import cloudflare_deploy_hook as hook


class _Result:
    returncode = 0


def test_build_target_snapshot_ignores_non_meeting(tmp_path):
    assert hook._build_target_snapshot(tmp_path) is None


def test_run_deploy_passes_merged_snapshot_to_deploy(tmp_path):
    meeting = tmp_path / "2026-10-07_HappyValley"
    meeting.mkdir()
    snapshot = meeting / "Dashboard_Snapshot" / "post-success-dashboard-data.json"
    snapshot.parent.mkdir()
    snapshot.write_text("{}", encoding="utf-8")

    captured = {}

    def fake_run(command, **kwargs):
        captured.update(kwargs)
        return type("Result", (), {"returncode": 0})()

    with patch.object(hook, "_build_target_snapshot", return_value=snapshot), \
            patch.object(hook.subprocess, "run", side_effect=fake_run):
        assert hook._run_deploy(
            source="test",
            target_dir=meeting,
            allow_failure=False,
            clear_queue_on_success=False,
        )

    assert captured["env"]["WC_DASHBOARD_BASE_SNAPSHOT"] == str(snapshot)


def test_build_target_snapshot_fetches_then_merges_meeting(tmp_path):
    meeting = tmp_path / "2026-10-07_HappyValley"
    meeting.mkdir()
    (meeting / "Race_1_Auto_Analysis.md").write_text("ready", encoding="utf-8")
    fetch_script = tmp_path / "fetch_live_snapshot.py"
    generator = tmp_path / "generate_static.py"
    fetch_script.touch()
    generator.touch()
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        if "--output" in command:
            Path(command[command.index("--output") + 1]).write_text("{}", encoding="utf-8")
        if "--output-json" in command:
            Path(command[command.index("--output-json") + 1]).write_text("{}", encoding="utf-8")
        return _Result()

    with patch.object(hook, "DASHBOARD_FETCH_LIVE", fetch_script), \
            patch.object(hook, "DASHBOARD_GENERATOR", generator), \
            patch.object(hook.subprocess, "run", side_effect=fake_run):
        result = hook._build_target_snapshot(meeting)

    assert result == meeting / "Dashboard_Snapshot" / "post-success-dashboard-data.json"
    assert len(calls) == 2
    assert calls[0][0][1] == str(fetch_script)
    assert calls[1][0][1] == str(generator)
    assert calls[1][1]["cwd"] == hook.DASHBOARD_ROOT


def test_run_deploy_refuses_stale_success_for_scored_meeting(tmp_path):
    meeting = tmp_path / "2026-10-07_HappyValley"
    meeting.mkdir()
    (meeting / "Race_1_Auto_Analysis.md").write_text("ready", encoding="utf-8")

    with patch.object(hook, "_build_target_snapshot", return_value=None), \
            patch.object(hook.subprocess, "run") as deploy:
        assert not hook._run_deploy(
            source="test",
            target_dir=meeting,
            allow_failure=True,
            clear_queue_on_success=False,
        )

    deploy.assert_not_called()


def test_auth_failure_reports_error_without_retry(capsys):
    result = type("Result", (), {"returncode": 77, "stdout": "[ERROR] invalid api token\n", "stderr": ""})()
    with patch.object(hook.subprocess, "run", return_value=result) as run:
        assert not hook._run_deploy(source="test", target_dir=None, allow_failure=True, clear_queue_on_success=False)
    assert run.call_count == 1
    assert "[ERROR] invalid api token" in capsys.readouterr().out


def test_structured_auth_and_timeout(capsys):
    import subprocess
    result = type("Result", (), {"returncode": 77, "stdout": "[ERROR] invalid token", "stderr": ""})()
    with patch.object(hook.subprocess, "run", return_value=result):
        outcome = hook.run_post_success_cloudflare_deploy_result(source="test")
    assert not outcome.ok and outcome.error_class == "auth" and "invalid token" in outcome.detail
    with patch.object(hook.subprocess, "run", side_effect=subprocess.TimeoutExpired("deploy", 30, output=b"partial", stderr=b"error")):
        outcome = hook.run_post_success_cloudflare_deploy_result(source="test")
    assert outcome.error_class == "timeout" and "partial" in capsys.readouterr().out


def test_deploy_output_redacts_credentials():
    secret = 'a' * 48
    for value in (f'Bearer {secret}', f'CLOUDFLARE_API_TOKEN={secret}', secret):
        assert secret not in hook._redact_output(value)


def test_whoami_preflight_json_classification(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    script = (Path(__file__).resolve().parents[5] / 'Horse_Racing_Dashboard/deploy.sh').read_text()
    code = script.split("<<'PYA'\n", 1)[1].split('\nPYA', 1)[0]
    npx = tmp_path / 'npx'
    npx.write_text('#!/bin/sh\nprintf %s "$TEST_WHOAMI"\nexit "${TEST_EXIT:-0}"\n')
    npx.chmod(0o755)
    env = {**os.environ, 'PATH': str(tmp_path) + os.pathsep + os.environ['PATH'], 'WRANGLER_VERSION': '1'}
    env.pop('CLOUDFLARE_ACCOUNT_ID', None)
    for payload, account, rc, expected in [
        ('{"error":"network"}', '123', '0', 1),
        ('{"error":"network"}', '', '1', 1),
        ('not json', '123', '0', 1),
        ('{"loggedIn":false}', '123', '0', 77),
        ('{"accounts":[]}', '', '0', 77),
        ('{"accounts":[]}', '123', '0', 0),
        ('{"accounts":[{"id":"abc"}]}', '', '0', 0),
    ]:
        e = {**env, 'TEST_WHOAMI': payload, 'TEST_EXIT': rc}
        if account:
            e['CLOUDFLARE_ACCOUNT_ID'] = account
        result = subprocess.run([sys.executable, '-c', code], env=e, capture_output=True, text=True)
        assert result.returncode == expected, (payload, result.stderr)


def test_timing_output_failure_keeps_lock_and_original_exception(monkeypatch, capsys):
    import builtins
    from contextlib import contextmanager
    import pytest

    events = []
    @contextmanager
    def lock():
        events.append("acquired")
        try:
            yield
        finally:
            events.append("released")

    original_print = builtins.print
    def broken_timing(*args, **kwargs):
        if args and isinstance(args[0], str) and args[0].startswith('{"stage"'):
            raise OSError("output failure")
        return original_print(*args, **kwargs)

    monkeypatch.setattr(hook, "publication_lock", lock)
    monkeypatch.setattr(builtins, "print", broken_timing)
    @hook._timed_publication
    def work():
        events.append("work")
        raise ValueError("original")
    with pytest.raises(ValueError, match="original"):
        work()
    assert events == ["acquired", "work", "released"]
    assert "Warning" in capsys.readouterr().err


def test_snapshot_decision_only_checked_once_by_deploy(tmp_path, monkeypatch):
    # Real _build_target_snapshot (not mocked): a flip-flopping scan must not
    # let a failed snapshot fall through into deploy.
    answers = iter([True, False, False])
    calls = []
    monkeypatch.setattr(hook, "_is_scored_meeting", lambda target: calls.append(target) or next(answers))
    monkeypatch.setattr(hook, "DASHBOARD_FETCH_LIVE", tmp_path / "missing-fetch")
    ran = []
    monkeypatch.setattr(hook.subprocess, "run", lambda *a, **k: ran.append(a))
    result = hook._run_deploy(source="test", target_dir=tmp_path, allow_failure=True, clear_queue_on_success=False)
    assert not result.ok
    assert calls == [tmp_path]
    assert ran == []


def test_early_exit_does_not_remove_inherited_wrangler_output(tmp_path):
    import os
    import subprocess
    inherited = tmp_path / "inherited"
    inherited.write_text("keep")
    script = Path(__file__).resolve().parents[5] / "Horse_Racing_Dashboard/deploy.sh"
    env = {**os.environ, "_WC_DASHBOARD_PUBLICATION_LOCK_HELD": "1", "wrangler_output": str(inherited)}
    result = subprocess.run(["bash", str(script), "--invalid"], env=env, capture_output=True)
    assert result.returncode == 1
    assert inherited.read_text() == "keep"


def test_hkjc_replacement_flag_is_scoped_to_deploy(monkeypatch):
    monkeypatch.delenv('WC_DASHBOARD_HKJC_REPLACEMENT', raising=False)
    monkeypatch.delenv(hook.DISABLE_ENV, raising=False)
    monkeypatch.delenv(hook.BATCH_MODE_ENV, raising=False)
    monkeypatch.setattr(hook, '_clear_queue', lambda: None)
    with patch.object(hook.subprocess, 'run', return_value=_Result()) as run:
        assert hook.run_post_success_cloudflare_deploy_result(source='HKJC', allow_hkjc_replacement=True).ok
        assert run.call_args.kwargs['env']['WC_DASHBOARD_HKJC_REPLACEMENT'] == '1'
        assert hook.run_post_success_cloudflare_deploy_result(source='NBA').ok
        assert 'WC_DASHBOARD_HKJC_REPLACEMENT' not in run.call_args.kwargs['env']


def test_hkjc_orchestrator_passes_replacement_flag():
    import ast
    path = hook.PROJECT_ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi/scripts/hkjc_orchestrator.py'
    tree = ast.parse(path.read_text())
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == 'run_post_success_cloudflare_deploy']
    assert len(calls) == 1
    assert any(k.arg == 'allow_hkjc_replacement' and isinstance(k.value, ast.Constant) and k.value.value is True for k in calls[0].keywords)
