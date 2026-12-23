import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import next_experiment as n


def test_ranges_folders_and_other_days():
    names = ["docs/experiments/EXP-20261224-01-a.md", "EXP-20261224-21-au-factors-21-to-31.md",
             "EXP-20261224-20-patches", "EXP-20261223-38-x.md", "INDEX.md"]
    assert n.used_numbers(names, "20261224") == {1, 20, *range(21, 32)}
    assert n.used_numbers(["EXP-20261224-05-top-3-to-9-runs.md"], "20261224") == {5}


def test_sees_other_branches_and_uncommitted_worktrees(tmp_path):
    def git(*a, cwd=tmp_path / "r"):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)
    (tmp_path / "r" / n.FOLDER).mkdir(parents=True)
    git("init", "-b", "main")
    git("commit", "--allow-empty", "-m", "x")
    git("switch", "-c", "other")
    (tmp_path / "r" / n.FOLDER / "EXP-20261224-03-a.md").write_text("a")
    git("add", "."), git("commit", "-m", "a"), git("switch", "main")
    git("worktree", "add", "-b", "w", str(tmp_path / "w"))
    (tmp_path / "w" / n.FOLDER).mkdir(parents=True)
    (tmp_path / "w" / n.FOLDER / "EXP-20261224-07-b.md").write_text("b")
    assert n.used_numbers(n.known_names(tmp_path / "r", "20261224"), "20261224") == {3, 7}
