import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".agents" / "scripts"))
import worktree_gc as gc  # noqa: E402


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "remote.git")
    git(tmp_path, "clone", "-q", "remote.git", "main")
    main = tmp_path / "main"
    (main / ".gitignore").write_text("*.log\n__pycache__/\n")
    git(main, "add", ".")
    git(main, "commit", "-qm", "one")
    git(main, "push", "-q", "origin", "HEAD:main")
    monkeypatch.setattr(gc, "working_dirs", lambda: ["/nowhere"])
    monkeypatch.setattr(gc, "archive_ready", lambda root: None)
    return main


def tree(repo, name, hours=48):
    path = repo.parent / name
    git(repo, "worktree", "add", "-q", "-b", name, str(path), "origin/main")
    age(path, hours)
    return path


def age(path, hours):
    old = time.time() - hours * 3600
    folder = Path(git(path, "rev-parse", "--absolute-git-dir"))
    for p in (path, folder / "HEAD", folder / "logs" / "HEAD"):
        os.utime(p, (old, old))


def run(repo, *extra):
    return gc.main(["--primary", str(repo), "--leftovers", str(repo.parent / "store"), *extra])


def test_only_finished_idle_worktrees_go(repo, monkeypatch):
    done, fresh, dirty, unpushed, busy = (tree(repo, n, h) for n, h in
                                          (("done", 48), ("fresh", 2), ("dirty", 48), ("unpushed", 48), ("busy", 48)))
    (dirty / "new.txt").write_text("x")
    git(unpushed, "commit", "-q", "--allow-empty", "-m", "local only")
    for p in (dirty, unpushed):
        age(p, 500)
    monkeypatch.setattr(gc, "working_dirs", lambda: [str(busy.resolve() / "sub")])
    run(repo)
    assert done.exists()                                    # 冇 --apply 唔准郁
    run(repo, "--apply")
    assert not done.exists()
    assert all(p.exists() for p in (repo, fresh, dirty, unpushed, busy))


def test_pushed_but_unmerged_work_waits_longer(repo):
    path = tree(repo, "side")
    git(path, "commit", "-q", "--allow-empty", "-m", "side")
    git(path, "push", "-q", "origin", "HEAD")
    age(path, 48)
    run(repo, "--apply")
    assert path.exists()
    age(path, gc.PUSHED_HOURS + 1)
    run(repo, "--apply")
    assert not path.exists()


def test_ignored_outputs_are_copied_first_or_the_worktree_stays(repo, monkeypatch):
    path = tree(repo, "logs")
    (path / "run.log").write_text("keep me")
    age(path, 48)
    monkeypatch.setattr(gc, "archive_ready", lambda root: "冇插碟")
    run(repo, "--apply")
    assert (path / "run.log").exists()
    monkeypatch.setattr(gc, "archive_ready", lambda root: None)
    run(repo, "--apply")
    assert not path.exists()
    assert next((repo.parent / "store").rglob("run.log")).read_text() == "keep me"


def test_locked_or_unknown_state_is_left_alone(repo, monkeypatch):
    path = tree(repo, "locked")
    git(repo, "worktree", "lock", str(path))
    run(repo, "--apply")
    assert path.exists()
    git(repo, "worktree", "unlock", str(path))
    monkeypatch.setattr(gc, "working_dirs", lambda: None)
    run(repo, "--apply")
    assert path.exists()
