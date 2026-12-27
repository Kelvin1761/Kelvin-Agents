"""Astra 每週審計：揀 commit、跳過／額度／失敗路徑都要寫狀態檔同通知（Kelvin 2026-11-25）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import astra_weekly_audit as aa  # noqa: E402

COMMITS = [
    {"sha": "a" * 40, "subject": "feat(au): 改評分", "files": [
        ".agents/skills/au_racing/au_racing_engine/scoring.py", ".agents/skills/au_racing/tests/test_x.py"]},
    {"sha": "b" * 40, "subject": "docs: 實驗記錄", "files": ["docs/experiments/EXP.md"]},
    {"sha": "c" * 40, "subject": "test only", "files": ["x/tests/test_y.py", "Horse_Racing_Dashboard/tests/a.test.mjs"]},
]


class IsCodeTest(unittest.TestCase):
    def test_filters(self):
        self.assertTrue(aa.is_code(".agents/scripts/codex_delegate.py"))
        self.assertTrue(aa.is_code("run.sh"))
        self.assertFalse(aa.is_code(".agents/scripts/tests/test_codex_delegate.py"))
        self.assertFalse(aa.is_code("test_foo.py"))
        self.assertFalse(aa.is_code("docs/plans/x.py"))
        self.assertFalse(aa.is_code("README.md"))


class BriefTest(unittest.TestCase):
    def test_only_code_commits_and_files_listed(self):
        brief = aa.build_brief(COMMITS)
        self.assertIn("aaaaaaaaaa", brief)
        self.assertIn("scoring.py", brief)
        self.assertNotIn("test_x.py", brief)
        self.assertNotIn("bbbbbbbbbb", brief)
        self.assertNotIn("cccccccccc", brief)
        self.assertIn("唔准改檔", brief)


class MainPathsTest(unittest.TestCase):
    def run_main(self, commits, delegate_rc=0, report_text="冇發現"):
        with tempfile.TemporaryDirectory() as tmp:
            sent = []

            def fake_git(*args, cwd=None):
                return "f" * 40 + "\n" if args[0] == "rev-parse" else ""

            def fake_run(cmd, **kw):
                if "run" in cmd and str(aa.DELEGATE) in cmd and report_text is not None:
                    Path(cmd[cmd.index("--out") + 1]).write_text(report_text, encoding="utf-8")
                return mock.Mock(returncode=delegate_rc, stderr="⛔ 唔派：Astra 超預算" if delegate_rc == 3 else "")

            with mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}), \
                 mock.patch.object(aa, "git", side_effect=fake_git), \
                 mock.patch.object(aa, "weekly_commits", return_value=commits), \
                 mock.patch.object(aa.subprocess, "run", side_effect=fake_run), \
                 mock.patch.object(aa, "notify", side_effect=lambda t, d: sent.append(t)):
                rc = aa.main([])
                state = json.loads((Path(tmp) / "astra_audit" / "latest.json").read_text())
            return rc, state, sent

    def test_no_code_changes_skips(self):
        rc, state, sent = self.run_main(COMMITS[1:])
        self.assertEqual((rc, state["status"]), (0, "no_changes"))
        self.assertIn("冇 code 改動", sent[0])

    def test_success_writes_report_and_notifies(self):
        rc, state, sent = self.run_main(COMMITS, report_text="1. 高：scoring.py:10 吞錯")
        self.assertEqual((rc, state["status"]), (0, "succeeded"))
        self.assertIn("吞錯", sent[0])
        self.assertIn("只係診斷", sent[0])

    def test_quota_refusal_is_skip_not_failure(self):
        rc, state, sent = self.run_main(COMMITS, delegate_rc=3, report_text=None)
        self.assertEqual((rc, state["status"]), (0, "skipped_quota"))
        self.assertIn("額度", sent[0])

    def test_failure_is_reported(self):
        rc, state, sent = self.run_main(COMMITS, delegate_rc=1, report_text=None)
        self.assertEqual((rc, state["status"]), (1, "failed"))
        self.assertIn("失敗", sent[0])


if __name__ == "__main__":
    unittest.main()


def test_queue_two_truncated_weeks_merge_history_no_repeats(monkeypatch):
    monkeypatch.setattr(aa, "MAX_COMMITS", 2)
    def c(sha):
        return {"sha": sha, "subject": sha, "files": ["x.py"]}
    queue = aa.extend_queue({"head": "base", "pending": []}, "merge1", [c(x) for x in "edcba"])
    reviewed = []
    for head, new in [("merge2", [c("g"), c("f")]), ("merge3", []), ("merge4", [])]:
        batch = queue["pending"][:aa.MAX_COMMITS]
        reviewed.extend(x["sha"] for x in batch)
        queue["pending"] = queue["pending"][len(batch):]
        queue = aa.extend_queue(queue, head, new)
    reviewed.extend(x["sha"] for x in queue["pending"])
    assert reviewed == list("abcdefg")


def test_queue_persists_truncated_batches_and_merged_commits(tmp_path, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    def c(sha):
        return {'sha': sha, 'subject': sha, 'files': ['x.py']}
    queue = aa.extend_queue(aa.read_queue(), 'merge1', [c(x) for x in 'edcba'])
    aa.write_queue(queue)
    seen = []
    for head, incoming in [('merge2', 'gf'), ('merge3', ''), ('merge4', '')]:
        queue = aa.read_queue()
        batch, queue['pending'] = queue['pending'][:2], queue['pending'][2:]
        seen.extend(item['sha'] for item in batch)
        queue = aa.extend_queue(queue, head, [c(x) for x in incoming])
        aa.write_queue(queue)
    queue = aa.read_queue()
    seen.extend(item['sha'] for item in queue['pending'])
    assert seen == list('abcdefg')
    assert queue['head'] == 'merge4'


def test_partial_report_only_dequeues_reviewed_shas_and_unparseable_keeps_all(tmp_path, monkeypatch):
    """Sol #10：報告只審完 A、未審 B（rc=0）時只出隊 A，B 留到下週；解析唔到 REVIEWED_SHAS 就全部留喺佇列。"""
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sha_a = "1" * 40
    sha_b = "2" * 40
    two_commits = [
        {"sha": sha_b, "subject": "commit B", "files": ["b.py"]},
        {"sha": sha_a, "subject": "commit A", "files": ["a.py"]},
    ]
    assert "REVIEWED_SHAS:" in aa.build_brief(two_commits)

    def fake_git(*args, cwd=None):
        return "9" * 40 + "\n" if args[0] == "rev-parse" else ""

    reports = iter([
        "只審咗 A、未審 B\nREVIEWED_SHAS: " + sha_a[:10],
        "格式走樣冇寫已審清單",
        f"補審完 B\nREVIEWED_SHAS: {sha_b}",
    ])

    def fake_run(cmd, **kw):
        if "run" in cmd and str(aa.DELEGATE) in cmd:
            Path(cmd[cmd.index("--out") + 1]).write_text(next(reports), encoding="utf-8")
        return mock.Mock(returncode=0, stderr="")

    with mock.patch.object(aa, "git", side_effect=fake_git), \
         mock.patch.object(aa, "weekly_commits", side_effect=[two_commits, [], []]), \
         mock.patch.object(aa.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(aa, "notify", return_value=True):
        assert aa.main([]) == 0
        q1 = aa.read_queue()
        assert [c["sha"] for c in q1["pending"]] == [sha_b]   # A 出隊，B 留低

        # 第 2 輪解析唔到 REVIEWED_SHAS：B 照留喺佇列
        assert aa.main([]) == 0
        q2 = aa.read_queue()
        assert [c["sha"] for c in q2["pending"]] == [sha_b]

        # 第 3 輪確認審完 B：佇列清空
        assert aa.main([]) == 0
        q3 = aa.read_queue()
        assert q3["pending"] == []


def test_reviewed_shas_must_be_final_standalone_wellformed_line():
    """Sol #10：中途 code block 入面嘅假 REVIEWED_SHAS、格式錯、重複、對唔上、歧義全部 = 成批留低。"""
    a, b = "1" * 40, "2" * 40
    commits = [{"sha": a}, {"sha": b}, {"sha": "1" * 7 + "f" * 33}]
    fake = f"報告\n```\nREVIEWED_SHAS: {b}\n```\n只審咗 A\nREVIEWED_SHAS: {a[:10]}\n"
    assert aa.parse_reviewed_shas(fake.replace(a[:10], "2" * 10), commits) == {b}
    # 假標記喺中途、真正最後一行係普通文字 = 空
    mid = f"```\nREVIEWED_SHAS: {b}\n```\n之後仲有嘢\n"
    assert aa.parse_reviewed_shas(mid, commits) == set()
    assert aa.parse_reviewed_shas(f"x\nREVIEWED_SHAS: {b}\n  \n", commits) == {b}
    assert aa.parse_reviewed_shas(f"x\nREVIEWED_SHAS: {b}, {b}\n", commits) == set()      # 重複
    assert aa.parse_reviewed_shas(f"x\nREVIEWED_SHAS: {b[:10]}, {b}\n", commits) == set()  # 同一個
    assert aa.parse_reviewed_shas(f"x\nREVIEWED_SHAS: {b} and more\n", commits) == set()   # 格式錯
    assert aa.parse_reviewed_shas(f"x\nREVIEWED_SHAS: {'3' * 40}\n", commits) == set()     # 對唔上
    assert aa.parse_reviewed_shas("x\nREVIEWED_SHAS: 1111111\n", commits) == set()          # 歧義
    assert aa.parse_reviewed_shas(f"x\nREVIEWED_SHAS: {a[:8]}x, {b}\n", commits) == set()
    assert aa.parse_reviewed_shas(f"x\nREVIEWED_SHAS: {a}, {b}\n", commits) == {a, b}


def test_reviewed_shas_rejects_unclosed_fence_duplicates_and_unpaired_markup():
    """Sol round 3 #10：未關閉 code fence 後嘅清單、兩個清單、未配對 Markdown = 成批留低。"""
    a, b = "1" * 40, "2" * 40
    commits = [{"sha": a}, {"sha": b}]
    unclosed = f"只審完 A\n```\n範例\nREVIEWED_SHAS: {b}\n"
    assert aa.parse_reviewed_shas(unclosed, commits) == set()
    unclosed2 = f"REVIEWED_SHAS: {a[:10]}\n```text\n之後嘢\nREVIEWED_SHAS: {b}"
    assert aa.parse_reviewed_shas(unclosed2, commits) == set()
    dup = f"REVIEWED_SHAS: {a}\n之後補充\nREVIEWED_SHAS: {b}\n"
    assert aa.parse_reviewed_shas(dup, commits) == set()
    assert aa.parse_reviewed_shas(f"x\n**REVIEWED_SHAS: {b}\n", commits) == set()
    assert aa.parse_reviewed_shas(f"x\nREVIEWED_SHAS: {b}**\n", commits) == set()
    assert aa.parse_reviewed_shas(f"x\n`REVIEWED_SHAS: {b}\n", commits) == set()
    assert aa.parse_reviewed_shas(f"x\nREVIEWED_SHAS: `{b}\n", commits) == set()
    # 完整格式照收
    assert aa.parse_reviewed_shas(f"x\n**REVIEWED_SHAS: {b}**\n", commits) == {b}
    assert aa.parse_reviewed_shas(f"x\n**REVIEWED_SHAS**: {b}\n", commits) == {b}
    assert aa.parse_reviewed_shas(f"x\nREVIEWED_SHAS: `{b}`\n", commits) == {b}
    closed = f"```\nREVIEWED_SHAS: {a}\n```\nREVIEWED_SHAS: {b}\n"
    assert aa.parse_reviewed_shas(closed, commits) == {b}
    assert aa.parse_reviewed_shas(f"REVIEWED_SHAS: {a}\n```\nx\n```", commits) == set()
    assert aa.parse_reviewed_shas(f"````\n```\nREVIEWED_SHAS: {b}", commits) == set()


def test_renamed_code_file_is_queued_under_real_path(tmp_path, monkeypatch):
    """2026-12-26 審計 #4：git 預設偵測改名，numstat 會俾 `src/{old.py => new.py}`，
    is_code() 當唔係 code，淨係改名嘅 commit 會靜靜唔入佇列。"""
    import subprocess as sp
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_TERMINAL_PROMPT": "0"}

    def run_git(*args, cwd=None, timeout=300):
        return sp.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                      cwd=repo, env=env, capture_output=True, text=True, check=True,
                      timeout=timeout).stdout

    run_git("init", "-q")
    (repo / "src" / "old.py").write_text("x = 1\n" * 20, encoding="utf-8")
    run_git("add", "-A")
    run_git("commit", "-q", "-m", "base")
    base = run_git("rev-parse", "HEAD").strip()
    run_git("mv", "src/old.py", "src/new.py")
    run_git("commit", "-q", "-m", "rename only")
    monkeypatch.setattr(aa, "git", run_git)

    commits = aa.weekly_commits("HEAD", base)

    assert [c["subject"] for c in commits] == ["rename only"]
    assert "src/new.py" in commits[0]["files"]
    queued = aa.extend_queue({"head": base, "pending": []}, "HEAD", commits)
    assert [c["subject"] for c in queued["pending"]] == ["rename only"]



def test_renames_do_not_displace_modified_code_from_brief(tmp_path, monkeypatch):
    import subprocess as sp
    repo = tmp_path / "repo"
    repo.mkdir()
    def run_git(*args, cwd=None, timeout=300):
        return sp.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                      cwd=repo, capture_output=True, text=True, check=True, timeout=timeout).stdout
    run_git("init", "-q")
    for i in range(8):
        (repo / f"a{i}.py").write_text(f"unique {i}\n" * 20)
    (repo / "z.py").write_text("before\n")
    run_git("add", ".")
    run_git("commit", "-q", "-m", "base")
    base = run_git("rev-parse", "HEAD").strip()
    for i in range(8):
        run_git("mv", f"a{i}.py", f"b{i}.py")
    (repo / "z.py").write_text("after\n")
    run_git("add", ".")
    run_git("commit", "-q", "-m", "mixed")
    monkeypatch.setattr(aa, "git", run_git)
    commits = aa.weekly_commits("HEAD", base)
    assert len(commits[0]["files"]) == 9
    queue = aa.extend_queue({"head": base, "pending": []}, "HEAD", commits)
    brief = aa.build_brief(queue["pending"])
    assert "`z.py`" in brief
    assert all(f"`b{i}.py`" in brief for i in range(8))


def test_pure_renames_sort_after_modified_code_beyond_15_cap(tmp_path, monkeypatch):
    """覆核甲1：純改名（零增刪）排喺最前會擠走第 14、15 個正式改動（真實例 7f99fa548）。
    15 個實際修改 + 2 個路徑排先嘅純改名 = 17 個有效 code 路徑，15 個修改都要入 brief。"""
    import subprocess as sp
    repo = tmp_path / "repo"
    repo.mkdir()

    def run_git(*args, cwd=None, timeout=300):
        return sp.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                      cwd=repo, capture_output=True, text=True, check=True, timeout=timeout).stdout

    run_git("init", "-q")
    for i in range(2):
        (repo / f"0a{i}.py").write_text(f"moved {i}\n" * 20)
    for i in range(15):
        (repo / f"m{i:02d}.py").write_text(f"before {i}\n")
    run_git("add", ".")
    run_git("commit", "-q", "-m", "base")
    base = run_git("rev-parse", "HEAD").strip()
    (repo / "0arch").mkdir()
    for i in range(2):
        run_git("mv", f"0a{i}.py", f"0arch/r{i}.py")
    for i in range(15):
        (repo / f"m{i:02d}.py").write_text(f"after {i}\n")
    run_git("add", ".")
    run_git("commit", "-q", "-m", "mixed over cap")
    monkeypatch.setattr(aa, "git", run_git)

    commits = aa.weekly_commits("HEAD", base)
    files = commits[0]["files"]
    assert len(files) == 17
    assert files[:15] == [f"m{i:02d}.py" for i in range(15)]
    assert sorted(files[15:]) == ["0arch/r0.py", "0arch/r1.py"]
    queue = aa.extend_queue({"head": base, "pending": []}, "HEAD", commits)
    brief = aa.build_brief(queue["pending"])
    assert all(f"`m{i:02d}.py`" in brief for i in range(15))
    assert "（仲有 2 個）" in brief

def test_second_concurrent_run_does_not_dispatch_or_touch_queue(tmp_path, monkeypatch):
    """2026-12-26 審計 #6：已有實例跑緊（持有鎖）時，第二個唔准再派 Codex、唔准寫 queue／latest。"""
    import fcntl
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    lock_path = tmp_path / "astra_audit" / ".run.lock"
    lock_path.parent.mkdir(parents=True)
    dispatched = []

    def fake_run(cmd, **kw):
        if str(aa.DELEGATE) in cmd:
            dispatched.append(cmd)
        return mock.Mock(returncode=1, stderr="")

    with lock_path.open("a+") as holder:
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        with mock.patch.object(aa, "git", side_effect=lambda *a, **k: "f" * 40 + "\n"), \
             mock.patch.object(aa, "weekly_commits", return_value=COMMITS), \
             mock.patch.object(aa.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(aa, "notify", return_value=True):
            assert aa.main([]) == 0
    assert dispatched == []
    assert not (tmp_path / "astra_audit" / "queue.json").exists()
    assert not (tmp_path / "astra_audit" / "latest.json").exists()


def test_indented_reviewed_shas_code_example_keeps_whole_batch():
    # Sol 2026-12-01：報告話只審咗 A，末行用縮排寫 `REVIEWED_SHAS: <B>` 做程式碼範例 → 唔可以出隊 B
    commits = [{"sha": "a" * 40}, {"sha": "b" * 40}]
    for indent in ("    ", "\t"):
        text = "只審完 A，B 未審。\n\n" + indent + "REVIEWED_SHAS: " + "b" * 40
        assert aa.parse_reviewed_shas(text, commits) == set()
