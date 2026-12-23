import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import heavy_test_scope as scope  # noqa: E402


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True,
                       capture_output=True)
    git("init", "-q")
    (root / "a.py").write_text("1")
    git("add", ".")
    git("commit", "-qm", "base")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("WC_HEAVY_TESTS", raising=False)
    return root, git


def passed(hours):
    scope.receipt_path().write_text(json.dumps(
        {"passed_at": (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()}))


def test_skips_only_with_a_fresh_pass_and_no_relevant_change(repo):
    root, _ = repo
    assert scope.decide(root)[0]                 # 冇紀錄 → 跑
    passed(25)
    assert scope.decide(root)[0]                 # 過期 → 跑
    passed(-1)
    assert scope.decide(root)[0]                 # 未來時間 → 跑
    passed(1)
    (root / "a.py").write_text("2")
    assert not scope.decide(root)[0]


@pytest.mark.parametrize("how", ["untracked", "staged", "committed"])
def test_relevant_change_always_runs(repo, how):
    root, git = repo
    passed(1)
    target = root / scope.SHARED / "control.py"
    target.parent.mkdir(parents=True)
    target.write_text("x")
    if how != "untracked":
        git("add", ".")
    if how == "committed":
        git("commit", "-qm", "change")
    assert scope.decide(root)[0]


def test_unknown_state_and_force_run(repo, tmp_path, monkeypatch):
    root, _ = repo
    passed(1)
    empty = tmp_path / "not-a-repo"
    empty.mkdir()
    assert scope.decide(empty)[0]
    monkeypatch.setenv("WC_HEAVY_TESTS", "always")
    assert scope.decide(root)[0]


@pytest.mark.parametrize("name,expected", [
    (scope.SHARED + "tests/test_lord.py", False), (scope.SHARED + "tests/test_research_x.py", True),
    (scope.SHARED + "tests/conftest.py", True), (".agents/skills/nba/nba_daily_auto/nba_daily_schedule.py", False),
    (".agents/skills/au_racing/au_daily_auto/install_macos_launchd.sh", True), ("docs/a.md", False),
    (".agents/scripts/job_freshness.py", False), ("run_tests.sh", True), ("Horse_Racing_Dashboard/functions/api/research.js", True)])
def test_relevance(name, expected):
    assert scope.relevant(name) is expected


def test_runner_and_scope_agree_on_the_heavy_files():
    runner = (scope.REPO / "run_tests.sh").read_text(encoding="utf-8")
    for prefix in scope.HEAVY_TESTS:
        assert f"--ignore-glob='*/{prefix}*'" in runner and f"-name '{prefix}*.py'" in runner
