"""每個排程 wrapper 開工之前都要追上 `origin/main`。

點解要有呢個 test
-----------------
五個排程住喺同一個 worktree，但 2026-09-09 之前**只有 AU 個 wrapper 會 ff**。
實測嗰日：`origin/main` = `e1cbe606`，排程 worktree 仲喺 `396dc522`（落後三個
commit），因為最後一個 AU run 11:49 收咗工。四個修正 merge 咗、Telegram 報咗
上線，但生產跑緊嘅係舊 code。

真正嘅風險唔係「慢咗」：AU 一停（休季、壞咗、被 disable），其餘四個 domain 就會
**無限期跑舊 code 而冇任何嘢會投訴**。所以呢個係一個「全部都要有」嘅不變式，
唔可以靠人記得 —— 加新 wrapper 嗰陣呢個 test 會即刻嗌。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_ROOT.parents[2]
sys.path.insert(0, str(REPO_ROOT / ".agents" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / ".agents" / "skills"))

import wongchoi_self_update as M  # noqa: E402

#: 每一個俾 launchd 直接叫嘅排程入口。
SCHEDULER_WRAPPERS = (
    ".agents/skills/au_racing/au_daily_auto/run_au_daily_schedule.sh",
    ".agents/skills/hkjc_racing/hkjc_daily_auto/run_hkjc_daily_schedule.sh",
    ".agents/skills/nba/nba_daily_auto/run_nba_daily_schedule.sh",
    ".agents/skills/central_wong_choi/scripts/run_central_daily_maintenance.sh",
    ".agents/skills/central_wong_choi/scripts/run_astra_audit.sh",
    ".agents/skills/central_wong_choi/scripts/run_review_weekly.sh",
    ".agents/skills/central_wong_choi/scripts/run_health_sweep.sh",
    ".agents/skills/central_wong_choi/scripts/run_model_probe.sh",
    ".agents/skills/central_wong_choi/scripts/run_colab_queue.sh",
    "tennis-wong-choi/scripts/run_tennis_daily_schedule.sh",
)


@pytest.mark.parametrize("relative", SCHEDULER_WRAPPERS)
def test_every_scheduler_wrapper_catches_up_with_main(relative: str) -> None:
    path = REPO_ROOT / relative
    assert path.is_file(), f"{relative} 唔見咗 —— 改咗路徑就要同時改呢個 test"
    text = path.read_text(encoding="utf-8")
    # 兩種都收：叫共用 helper，或者自己有 ff 邏輯（AU 因為要保住個 meeting-ID
    # mapping，一直有自己嗰套）。
    assert ("wongchoi_self_update.py" in text) or ("merge --ff-only" in text), (
        f"{relative} 開工之前唔會追 origin/main。五個排程共用一個 worktree，"
        "唔追嘅話 AU 一停就會無限期跑舊 code 而冇任何嘢會投訴。"
    )


def _repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    run = lambda *a: subprocess.run(["git", "-C", str(path), *a], check=True,
                                    capture_output=True)
    run("init", "--quiet", "-b", "main")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    (path / "f.txt").write_text("one\n", encoding="utf-8")
    run("add", "f.txt")
    run("commit", "--quiet", "-m", "one")
    return path


def _clone(origin: Path, dest: Path) -> Path:
    subprocess.run(["git", "clone", "--quiet", str(origin), str(dest)],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(dest), "config", "user.email", "t@example.com"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(dest), "config", "user.name", "t"],
                   check=True, capture_output=True)
    return dest


def _commit(repo: Path, text: str) -> None:
    (repo / "f.txt").write_text(text, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-am", text],
                   check=True, capture_output=True)


def test_behind_main_fast_forwards(tmp_path: Path) -> None:
    origin = _repo(tmp_path / "origin")
    work = _clone(origin, tmp_path / "work")
    _commit(origin, "two\n")

    assert M.self_update(work) == ""
    assert (work / "f.txt").read_text(encoding="utf-8") == "two\n"


def test_a_diverged_branch_is_reported_not_merged(tmp_path: Path) -> None:
    origin = _repo(tmp_path / "origin")
    work = _clone(origin, tmp_path / "work")
    _commit(origin, "upstream\n")
    _commit(work, "local\n")

    warning = M.self_update(work)

    assert "分叉" in warning
    # ⚠️ 最緊要係：一個字都冇改過本機嘅嘢。
    assert (work / "f.txt").read_text(encoding="utf-8") == "local\n"


def test_uncommitted_work_is_never_discarded(tmp_path: Path) -> None:
    origin = _repo(tmp_path / "origin")
    work = _clone(origin, tmp_path / "work")
    _commit(origin, "upstream\n")
    (work / "f.txt").write_text("work in progress\n", encoding="utf-8")

    warning = M.self_update(work)

    assert "fast-forward" in warning
    assert (work / "f.txt").read_text(encoding="utf-8") == "work in progress\n"


def test_a_dead_lock_file_cannot_disable_updates_forever(tmp_path: Path) -> None:
    """鎖要用 flock，唔可以用「個檔存唔存在」。

    process 俾 SIGKILL 殺咗，flock 會由 OS 放返；而「有冇個檔」嗰種鎖會留低一個
    爛鎖，令自動更新**永久靜靜咁停咗** —— 正正就係我哋想避免嗰種失敗形狀。
    """
    origin = _repo(tmp_path / "origin")
    work = _clone(origin, tmp_path / "work")
    _commit(origin, "two\n")
    (work / M.LOCK_NAME).write_text("上一個 process 死咗留低", encoding="utf-8")

    assert M.self_update(work) == ""
    assert (work / "f.txt").read_text(encoding="utf-8") == "two\n"


def test_a_held_lock_skips_instead_of_waiting(tmp_path: Path, monkeypatch) -> None:
    """等夠上限都攞唔到，就照開工。"""
    import fcntl

    monkeypatch.setattr(M, "UPDATE_WAIT_SECONDS", 0)

    origin = _repo(tmp_path / "origin")
    work = _clone(origin, tmp_path / "work")
    _commit(origin, "two\n")

    holder = (work / M.LOCK_NAME).open("w")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        assert M.self_update(work) == ""
        # 另一個 wrapper 做緊 —— 我哋唔再等、唔更新，亦唔當失敗。
        assert (work / "f.txt").read_text(encoding="utf-8") == "one\n"
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        holder.close()


def test_no_upstream_never_raises_and_never_blocks(tmp_path: Path) -> None:
    """fetch 失敗（冇 origin）唔可以令排程唔開工。"""
    work = _repo(tmp_path / "solo")
    warning = M.self_update(work)
    assert warning  # 有嘢報
    assert M.main([str(work)]) == 0  # 但退出碼一定係 0


def test_a_non_git_directory_is_silently_fine(tmp_path: Path) -> None:
    plain = tmp_path / "tarball"
    plain.mkdir()
    assert M.self_update(plain) == ""
    assert M.main([str(plain)]) == 0


def test_the_kill_switch_is_honoured(tmp_path: Path, monkeypatch) -> None:
    origin = _repo(tmp_path / "origin")
    work = _clone(origin, tmp_path / "work")
    _commit(origin, "two\n")
    monkeypatch.setenv("WC_NO_SELF_UPDATE", "1")

    assert M.self_update(work) == ""
    assert (work / "f.txt").read_text(encoding="utf-8") == "one\n"


@pytest.fixture(autouse=True)
def own_temp(tmp_path: Path, monkeypatch) -> Path:
    """延後時間嘅後備記錄唔好寫去真嘅暫存位。"""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(M.tempfile, "gettempdir", lambda: str(folder))
    return folder


@pytest.fixture
def held_hkjc(tmp_path: Path):
    """香港班跑緊：真係由另一個 handle 揸住佢個 run 鎖。"""
    import fcntl

    origin = _repo(tmp_path / "origin")
    work = _clone(origin, tmp_path / "work")
    lock = work / ".agents/skills/hkjc_racing/hkjc_daily_auto/state/hkjc_daily_state.lock"
    lock.parent.mkdir(parents=True)
    with lock.open("w") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield origin, work, holder


def _read(work: Path) -> str:
    return (work / "f.txt").read_text(encoding="utf-8")


def test_a_running_schedule_defers_the_update_until_it_finishes(held_hkjc) -> None:
    import fcntl

    origin, work, holder = held_hkjc
    _commit(origin, "two\n")
    assert M.self_update(work) == ""
    assert _read(work) == "one\n"

    holder.close()
    assert M.self_update(work) == ""
    assert _read(work) == "two\n"


def test_deferral_is_bounded_from_the_first_skip(held_hkjc, monkeypatch) -> None:
    origin, work, _holder = held_hkjc
    # commit 幾舊都唔計，由第一次跳過開始計
    monkeypatch.setenv("GIT_COMMITTER_DATE", f"{int(M.time.time()) - 5 * M.MAX_DEFER_SECONDS} +0000")
    _commit(origin, "two\n")
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    now = M.time.time()
    for later, expected in ((0, "one\n"), (M.MAX_DEFER_SECONDS - 60, "one\n"), (M.MAX_DEFER_SECONDS + 60, "two\n")):
        monkeypatch.setattr(M.time, "time", lambda t=now + later: t)
        assert M.self_update(work) == ""
        assert _read(work) == expected
    # 換過版本，下一次延後由頭計
    _commit(origin, "three\n")
    assert M.self_update(work) == ""
    assert _read(work) == "two\n"


def test_deferral_survives_an_unwritable_stamp_and_stays_bounded(held_hkjc, monkeypatch) -> None:
    origin, work, _holder = held_hkjc
    _commit(origin, "two\n")
    (work / ".git/wc-self-update-deferred").mkdir()
    assert M.self_update(work) == ""
    assert _read(work) == "one\n"
    now = M.time.time()
    monkeypatch.setattr(M.time, "time", lambda: now + M.MAX_DEFER_SECONDS + 60)
    assert M.self_update(work) == ""
    assert _read(work) == "two\n"


def test_a_recovered_stamp_keeps_the_first_start(held_hkjc, monkeypatch) -> None:
    """頭 11 個鐘寫唔到 git 資料夾，之後寫得返：都係由第一次跳過計，唔可以重新等 12 個鐘。"""
    origin, work, _holder = held_hkjc
    _commit(origin, "two\n")
    stamp, now = work / ".git/wc-self-update-deferred", M.time.time()
    stamp.mkdir()
    assert M.self_update(work) == "" and _read(work) == "one\n"
    stamp.rmdir()
    monkeypatch.setattr(M.time, "time", lambda: now + 11 * 3600)
    assert M.self_update(work) == "" and _read(work) == "one\n"
    assert float(stamp.read_text().split()[1]) < now + 60
    monkeypatch.setattr(M.time, "time", lambda: now + M.MAX_DEFER_SECONDS + 60)
    assert M.self_update(work) == "" and _read(work) == "two\n"


def test_no_place_to_write_is_still_bounded(held_hkjc, own_temp, monkeypatch) -> None:
    origin, work, _holder = held_hkjc
    _commit(origin, "two\n")
    for stamp in M._stamps(work):
        stamp.mkdir()
    assert M.self_update(work) == "" and _read(work) == "one\n"
    now = M.time.time()
    monkeypatch.setattr(M.time, "time", lambda: now + M.MAX_DEFER_SECONDS + 60)
    assert M.self_update(work) == "" and _read(work) == "two\n"


def test_unknown_commit_age_with_no_record_does_not_defer_for_ever(held_hkjc, own_temp, monkeypatch) -> None:
    """兩份記錄都寫唔到，連新版本幾時出都攞唔到：當等夠，唔可以次次都跳過。"""
    origin, work, _holder = held_hkjc
    _commit(origin, "two\n")
    for stamp in M._stamps(work):
        stamp.mkdir()
    real = M._git

    def no_log(root, *args, **kwargs):
        if args[0] == "log":
            raise M.subprocess.TimeoutExpired("git log", 30)
        return real(root, *args, **kwargs)

    monkeypatch.setattr(M, "_git", no_log)
    assert M.self_update(work) == "" and _read(work) == "two\n"


def test_no_temp_folder_still_uses_the_first_record(held_hkjc, monkeypatch) -> None:
    origin, work, _holder = held_hkjc
    _commit(origin, "two\n")

    def nowhere():
        raise FileNotFoundError("No usable temporary directory found")

    monkeypatch.setattr(M.tempfile, "gettempdir", nowhere)
    assert M.self_update(work) == "" and _read(work) == "one\n"
    now = M.time.time()
    monkeypatch.setattr(M.time, "time", lambda: now + M.MAX_DEFER_SECONDS + 60)
    assert M.self_update(work) == "" and _read(work) == "two\n"


def test_a_known_running_schedule_defers_even_if_the_clock_fails(held_hkjc, monkeypatch) -> None:
    origin, work, _holder = held_hkjc
    _commit(origin, "two\n")

    def broken(_root):
        raise M.subprocess.TimeoutExpired("git log", 30)

    monkeypatch.setattr(M, "_deferred_since", broken)
    assert M.self_update(work) == "" and _read(work) == "one\n"


@pytest.mark.parametrize("mode", ["LOCK_EX", "LOCK_SH"])
def test_other_systems_probe_and_release(tmp_path, monkeypatch, mode) -> None:
    import fcntl

    from shared_wong_choi import release_automation as release

    monkeypatch.setattr(release.sys, "platform", "linux")
    lock = tmp_path / "run.lock"
    assert release._lock_is_held(lock) is False
    lock.touch()
    with lock.open("w") as holder:
        fcntl.flock(holder, getattr(fcntl, mode) | fcntl.LOCK_NB)
        assert release._lock_is_held(lock) is True
        fcntl.flock(holder, fcntl.LOCK_UN)
        assert release._lock_is_held(lock) is False
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 試完有放返


def test_checking_never_takes_the_schedule_lock(tmp_path, monkeypatch) -> None:
    import fcntl

    M.busy_domains(tmp_path)
    from shared_wong_choi import release_automation as release

    lock = tmp_path / "run.lock"
    assert release._lock_is_held(lock) is False
    lock.touch()
    with lock.open("w") as holder:
        assert release._lock_is_held(lock) is False  # 淨係開住唔算
        for mode in (fcntl.LOCK_EX, fcntl.LOCK_SH):
            fcntl.flock(holder, mode)
            with monkeypatch.context() as patch:
                if sys.platform == "darwin":  # 其他系統只可以試攞即放
                    patch.setattr(fcntl, "flock", lambda *_a: pytest.fail("掂咗把鎖"))
                assert release._lock_is_held(lock) is True
            fcntl.flock(holder, fcntl.LOCK_UN)
        assert release._lock_is_held(lock) is False
    lock.chmod(0)
    with pytest.raises(PermissionError):  # 查唔到唔可以靜靜當冇人用
        release._lock_is_held(lock)


def test_unreadable_locks_keep_the_old_behaviour(held_hkjc, monkeypatch) -> None:
    origin, work, _holder = held_hkjc
    _commit(origin, "two\n")

    def broken(_root):
        raise OSError("讀唔到")

    monkeypatch.setattr(M, "busy_domains", broken)
    assert M.self_update(work) == ""
    assert _read(work) == "two\n"


@pytest.mark.parametrize("domain", M.DOMAINS)
def test_each_domain_lock_defers_even_when_the_others_cannot_be_read(tmp_path, monkeypatch, domain) -> None:
    import fcntl

    origin = _repo(tmp_path / "origin")
    work = _clone(origin, tmp_path / "work")
    _commit(origin, "two\n")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    data = tmp_path / "au-data"
    data.mkdir()
    monkeypatch.delenv("WONGCHOI_AU_DATA_ROOT", raising=False)
    monkeypatch.delenv("WONGCHOI_HK_DATA_ROOT", raising=False)
    for marker in (".wongchoi_au_data_root", ".wongchoi_hk_data_root"):
        (work / marker).write_text(str(data), encoding="utf-8")
    M.busy_domains(work)
    from shared_wong_choi import release_automation as release

    real, held = release._schedule_lock, release._schedule_lock(domain, work)

    def only_this_one(name, root):
        if name != domain:
            raise OSError("讀唔到")
        return real(name, root)

    monkeypatch.setattr(release, "_schedule_lock", only_this_one)
    held.parent.mkdir(parents=True, exist_ok=True)
    with held.open("w") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert M.busy_domains(work) == [domain]
        assert M.self_update(work) == ""
        assert _read(work) == "one\n"
    assert M.self_update(work) == ""
    assert _read(work) == "two\n"


def test_should_defer_command_for_the_au_wrapper(held_hkjc) -> None:
    import fcntl

    origin, work, holder = held_hkjc
    _commit(origin, "two\n")
    subprocess.run(["git", "-C", str(work), "fetch", "-q"], check=True)
    assert M.main(["--should-defer", str(work)]) == 0
    holder.close()
    assert M.main(["--should-defer", str(work)]) == 1

    text = (REPO_ROOT / SCHEDULER_WRAPPERS[0]).read_text(encoding="utf-8")
    assert 0 < text.index("--should-defer") < text.index("merge --ff-only")


HOLD_THEN_UPDATE = """
import fcntl, subprocess, sys, time
lock = open(sys.argv[1] + "/.wongchoi_code_update.lock", "w")
fcntl.flock(lock, fcntl.LOCK_EX)
print("held", flush=True)
time.sleep(1.2)
if sys.argv[2] == "merge":
    subprocess.run(["git", "-C", sys.argv[1], "pull", "-q", "--ff-only"], check=True)
"""


def _hold(work: Path, action: str) -> subprocess.Popen:
    holder = subprocess.Popen([sys.executable, "-c", HOLD_THEN_UPDATE, str(work), action],
                              stdout=subprocess.PIPE, encoding="utf-8")
    assert holder.stdout.readline().strip() == "held"
    return holder


def test_a_schedule_starting_during_an_update_waits_for_it(tmp_path: Path, monkeypatch) -> None:
    """兩個排程同一秒開：後到嗰個唔可以趁人哋換緊 code 就開工（一半舊一半新）。"""
    origin = _repo(tmp_path / "origin")
    work = _clone(origin, tmp_path / "work")
    _commit(origin, "two\n")
    holder = _hold(work, "merge")
    real, called = M._git, []
    monkeypatch.setattr(M, "_git", lambda root, *args, **kw: called.append(args[0]) or real(root, *args, **kw))
    try:
        assert M.self_update(work) == ""
        assert _read(work) == "two\n"
    finally:
        assert holder.wait(timeout=30) == 0
    assert "fetch" not in called  # 人哋啱啱 fetch 完；斷網嗰陣唔可以逐個排隊等逾時


def test_a_killed_updater_does_not_hold_up_the_next_one(tmp_path: Path) -> None:
    origin = _repo(tmp_path / "origin")
    work = _clone(origin, tmp_path / "work")
    holder = _hold(work, "none")
    holder.kill()
    holder.wait()
    _commit(origin, "two\n")
    assert M.self_update(work) == "" and _read(work) == "two\n"


def test_locked_command_shares_the_update_lock(tmp_path: Path, monkeypatch) -> None:
    import fcntl

    probe = ("import fcntl,sys\n"
             f"f=open({str(tmp_path / M.LOCK_NAME)!r})\n"
             "try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
             "except BlockingIOError: sys.exit(7)\n")
    command = ["--locked", str(tmp_path), sys.executable, "-c", probe]
    assert M.main(command) == 7  # 行緊嗰陣真係揸住把鎖
    monkeypatch.setattr(M, "UPDATE_WAIT_SECONDS", 0)
    with (tmp_path / M.LOCK_NAME).open("w") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        assert M.main(command) == 1  # 攞唔到就唔行

    text = (REPO_ROOT / SCHEDULER_WRAPPERS[0]).read_text(encoding="utf-8")
    code = [line for line in text.splitlines() if not line.strip().startswith("#")]
    for step in ("git fetch --quiet origin", "git merge --ff-only"):
        assert [line for line in code if step in line and "--locked" in line], f"澳洲 wrapper 嘅 {step} 冇揸更新鎖"


def test_a_rolled_back_version_does_not_reuse_an_old_wait(held_hkjc, monkeypatch) -> None:
    """延後過一次、跟住順利換咗版；幾日後發佈退返舊版，唔可以攞幾日前嘅起點當「等夠」。"""
    import fcntl

    origin, work, holder = held_hkjc
    git = lambda *args: subprocess.run(["git", "-C", str(work), *args], check=True, capture_output=True)  # noqa: E731
    _commit(origin, "two\n")
    assert M.self_update(work) == "" and _read(work) == "one\n"
    fcntl.flock(holder, fcntl.LOCK_UN)
    assert M.self_update(work) == "" and _read(work) == "two\n"

    git("reset", "--hard", "-q", "HEAD~1")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    now = M.time.time()
    monkeypatch.setattr(M.time, "time", lambda: now + 3 * 86400)
    assert M.self_update(work) == "" and _read(work) == "one\n"


def test_a_release_that_already_caught_up_clears_the_wait(held_hkjc) -> None:
    origin, work, _holder = held_hkjc
    _commit(origin, "two\n")
    assert M.self_update(work) == "" and _read(work) == "one\n"
    stamps = M._stamps(work)
    assert all(stamp.is_file() for stamp in stamps)
    subprocess.run(["git", "-C", str(work), "merge", "-q", "--ff-only", "origin/main"], check=True)
    assert M.self_update(work) == ""
    assert not any(stamp.exists() for stamp in stamps)


def test_an_unknown_data_root_is_said_out_loud(tmp_path, monkeypatch, capsys) -> None:
    for name in ("WONGCHOI_AU_DATA_ROOT", "WONGCHOI_HK_DATA_ROOT", "WONGCHOI_DATA_ROOT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert M.busy_domains(tmp_path) == []
    warned = capsys.readouterr().err
    assert "au 個資料根" in warned and "hkjc_live 個資料根" in warned


def test_hkjc_forward_replays_use_the_locks_the_schedule_takes(tmp_path) -> None:
    M.busy_domains(tmp_path)
    from shared_wong_choi import release_automation as release

    source = (REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_daily_schedule.py").read_text(encoding="utf-8")
    for domain, suffix in (("hkjc_weekly_forward", ".weekly-forward.lock"), ("hkjc_l200c_forward", ".l200c-forward.lock")):
        assert f'with_suffix("{suffix}")' in source
        assert release._schedule_lock(domain, tmp_path).name == f"hkjc_daily_state{suffix}"
