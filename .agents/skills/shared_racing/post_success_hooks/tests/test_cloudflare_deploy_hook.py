import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import cloudflare_deploy_hook as hook
import pytest


class _Result:
    returncode = 0


@pytest.fixture(autouse=True)
def _isolated_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(hook, "QUEUE_PATH", tmp_path / "queue" / "post_success_deploy_queue.json")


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
            patch.object(hook, "_run_group", side_effect=fake_run):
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
            patch.object(hook, "_run_group") as deploy:
        assert not hook._run_deploy(
            source="test",
            target_dir=meeting,
            allow_failure=True,
            clear_queue_on_success=False,
        )

    deploy.assert_not_called()


def test_auth_failure_reports_error_without_retry(capsys):
    result = type("Result", (), {"returncode": 77, "stdout": "[ERROR] invalid api token\n", "stderr": ""})()
    with patch.object(hook, "_run_group", return_value=result) as run:
        assert not hook._run_deploy(source="test", target_dir=None, allow_failure=True, clear_queue_on_success=False)
    assert run.call_count == 1
    assert "[ERROR] invalid api token" in capsys.readouterr().out


def test_structured_auth_and_timeout(capsys):
    import subprocess
    result = type("Result", (), {"returncode": 77, "stdout": "[ERROR] invalid token", "stderr": ""})()
    with patch.object(hook, "_run_group", return_value=result):
        outcome = hook.run_post_success_cloudflare_deploy_result(source="test")
    assert not outcome.ok and outcome.error_class == "auth" and "invalid token" in outcome.detail
    with patch.object(hook, "_run_group", side_effect=subprocess.TimeoutExpired("deploy", 30, output="partial", stderr="error")):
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
    monkeypatch.setattr(hook, "_run_group", lambda *a, **k: ran.append(a))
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
    env = {**os.environ, "wrangler_output": str(inherited)}
    env.pop("_WC_DASHBOARD_PUBLICATION_LOCK_HELD", None)  # 經 wrapper 攞（conftest 已隔離鎖路徑）
    result = subprocess.run(["bash", str(script), "--invalid"], env=env, capture_output=True)
    assert result.returncode == 1
    assert inherited.read_text() == "keep"


def test_hkjc_replacement_flag_is_scoped_to_deploy(monkeypatch):
    monkeypatch.delenv('WC_DASHBOARD_HKJC_REPLACEMENT', raising=False)
    monkeypatch.delenv(hook.DISABLE_ENV, raising=False)
    monkeypatch.delenv(hook.BATCH_MODE_ENV, raising=False)
    with patch.object(hook, '_run_group', return_value=_Result()) as run:
        assert hook.run_post_success_cloudflare_deploy_result(source='HKJC', allow_hkjc_replacement=True).ok
        assert run.call_args.kwargs['env']['WC_DASHBOARD_HKJC_REPLACEMENT'] == '1'
        assert hook.run_post_success_cloudflare_deploy_result(source='NBA').ok
        assert 'WC_DASHBOARD_HKJC_REPLACEMENT' not in run.call_args.kwargs['env']


def _ok(*_args, **_kwargs):
    return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()


def test_success_only_clears_items_read_when_publish_started():
    hook.queue_post_success_deploy(source="AU", target_dir=Path("/m/a"))
    hook.queue_post_success_deploy(source="HKJC", target_dir=Path("/m/h"))

    def deploy_while_more_arrive(*args, **kwargs):
        hook.queue_post_success_deploy(source="AU", target_dir=Path("/m/a"))   # 同一場再入隊
        hook.queue_post_success_deploy(source="NBA", target_dir=Path("/m/n"))
        return _ok()

    with patch.object(hook, "_run_group", side_effect=deploy_while_more_arrive):
        assert hook.flush_post_success_cloudflare_deploy(allow_failure=False)
    assert [(i["source"], i["target_dir"]) for i in hook._read_queue()] == [("AU", "/m/a"), ("NBA", "/m/n")]


def test_failed_deploy_keeps_whole_queue():
    hook.queue_post_success_deploy(source="AU", target_dir=Path("/m/a"))
    failed = type("Result", (), {"returncode": 1, "stdout": "", "stderr": ""})()
    with patch.object(hook, "_run_group", return_value=failed):
        assert not hook.flush_post_success_cloudflare_deploy(allow_failure=True)
    assert len(hook._read_queue()) == 1


def test_manual_clear_during_deploy_is_not_overwritten(capsys):
    hook.queue_post_success_deploy(source="AU", target_dir=Path("/m/a"))

    def clear_then_queue(*args, **kwargs):
        hook._clear_queue()
        hook.queue_post_success_deploy(source="NBA", target_dir=Path("/m/n"))
        return _ok()

    with patch.object(hook, "_run_group", side_effect=clear_then_queue):
        assert hook.flush_post_success_cloudflare_deploy(allow_failure=False)
    assert [i["source"] for i in hook._read_queue()] == ["NBA"]
    assert "前段俾人改過" in capsys.readouterr().err


def test_corrupt_queue_fails_loudly_and_is_not_overwritten():
    hook.QUEUE_PATH.parent.mkdir(parents=True)
    hook.QUEUE_PATH.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError):
        hook.queue_post_success_deploy(source="AU", target_dir=Path("/m/a"))
    assert hook.QUEUE_PATH.read_text(encoding="utf-8") == "{broken"


def test_concurrent_enqueue_loses_nothing():
    import threading
    threads = [threading.Thread(target=hook.queue_post_success_deploy,
                                kwargs={"source": f"S{n}", "target_dir": None}) for n in range(30)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(i["source"] for i in hook._read_queue()) == sorted(f"S{n}" for n in range(30))


def test_deploy_child_inherits_the_same_lock_fd():
    import sys as _sys
    helper = hook.PROJECT_ROOT / ".agents/skills/shared_wong_choi/dashboard_publish_lock.py"
    with hook.publication_lock():
        result = hook._run_group([_sys.executable, str(helper), "--verify"], timeout=30)
    assert result.returncode == 0, result.stderr


def test_timeout_kills_whole_process_group_before_returning(tmp_path, monkeypatch):
    import os
    import subprocess
    monkeypatch.setattr(hook, "GROUP_EXIT_GRACE_SEC", 3)
    pid_file = tmp_path / "grandchild.pid"
    script = tmp_path / "slow.sh"
    script.write_text(f"#!/bin/bash\nsleep 60 &\necho $! > {pid_file}\nwait\n")
    script.chmod(0o755)
    with pytest.raises(subprocess.TimeoutExpired):
        hook._run_group([str(script)], timeout=1)
    grandchild = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(grandchild, 0)


def test_hkjc_orchestrator_passes_replacement_flag():
    import ast
    path = hook.PROJECT_ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi/scripts/hkjc_orchestrator.py'
    tree = ast.parse(path.read_text())
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == 'run_post_success_cloudflare_deploy']
    assert len(calls) == 1
    assert any(k.arg == 'allow_hkjc_replacement' and isinstance(k.value, ast.Constant) and k.value.value is True for k in calls[0].keywords)


def test_same_second_clear_and_requeue_keeps_new_request(monkeypatch):
    class FrozenDatetime:
        @staticmethod
        def now():
            from datetime import datetime
            return datetime(2026, 12, 27, 12, 0, 0)
    monkeypatch.setattr(hook, "datetime", FrozenDatetime)
    hook.queue_post_success_deploy(source="AU", target_dir=Path("/m/a"))
    started = hook._read_queue()
    hook._clear_queue()
    hook.queue_post_success_deploy(source="AU", target_dir=Path("/m/a"))
    hook._drop_published(started)
    assert len(hook._read_queue()) == 1


def test_interruption_cleans_process_group(monkeypatch):
    import subprocess
    real_popen = subprocess.Popen
    child = []
    def interrupted(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        if child:
            return proc
        child.append(proc)
        communicate = proc.communicate
        calls = iter([True, False])
        def interrupt_once(*args, **kwargs):
            if next(calls, False):
                raise KeyboardInterrupt
            return communicate(*args, **kwargs)
        proc.communicate = interrupt_once
        return proc
    monkeypatch.setattr(hook.subprocess, "Popen", interrupted)
    try:
        with pytest.raises(KeyboardInterrupt):
            hook._run_group([sys.executable, "-c", "import time; time.sleep(60)"], timeout=10)
        assert child[0].poll() is not None
    finally:
        if child and child[0].poll() is None:
            child[0].kill()
            child[0].wait()


def test_timeout_handles_incomplete_utf8():
    import subprocess
    with pytest.raises(subprocess.TimeoutExpired) as exc:
        hook._run_group([sys.executable, "-c", "import os,time; os.write(1, b'\\xe4'); time.sleep(60)"], timeout=1)
    assert "\ufffd" in exc.value.output


def test_descendants_follow_parent_links_and_ignore_zombies(monkeypatch):
    class Result:
        stdout = "10 1 S\n11 10 S\n12 11 Z\n13 11 S\n99 1 S\n"
    monkeypatch.setattr(hook.subprocess, "run", lambda *args, **kwargs: Result())
    tracked = {10}
    assert hook._deploy_descendants(tracked) == [10, 11, 13]
    assert tracked == {10, 11, 12, 13}

@pytest.mark.parametrize("cancel", ["timeout", "sigterm"])
def test_outer_runner_cancellation_stops_deploy_and_releases_lock(tmp_path, cancel):
    import fcntl
    import os
    import signal
    import subprocess
    import time

    skills = hook.PROJECT_ROOT / ".agents/skills"
    scripts = Path(hook.__file__).parent
    lock = tmp_path / "publication.lock"
    pidfile = tmp_path / "deploy.pid"
    deploy = tmp_path / "deploy.py"
    deploy.write_text("import os,time\nfrom pathlib import Path\nPath(os.environ['TEST_PID']).write_text(str(os.getpid()))\ntime.sleep(60)\n")
    child = tmp_path / "hook_child.py"
    child.write_text(f"import sys\nsys.path.insert(0, {str(scripts)!r})\nimport cloudflare_deploy_hook as h\nwith h.publication_lock():\n h._run_group([sys.executable, {str(deploy)!r}], timeout=60)\n")
    runner = tmp_path / "runner.py"
    runner.write_text(f"import sys\nfrom pathlib import Path\nsys.path.insert(0, {str(skills)!r})\nfrom shared_wong_choi.process_runner import run_bounded\nrun_bounded([sys.executable, {str(child)!r}], cwd=Path({str(tmp_path)!r}), timeout={3 if cancel == 'timeout' else 60})\n")
    env = dict(os.environ, WC_DASHBOARD_PUBLICATION_LOCK_PATH=str(lock), TEST_PID=str(pidfile))
    proc = subprocess.Popen([sys.executable, str(runner)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    pid = None
    try:
        deadline = time.monotonic() + 10
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pidfile.exists(), "發佈程序冇啟動"
        pid = int(pidfile.read_text())
        if cancel == "sigterm":
            proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=10)
        assert proc.returncode != 0
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            pytest.fail("外層取消後發佈程序仍然存在")
        with lock.open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
        if pid:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

import subprocess

@pytest.mark.parametrize("error", [PermissionError("ps 被拒"), subprocess.TimeoutExpired("ps", 5)])
def test_ps_failure_still_reaps_direct_child(monkeypatch, error):
    real_popen = subprocess.Popen
    children = []
    def capture(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        children.append(proc)
        return proc
    monkeypatch.setattr(hook.subprocess, "Popen", capture)
    monkeypatch.setattr(hook, "_deploy_descendants", lambda tracked: (_ for _ in ()).throw(error))
    try:
        with pytest.raises(RuntimeError, match="未能確認"):
            hook._run_group([sys.executable, "-c", "import time; time.sleep(60)"], timeout=1)
        assert children[0].poll() is not None
    finally:
        if children and children[0].poll() is None:
            children[0].kill()
            children[0].communicate()


def test_direct_hkjc_upload_only_records_success_without_claiming_a_prediction(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(hook, "_build_target_snapshot", lambda *a, **kw: tmp_path / "dashboard.json")
    for code in [1, 0]:
        result = type("Result", (), {"returncode": code})()
        monkeypatch.setattr(hook, "_run_group", lambda *a, **kw: result)
        hook._run_deploy(source="HKJC", target_dir=tmp_path, allow_failure=True,
                         clear_queue_on_success=False, allow_hkjc_replacement=True)
        records = [json.loads(p.read_bytes()) for p in (tmp_path / "Prediction_Deployments").glob("*.json")]
        assert [r["snapshot"] for r in records] == ([] if code else [None])
