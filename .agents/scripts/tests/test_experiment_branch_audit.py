import importlib.util
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "experiment_branch_audit.py"
spec = importlib.util.spec_from_file_location("experiment_branch_audit", SCRIPT)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def run(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def test_only_remote_branch_files_absent_from_main_are_reported(tmp_path):
    run(tmp_path, "init", "-q")
    run(tmp_path, "config", "user.email", "test@example.invalid")
    run(tmp_path, "config", "user.name", "Test")
    folder = tmp_path / "docs/experiments"
    folder.mkdir(parents=True)
    (folder / "EXP-existing.md").write_text("main")
    run(tmp_path, "add", ".")
    run(tmp_path, "commit", "-qm", "baseline")
    main = run(tmp_path, "rev-parse", "HEAD")
    run(tmp_path, "update-ref", "refs/remotes/origin/main", main)
    (folder / "EXP-missing.md").write_text("branch")
    (folder / "unrelated.md").write_text("ignore")
    run(tmp_path, "add", ".")
    run(tmp_path, "commit", "-qm", "branch")
    branch = run(tmp_path, "rev-parse", "HEAD")
    run(tmp_path, "update-ref", "refs/remotes/origin/old", branch)
    run(tmp_path, "update-ref", "refs/remotes/origin/other", branch)
    assert audit.missing_experiments(tmp_path) == {
        "EXP-missing.md": ["origin/old", "origin/other"]
    }
    run(tmp_path, "update-ref", "refs/remotes/origin/main", branch)
    assert audit.missing_experiments(tmp_path) == {}


def test_missing_main_is_an_error(tmp_path):
    run(tmp_path, "init", "-q")
    try:
        audit.missing_experiments(tmp_path)
    except RuntimeError as exc:
        assert "origin/main" in str(exc)
    else:
        raise AssertionError("missing main must be reported")


def test_unicode_filename_is_reported(tmp_path):
    run(tmp_path, "init", "-q")
    run(tmp_path, "config", "user.email", "test@example.invalid")
    run(tmp_path, "config", "user.name", "Test")
    folder = tmp_path / "docs/experiments"
    folder.mkdir(parents=True)
    (folder / "EXP-base.md").write_text("base")
    run(tmp_path, "add", ".")
    run(tmp_path, "commit", "-qm", "base")
    run(tmp_path, "update-ref", "refs/remotes/origin/main", run(tmp_path, "rev-parse", "HEAD"))
    (folder / "EXP-中文.md").write_text("test")
    run(tmp_path, "add", ".")
    run(tmp_path, "commit", "-qm", "branch")
    run(tmp_path, "update-ref", "refs/remotes/origin/topic", run(tmp_path, "rev-parse", "HEAD"))
    assert audit.missing_experiments(tmp_path) == {"EXP-中文.md": ["origin/topic"]}


def test_branch_deleted_after_enumeration_still_scanned(tmp_path, monkeypatch):
    run(tmp_path, "init", "-q")
    run(tmp_path, "config", "user.email", "test@example.invalid")
    run(tmp_path, "config", "user.name", "Test")
    folder = tmp_path / "docs/experiments"
    folder.mkdir(parents=True)
    (folder / "EXP-base.md").write_text("base")
    run(tmp_path, "add", ".")
    run(tmp_path, "commit", "-qm", "base")
    run(tmp_path, "update-ref", "refs/remotes/origin/main", run(tmp_path, "rev-parse", "HEAD"))
    (folder / "EXP-topic.md").write_text("topic")
    run(tmp_path, "add", ".")
    run(tmp_path, "commit", "-qm", "topic")
    run(tmp_path, "update-ref", "refs/remotes/origin/topic", run(tmp_path, "rev-parse", "HEAD"))
    original = audit.git
    def disappearing(repo, *args, **kwargs):
        result = original(repo, *args, **kwargs)
        if args[0] == "for-each-ref":
            run(repo, "update-ref", "-d", "refs/remotes/origin/topic")
        return result
    monkeypatch.setattr(audit, "git", disappearing)
    assert audit.missing_experiments(tmp_path) == {"EXP-topic.md": ["origin/topic"]}
