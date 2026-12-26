from __future__ import annotations

import fcntl
import json
import plistlib
from pathlib import Path

import pytest

from test_release_manager import git, repo as repo_fixture
from shared_wong_choi import release_activation, release_approval, release_automation
from shared_wong_choi.release_events import ReleaseEventStore
from shared_wong_choi.release_manager import ReleaseError, prepare_release


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    # 唔好讀本機真 launchd／真排程鎖：生產根指去臨時位，等排程嘅邏輯另有測試。
    monkeypatch.setattr(release_automation, "production_roots", lambda: {
        domain: tmp_path / "production" for domain in ("au", "hkjc", "nba", "tennis")})
    monkeypatch.setattr(release_automation, "_wait_for_schedules", lambda domains, roots: {
        "waited_seconds": 0.0, "still_running": [], "unknown_locks": []})
    return repo_fixture.__wrapped__(tmp_path)


def enable(repo: Path) -> None:
    path = repo / release_automation.CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"enabled": True, "authorization": "user request"}))
    git(repo, "add", str(release_automation.CONFIG_PATH))
    git(repo, "commit", "-m", "enable delegated approval")
    git(repo, "push", "origin", "main")


def release(repo: Path, *, notify: bool = False,
            path: str = ".agents/skills/nba/scripts/nba_engine.py") -> dict:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text("VALUE = 1\n")
    return prepare_release(
        repo, paths=[path], message="fix: engine",
        expected_results=["Avoid missing runner history"],
        state_root=repo.parent / "state" / "releases", notify=notify,
    )


def test_delegated_release_merges_exact_commit_and_activates(repo, monkeypatch):
    enable(repo)
    calls = []
    monkeypatch.setattr(release_activation, "activate_release",
                        lambda *args, **kwargs: calls.append(kwargs) or {"status": "activated"})
    result = release(repo)
    assert result["status"] == "merged"
    assert result["automation_status"] == "completed"
    assert result["activation"] == "succeeded"
    assert git(repo.parent / "remote.git", "rev-parse", "main") == result["commit"]
    assert calls[0]["selector"] == result["commit"]
    events = ReleaseEventStore(repo.parent / "state" / "release-events").list(result["release_id"])
    approval = next(e for e in events if e["event_type"] == "approval_granted")
    assert approval["actor"] == "user-delegated:auto-release"
    assert approval["detail"]["authorization"] == "user request"
    manifest = json.loads(Path(result["manifest"]).read_text())
    assert manifest["status"] == "pushed"
    assert manifest["expected_results"] == ["Avoid missing runner history"]


def test_clean_commit_recheck_failure_blocks_automatic_merge(repo, monkeypatch):
    enable(repo)
    base = git(repo, "rev-parse", "origin/main")
    def failed(*args):
        raise ReleaseError("approval recheck gate failed")
    monkeypatch.setattr(release_approval, "_run_gate_in_clean_clone", failed)
    result = release(repo)
    assert result["automation_status"] == "blocked"
    assert "recheck gate failed" in result["error"]
    assert git(repo.parent / "remote.git", "rev-parse", "main") == base


def test_activation_failure_reports_merged_but_incomplete(repo, monkeypatch):
    enable(repo)
    def failed(*args, **kwargs):
        raise ReleaseError("activation failed; rollback complete")
    monkeypatch.setattr(release_activation, "activate_release", failed)
    result = release(repo)
    assert result["status"] == "merged"
    assert result["automation_status"] == "blocked"
    assert result["activation"] != "succeeded"
    assert "rollback complete" in result["error"]


def test_missing_production_roots_blocks_before_merge(repo, monkeypatch):
    enable(repo)
    base = git(repo, "rev-parse", "origin/main")
    source = repo / ".agents/skills/nba/engine.py"
    source.parent.mkdir(parents=True)
    source.write_text("VALUE = 1\n")
    monkeypatch.setattr(release_automation, "production_roots", lambda: {})
    result = prepare_release(repo, paths=[str(source.relative_to(repo))], message="fix: nba",
                             state_root=repo.parent / "state/releases", notify=False)
    assert result["automation_status"] == "blocked"
    assert "nba" in result["error"]
    assert git(repo.parent / "remote.git", "rev-parse", "main") == base


def test_release_without_sync_targets_merges_but_never_claims_activation(repo, monkeypatch):
    """覆核甲項：只改 colab_queue.py 冇同步目標，照舊 merge，靠自動更新追上，但唔可以報已啟用。"""
    from shared_wong_choi import release_manager
    enable(repo)
    messages = []
    monkeypatch.setattr(release_manager, "_notify",
                        lambda repo, message, **kwargs: messages.append(message) or {"ok": True})
    def must_not_activate(*args, **kwargs):
        raise AssertionError("no sync target must not run activation")
    monkeypatch.setattr(release_activation, "activate_release", must_not_activate)
    result = release(repo, notify=True, path=".agents/scripts/colab_queue.py")
    assert result["status"] == "merged" and result["automation_status"] == "completed"
    assert result["activation"] == "awaiting_self_update" and "等自動更新" in result["activation_note"]
    assert git(repo.parent / "remote.git", "rev-parse", "main") == result["commit"]
    assert "等自動更新" in messages[-1] and "發佈完成" not in messages[-1] and "succeeded" not in messages[-1]
    events = ReleaseEventStore(repo.parent / "state" / "release-events").list(result["release_id"])
    assert not any(e["event_type"].startswith("activation_") for e in events)


@pytest.mark.parametrize("when", ["queued", "gate"])
def test_rejection_during_auto_approval_stops_the_push(repo, monkeypatch, when):
    """審計第 2 項：排隊或跑閘期間拒絕，唔可以之後照批准兼 push main。"""
    from shared_wong_choi.release_approval import reject_release
    enable(repo)
    base = git(repo, "rev-parse", "origin/main")
    state = repo.parent / "state"
    if when == "queued":
        from contextlib import contextmanager
        real_lock = release_automation._queued_release_lock

        @contextmanager
        def lock_then_reject(state_root, *, manifest):
            reject_release(repo, state_root, selector=manifest["commit"], actor="telegram:kelvin",
                           reason="排隊期間拒絕", notify=False)
            with real_lock(state_root, manifest=manifest) as waited:
                yield waited
        monkeypatch.setattr(release_automation, "_queued_release_lock", lock_then_reject)
    else:
        real_gate = release_approval._run_gate_in_clean_clone

        def gate_then_reject(source, commit, check):
            receipt = real_gate(source, commit, check)
            reject_release(repo, state, selector=commit, actor="telegram:kelvin", reason="跑閘期間拒絕", notify=False)
            return receipt
        monkeypatch.setattr(release_approval, "_run_gate_in_clean_clone", gate_then_reject)
    result = release(repo)
    assert result["automation_status"] == "blocked" and result["status"] == "rejected"
    assert git(repo.parent / "remote.git", "rev-parse", "main") == base
    events = ReleaseEventStore(state / "release-events").list(result["release_id"])
    assert "approval_granted" not in [e["event_type"] for e in events]


def test_rejection_waits_for_an_approval_already_pushing(repo, monkeypatch):
    """拒絕撞正批准 push 緊：要等 push 記錄完先睇狀態，唔可以喺已 merge 嘅版本記拒絕。"""
    import threading
    from shared_wong_choi.release_approval import reject_release
    enable(repo)
    state = repo.parent / "state"
    real_run, outcome = release_approval._run, {}

    def push_slowly(root, *args, **kwargs):
        if args[:2] == ("git", "push") and str(args[-1]).endswith(":main"):
            commit = str(args[-1]).split(":")[0]
            def reject():
                try:
                    reject_release(repo, state, selector=commit, actor="telegram:kelvin", notify=False)
                except ReleaseError as exc:
                    outcome["error"] = str(exc)
            worker = threading.Thread(target=reject)
            worker.start()
            worker.join(0.5)
            assert worker.is_alive()        # 揸住決定鎖，拒絕要等
            outcome["worker"] = worker
        return real_run(root, *args, **kwargs)
    monkeypatch.setattr(release_approval, "_run", push_slowly)
    monkeypatch.setattr(release_activation, "activate_release", lambda *a, **k: {"status": "activated"})
    result = release(repo)
    outcome["worker"].join(10)
    assert result["status"] == "merged"
    assert "already merged" in outcome["error"]
    events = ReleaseEventStore(state / "release-events").list(result["release_id"])
    assert "approval_rejected" not in [e["event_type"] for e in events]


def test_invalid_automation_config_cannot_silently_enable(repo):
    path = repo / release_automation.CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"enabled": "false"}')
    with pytest.raises(ReleaseError, match="boolean"):
        release_automation.release_automation_config(repo)
    path.write_text('{"enabled": true}')
    with pytest.raises(ReleaseError, match="authorization"):
        release_automation.release_automation_config(repo)


def test_telegram_reports_expected_results_and_outcome(repo, monkeypatch):
    from shared_wong_choi import release_manager
    enable(repo)
    messages = []
    monkeypatch.setattr(release_manager, "_notify",
                        lambda repo, message, **kwargs: messages.append(message) or {"ok": True})
    monkeypatch.setattr(release_activation, "activate_release", lambda *a, **k: {"status": "activated"})
    result = release(repo, notify=True)
    assert len(messages) == 2
    assert all("Avoid missing runner history" in m for m in messages)
    assert "/approve" not in "\n".join(messages)
    assert "succeeded" in messages[-1]
    assert result["telegram"]["ok"]


def test_disabling_setting_restores_manual_approval(repo):
    enable(repo)
    path = repo / release_automation.CONFIG_PATH
    path.write_text('{"enabled": false}')
    git(repo, "add", str(release_automation.CONFIG_PATH))
    git(repo, "commit", "-m", "restore manual approval")
    git(repo, "push", "origin", "main")
    base = git(repo, "rev-parse", "origin/main")
    result = release(repo)
    assert result["status"] == "pushed"
    assert result["approval_mode"] == "telegram"
    assert git(repo.parent / "remote.git", "rev-parse", "main") == base


def test_roots_are_derived_from_installed_scripts_without_working_directory(monkeypatch):
    monkeypatch.setattr(release_automation, "DOMAIN_LABELS", {"nba": {"job": ("nba/run.sh",)}})
    monkeypatch.setattr(Path, "exists", lambda path: True)
    monkeypatch.delenv("WC_NBA_PRODUCTION_ROOT", raising=False)
    monkeypatch.setattr(release_automation, "_load_plist", lambda path: (
        {"ProgramArguments": ["/bin/zsh", "/tmp/runtime/nba/run.sh"]}, None))
    assert release_automation.production_roots() == {"nba": Path("/tmp/runtime").resolve()}


def test_conflicting_installed_roots_are_not_guessed(monkeypatch):
    monkeypatch.setattr(release_automation, "DOMAIN_LABELS", {
        "nba": {"one": ("nba/run.sh",), "two": ("nba/run.sh",)}})
    monkeypatch.delenv("WC_NBA_PRODUCTION_ROOT", raising=False)
    monkeypatch.setattr(Path, "exists", lambda path: True)
    monkeypatch.setattr(release_automation, "_load_plist", lambda path: (
        {"ProgramArguments": [f"/tmp/{path.stem}/nba/run.sh"]}, None))
    assert release_automation.production_roots() == {}


def test_missing_optional_job_does_not_hide_existing_production_root(monkeypatch):
    monkeypatch.setattr(release_automation, "DOMAIN_LABELS", {
        "hkjc": {"intraday": ("hk/run.sh",), "prerace": ("hk/run.sh",)}})
    monkeypatch.delenv("WC_HKJC_PRODUCTION_ROOT", raising=False)
    monkeypatch.setattr(Path, "exists", lambda path: path.stem != "intraday")
    monkeypatch.setattr(release_automation, "_load_plist", lambda path: (
        {"ProgramArguments": ["/tmp/production/hk/run.sh"]}, None))
    assert release_automation.production_roots() == {"hkjc": Path("/tmp/production").resolve()}


def test_generated_hkjc_cache_survives_sync_and_rollback(repo):
    cache = Path(".agents/scripts/hkjc_draw_stats.json")
    (repo / cache).parent.mkdir(parents=True)
    (repo / cache).write_text('{"meeting": "baseline"}')
    git(repo, "add", str(cache))
    git(repo, "commit", "-m", "base draw cache")
    git(repo, "push", "origin", "main")
    base = git(repo, "rev-parse", "HEAD")
    production = repo.parent / "production"
    git(repo.parent, "clone", str(repo.parent / "remote.git"), str(production))
    runtime = '{"meeting": "current", "draw": [1, 2, 3]}'
    (production / cache).write_text(runtime)
    (repo / cache).write_text('{"meeting": "candidate"}')
    git(repo, "add", str(cache))
    git(repo, "commit", "-m", "next version")
    git(repo, "push", "origin", "main")
    commit = git(repo, "rev-parse", "HEAD")
    release_activation._sync_checkout(production, commit)
    assert (production / cache).read_text() == runtime
    release_activation._rollback_checkout(production, base)
    assert (production / cache).read_text() == runtime


def hold(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("w")
    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return handle


def test_activation_waits_until_running_schedule_releases_its_lock(tmp_path, monkeypatch):
    handle = hold(release_automation._schedule_lock("nba", tmp_path))
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        handle.close()          # 嗰班跑完
    monkeypatch.setattr(release_automation.time, "sleep", sleep)
    result = release_automation._wait_for_schedules(["nba", "hkjc"], {"nba": tmp_path, "hkjc": tmp_path})
    assert len(sleeps) == 1 and result["still_running"] == [] and result["unknown_locks"] == []


def test_schedule_wait_is_bounded_and_names_who_is_still_running(tmp_path, monkeypatch):
    monkeypatch.setattr(release_automation, "SCHEDULE_WAIT_SECONDS", 0.0)
    with hold(release_automation._schedule_lock("hkjc", tmp_path)):
        result = release_automation._wait_for_schedules(["nba", "hkjc"], {"nba": tmp_path, "hkjc": tmp_path})
    assert result["still_running"] == ["hkjc"]


def test_probe_never_keeps_or_creates_a_schedule_lock(tmp_path):
    path = release_automation._schedule_lock("nba", tmp_path)
    assert release_automation._lock_is_held(path) is False and not path.exists()
    hold(path).close()
    assert release_automation._lock_is_held(path) is False
    hold(path).close()          # 試完之後排程照攞到


def test_schedule_locks_follow_each_domain_runtime(tmp_path, monkeypatch):
    monkeypatch.delenv("WONGCHOI_AU_DATA_ROOT", raising=False)
    monkeypatch.delenv("WONGCHOI_HK_DATA_ROOT", raising=False)
    monkeypatch.delenv("WONGCHOI_DATA_ROOT", raising=False)
    assert release_automation._schedule_lock("au", tmp_path) is None
    (tmp_path / ".wongchoi_au_data_root").write_text(f"{tmp_path}/data\n")
    assert release_automation._schedule_lock("au", tmp_path) == tmp_path / "data/.au_daily_schedule.lock"
    monkeypatch.setenv("WONGCHOI_AU_DATA_ROOT", str(tmp_path / "other"))        # 排程係環境變數行先
    assert release_automation._schedule_lock("au", tmp_path) == tmp_path / "other/.au_daily_schedule.lock"
    monkeypatch.setenv("WONGCHOI_HK_DATA_ROOT", str(tmp_path / "hk"))
    assert release_automation._schedule_lock("hkjc_live", tmp_path) == tmp_path / "hk/HKJC_Race_Results_Database/_live/.lock"
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert release_automation._schedule_lock("tennis", tmp_path) == (
        tmp_path / "tennis-wong-choi/data/logs/tennis_daily_schedule.lock")
    label = next(iter(release_automation.DOMAIN_LABELS["tennis"]))
    plist = tmp_path / "Library/LaunchAgents" / f"{label}.plist"
    plist.parent.mkdir(parents=True)
    plist.write_bytes(plistlib.dumps({"ProgramArguments": [f"{tmp_path}/run.sh"],
                                      "EnvironmentVariables": {"TENNIS_LOG_DIR": f"{tmp_path}/logs"}}))
    assert release_automation._schedule_lock("tennis", tmp_path) == tmp_path / "logs/tennis_daily_schedule.lock"


def test_lock_paths_match_the_schedulers_own_source():
    """排程改咗把鎖而呢度冇跟，就會靜靜變返唔等。"""
    skills = Path(release_automation.__file__).resolve().parents[1]
    hkjc = (skills / "hkjc_racing/hkjc_daily_auto/hkjc_daily_schedule.py").read_text(encoding="utf-8")
    assert 'DEFAULT_STATE = STATE_DIR / "hkjc_daily_state.json"' in hkjc and '.with_suffix(".lock")' in hkjc
    assert 'STATE_DIR / "nba_daily_schedule.lock"' in (
        skills / "nba/nba_daily_auto/nba_daily_schedule.py").read_text(encoding="utf-8")
    assert 'Path(AU_RACING) / ".au_daily_schedule.lock"' in (
        skills / "au_racing/au_daily_auto/au_daily_schedule.py").read_text(encoding="utf-8")
    assert 'LOCK_NAME = "tennis_daily_schedule.lock"' in (
        skills.parents[1] / "tennis-wong-choi/scripts/tennis_daily_schedule.py").read_text(encoding="utf-8")


def test_release_waits_for_schedules_before_activation_starts(repo, monkeypatch):
    enable(repo)
    order = []
    monkeypatch.setattr(release_automation, "_wait_for_schedules", lambda domains, roots: order.append("wait") or {
        "waited_seconds": 0.0, "still_running": [], "unknown_locks": []})
    monkeypatch.setattr(release_activation, "activate_release",
                        lambda *args, **kwargs: order.append("activate") or {"status": "activated"})
    assert release(repo)["schedule_wait"]["still_running"] == []
    assert order == ["wait", "wait", "activate"]


def test_a_schedule_starting_during_merge_defers_activation_and_can_resume(repo, monkeypatch):
    """merge 期間先開工嘅班：唔硬換、唔當失敗，留「已 merge 未啟用」；空咗再跑同一句補做。"""
    enable(repo)
    waits = iter([[], ["nba"], [], []])     # merge 前空、merge 後 NBA 開咗工；補跑嗰次前後都空
    monkeypatch.setattr(release_automation, "_wait_for_schedules", lambda domains, roots: {
        "waited_seconds": 3600.0, "still_running": next(waits), "unknown_locks": []})
    calls = []
    monkeypatch.setattr(release_activation, "activate_release",
                        lambda *args, **kwargs: calls.append(kwargs["selector"]) or {"status": "activated"})
    result = release(repo)
    assert result["status"] == "merged" and result["automation_status"] == "deferred"
    assert result["activation"] == "deferred" and calls == []
    assert "nba" in result["error"] and f"--commit {result['commit']}" in result["error"]
    assert git(repo.parent / "remote.git", "rev-parse", "main") == result["commit"]
    resumed = release_automation.auto_approve_release(
        repo, repo.parent / "state", selector=result["commit"], notify=False)
    assert resumed["automation_status"] == "completed" and calls == [result["commit"]]


def test_tennis_price_jobs_have_their_own_locks(tmp_path, monkeypatch):
    monkeypatch.setattr(release_automation.Path, "home", lambda: tmp_path)
    names = {d: release_automation._schedule_lock(d, tmp_path).name for d in ("tennis", "tennis_preclose", "tennis_betfair")}
    assert names == {"tennis": "tennis_daily_schedule.lock", "tennis_preclose": "tennis_preclose_refresh.lock",
                     "tennis_betfair": "tennis_betfair_tick.lock"}


def test_platform_locks_follow_the_shared_data_root_when_no_platform_marker(tmp_path, monkeypatch):
    """平台標記檔係可選（SETUP.md）；只有總資料根都要搵到同引擎一樣嘅位，唔可以靜靜當冇排程。"""
    for name in ("WONGCHOI_AU_DATA_ROOT", "WONGCHOI_HK_DATA_ROOT", "WONGCHOI_DATA_ROOT"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".wongchoi_data_root").write_text(f"{tmp_path}/all\n", encoding="utf-8")
    races = tmp_path / "all/Wong Choi Horse Race Analysis"
    assert release_automation._schedule_lock("au", tmp_path) == races / "AU_Racing/.au_daily_schedule.lock"
    assert release_automation._schedule_lock("hkjc_live", tmp_path) == (
        races / "HK_Racing/HKJC_Race_Results_Database/_live/.lock")
    monkeypatch.setenv("WONGCHOI_DATA_ROOT", str(tmp_path / "env"))
    assert release_automation._schedule_lock("au", tmp_path) == (
        tmp_path / "env/Wong Choi Horse Race Analysis/AU_Racing/.au_daily_schedule.lock")


def test_an_unreadable_platform_marker_falls_back_to_the_shared_root(tmp_path, monkeypatch):
    """讀唔到平台標記唔可以拋錯：發佈係 merge 之後先等排程，拋錯就會卡喺「已 merge 未啟用」。"""
    for name in ("WONGCHOI_AU_DATA_ROOT", "WONGCHOI_DATA_ROOT"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".wongchoi_au_data_root").mkdir()       # 用資料夾扮讀唔到，root 都一樣會拋 OSError
    (tmp_path / ".wongchoi_data_root").write_text(f"{tmp_path}/all\n", encoding="utf-8")
    assert release_automation._schedule_lock("au", tmp_path) == (
        tmp_path / "all/Wong Choi Horse Race Analysis/AU_Racing/.au_daily_schedule.lock")

@pytest.mark.parametrize("secondary", ["nba_bet_return", "hkjc_live", "tennis_preclose"])
def test_activation_checks_secondary_locks_on_shared_checkout(tmp_path, monkeypatch, secondary):
    monkeypatch.setattr(release_automation, "SCHEDULE_WAIT_SECONDS", 0.0)
    monkeypatch.setattr(release_automation, "_schedule_lock", lambda domain, root: root / domain)
    with hold(tmp_path / secondary):
        result = release_automation._wait_for_schedules(["nba"], {"nba": tmp_path, "hkjc": tmp_path, "tennis": tmp_path})
    assert secondary in result["still_running"]


def test_schedule_wait_checks_only_updated_checkout_and_repeated_calls(tmp_path, monkeypatch):
    first, other = tmp_path / "first", tmp_path / "other"
    monkeypatch.setattr(release_automation, "SCHEDULE_WAIT_SECONDS", 0.0)
    monkeypatch.setattr(release_automation, "_schedule_lock", lambda domain, root: root / domain)
    roots = {"nba": first, "hkjc": other}
    with hold(other / "hkjc_live"):
        assert release_automation._wait_for_schedules(["nba"], roots)["still_running"] == []
        assert release_automation._wait_for_schedules(["nba"], roots)["still_running"] == []
        assert "hkjc_live" in release_automation._wait_for_schedules(["hkjc"], roots)["still_running"]



def test_other_domain_running_defers_activation(tmp_path, monkeypatch):
    roots = {name: tmp_path for name in ("au", "hkjc", "nba", "tennis")}
    (tmp_path / ".wongchoi_au_data_root").write_text(str(tmp_path))
    monkeypatch.setattr(release_automation, "SCHEDULE_WAIT_SECONDS", 0.0)
    with hold(release_automation._schedule_lock("nba", tmp_path)):
        result = release_automation._wait_for_schedules(["au"], roots)
        assert result["still_running"] == ["nba"]
        with pytest.raises(ReleaseError, match="nba"):
            release_automation._require_idle(["au"], roots)
