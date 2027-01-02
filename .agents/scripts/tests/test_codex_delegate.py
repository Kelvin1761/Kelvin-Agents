"""codex_delegate: 揀最新模型、讀額度、節流、唔准喺主 checkout 寫。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["WC_DELEGATE_ALERTS"] = "0"  # 測試永遠唔發 Telegram
import codex_delegate as cd  # noqa: E402

# 派工開頭嘅型號檢查會真係叫 codex／agy —— 測試一律關咗，個別測試用 REAL_CHECK_VERSIONS 自己測
REAL_CHECK_VERSIONS = cd.check_model_versions
cd.check_model_versions = lambda *a, **k: []
REAL_NUDGE = cd.nudge_codex_surplus
_REAL_LOGIN_CHECK = cd.check_claude_login
cd.check_claude_login = lambda *a, **k: "ok"  # 唔好喺測試叫真 claude
cd.nudge_codex_surplus = lambda *a, **k: False  # 唔好讀真 Codex 額度（11-26 真窗觸發令 probe 測試紅）
REAL_REFRESH = cd.refresh_if_stale
cd.refresh_if_stale = lambda limits, state, **k: limits  # 測試唔好真係行 codex 探測


@pytest.fixture(autouse=True)
def isolated_gemini_catalog(monkeypatch):
    """每個測試用獨立空清單；要測真實讀取時可自行設回 None。"""
    monkeypatch.setattr(cd, "_GEMINI_CATALOG", [])


def test_gemini_catalog_reads_and_caches_without_real_cli(monkeypatch):
    monkeypatch.setattr(cd, "_GEMINI_CATALOG", None)
    with mock.patch.object(cd, "_run_agy", return_value=mock.Mock(
        stdout="gemini-4-hydrogen-high\tHydrogen\ninvalid\n"
    )) as run:
        assert cd.gemini_catalog() == ["gemini-4-hydrogen-high"]
        assert cd.gemini_catalog() == ["gemini-4-hydrogen-high"]
        run.assert_called_once()


MODELS = [
    {"slug": "gpt-6.2-sol", "visibility": "list"},
    {"slug": "gpt-6.1-sol", "visibility": "list"},
    {"slug": "gpt-6.1-terra", "visibility": "list"},
    {"slug": "gpt-5.6-terra", "visibility": "list"},
    {"slug": "gpt-6.10-terra", "visibility": "hide"},
    {"slug": "gpt-6-luna", "visibility": "list"},
    {"slug": "codex-auto-review", "visibility": "hide"},
]


class ClaudeLoginTests(unittest.TestCase):
    NOW = 1_800_000_000.0

    def _check(self, stdout):
        with mock.patch.object(cd, "shutil_which", return_value="/x/claude"), \
             mock.patch.object(cd.subprocess, "run", return_value=mock.Mock(stdout=stdout)) as run, \
             mock.patch.object(cd, "alert") as alert:
            result = _REAL_LOGIN_CHECK(self.NOW)
        self.assertTrue(run.call_args.kwargs["env"]["USER"])
        return result, alert.call_count

    def _expires(self, days):
        from datetime import datetime, timezone
        when = datetime.fromtimestamp(self.NOW + days * 86400, timezone.utc).isoformat().replace("+00:00", "Z")
        return json.dumps({"loggedIn": True, "loginExpiresAt": when})

    def test_login_states(self):
        self.assertEqual(self._check('{"loggedIn": false}'), ("logged_out", 1))
        self.assertEqual(self._check(self._expires(3)), ("expiring", 1))
        self.assertEqual(self._check(self._expires(29)), ("ok", 0))
        self.assertEqual(self._check('{"loggedIn": true}'), ("ok", 0))

    def test_unreadable_status_never_claims_logged_out(self):
        for text in ("", "not json", "[]", "{}", '{"loggedIn": null}', '{"loggedIn": "false"}'):
            self.assertEqual(self._check(text), ("unknown", 0))


class LatestModelTest(unittest.TestCase):
    def test_picks_newest_listed_version_per_family(self):
        self.assertEqual(cd.latest_model("sol", MODELS), "gpt-6.2-sol")
        # hidden 6.10 唔計；6.1 > 5.6
        self.assertEqual(cd.latest_model("terra", MODELS), "gpt-6.1-terra")
        self.assertEqual(cd.latest_model("luna", MODELS), "gpt-6-luna")

    def test_numeric_not_lexical_version_order(self):
        models = [{"slug": "gpt-6.9-sol"}, {"slug": "gpt-6.10-sol"}]
        self.assertEqual(cd.latest_model("sol", models), "gpt-6.10-sol")

    def test_fallback_when_family_missing(self):
        self.assertEqual(cd.latest_model("astra", MODELS), cd.FALLBACK_MODELS["astra"])


class ModelCatalogTest(unittest.TestCase):
    def setUp(self):
        cd._CATALOG = None

    def tearDown(self):
        cd._CATALOG = None

    def test_prefers_live_catalog_so_new_models_are_used_at_once(self):
        live = json.dumps({"models": [{"slug": "gpt-7-terra", "visibility": "list"}]})
        with mock.patch.object(cd.subprocess, "run",
                               return_value=mock.Mock(returncode=0, stdout=live, stderr="")):
            self.assertEqual(cd.latest_model("terra"), "gpt-7-terra")

    def test_falls_back_to_cache_file_when_cli_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "models_cache.json").write_text(json.dumps({"models": MODELS}))
            with mock.patch.object(cd, "CODEX_HOME", Path(tmp)), \
                    mock.patch.object(cd.subprocess, "run", side_effect=FileNotFoundError):
                self.assertEqual(cd.latest_model("sol"), "gpt-6.2-sol")

    def test_chore_is_luna_and_writes(self):
        family, _, sandbox = cd.ROLES["chore"]
        self.assertEqual((family, sandbox), ("luna", "workspace-write"))


def _limits(weekly_used, week_left_h, five_used=0.0, now=1_000_000.0):
    return cd.Limits(
        five_hour=cd.Window(five_used, 300, now + 3600),
        weekly=cd.Window(weekly_used, 10080, now + week_left_h * 3600),
        observed_at=now,
    )


class BudgetStateTest(unittest.TestCase):
    NOW = 1_000_000.0

    def test_enough_headroom_is_normal(self):
        # 2026-11-24 實況：65% 用咗，仲有 ~82h → 剩 30pp 撐 3.4 日
        self.assertEqual(cd.budget_state(_limits(65, 82), now=self.NOW)[0], "normal")
        self.assertEqual(cd.budget_state(_limits(0, 168), now=self.NOW)[0], "normal")

    def test_thin_headroom_is_tight(self):
        # 90% 用咗、仲有 2 日：剩 5pp < 8pp
        self.assertEqual(cd.budget_state(_limits(90, 48), now=self.NOW)[0], "tight")

    def test_weekly_cap_stops(self):
        self.assertEqual(cd.budget_state(_limits(96, 10), now=self.NOW)[0], "stop")

    def test_five_hour_cap_stops(self):
        self.assertEqual(cd.budget_state(_limits(10, 150, five_used=90), now=self.NOW)[0], "stop")

    def test_reset_window_counts_as_zero(self):
        limits = cd.Limits(None, cd.Window(99, 10080, self.NOW - 1), self.NOW - 7200)
        self.assertEqual(cd.budget_state(limits, now=self.NOW)[0], "normal")

    def test_unknown_without_data(self):
        self.assertEqual(cd.budget_state(None)[0], "unknown")

    def test_role_gating(self):
        self.assertTrue(cd.role_allowed("grunt", "normal"))
        self.assertFalse(cd.role_allowed("grunt", "tight"))
        self.assertTrue(cd.role_allowed("review", "tight"))
        # Luna 最平，收緊都照派（Kelvin 2026-11-24）
        self.assertTrue(cd.role_allowed("chore", "tight"))
        self.assertTrue(cd.role_allowed("quick", "tight"))
        self.assertFalse(cd.role_allowed("deep", "tight"))
        self.assertFalse(cd.role_allowed("review", "stop"))


class ReadLimitsTest(unittest.TestCase):
    def test_reads_last_rate_limits_from_newest_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            day = Path(tmp) / "2026" / "11" / "24"
            day.mkdir(parents=True)
            old = day / "rollout-old.jsonl"
            new = day / "rollout-new.jsonl"

            def ev(used):
                return json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
                    "primary": {"used_percent": 3.0, "window_minutes": 300, "resets_at": 2},
                    "secondary": {"used_percent": used, "window_minutes": 10080, "resets_at": 9}}}})

            old.write_text(ev(10) + "\n")
            new.write_text(ev(40) + "\n" + '{"type":"x"}\n' + ev(65) + "\n")
            os.utime(old, (time.time() - 100, time.time() - 100))
            limits = cd.read_limits(Path(tmp))
            self.assertIsNotNone(limits)
            self.assertEqual(limits.weekly.used, 65)
            self.assertEqual(limits.five_hour.window_minutes, 300)

    def test_missing_dir_returns_none(self):
        self.assertIsNone(cd.read_limits(Path("/nonexistent/codex/sessions")))


class RunGuardTest(unittest.TestCase):
    def _args(self, **kw):
        base = dict(role="grunt", prompt_file=None, cd=None, out=None, title=None, model=None,
                    effort=None, reply_limit=300, timeout=10, force=False)
        base.update(kw)
        return type("A", (), base)()

    def test_write_target_rejects_primary_and_its_subdirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            primary = Path(tmp) / "repo"
            (primary / ".agents" / "scripts").mkdir(parents=True)
            self.assertIsNotNone(cd.write_target_problem(primary, primary))
            # Sol 覆核搵到：子目錄以前可以繞過
            self.assertIsNotNone(cd.write_target_problem(primary / ".agents" / "scripts", primary))
            # 唔係 git repo 都唔准寫
            other = Path(tmp) / "plain"
            other.mkdir()
            self.assertIsNotNone(cd.write_target_problem(other, primary))

    def test_write_role_refuses_primary_checkout(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(cd, "PRIMARY_REPO", Path(tmp)), \
                mock.patch.object(cd, "read_limits", return_value=None), \
                mock.patch.object(cd.subprocess, "run") as run:
            self.assertEqual(cd.cmd_run(self._args(cd=tmp)), 2)
            run.assert_not_called()

    def test_force_cannot_override_stop(self):
        with mock.patch.object(cd, "read_limits", return_value=_limits(99, 5, now=time.time())), \
                mock.patch.object(cd.subprocess, "run") as run:
            self.assertEqual(cd.cmd_run(self._args(role="review", force=True)), 3)
            run.assert_not_called()

    def test_tight_blocks_grunt_unless_forced(self):
        with mock.patch.object(cd, "read_limits", return_value=_limits(90, 48, now=time.time())), \
                mock.patch.object(cd.subprocess, "run") as run:
            self.assertEqual(cd.cmd_run(self._args(role="grunt")), 3)
            run.assert_not_called()

    def test_missing_brief_is_usage_error(self):
        with mock.patch.object(cd, "read_limits", return_value=None):
            self.assertEqual(cd.cmd_run(self._args(role="review", prompt_file="/nonexistent/brief.md")), 2)

    def test_success_needs_turn_completed_and_fresh_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.md"
            brief = Path(tmp) / "brief.md"
            brief.write_text("x")
            out.write_text("stale answer from last run")

            def fake_run(cmd, **kw):
                self.assertEqual(cmd[-1], "-")
                self.assertIn("唔准 git commit", kw["input"])
                return mock.Mock(returncode=0, stdout='{"type":"turn.started"}\n', stderr="")

            with mock.patch.object(cd, "read_limits", return_value=None), \
                    mock.patch.object(cd, "_CATALOG", MODELS), \
                    mock.patch.object(cd, "append_ledger", return_value=Path(tmp) / "l"), \
                    mock.patch.object(cd, "warn_release_gates", return_value=None), \
                    mock.patch.object(cd, "changed_files", return_value=[]), \
                    mock.patch.object(cd.subprocess, "run", side_effect=fake_run):
                rc = cd.cmd_run(self._args(role="review", prompt_file=str(brief), out=str(out), cd=tmp))
            self.assertEqual(rc, 1)  # 冇 turn.completed、舊輸出已刪
            self.assertIn("## ❌ 派工失敗", out.read_text())

    def test_every_background_command_blocks_screen_control(self):
        """2026-12-26：背景 Codex 用電腦操作開咗 Kelvin 部機嘅 Finder。"""
        with tempfile.TemporaryDirectory() as tmp:
            for role, read_only in (("grunt", False), ("review", True), ("analyze", True)):
                line = " ".join(cd.build_command(role, Path(tmp), Path(tmp) / "o", model="m", read_only=read_only))
                for part in (*(f"--disable {n}" for n in ("computer_use", "browser_use", "browser_use_external", "in_app_browser", "apps")),
                             *(f'mcp_servers.{n}={{command="/usr/bin/false",enabled=false}}' for n in ("cua_repl", "node_repl", "computer-use", "codex_app")),
                             'plugins."unified-computer-use@openai-bundled".enabled=false'):
                    self.assertIn(part, line)

    def test_write_command_opens_dot_dirs_but_never_ephemeral(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp)
            (w / ".agents").mkdir()
            cmd = cd.build_command("grunt", w, w / "o.md", model="gpt-6.1-terra")
            self.assertIn(str(w / ".agents"), cmd)
            self.assertNotIn(str(w / ".claude"), cmd)  # 唔存在就唔加
            self.assertNotIn(str(w / ".git"), cmd)
            self.assertNotIn("--ephemeral", cmd)  # 要留 session 檔先讀到額度
            review = cd.build_command("review", w, w / "o.md", model="gpt-6.2-sol")
            self.assertIn("read-only", review)
            self.assertNotIn("--add-dir", review)


class LedgerTest(unittest.TestCase):
    def test_summary_sums_per_role_and_skips_old_and_bad_lines(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}):
            now = time.time()
            cd.append_ledger({"ts": now, "role": "review", "ok": True, "input_tokens": 100, "output_tokens": 10})
            cd.append_ledger({"ts": now, "role": "review", "ok": False, "input_tokens": 50, "output_tokens": None})
            cd.append_ledger({"ts": now - 8 * 86400, "role": "review", "ok": True, "input_tokens": 999})
            cd.append_ledger({"ts": now, "role": "grunt", "ok": True, "input_tokens": 7, "output_tokens": 3})
            with (Path(tmp) / cd.LEDGER_NAME).open("a") as fh:
                fh.write("{not json\n")
            summary = cd.ledger_summary()
            self.assertEqual(summary["review"], {"runs": 2, "ok": 1, "input": 150, "output": 10})
            self.assertEqual(summary["grunt"], {"runs": 1, "ok": 1, "input": 7, "output": 3})



class OffloadModeTest(unittest.TestCase):
    NOW = 1_800_000_000.0
    DAY = 86400.0

    def codex(self, used, days_left):
        week = cd.Window(used, 10080, self.NOW + days_left * self.DAY)
        return cd.Limits(None, week, self.NOW)

    def mode(self, codex_state, codex, claude_used, claude_days_left):
        return cd.offload_mode(codex_state, codex, claude_used,
                               self.NOW + claude_days_left * self.DAY, now=self.NOW)[0]

    def test_claude_running_hot_offloads_max(self):
        # 2026-11-24 實況：Claude 42%、時間先過 12%
        self.assertEqual(self.mode("normal", self.codex(50, 4), 42, 6.2), "offload-max")

    def test_on_pace_is_balanced(self):
        # Codex 每日剩 ~6pp（唔算大把）、Claude 跟住速度
        self.assertEqual(self.mode("normal", self.codex(70, 4), 30, 5), "balanced")

    def test_codex_ample_offloads_even_if_claude_on_pace(self):
        # Kelvin 2026-11-26：Codex 啱啱重置（每日 ~13pp）就要多 offload，Opus 慳返
        self.assertEqual(self.mode("normal", self.codex(2, 6.9), 5, 6.5), "offload-max")
        self.assertEqual(self.mode("normal", self.codex(50, 4), 30, 5), "offload-max")

    def test_ample_edges(self):
        week = lambda used, resets: cd.Limits(None, cd.Window(used, 10080, resets), self.NOW)
        # 讀到嘅窗已經重置 = 新窗 → 大把
        self.assertEqual(cd.offload_mode("normal", week(90, self.NOW - 60), 30,
                                         self.NOW + 5 * self.DAY, now=self.NOW)[0], "offload-max")
        # resets_at 冇值 = 唔知 → 唔當大把
        self.assertEqual(cd.offload_mode("normal", week(94, 0), 30,
                                         self.NOW + 5 * self.DAY, now=self.NOW)[0], "balanced")
        # tight 唔觸發
        self.assertEqual(self.mode("tight", self.codex(50, 4), 30, 5), "balanced")

    def test_claude_rich_does_not_force_offload(self):
        # Claude 慢過時間 ≥15pp（有大把）就唔使硬推俾 Codex
        self.assertEqual(self.mode("normal", self.codex(20, 5), 5, 4), "balanced")

    def test_codex_stop_means_claude_only(self):
        self.assertEqual(self.mode("stop", self.codex(96, 4), 90, 1), "claude-only")

    def test_both_tight_is_light(self):
        self.assertEqual(self.mode("tight", self.codex(85, 4), 60, 4), "offload-light")

    def test_codex_tight_claude_idle_keeps_claude(self):
        self.assertEqual(self.mode("tight", self.codex(85, 4), 5, 4), "keep-claude")

    def test_codex_about_to_reset_with_headroom_use_it(self):
        # Claude 正常，但 Codex 一日後重置仲剩 45pp
        self.assertEqual(self.mode("normal", self.codex(50, 1), 30, 5), "use-codex")

    def test_claude_slow_near_reset_uses_claude(self):
        # Claude 剩 2 日先用咗 40%（時間過咗 71%）
        self.assertEqual(self.mode("normal", self.codex(50, 4), 40, 2), "use-claude")

    def test_both_surplus_burn_the_more_urgent_first(self):
        # Codex 1 日後重置剩 55pp（55pp／日）vs Claude 2.5 日剩 55pp（22pp／日）
        self.assertEqual(self.mode("normal", self.codex(40, 1), 40, 2.5), "use-codex")
        # Codex 3 日剩 25pp（8pp／日）vs Claude 1 日剩 45pp
        self.assertEqual(self.mode("normal", self.codex(70, 2.5), 50, 1), "use-claude")

    def test_claude_critical_even_if_late_in_week(self):
        self.assertEqual(self.mode("normal", self.codex(50, 4), 88, 0.5), "offload-max")

    def test_five_hour_tight_and_pace_override_weekly(self):
        for used, reset in ((58, self.NOW + 261 * 60), (30, self.NOW + 4.5 * 3600)):
            mode, pace = cd.offload_mode("normal", self.codex(70, 4), 10,
                                         self.NOW + 4 * self.DAY, now=self.NOW,
                                         claude_5h=used, claude_5h_resets_at=reset)
            self.assertEqual(mode, "offload-max")
            self.assertIn("分鐘後重置", pace)

    def test_status_prints_mode(self):
        import io, contextlib
        buf = io.StringIO()
        with mock.patch.object(cd, "read_limits", return_value=self.codex(50, 4)), \
             mock.patch.object(cd, "gemini_catalog", return_value=[]), \
             mock.patch.object(cd, "gemini_paused_until", return_value=None), \
             mock.patch.object(cd, "ledger_summary", return_value={}), \
             mock.patch.object(cd, "latest_model", return_value="m"), \
             contextlib.redirect_stdout(buf):
            cd.main(["status", "--claude-weekly", "42", "--claude-resets", "2099-01-01T00:00:00Z", "--json"])
        self.assertIn("分工模式：", buf.getvalue())
        self.assertIn('"mode"', buf.getvalue())


AGY = ["gemini-4-hydrogen-high", "gemini-4-hydrogen-xhigh", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-low",
       "gemini-3.8-flash-high", "gemini-3.8-flash-medium", "gemini-3.8-flash-low", "claude-sonnet-4-6",
       "gpt-oss-120b-medium"]


class GeminiModelTest(unittest.TestCase):
    def test_picks_latest_non_flash(self):
        self.assertEqual(cd.latest_gemini("high", AGY), "gemini-4-hydrogen-high")
        self.assertEqual(cd.latest_gemini("medium", AGY), "gemini-4-hydrogen-medium")

    def test_never_picks_flash_or_lite(self):
        # Kelvin 2026-11-25：Flash 就退役兼太弱；就算 flash 版本號較新都唔揀
        slugs = ["gemini-5-flash-high", "gemini-5-lite-high", "gemini-4-hydrogen-high"]
        self.assertEqual(cd.latest_gemini("high", slugs), "gemini-4-hydrogen-high")

    def test_follows_new_release(self):
        slugs = AGY + ["gemini-4.1-helium-high"]
        self.assertEqual(cd.latest_gemini("high", slugs), "gemini-4.1-helium-high")

    def test_nearest_effort_when_missing(self):
        self.assertEqual(cd.latest_gemini("xhigh", ["gemini-4-hydrogen-high", "gemini-4-hydrogen-low"]),
                         "gemini-4-hydrogen-high")

    def test_fallback_when_catalog_empty(self):
        self.assertEqual(cd.latest_gemini("high", []), "gemini-4-hydrogen-high")

    def test_quota_error_detection(self):
        self.assertTrue(cd._gemini_quota_error("Resource has been exhausted (e.g. check quota). (Status: 429)"))
        self.assertTrue(cd._gemini_quota_error("RESOURCE_EXHAUSTED"))
        self.assertFalse(cd._gemini_quota_error("timeout after 1429s"))
        self.assertFalse(cd._gemini_quota_error("empty prompt"))


class GeminiRunTest(unittest.TestCase):
    def run_with(self, stdout, returncode=0):
        with tempfile.TemporaryDirectory() as tmp:
            brief = Path(tmp) / "b.md"
            brief.write_text("做嘢")
            out = Path(tmp) / "out" / "r.md"
            fake = mock.Mock(stdout=stdout, stderr="", returncode=returncode)
            with mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}), \
                 mock.patch.object(cd, "latest_gemini", return_value="gemini-4-hydrogen-high"), \
                 mock.patch.object(cd, "changed_files", return_value=[]), \
                 mock.patch.object(cd, "warn_release_gates", return_value=None), \
                 mock.patch.object(cd.subprocess, "run", return_value=fake) as run:
                rc = cd.main(["run", "third", "--cd", tmp, "--prompt-file", str(brief), "--out", str(out)])
                ledger = (Path(tmp) / cd.LEDGER_NAME).read_text().strip().splitlines()
                paused = cd.gemini_paused_until(tier="hydrogen")
                reply = out.read_text() if out.exists() else ""
            cmd = run.call_args[0][0]
            brief_dir = Path(cmd[cmd.index("--add-dir") + 1])
            return rc, json.loads(ledger[-1]), paused, reply, cmd, brief_dir

    def test_success_writes_reply_and_ledger(self):
        rc, entry, paused, reply, cmd, brief_dir = self.run_with(json.dumps(
            {"status": "SUCCESS", "response": "冇問題", "usage": {"input_tokens": 10, "output_tokens": 2}}))
        self.assertEqual(rc, 0)
        self.assertEqual(reply.strip(), "冇問題")
        self.assertEqual(entry["provider"], "gemini")
        self.assertTrue(entry["ok"])
        self.assertIsNone(paused)
        self.assertIn("plan", cmd)            # 唯讀
        self.assertFalse(brief_dir.exists())  # 臨時 brief 清走

    def test_quota_error_pauses(self):
        rc, entry, paused, reply, _, brief_dir = self.run_with(json.dumps(
            {"status": "ERROR", "response": "", "error": "Resource has been exhausted (Status: 429)"}))
        self.assertNotEqual(rc, 0)
        self.assertFalse(entry["ok"])
        self.assertIsNotNone(paused)
        self.assertFalse(brief_dir.exists())

    def test_paused_refuses(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}):
            cd.gemini_quota_file().write_text(json.dumps({"exhausted_until": time.time() + 99}))
            self.assertEqual(cd.main(["run", "third", "--prompt-file", __file__]), 3)  # third 冇後備

    def test_garbage_output_is_failure(self):
        rc, entry, *_ = self.run_with("not json\n[1,2]")
        self.assertEqual(rc, 1)
        self.assertFalse(entry["ok"])


class TeamSplitTest(unittest.TestCase):
    """Kelvin 2026-11-25 分工：Hydrogen 做 quick／chore／sprint，Luna／Terra 後備；預算；收貨評分。"""

    def setUp(self):
        # 唔准讀真嘅控制目錄（gemini_quota.json、記帳）：2026-11-30 Gemini 真係停派 3 日，令呢組測試喺所有 release gate 紅
        self._tmp = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": self._tmp.name})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def limits(self, used=40.0):
        now = time.time()
        return cd.Limits(None, cd.Window(used, 10080, now + 5 * 86400), now)  # 5 日：唔觸發「用得慢」

    def test_family_spent_and_budget(self):
        lim = self.limits()
        now = time.time()
        entries = [
            {"ts": now - 60, "model": "gpt-6.2-astra", "weekly_pp": 30.0},
            {"ts": now - 50, "model": "gpt-6.2-astra", "weekly_pp": 16.0},
            {"ts": now - 40, "model": "gpt-6.1-terra", "weekly_pp": 2.0},
            {"ts": now - 30, "model": "gpt-6.1-terra", "weekly_pp": None},
            {"ts": now - 8 * 86400, "model": "gpt-6.2-sol", "weekly_pp": 50.0},  # 上個窗
            {"ts": now - 20, "type": "grade", "grade": "accepted", "run_ts": now - 40},
        ]
        spent = cd.family_spent(lim, entries)
        self.assertAlmostEqual(spent["astra"], 46.0)
        self.assertAlmostEqual(spent["terra"], 2.0)
        self.assertNotIn("sol", spent)
        self.assertIsNone(cd.over_budget("astra", lim, entries))  # Astra 冇每週上限（Kelvin 2026-12-27）
        self.assertIn("Terra", cd.over_budget("terra", lim, entries + [{"ts": now - 10, "model": "gpt-6.1-terra", "weekly_pp": 44.0}]))
        self.assertIsNone(cd.over_budget("terra", lim, entries))
        self.assertIsNone(cd.over_budget("luna", lim, entries))

    def test_overlapping_runs_share_observed_usage(self):
        lim = self.limits()
        now = time.time()
        def entry(model, begin, end, before, after):
            return {"ts": begin, "model": model, "weekly_pp": after - before,
                    "weekly_observation": {"start": begin, "end": end, "before": before,
                                           "after": after, "resets_at": lim.weekly.resets_at}}
        entries = [entry("gpt-6.1-terra", now - 100, now - 10, 20, 30),
                   entry("gpt-6.2-sol", now - 100, now - 10, 20, 30)]
        spent = cd.family_spent(lim, entries)
        self.assertAlmostEqual(spent["terra"], 5)
        self.assertAlmostEqual(spent["sol"], 5)
        self.assertAlmostEqual(sum(spent.values()), 10)

    def test_staggered_runs_share_only_overlap(self):
        lim = self.limits()
        now = time.time()
        def entry(model, begin, end, before, after):
            return {"ts": begin, "model": model, "weekly_pp": after - before,
                    "weekly_observation": {"start": begin, "end": end, "before": before,
                                           "after": after, "resets_at": lim.weekly.resets_at}}
        entries = [entry("gpt-6.1-terra", now - 90, now - 30, 0, 8),
                   entry("gpt-6.2-sol", now - 60, now, 4, 10)]
        spent = cd.family_spent(lim, entries)
        self.assertAlmostEqual(spent["terra"], 6)
        self.assertAlmostEqual(spent["sol"], 4)

    def test_stale_reading_does_not_count_same_increase_twice(self):
        lim = self.limits()
        now = time.time()
        def entry(begin, end, before, after):
            return {"ts": begin, "model": "gpt-6.1-terra", "weekly_pp": after - before,
                    "weekly_observation": {"start": begin, "end": end, "before": before,
                                           "after": after, "resets_at": lim.weekly.resets_at}}
        entries = [entry(now - 90, now - 60, 20, 30),
                   entry(now - 50, now - 10, 25, 30)]
        self.assertAlmostEqual(cd.family_spent(lim, entries)["terra"], 10)

    def test_same_timestamp_readings_do_not_drop_increment(self):
        lim = self.limits()
        now = time.time()
        def entry(model, begin, end, before, after):
            return {"ts": begin, "model": model, "weekly_pp": after - before,
                    "weekly_observation": {"start": begin, "end": end, "before": before,
                                           "after": after, "resets_at": lim.weekly.resets_at}}
        entries = [entry("gpt-6.1-terra", now - 100, now - 10, 20, 25),
                   entry("gpt-6.2-sol", now - 100, now - 10, 20, 30)]
        spent = cd.family_spent(lim, entries)
        self.assertAlmostEqual(spent["terra"], 5)
        self.assertAlmostEqual(spent["sol"], 5)

    def test_grade_summary_maps_to_model(self):
        now = time.time()
        entries = [
            {"ts": 100.0, "model": "gemini-4-hydrogen-high", "ok": True},
            {"ts": 200.0, "model": "gpt-6.1-terra", "ok": True},
            {"ts": now, "type": "grade", "run_ts": 100.0, "grade": "accepted"},
            {"ts": now, "type": "grade", "run_ts": 100.0, "grade": "rework"},
            {"ts": now, "type": "grade", "run_ts": 200.0, "grade": "redo"},
        ]
        g = cd.grade_summary(entries=entries)
        self.assertEqual(g["gemini-4-hydrogen-high"], {"rework": 1})  # 同一次 run 重評，只計最後一次
        self.assertEqual(g["gpt-6.1-terra"], {"redo": 1})

    def test_grade_cli_last(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}):
            self.assertEqual(cd.main(["grade", "accepted"]), 2)  # 冇 run
            cd.append_ledger({"ts": 1.0, "role": "sprint", "model": "gemini-4-hydrogen-high", "ok": True})
            self.assertEqual(cd.main(["grade", "rework", "--note", "漏 edge case"]), 0)
            self.assertEqual(cd.grade_summary()["gemini-4-hydrogen-high"], {"rework": 1})
            # 評分唔計入委派次數
            self.assertEqual(cd.ledger_summary(days=100000)["sprint"]["runs"], 1)

    def test_grade_cli_picks_exact_run_among_concurrent(self):
        # 2026-11-30：兩個並行 run ts 只差 0.0002，舊 code 揀第一個 = 評錯人
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}):
            cd.append_ledger({"ts": 100.000200, "role": "grunt", "model": "a", "ok": True})
            cd.append_ledger({"ts": 100.000000, "role": "grunt", "model": "b", "ok": True})
            self.assertEqual(cd.main(["grade", "accepted", "--run", "100.0"]), 0)
            self.assertEqual(cd.grade_summary(), {"b": {"accepted": 1}})
            self.assertEqual(cd.main(["grade", "accepted", "--run", "100.0001"]), 2)  # 撞埋

    def test_grade_cli_rejects_duplicate_ts_including_last(self):
        import io
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}):
            cd.append_ledger({"ts": 200.0, "role": "grunt", "model": "b", "ok": True})
            cd.append_ledger({"ts": 200.0, "role": "grunt", "model": "c", "ok": True})
            err = io.StringIO()
            with mock.patch("sys.stderr", err):
                self.assertEqual(cd.main(["grade", "accepted"]), 2)
            self.assertIn("完整 ts", err.getvalue())
            err2 = io.StringIO()
            with mock.patch("sys.stderr", err2):
                self.assertEqual(cd.main(["grade", "accepted", "--run", "200.0"]), 2)
            self.assertIn("完整 ts", err2.getvalue())
            self.assertEqual(cd.grade_summary(), {})

    def test_grade_cli_by_thread_disambiguates_same_ts(self):
        import io
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}):
            cd.append_ledger({
                "ts": 200.0, "role": "grunt", "model": "m1", "ok": True,
                "thread_id": "th-1", "title": "任務甲",
            })
            cd.append_ledger({
                "ts": 200.0, "role": "sprint", "model": "m2", "ok": True,
                "thread_id": "th-2", "title": "任務乙",
            })
            err = io.StringIO()
            with mock.patch("sys.stderr", err):
                self.assertEqual(cd.main(["grade", "accepted", "--run", "200.0"]), 2)
            msg = err.getvalue()
            self.assertIn("th-1", msg)
            self.assertIn("th-2", msg)
            self.assertIn("任務甲", msg)
            self.assertIn("任務乙", msg)
            self.assertIn("--thread", msg)

            self.assertEqual(cd.main(["grade", "accepted", "--thread", "th-1"]), 0)
            self.assertEqual(cd.grade_summary(), {"m1": {"accepted": 1}})
            self.assertEqual(cd.main(["grade", "rework", "--thread", "th-2"]), 0)
            self.assertEqual(cd.grade_summary(), {"m1": {"accepted": 1}, "m2": {"rework": 1}})
            # 同一個 thread_id 重評只計最後一次，唔影響同 ts 另一單
            self.assertEqual(cd.main(["grade", "redo", "--thread", "th-1"]), 0)
            self.assertEqual(cd.grade_summary(), {"m1": {"redo": 1}, "m2": {"rework": 1}})
            self.assertEqual(cd.main(["grade", "accepted", "--thread", "th-missing"]), 2)

    def test_grade_cli_by_title_picks_latest(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}):
            cd.append_ledger({"ts": 100.0, "role": "sprint", "model": "old", "ok": True, "title": "修 bug"})
            cd.append_ledger({"ts": 300.0, "role": "sprint", "model": "newest", "ok": True, "title": "修 bug"})
            cd.append_ledger({"ts": 200.0, "role": "sprint", "model": "mid", "ok": True, "title": "修 bug"})
            cd.append_ledger({"ts": 400.0, "role": "sprint", "model": "other", "ok": True, "title": "修 bug 2"})
            self.assertEqual(cd.main(["grade", "accepted", "--title", "修 bug"]), 0)
            self.assertEqual(cd.grade_summary(), {"newest": {"accepted": 1}})
            # 只接受完整 title，唔接受前綴
            self.assertEqual(cd.main(["grade", "accepted", "--title", "修"]), 2)

    def test_grade_cli_rejects_multiple_selectors(self):
        import io
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}):
            cd.append_ledger({
                "ts": 100.0, "role": "grunt", "model": "m1", "ok": True,
                "thread_id": "th-1", "title": "任務甲",
            })
            combos = [
                ["grade", "accepted", "--run", "100.0", "--thread", "th-1", "--title", "任務甲"],
                ["grade", "accepted", "--run", "100.0", "--thread", "th-1"],
                ["grade", "accepted", "--run", "100.0", "--title", "任務甲"],
                ["grade", "accepted", "--thread", "th-1", "--title", "任務甲"],
            ]
            for argv in combos:
                err = io.StringIO()
                with mock.patch("sys.stderr", err):
                    self.assertEqual(cd.main(argv), 2)
                self.assertIn("只准揀一個", err.getvalue())
            self.assertEqual(cd.grade_summary(), {})

    def test_quick_falls_back_to_luna_when_gemini_paused(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}), \
             mock.patch.object(cd, "gemini_unavailable", return_value="Gemini 額度用完"), \
             mock.patch.object(cd, "read_limits", return_value=None), \
             mock.patch.object(cd, "cmd_run_gemini") as gem, \
             mock.patch.object(cd, "latest_model", return_value="gpt-6-luna"), \
             mock.patch.object(cd.subprocess, "run", side_effect=FileNotFoundError):
            brief = Path(tmp) / "b.md"
            brief.write_text("x")
            cd.main(["run", "quick", "--prompt-file", str(brief), "--out", str(Path(tmp) / "o.md")])
            gem.assert_not_called()
            entry = json.loads((Path(tmp) / cd.LEDGER_NAME).read_text().splitlines()[-1])
            self.assertEqual(entry["role"], "quick")
            self.assertEqual(entry["model"], "gpt-6-luna")

    def test_sprint_falls_back_to_terra(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}), \
             mock.patch.object(cd, "gemini_unavailable", return_value="agy 唔喺 PATH"), \
             mock.patch.object(cd, "read_limits", return_value=None), \
             mock.patch.object(cd, "write_target_problem", return_value=None), \
             mock.patch.object(cd, "changed_files", return_value=[]), \
             mock.patch.object(cd, "latest_model", side_effect=lambda f: f"gpt-x-{f}"), \
             mock.patch.object(cd.subprocess, "run", side_effect=FileNotFoundError):
            brief = Path(tmp) / "b.md"
            brief.write_text("x")
            cd.main(["run", "sprint", "--cd", tmp, "--prompt-file", str(brief), "--out", str(Path(tmp) / "o.md")])
            entry = json.loads((Path(tmp) / cd.LEDGER_NAME).read_text().splitlines()[-1])
            self.assertEqual(entry["role"], "grunt")
            self.assertEqual(entry["model"], "gpt-x-terra")

    def test_provider_codex_rejects_gemini_only_role(self):
        self.assertEqual(cd.main(["run", "third", "--provider", "codex", "--prompt-file", __file__]), 2)

    def test_provider_gemini_rejects_codex_only_role(self):
        self.assertEqual(cd.main(["run", "deep", "--provider", "gemini", "--prompt-file", __file__]), 2)

    def test_stale_window_does_not_lock_budget(self):
        now = time.time()
        stale = cd.Limits(None, cd.Window(90.0, 10080, now - 60), now - 86400)  # 已經重置咗嘅舊窗
        entries = [{"ts": now - 3 * 86400, "model": "gpt-6.2-astra", "weekly_pp": 40.0}]
        self.assertEqual(cd.family_spent(stale, entries), {})
        self.assertIsNone(cd.over_budget("astra", stale, entries))

    def test_third_has_no_fallback(self):
        # 快速獨立檢查冇 Codex 替身 —— B 級覆核唔靠佢，用唔到就唔派
        with mock.patch.object(cd, "gemini_unavailable", return_value="Gemini 額度用完"):
            self.assertEqual(cd.main(["run", "third", "--prompt-file", __file__]), 3)

    def test_model_flag_cannot_bypass_flash_ban(self):
        with mock.patch.object(cd, "gemini_unavailable", return_value=None):
            self.assertEqual(cd.main(["run", "quick", "--model", "gemini-3.8-flash-high", "--prompt-file", __file__]), 2)

    def test_provider_codex_forces_luna(self):
        with mock.patch.object(cd, "gemini_unavailable", return_value=None), \
             mock.patch.object(cd, "cmd_run_gemini", return_value=0) as gem, \
             mock.patch.object(cd, "read_limits", return_value=None), \
             mock.patch.object(cd, "latest_model", return_value="gpt-6-luna"), \
             mock.patch.object(cd, "append_ledger", return_value=Path("/x")), \
             mock.patch.object(cd.subprocess, "run", side_effect=FileNotFoundError):
            cd.main(["run", "quick", "--provider", "codex", "--prompt-file", __file__])
            gem.assert_not_called()

    def test_astra_over_budget_refuses(self):
        lim = self.limits()
        with mock.patch.object(cd, "read_limits", return_value=lim), \
             mock.patch.object(cd, "over_budget", return_value="Astra 今週已用 16pp ≥ 預算 15pp"):
            self.assertEqual(cd.main(["run", "design", "--prompt-file", __file__]), 3)

    def test_gemini_write_mode_uses_accept_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief = Path(tmp) / "b.md"
            brief.write_text("改檔")
            fake = mock.Mock(stdout=json.dumps({"status": "SUCCESS", "response": "改咗"}), stderr="", returncode=0)
            seen = {}

            def run(cmd, **kw):
                seen["cmd"] = cmd
                tool = Path(json.loads(cmd[cmd.index("--settings") + 1])["permissions"]["allow"][0][8:-1])
                seen.update(tool_name=tool.name, tool_dir=str(tool.parent), tool_src=tool.read_text())
                bf = Path(cmd[cmd.index("--add-dir") + 1]) / "brief.md"
                seen["brief"] = bf.read_text()
                return fake

            with mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}), \
                 mock.patch.object(cd, "gemini_unavailable", return_value=None), \
                 mock.patch.object(cd, "write_target_problem", return_value=None), \
                 mock.patch.object(cd, "changed_files", return_value=["a.py"]), \
                 mock.patch.object(cd, "latest_gemini", return_value="gemini-4-hydrogen-high"), \
                 mock.patch.object(cd, "warn_release_gates", return_value=None), \
                 mock.patch.object(cd.subprocess, "run", side_effect=run):
                rc = cd.main(["run", "sprint", "--cd", tmp, "--prompt-file", str(brief)])
                entry = json.loads((Path(tmp) / cd.LEDGER_NAME).read_text().splitlines()[-1])
        self.assertEqual(rc, 0)
        self.assertIn("accept-edits", seen["cmd"])
        self.assertIn("改檔只可以用改檔工具", seen["brief"])
        self.assertIn("測試由總指揮跑", seen["brief"])
        self.assertNotIn(cd.WRITE_TEST_RULES.strip(), seen["brief"])
        self.assertIn("hydrogen_ro.py grep", seen["brief"])
        allow = json.loads(seen["cmd"][seen["cmd"].index("--settings") + 1])["permissions"]["allow"]
        self.assertEqual(len(allow), 1)  # 淨係 wrapper，冇 rg／git／cat
        self.assertEqual(seen["tool_name"], "hydrogen_ro.py")
        self.assertNotIn(str(Path(tmp).resolve()), seen["tool_dir"])  # 抄咗去 workspace 以外
        self.assertIn(str(Path(tmp).resolve()), seen["tool_src"])     # 允許路徑寫死入去
        self.assertEqual(entry["changed_files"], 1)

    def test_gemini_write_refuses_primary_checkout(self):
        with mock.patch.object(cd, "gemini_unavailable", return_value=None), \
             mock.patch.object(cd, "write_target_problem", return_value="主 checkout 唔准寫"):
            self.assertEqual(cd.main(["run", "chore", "--prompt-file", __file__]), 2)

    def test_denied_action_with_empty_reply_is_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief = Path(tmp) / "b.md"
            brief.write_text("x")
            out = {"status": "SUCCESS", "response": "", "denied_actions": [{"action": "command", "display_name": "Bash"}]}
            fake = mock.Mock(stdout=json.dumps(out), stderr="", returncode=0)
            with mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}), \
                 mock.patch.object(cd, "gemini_unavailable", return_value=None), \
                 mock.patch.object(cd, "latest_gemini", return_value="gemini-4-hydrogen-low"), \
                 mock.patch.object(cd.subprocess, "run", return_value=fake):
                rc = cd.main(["run", "quick", "--cd", tmp, "--prompt-file", str(brief)])
                entry = json.loads((Path(tmp) / cd.LEDGER_NAME).read_text().splitlines()[-1])
        self.assertEqual(rc, 1)
        self.assertIn("被拒動作", entry["error"])



class RouteTest(unittest.TestCase):
    def lim(self):
        now = time.time()
        return cd.Limits(None, cd.Window(30.0, 10080, now + 5 * 86400), now)  # 5 日：唔觸發「用得慢」

    def r(self, task, state="normal", gem=None, claude=40.0, budget=None, bad=None, orchestrator="claude", colab=True):
        with mock.patch.object(cd, "over_budget", side_effect=lambda fam, lim, entries=None: (budget or {}).get(fam)), \
             mock.patch.object(cd, "shutil_which", return_value="/mock/agy"), \
             mock.patch.object(cd, "gemini_paused_until", return_value=None), \
             mock.patch.object(cd, "model_is_bad", side_effect=lambda m: (bad or {}).get(m)), \
             mock.patch.object(cd, "latest_model", side_effect=lambda f: cd.FALLBACK_MODELS[f]), \
             mock.patch.object(cd, "latest_gemini", side_effect=lambda eff, slugs=None, tier=None: f"gemini-4-{tier or 'hydrogen'}-{eff}"):
            return cd.route(task, self.lim(), state, gem, claude, orchestrator=orchestrator, colab_available=colab)

    def test_five_hour_reorders_and_stops_with_fallback(self):
        now = time.time()
        with mock.patch.object(cd, "candidate_problem", return_value=None), \
             mock.patch.object(cd, "read_agy_usage", return_value={}), \
             mock.patch.object(cd, "read_colab_usage", return_value=None):
            args = ("big-read", self.lim(), "normal", None, 40, now + 2 * 86400)
            baseline = cd.route(*args, now=now)
            tight = cd.route(*args, now=now, claude_5h=50)
            stopped = cd.route(*args, now=now, claude_5h=80)
            self.assertEqual(baseline["role"], "sonnet")
            self.assertNotEqual(tight["role"], "sonnet")
            self.assertIn("押後", tight["notice"])
            self.assertNotEqual(stopped["role"], "sonnet")
            self.assertTrue(any("暫停派遣" in item for item in stopped["skipped"]))
            with mock.patch.object(cd, "candidate_problem", side_effect=lambda role, *a, **kw: None if role == "sonnet" else "unavailable"):
                self.assertEqual(cd.route(*args, now=now, claude_5h=80)["role"], "sonnet")

    def test_default_chain_first_choice(self):
        # Kelvin 2026-12-04：四方均衡，Gemini Pro 重開入日常（Hydrogen quick/scan/chore, Neon sprint）
        self.assertEqual((self.r("lookup")["role"], self.r("lookup")["provider"]), ("quick", "gemini"))
        self.assertEqual((self.r("feature")["role"], self.r("feature")["provider"]), ("sprint", "gemini"))
        self.assertEqual((self.r("heavy")["role"], self.r("heavy")["provider"]), ("work", "gemini"))
        self.assertEqual(self.r("review")["role"], "review")
        self.assertEqual(self.r("design")["role"], "design")
        self.assertEqual((self.r("compute")["role"], self.r("compute")["provider"]), ("colab", "colab"))

    def test_gemini_down_falls_to_haiku_or_codex(self):
        r = self.r("feature", gem="Gemini 額度用完")
        self.assertEqual((r["role"], r["provider"]), ("grunt", "codex"))
        self.assertEqual(len(r["skipped"]), 1)
        rl = self.r("lookup", gem="Gemini 額度用完")
        self.assertEqual((rl["role"], rl["provider"]), ("quick", "codex"))

    def test_review_mapping_and_fallback(self):
        self.assertEqual(cd.ROLES["review"], ("astra", "high", "read-only"))
        self.assertEqual(cd.ROLES["review_sol"], ("sol", "high", "read-only"))
        self.assertEqual(cd.FAMILY_BUDGET_PP, {"terra": 45.0, "sol": 10.0})
        for orch in ("claude", "gemini"):
            self.assertEqual(self.r("review", orchestrator=orch)["role"], "review")
            self.assertEqual(self.r("review", orchestrator=orch, budget={"astra": "x"})["role"], "review_sol")
        self.assertEqual(self.r("review", budget={"astra": "x", "sol": "x"})["role"], "b_review")
        self.assertEqual(self.r("review", budget={"astra": "x", "sol": "x"}, gem="429")["role"], "agy_opus")

    def test_review_never_falls_to_hydrogen(self):
        # B 級覆核用 Neon (`b_review`) 唔用 Hydrogen，Gemini 同 Codex 都停派就交 Opus
        for args in ({"state": "stop"}, {"budget": {"sol": "x"}}):
            r = self.r("review", gem=None, **args)
            if r["provider"] == "gemini":
                self.assertEqual(r["role"], "b_review")
                self.assertEqual(cd.GEMINI_ROLE_TIER[r["role"]], "neon")
        self.assertEqual(self.r("review", state="stop", gem="429")["role"], "agy_opus")

    def test_codex_tight_blocks_grunt(self):
        r = self.r("heavy", state="tight")
        self.assertEqual((r["role"], r["provider"]), ("work", "gemini"))
        r2 = self.r("heavy", state="tight", gem="429")
        self.assertEqual(r2["role"], "sonnet")

    def test_everything_exhausted(self):
        with mock.patch.object(cd, "agy_unavailable", return_value="額度用完"):
            r = self.r("feature", state="stop", gem="x", claude=97.0)
        self.assertIsNone(r["role"])
        self.assertEqual(len(r["skipped"]), 4)

    def test_reviews_and_design_never_go_to_sonnet_or_haiku(self):
        # 覆核／設計要獨立意見：即使 Codex 同 Gemini 都停派，最後兜底都係 Opus，唔落平價 subagent
        for task in ("review", "design", "arbitrate"):
            self.assertEqual(self.r(task, state="stop", gem="429")["role"], "agy_opus", task)
        self.assertEqual(self.r("lookup", state="stop", gem="x")["role"], "agy_opus")
        self.assertEqual(self.r("big-read", state="stop", gem="x")["role"], "sonnet")

    def test_gemini_orchestrator_b_review_must_be_independent(self):
        # Gemini Orchestrator / Neon 做總指揮時，B 級覆核必經 Codex Sol，其次 Opus，絕不自我覆核
        r = self.r("review", orchestrator="gemini")
        self.assertEqual((r["role"], r["provider"]), ("review", "codex"))
        r2 = self.r("review", state="stop", orchestrator="gemini")
        self.assertEqual((r2["role"], r2["provider"]), ("agy_opus", "agy"))
        for task in ("review", "arbitrate"):
            self.assertNotIn("gemini", [p for _, p in cd.GEMINI_ORCH_ROUTES[task][1]])

    def test_gemini_tier_selection_prefers_neon_and_respects_role_tier(self):
        slugs = [
            "gemini-4-hydrogen-low", "gemini-4-hydrogen-high",
            "gemini-4-carbon-high",
            "gemini-4-neon-high", "gemini-4-neon-xhigh",
            "gemini-4-flash-high",
        ]
        self.assertEqual(cd.latest_gemini("high", slugs), "gemini-4-neon-high")
        self.assertEqual(cd.latest_gemini("high", slugs, tier="hydrogen"), "gemini-4-hydrogen-high")
        self.assertEqual(cd.latest_gemini("xhigh", slugs, tier="neon"), "gemini-4-neon-xhigh")
        self.assertEqual(cd.ROLES["analyze"], ("terra", "medium", "read-only"))

    def test_gemini_reset_seconds_parses_agy_message(self):
        msg = '"short_error":"RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 68h55m35s."'
        self.assertEqual(cd.gemini_reset_seconds(msg), 68 * 3600 + 55 * 60 + 35)
        self.assertEqual(cd.gemini_reset_seconds("Resets in 2d3h"), 2 * 86400 + 3 * 3600)
        self.assertIsNone(cd.gemini_reset_seconds("429 too many requests"))
        # 1 個半鐘後重置就唔好硬停 5 個鐘
        self.assertEqual(cd.gemini_cooldown("Resets in 1h34m48s."), 5688)
        self.assertEqual(cd.gemini_cooldown("Resets in 68h55m35s."), 68 * 3600 + 55 * 60 + 35)
        self.assertEqual(cd.gemini_cooldown("429 too many requests"), cd.GEMINI_COOLDOWN)

    def test_bad_model_is_skipped(self):
        r = self.r("review", bad={cd.FALLBACK_MODELS["astra"]: "Astra 標咗唔正常"})
        self.assertEqual(r["role"], "review_sol")
        r2 = self.r("review", bad={cd.FALLBACK_MODELS["astra"]: "bad", "gpt-6.2-sol": "bad", "gemini-4-neon-xhigh": "bad"})
        self.assertEqual(r2["role"], "agy_opus")
        r3 = self.r("feature", bad={"gemini-4-helium-high": "Helium 唔正常", "gemini-4-hydrogen-high": "Hydrogen 唔正常"})
        self.assertEqual(r3["role"], "grunt")

    def test_design_falls_back_to_sol_then_neon_then_opus(self):
        self.assertEqual(self.r("design", budget={"astra": "x"})["role"], "review_sol")
        self.assertEqual(self.r("design", budget={"astra": "x", "sol": "y"})["role"], "b_review")
        self.assertEqual(self.r("design", budget={"astra": "x", "sol": "y"}, gem="429")["role"], "agy_opus")


class SurplusTest(unittest.TestCase):
    """Kelvin 2026-11-26：用得慢、就嚟重置 = 唔用就嘥，要主動多派。"""
    NOW = 1_800_000_000.0
    DAY = 86400.0

    def lim(self, used, days_left, five=None):
        five_w = cd.Window(five, 300, self.NOW + 3600) if five is not None else None
        return cd.Limits(five_w, cd.Window(used, 10080, self.NOW + days_left * self.DAY), self.NOW)

    def test_surplus_needs_near_reset_and_behind(self):
        self.assertIsNone(cd.codex_surplus(self.lim(10, 5), self.NOW))   # 好早，唔急
        self.assertIsNotNone(cd.codex_surplus(self.lim(30, 2.5), self.NOW))  # 時間過咗 64%、用咗 30%
        self.assertIsNone(cd.codex_surplus(self.lim(60, 2.5), self.NOW))  # 差唔多跟到速度
        self.assertIsNotNone(cd.codex_surplus(self.lim(70, 1), self.NOW))  # 剩 1 日仲有 25pp
        self.assertIsNone(cd.codex_surplus(self.lim(92, 1), self.NOW))   # 剩得 3pp，唔值得
        self.assertIsNone(cd.codex_surplus(self.lim(30, 1, five=90), self.NOW))  # 5 小時窗頂住

    def test_unknown_reset_time_is_not_a_reset(self):
        self.assertEqual(cd.Window(90.0, 300, 0).effective_used(self.NOW), 90.0)
        self.assertEqual(cd.Window(90.0, 300, self.NOW - 1).effective_used(self.NOW), 0.0)
        self.assertIsNone(cd.codex_surplus(cd.Limits(cd.Window(90.0, 300, 0),
                                                     cd.Window(30, 10080, self.NOW + self.DAY), self.NOW), self.NOW))

    def test_lifted_budget_keeps_reserve_for_sol(self):
        entries = [{"ts": self.NOW - 3600, "model": m, "weekly_pp": 50.0} for m in ("gpt-6.1-terra", "gpt-6.2-sol")]
        with mock.patch.object(cd.time, "time", return_value=self.NOW):
            lim = self.lim(87, 0.5)  # 剩 8pp：有餘但唔夠 reserve
            self.assertIsNotNone(cd.codex_surplus(lim, self.NOW))
            self.assertIsNotNone(cd.over_budget("terra", lim, entries))
            self.assertIsNone(cd.over_budget("sol", lim, entries))

    def test_claude_surplus(self):
        self.assertIsNotNone(cd.claude_surplus(40, self.NOW + 2 * self.DAY, self.NOW))
        self.assertIsNone(cd.claude_surplus(80, self.NOW + 2 * self.DAY, self.NOW))
        self.assertIsNone(cd.claude_surplus(None, None, self.NOW))

    def test_colab_usage_and_surplus(self):
        fake_proc = mock.Mock(returncode=0, stdout="Current balance: 195.50 compute units\nUsage rate: 1.32/hr\nActive assignments: 0\n", stderr="")
        u = cd.read_colab_usage(runner=lambda *a, **k: fake_proc)
        self.assertEqual(u, {"balance": 195.5, "rate_per_hr": 1.32, "active": 0})
        from datetime import date as Date
        self.assertIsNotNone(cd.colab_surplus({"balance": 195.5}, today=Date(2026, 12, 4)))
        self.assertIsNotNone(cd.colab_surplus({"balance": 195.5}, today=Date(2026, 12, 20)))
        self.assertIsNotNone(cd.colab_surplus({"balance": 80.0}, today=Date(2026, 12, 26)))
        self.assertIsNotNone(cd.colab_surplus({"balance": 40.0}, today=Date(2026, 12, 29)))

    def test_surplus_lifts_family_budget(self):
        entries = [{"ts": self.NOW - 3600, "model": "gpt-6.1-terra", "weekly_pp": 50.0}]
        with mock.patch.object(cd.time, "time", return_value=self.NOW):
            self.assertIsNotNone(cd.over_budget("terra", self.lim(50, 4), entries))
            self.assertIsNone(cd.over_budget("terra", self.lim(50, 1), entries))

    def r(self, task, codex, claude=None, claude_days=None, gem=None):
        with mock.patch.object(cd, "model_is_bad", return_value=None), \
             mock.patch.object(cd, "latest_model", side_effect=lambda f: cd.FALLBACK_MODELS[f]), \
             mock.patch.object(cd, "latest_gemini", side_effect=lambda eff, slugs=None, tier=None: f"gemini-4-{tier or 'hydrogen'}-{eff}"), \
             mock.patch.object(cd.time, "time", return_value=self.NOW):
            resets = self.NOW + claude_days * self.DAY if claude_days else None
            return cd.route(task, codex, "normal", gem, claude, resets, now=self.NOW)

    def test_codex_surplus_goes_before_gemini_for_daily_work(self):
        r = self.r("feature", self.lim(30, 1))
        self.assertEqual((r["role"], r["provider"]), ("grunt", "codex"))
        self.assertIn("唔用就嘥", r["surplus"])
        self.assertEqual(self.r("lookup", self.lim(30, 1))["provider"], "codex")
        self.assertEqual(self.r("feature", self.lim(30, 5))["provider"], "gemini")  # 冇餘：日常派 Gemini Pro

    def test_claude_surplus_sonnet_does_daily_but_not_reviews(self):
        self.assertEqual(self.r("edit", self.lim(50, 5), claude=40, claude_days=2)["role"], "sonnet")
        self.assertEqual(self.r("review", self.lim(50, 5), claude=40, claude_days=2)["role"], "review")

    def test_both_surplus_more_urgent_pool_first(self):
        r = self.r("feature", self.lim(40, 1), claude=40, claude_days=2.5)
        self.assertEqual(r["provider"], "codex")
        r = self.r("feature", self.lim(70, 2.5), claude=50, claude_days=1)
        self.assertEqual(r["role"], "sonnet")


    def test_nudge_once_per_window(self):
        sent = []
        on, transport = fake_transport(sent)
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}), on, transport:
            lim = self.lim(30, 1)
            self.assertTrue(REAL_NUDGE(lim, self.NOW))
            self.assertFalse(REAL_NUDGE(lim, self.NOW))
            self.assertFalse(REAL_NUDGE(self.lim(30, 5), self.NOW))
        self.assertEqual(len(sent), 1)
        self.assertIn("唔用就嘥", sent[0])


CONFIRMED = {"ok": True, "status": "sent", "sent_parts": 1, "total_parts": 1, "sent_targets": 1}


def fake_transport(sent, replies=None):
    """開通知＋假傳輸：經真 notify_once，只換最底層 send_message。replies＝逐次回覆（iterator）。"""
    T = cd._telegram()

    def send(text, **kw):
        sent.append(text)
        return next(replies) if replies is not None else dict(CONFIRMED)
    return [mock.patch.object(cd, "_alerts_disabled", return_value=False),
            mock.patch.object(T, "send_message", side_effect=send)]


class HealthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": self.tmp.name})
        self.env.start()
        self.sent = []
        self.replies = None      # 個別測試設成 iterator，逐次決定傳輸結果
        T = cd._telegram()

        def send(text, **kw):
            self.sent.append(text)
            return next(self.replies) if self.replies is not None else dict(CONFIRMED)
        self.patches = [mock.patch.object(cd, "_alerts_disabled", return_value=False),
                        mock.patch.object(T, "send_message", side_effect=send)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_two_failures_alert_once_then_recovery(self):
        m = "gpt-6.2-sol"
        entries = [{"ts": 1, "model": m, "ok": False}]
        cd.note_run_health(m, False, "timeout", entries)
        self.assertEqual(self.sent, [])  # 一次唔報
        entries.append({"ts": 2, "model": m, "ok": False})
        cd.note_run_health(m, False, "timeout", entries)
        entries.append({"ts": 3, "model": m, "ok": False})
        cd.note_run_health(m, False, "timeout", entries)
        self.assertEqual(len(self.sent), 1)  # 連續失敗只報一次
        self.assertIn("gpt-6.2-sol", self.sent[0])
        entries.append({"ts": 4, "model": m, "ok": True})
        cd.note_run_health(m, True, None, entries)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("已恢復", self.sent[1])

    def test_unsent_recovery_notice_is_retried_on_next_success(self):
        m = "gpt-6.2-sol"
        entries = []
        for ts in (1, 2, 3):
            entries.append({"ts": ts, "model": m, "ok": False})
            cd.note_run_health(m, False, "timeout", entries)
        calls = []
        real = cd._notify

        def flaky(key, text, **kw):
            if key.startswith("delegate-model-ok:"):
                calls.append(key)
                return "unsent" if len(calls) == 1 else real(key, text, **kw)
            return real(key, text, **kw)
        with mock.patch.object(cd, "_notify", side_effect=flaky):
            cd.note_run_health(m, True, None, entries)      # 通知 unsent
            self.assertEqual(len(calls), 1)
            cd.note_run_health(m, True, None, entries)      # 下一轉補發
            self.assertEqual(len(calls), 2)
            cd.note_run_health(m, True, None, entries)      # sent 之後唔再發
            self.assertEqual(len(calls), 2)
        self.assertEqual(sum("已恢復" in s for s in self.sent), 1)

    def test_permission_denials_are_not_model_failures(self):
        m = "gemini-4-hydrogen-low"
        deny = 'no output produced — a tool required the "read_file" permission that headless mode cannot prompt for, so it was auto-denied'
        entries = [{"ts": 1, "model": m, "ok": False, "error": deny}, {"ts": 2, "model": m, "ok": False, "error": deny}]
        cd.note_run_health(m, False, deny, entries)
        self.assertEqual(self.sent, [])
        self.assertIsNone(cd.model_is_bad(m))
        # 一次真失敗＋一次被拒：唔夠連續 2 次真失敗
        entries = [{"ts": 1, "model": m, "ok": False, "error": "timeout"}, {"ts": 2, "model": m, "ok": False, "error": deny}]
        cd.note_run_health(m, False, deny, entries)
        self.assertEqual(self.sent, [])

    def test_real_fail_denial_real_fail_still_alerts(self):
        m = "gemini-4-hydrogen-low"
        entries = [{"ts": 1, "model": m, "ok": False, "error": "timeout"},
                   {"ts": 2, "model": m, "ok": False, "error": "x", "caller_fault": True},
                   {"ts": 3, "model": m, "ok": False, "error": "timeout"}]
        cd.note_run_health(m, False, "timeout", entries, fault=False)
        self.assertEqual(len(self.sent), 1)

    def test_add_dir_refused_for_write_roles(self):
        args = cd.argparse.Namespace(role="chore", provider="gemini", prompt_file=None, cd=None, out=None, title="t",
                                     model=None, effort=None, reply_limit=10, timeout=5, force=False, add_dir=["/tmp"])
        with mock.patch.object(cd, "gemini_unavailable", return_value=None), \
             mock.patch.object(cd, "write_target_problem", return_value=None), \
             mock.patch.object(cd.sys, "stdin") as stdin, \
             mock.patch.object(cd.subprocess, "run") as run:
            stdin.read.return_value = "task"
            self.assertEqual(cd.cmd_run_gemini(args), 2)
            run.assert_not_called()

    def test_other_model_failures_do_not_count(self):
        entries = [{"ts": 1, "model": "gpt-6.1-terra", "ok": False}, {"ts": 2, "model": "gpt-6.2-sol", "ok": False}]
        cd.note_run_health("gpt-6.2-sol", False, "x", entries)
        self.assertEqual(self.sent, [])

    def test_version_change_is_reported(self):
        with mock.patch.object(cd, "latest_model", side_effect=lambda f: cd.FALLBACK_MODELS[f]), \
             mock.patch.object(cd, "model_catalog", return_value=[{"slug": "x"}]), \
             mock.patch.object(cd, "gemini_unavailable", return_value="agy 唔喺 PATH"), \
             mock.patch.object(cd, "gemini_catalog", return_value=[]), \
             mock.patch.object(cd, "shutil_which", return_value=None):
            self.assertEqual(REAL_CHECK_VERSIONS(force=True), [])  # 第一次只記低
        newer = dict(cd.FALLBACK_MODELS, sol="gpt-6.3-sol")
        with mock.patch.object(cd, "latest_model", side_effect=lambda f: newer[f]), \
             mock.patch.object(cd, "model_catalog", return_value=[{"slug": "x"}]), \
             mock.patch.object(cd, "gemini_unavailable", return_value="agy 唔喺 PATH"), \
             mock.patch.object(cd, "gemini_catalog", return_value=[]), \
             mock.patch.object(cd, "shutil_which", return_value=None):
            msgs = REAL_CHECK_VERSIONS(force=True)
        self.assertEqual(len(msgs), 1)
        self.assertIn("gpt-6.2-sol → gpt-6.3-sol", msgs[0])
        self.assertEqual(len(self.sent), 1)

    def test_missing_catalog_alerts_once_a_day(self):
        with mock.patch.object(cd, "latest_model", side_effect=lambda f: cd.FALLBACK_MODELS[f]), \
             mock.patch.object(cd, "model_catalog", return_value=[]), \
             mock.patch.object(cd, "gemini_unavailable", return_value="agy 唔喺 PATH"), \
             mock.patch.object(cd, "gemini_catalog", return_value=[]), \
             mock.patch.object(cd, "shutil_which", return_value=None):
            REAL_CHECK_VERSIONS(today="2026-11-26", force=True)
            REAL_CHECK_VERSIONS(today="2026-11-26", force=True)
            REAL_CHECK_VERSIONS(today="2026-11-27", force=True)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("後備型號", self.sent[0])

    def test_version_check_throttled(self):
        with mock.patch.object(cd, "latest_model", side_effect=lambda f: cd.FALLBACK_MODELS[f]) as lm, \
             mock.patch.object(cd, "model_catalog", return_value=[{"slug": "x"}]), \
             mock.patch.object(cd, "gemini_unavailable", return_value="x"), \
             mock.patch.object(cd, "gemini_catalog", return_value=[]), \
             mock.patch.object(cd, "shutil_which", return_value=None):
            REAL_CHECK_VERSIONS(force=True)
            calls = lm.call_count
            REAL_CHECK_VERSIONS()  # 6 個鐘內唔再查
            self.assertEqual(lm.call_count, calls)
        with mock.patch.dict(os.environ, {"WC_SKIP_VERSION_CHECK": "1"}):
            self.assertEqual(REAL_CHECK_VERSIONS(force=True), [])

    def test_flash_only_catalog_alerts(self):
        with mock.patch.object(cd, "latest_model", side_effect=lambda f: cd.FALLBACK_MODELS[f]), \
             mock.patch.object(cd, "model_catalog", return_value=[{"slug": "x"}]), \
             mock.patch.object(cd, "gemini_unavailable", return_value="x"), \
             mock.patch.object(cd, "gemini_catalog", return_value=["gemini-5-flash-high"]), \
             mock.patch.object(cd, "shutil_which", return_value="/opt/homebrew/bin/agy"):
            msgs = REAL_CHECK_VERSIONS(force=True)
        self.assertTrue(any("冇合格型號" in m for m in msgs))

    def _bad_twice_then_again(self, m="gpt-6.2-sol"):
        entries = [{"ts": 1, "model": m, "ok": False}, {"ts": 2, "model": m, "ok": False}]
        cd.note_run_health(m, False, "x", entries)
        entries.append({"ts": 3, "model": m, "ok": False})
        cd.note_run_health(m, False, "x", entries)
        entries.append({"ts": 4, "model": m, "ok": False})
        cd.note_run_health(m, False, "x", entries)
        return cd._load_health()["models"][m]

    # ── 三態：模型故障提醒 ──
    def test_model_alert_unsent_is_retried(self):
        # 確定未送出（被拒）→ 下次補；補到之後唔再發
        self.replies = iter([{"ok": False, "status": "rejected"}, dict(CONFIRMED)])
        rec = self._bad_twice_then_again()
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(rec["alerted"], "sent")

    def test_model_alert_disabled_is_unsent_and_retried(self):
        self.replies = iter([{"ok": True, "status": "disabled", "sent_parts": 0}, dict(CONFIRMED)])
        rec = self._bad_twice_then_again()
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(rec["alerted"], "sent")

    def test_model_alert_timeout_stays_pending_without_resend(self):
        # 結果不明（逾時）→ 保留 pending，唔自動重發，健康檢查列出
        self.replies = iter([{"ok": False, "status": "request_failed", "error": "timed out"}])
        rec = self._bad_twice_then_again()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(rec["alerted"], "pending")
        pend = cd._telegram().pending_notices(state_dir=Path(self.tmp.name) / "notify_once")
        self.assertEqual([p["key"] for p in pend], [rec["alert_key"]])

    def test_model_alert_sent_once(self):
        rec = self._bad_twice_then_again()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(rec["alerted"], "sent")

    def test_legacy_alerted_true_is_not_resent(self):
        m = "gpt-6.2-sol"
        cd.update_health(lambda s: s.setdefault("models", {}).__setitem__(
            m, {"status": "bad", "since": 100.0, "error": "x", "alerted": True}))
        entries = [{"ts": 1, "model": m, "ok": False}, {"ts": 2, "model": m, "ok": False}]
        cd.note_run_health(m, False, "x", entries)
        self.assertEqual(self.sent, [])
        self.assertEqual(cd._load_health()["models"][m]["alerted"], "sent")

    def test_save_keeps_other_process_models(self):
        # 模型 A 等通知期間，另一程序加咗 B：A 寫結果時唔可以蓋走 B（K221 覆核甲 2）
        m = "gpt-6.2-sol"
        T = cd._telegram()

        def send(text, **kw):
            cd.update_health(lambda s: s.setdefault("models", {}).__setitem__(
                "other-model", {"status": "bad", "since": 1.0, "alerted": "sent"}))
            self.sent.append(text)
            return dict(CONFIRMED)
        with mock.patch.object(T, "send_message", side_effect=send):
            entries = [{"ts": 1, "model": m, "ok": False}, {"ts": 2, "model": m, "ok": False}]
            cd.note_run_health(m, False, "x", entries)
        models = cd._load_health()["models"]
        self.assertEqual(set(models), {m, "other-model"})
        self.assertEqual(models[m]["alerted"], "sent")

    def test_alert_suppressed_in_tests(self):
        for p in self.patches:
            p.stop()
        try:
            self.assertFalse(cd.alert("x"))
            self.assertEqual(cd._notify("k", "x"), "unsent")
        finally:
            for p in self.patches:
                p.start()

    # ── 三態：型號目錄提醒 ──
    def _catalog_missing(self, day="2026-11-26"):
        with mock.patch.object(cd, "latest_model", side_effect=lambda f: cd.FALLBACK_MODELS[f]), \
             mock.patch.object(cd, "model_catalog", return_value=[]), \
             mock.patch.object(cd, "gemini_unavailable", return_value="agy 唔喺 PATH"), \
             mock.patch.object(cd, "gemini_catalog", return_value=[]), \
             mock.patch.object(cd, "shutil_which", return_value=None):
            return REAL_CHECK_VERSIONS(today=day, force=True)

    def test_catalog_disabled_is_not_recorded_as_sent(self):
        # 通知停用 → 唔當已發，同日再查照出（覆核甲 5）
        self.replies = iter([{"ok": True, "status": "disabled", "sent_parts": 0}, dict(CONFIRMED)])
        self.assertTrue(self._catalog_missing())
        self.assertTrue(self._catalog_missing())
        self.assertEqual(self._catalog_missing(), [])
        self.assertEqual(len(self.sent), 2)

    def test_catalog_timeout_pending_not_resent(self):
        self.replies = iter([{"ok": False, "status": "request_failed"}])
        self.assertTrue(self._catalog_missing())
        self.assertEqual(self._catalog_missing(), [])
        self.assertEqual(len(self.sent), 1)

    def test_catalog_legacy_day_counts_as_sent(self):
        cd.update_health(lambda s: s.__setitem__("catalog_alert_day", "2026-11-26"))
        self.assertEqual(self._catalog_missing(), [])
        self.assertEqual(self.sent, [])

    # ── 三態：Codex 額度提醒 ──
    def _nudge(self):
        lim = cd.Limits(cd.Window(30, 300, 1_800_000_000.0 + 86400), cd.Window(30, 10080, 1_800_000_000.0 + 86400),
                        1_800_000_000.0)
        with mock.patch.object(cd, "codex_surplus", return_value=mock.Mock(describe=lambda: "Codex 唔用就嘥")), \
             mock.patch.object(cd, "budget_state", return_value=("normal", "")):
            return REAL_NUDGE(lim, 1_800_000_000.0)

    def test_nudge_three_states(self):
        self.replies = iter([{"ok": False, "status": "rejected"},          # 未送出 → 下次補
                             {"ok": False, "status": "partial_failure"}])  # 結果不明 → pending
        self.assertFalse(self._nudge())
        self.assertFalse(self._nudge())
        self.assertFalse(self._nudge())                                    # pending：唔再發
        self.assertEqual(len(self.sent), 2)

    def test_nudge_sent_once_and_legacy_file(self):
        self.assertTrue(self._nudge())
        self.assertFalse(self._nudge())
        self.assertEqual(len(self.sent), 1)

    def test_nudge_legacy_marker_counts_as_sent(self):
        window = str(int(1_800_000_000.0 + 86400))
        (Path(self.tmp.name) / "quota_nudge.json").write_text(json.dumps({"codex": window}))
        self.assertFalse(self._nudge())
        self.assertEqual(self.sent, [])

    def test_probe_missing_cli_is_failure(self):
        rcs = iter([0, 0, 0, 0, 0, 0, 3, 0, 0])
        fake = lambda cmd, **kw: mock.Mock(returncode=0 if cmd[0] == "git" else next(rcs),
                                           stderr="⛔ 唔派：agy 唔喺 PATH。", stdout="")
        with mock.patch.object(cd.subprocess, "run", side_effect=fake), \
             mock.patch.object(cd, "check_model_versions", return_value=[]), \
             mock.patch.object(cd, "_probe_slug", side_effect=lambda a: f"m-{a[0]}"):
            self.assertEqual(cd.main(["health", "--probe"]), 1)
        state = json.loads((Path(self.tmp.name) / "model_probe" / "latest.json").read_text())
        self.assertEqual(state["results"][6]["status"], "failed")

    def test_probe_all_fail_retries_then_environment_alert(self):
        fake = lambda cmd, **kw: mock.Mock(returncode=0 if cmd[0] == "git" else 1, stderr="timeout after 300s", stdout="")
        with mock.patch.object(cd.subprocess, "run", side_effect=fake) as run, \
             mock.patch.object(cd, "check_model_versions", return_value=[]), \
             mock.patch.object(cd, "_probe_slug", side_effect=lambda a: f"m-{a[0]}"), \
             mock.patch.object(cd.time, "sleep") as sleep:
            self.assertEqual(cd.main(["health", "--probe"]), 1)
        sleep.assert_called_once_with(cd.PROBE_RETRY_WAIT)
        self.assertEqual(sum(1 for c in run.call_args_list if c[0][0][0] != "git"), 2 * len(cd.PROBES))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("同時失敗", self.sent[0])
        state = json.loads((Path(self.tmp.name) / "model_probe" / "latest.json").read_text())
        self.assertTrue(state["environment_failure"])
        self.assertFalse(cd._load_health().get("models"))  # 環境問題唔會將模型標壞

    def test_probe_all_fail_then_recover_on_retry(self):
        rcs = iter([1] * len(cd.PROBES) + [0] * len(cd.PROBES))
        fake = lambda cmd, **kw: mock.Mock(returncode=0 if cmd[0] == "git" else next(rcs), stderr="x", stdout="")
        with mock.patch.object(cd.subprocess, "run", side_effect=fake), \
             mock.patch.object(cd, "check_model_versions", return_value=[]), \
             mock.patch.object(cd, "_probe_slug", side_effect=lambda a: f"m-{a[0]}"), \
             mock.patch.object(cd.time, "sleep"):
            self.assertEqual(cd.main(["health", "--probe"]), 0)
        self.assertEqual(self.sent, [])

    def test_probe_recovery_retry_excludes_model_that_failed_again(self):
        sol, terra = "gpt-6.2-sol", "gpt-6.2-terra"
        cd.update_health(lambda s: s.update(models={
            sol: {"status": "bad", "since": 1}, terra: {"status": "bad", "since": 2}}))
        rounds = iter([
            [{"slug": sol, "model": "Sol", "status": "ok"},
             {"slug": terra, "model": "Terra", "status": "ok"}],
            [{"slug": sol, "model": "Sol", "status": "failed", "detail": "timeout"},
             {"slug": terra, "model": "Terra", "status": "ok"}],
        ])
        notices = []
        def notify(key, text, **kw):
            notices.append((key, text))
            return "unsent" if len(notices) <= 2 else "sent"
        with mock.patch.object(cd, "_probe_once", side_effect=lambda: next(rounds)), \
             mock.patch.object(cd, "check_claude_login"), \
             mock.patch.object(cd, "check_model_versions", return_value=[]), \
             mock.patch.object(cd, "nudge_codex_surplus"), \
             mock.patch.object(cd, "_notify", side_effect=notify):
            cd.main(["health", "--probe"])
            cd.main(["health", "--probe"])
        self.assertEqual(cd._load_health()["models"][sol]["status"], "bad")
        recovered = [text for _, text in notices[2:] if "已恢復" in text]
        self.assertTrue(any(terra in text for text in recovered))
        self.assertTrue(all(sol not in text for text in recovered))

    def test_legacy_grouped_recovery_does_not_report_new_failure(self):
        sol, terra = "gpt-6.2-sol", "gpt-6.2-terra"
        key = f"delegate-probe-ok:{sol}:incident1|{terra}:incident2"
        cd.update_health(lambda s: s.update(models={
            sol: {"status": "bad"},
            terra: {"status": "ok", "recovery_key": key,
                    "recovery_text": "Sol、Terra 已恢復"}}))
        with mock.patch.object(cd, "_notify") as notify:
            cd._flush_recoveries()
            notify.assert_not_called()
        self.assertEqual(cd._load_health()["models"][terra]["recovery_key"], key)

    def test_probe_marks_bad_and_recovered(self):
        def go(rc_list):
            rcs = iter(rc_list)
            fake = lambda cmd, **kw: mock.Mock(returncode=0 if cmd[0] == "git" else next(rcs), stderr="boom", stdout="")
            with mock.patch.object(cd.subprocess, "run", side_effect=fake), \
                 mock.patch.object(cd, "check_model_versions", return_value=[]), \
                 mock.patch.object(cd, "_probe_slug", side_effect=lambda a: f"m-{a[0]}"):
                return cd.main(["health", "--probe"])
        self.assertEqual(go([0, 0, 1, 0, 0, 0, 0, 0, 0]), 1)
        self.assertEqual(cd.model_is_bad("m-review_sol") is not None, True)
        self.assertEqual(go([0, 0, 0, 0, 0, 0, 0, 0, 0]), 0)
        self.assertIsNone(cd.model_is_bad("m-review_sol"))
        self.assertIn("已恢復", self.sent[-1])

    def test_running_out_of_quota_is_not_a_broken_model(self):
        m = "gemini-4-neon-xhigh"
        entries = []
        for error in ("429 quota exceeded", "Resource has been exhausted", "You've hit your usage limit."):
            entries.append({"ts": len(entries), "model": m, "ok": False, "error": error})
            cd.note_run_health(m, False, error, entries)
        self.assertIsNone(cd.model_is_bad(m))
        for expected in (False, True):      # 之後真崩潰兩次照記，中間撞額度唔打斷
            entries += [{"ts": 8, "model": m, "ok": False, "error": "crash"}]
            cd.note_run_health(m, False, "crash", entries)
            self.assertEqual(bool(cd.model_is_bad(m)), expected)
            entries += [{"ts": 9, "model": m, "ok": False, "error": "429"}]

    def test_probe_recovers_every_effort_and_never_counts_quota(self):
        """真 cmd_health＋_probe_once，淨係假子程序。"""
        catalog = [f"gemini-{t}-{e}" for t in ("helium", "4-hydrogen", "4-neon") for e in ("low", "medium", "high", "xhigh")]
        bad = ("gemini-helium-high", "gemini-4-neon-xhigh", "gemini-4-neon-high", "gemini-3-neon-high")
        cd.update_health(lambda s, new={"models": {m: {"status": "bad", "error": "crash"} for m in bad}}: (s.clear(), s.update(new)))
        probed = []
        def fake(cmd, **kw):
            if cmd[0] == "git":
                return mock.Mock(returncode=0)
            slug = cmd[cmd.index("--model") + 1] if "--model" in cmd else cmd[3]
            probed.append(slug)
            quota = slug == "gemini-helium-low"
            return mock.Mock(returncode=int(quota), stdout="", stderr="錯誤：429 quota exceeded\n" + "x" * 300 if quota else "")
        with mock.patch.object(cd.subprocess, "run", side_effect=fake), \
             mock.patch.object(cd, "check_model_versions", return_value=[]), \
             mock.patch.object(cd, "gemini_catalog", return_value=catalog), \
             mock.patch.object(cd, "model_catalog", return_value=[]):
            self.assertEqual(cd.main(["health", "--probe"]), 0)
        self.assertIn("gemini-4-neon-low", probed)
        self.assertEqual([bool(cd.model_is_bad(m)) for m in bad], [True, False, False, True])      # Helium 冇額度、舊版 Neon 冇探過
        self.assertIsNone(cd.model_is_bad("gemini-helium-low"))

    def test_skip_run_health_env(self):
        with mock.patch.dict(os.environ, {"WC_SKIP_RUN_HEALTH": "1"}):
            entries = [{"ts": 1, "model": "m", "ok": False}, {"ts": 2, "model": "m", "ok": False}]
            cd.note_run_health("m", False, "x", entries)
        self.assertEqual(self.sent, [])

    def test_probe_writes_state_and_alerts_failures(self):
        rcs = iter([0, 0, 1, 3, 0, 0, 0, 0, 0])
        fake = lambda cmd, **kw: mock.Mock(returncode=0 if cmd[0] == "git" else next(rcs), stderr="boom", stdout="")
        with mock.patch.object(cd.subprocess, "run", side_effect=fake), \
             mock.patch.object(cd, "check_model_versions", return_value=[]), \
             mock.patch.object(cd, "_probe_slug", side_effect=lambda a: f"m-{a[0]}"):
            rc = cd.main(["health", "--probe"])
        self.assertEqual(rc, 1)
        state = json.loads((Path(self.tmp.name) / "model_probe" / "latest.json").read_text())
        self.assertEqual([r["status"] for r in state["results"]], ["ok", "ok", "failed", "skipped", "ok", "ok", "ok", "ok", "ok"])
        self.assertIn("Sol", self.sent[-1])

if __name__ == "__main__":
    unittest.main()


class StaleRefreshTest(unittest.TestCase):
    """2026-12-03：額度提早重置時，舊 session 檔令 status／run 永遠 stop。"""

    def test_probes_once_when_stop_and_stale_then_cools_down(self):
        now = 1_800_000_000.0
        stale = cd.Limits(cd.Window(99, 300, now + 3600), None, now - 3600)
        fresh = cd.Limits(cd.Window(1, 300, now + 18000), None, now)
        calls = []
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"WONGCHOI_CONTROL_STATE_ROOT": tmp}), \
                mock.patch.object(cd, "latest_model", return_value="gpt-6-luna"), \
                mock.patch.object(cd, "read_limits", return_value=fresh):
            got = REAL_REFRESH(stale, "stop", now=now, runner=lambda cmd, **k: calls.append(cmd))
            self.assertIs(got, fresh)
            self.assertEqual(calls[0][:2], ["codex", "exec"])
            self.assertEqual(calls[0][calls[0].index("-m") + 1], "gpt-6-luna")
            self.assertIn("computer_use", calls[0])
            self.assertIn("read-only", calls[0])
            # 冷卻期內唔再探測
            self.assertIs(REAL_REFRESH(stale, "stop", now=now + 60, runner=lambda cmd, **k: calls.append(cmd)), stale)
            self.assertEqual(len(calls), 1)

    def test_no_probe_when_fresh_or_not_stop(self):
        now = 1_800_000_000.0
        recent = cd.Limits(cd.Window(99, 300, now + 3600), None, now - 60)
        boom = lambda *a, **k: self.fail("唔應該探測")  # noqa: E731
        self.assertIs(REAL_REFRESH(recent, "stop", now=now, runner=boom), recent)
        old = cd.Limits(cd.Window(10, 300, now + 3600), None, now - 9999)
        self.assertIs(REAL_REFRESH(old, "normal", now=now, runner=boom), old)


def test_run_agy_offline_never_starts_cli(monkeypatch):
    import socket
    def down(*_a, **_k):
        raise OSError("no such host")
    monkeypatch.setattr(socket, "create_connection", down)
    monkeypatch.setattr(cd.subprocess, "run", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("開咗 agy")))
    with __import__("pytest").raises(OSError, match="連唔到 Google"):
        cd._run_agy(["agy", "models"])


def test_run_agy_blocks_browser_open(monkeypatch):
    import io
    import socket
    monkeypatch.setattr(socket, "create_connection", lambda *_a, **_k: io.BytesIO())
    done = cd._run_agy(["/bin/sh", "-c", "command -v open; open https://example.invalid"], capture_output=True, text=True)
    assert "agy_no_browser_" in done.stdout and done.returncode == 1


def test_agy_usage_two_pools_and_cache(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import json
    monkeypatch.setattr(cd, 'control_root', lambda: tmp_path)
    raw = {'status': 'SUCCESS', 'command': {'data': {'groups': [{'buckets': [
        {'id': 'gemini-weekly', 'window': 'weekly', 'remaining_fraction': .55, 'reset_time': '2030-01-01T00:00:00Z'},
        {'id': '3p-5h', 'window': '5h', 'remaining_fraction': .4, 'reset_time': '1970-01-01T00:00:00Z'}]}]}}}
    calls = []
    def fake(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return SimpleNamespace(returncode=0, stdout=json.dumps(raw))
    result = cd.read_agy_usage(fake)
    assert round(result['gemini'].weekly.used) == 45
    assert round(result['agy3p'].five_hour.used) == 60
    assert cd.read_agy_usage(fake) and len(calls) == 1
    assert calls[0][1]['timeout'] == 60


def test_agy_claude_latest():
    assert cd.latest_agy_claude('agy_opus', ['claude-opus-5-5-high', 'claude-opus-6-1-high']) == 'claude-opus-6-1-high'


def test_automation_order_ahead_and_python(monkeypatch):
    now = 2000000
    limits = cd.Limits(None, cd.Window(45, 10080, now + 7 * 86400 * .82), now)
    monkeypatch.setattr(cd, 'read_agy_usage', lambda: {'gemini': limits})
    monkeypatch.setattr(cd, 'read_limits', lambda: None)
    monkeypatch.setattr(cd, 'read_colab_usage', lambda: None)
    assert cd.automation_order(['hydrogen', 'luna', 'python'], now=now) == ['hydrogen', 'luna', 'python']


def test_review_writer_family(monkeypatch):
    monkeypatch.setattr(cd, 'read_agy_usage', lambda: None)
    monkeypatch.setattr(cd, 'read_colab_usage', lambda: None)
    monkeypatch.setattr(cd, 'candidate_problem', lambda *a, **k: None)
    assert cd.route('review', None, 'unknown', None, writer='codex')['role'] == 'b_review'
    assert cd.route('review', None, 'unknown', None, writer='gemini')['role'] == 'review'
    assert cd.route('review', None, 'unknown', None, writer='claude')['role'] == 'review'


def test_lookup_avoids_claude_when_gemini_ahead(monkeypatch):
    now = 2_000_000_000
    week = 7 * 86400
    gem = cd.Limits(five_hour=None, weekly=cd.Window(used=45, resets_at=now + week * .82, window_minutes=7 * 1440), observed_at=now)
    codex = cd.Limits(five_hour=None, weekly=cd.Window(used=20, resets_at=now + week * .82, window_minutes=7 * 1440), observed_at=now)
    monkeypatch.setattr(cd, 'read_agy_usage', lambda: {'gemini': gem})
    monkeypatch.setattr(cd, 'read_colab_usage', lambda: None)
    monkeypatch.setattr(cd, 'candidate_problem', lambda *a, **k: None)
    result = cd.route('lookup', codex, 'normal', None, 2, now + week * .82, now=now)
    assert (result['role'], result['provider']) == ('quick', 'gemini')


def test_automation_order_claude_and_colab_tiers(monkeypatch):
    now = 2_000_000_000
    week = 7 * 86400
    gem = cd.Limits(None, cd.Window(45, 10080, now + week * .82), now)
    codex = cd.Limits(None, cd.Window(20, 10080, now + week * .82), now)
    monkeypatch.setattr(cd, 'read_agy_usage', lambda: {'gemini': gem})
    monkeypatch.setattr(cd, 'read_limits', lambda: codex)
    monkeypatch.setattr(cd, 'read_colab_usage', lambda: {'balance': 190})
    monkeypatch.setattr(cd, 'gemini_paused_until', lambda **kw: None)
    candidates = ['hydrogen', 'gemini_api', 'terra', 'luna', 'agy_sonnet', 'sonnet', 'colab', 'python']
    assert cd.automation_order(candidates, claude_used=3, claude_resets_at=now + week * .82, now=now) == [
        'hydrogen', 'gemini_api', 'terra', 'luna', 'agy_sonnet', 'sonnet', 'colab', 'python']
    assert cd.automation_order(candidates, claude_used=3, claude_resets_at=now + 86400, now=now)[0] == 'sonnet'


def test_batch_llm_policy_and_reserve(monkeypatch):
    monkeypatch.setattr(cd, 'read_agy_usage', lambda: None)
    monkeypatch.setattr(cd, 'gemini_paused_until', lambda **kw: None)
    monkeypatch.setattr(cd, 'candidate_problem', lambda role, provider, *a, **kw: 'unavailable' if provider == 'colab' and not kw['colab_available'] else None)
    monkeypatch.setattr(cd, 'read_colab_usage', lambda: {'balance': 2})
    assert cd.route('batch-llm', None, 'normal', None, colab_available=True)['provider'] == 'gemini'
    monkeypatch.setattr(cd, 'read_colab_usage', lambda: {'balance': 0.5})
    assert cd.route('batch-llm', None, 'normal', None, colab_available=True)['provider'] == 'gemini'
    assert '每日燒' not in cd.colab_surplus({'balance': 190})


def test_gemini_tight_goes_after_codex(monkeypatch):
    now = 2_000_000_000
    gem = cd.Limits(None, cd.Window(80, 10080, now + 6 * 86400), now)
    monkeypatch.setattr(cd, 'gemini_paused_until', lambda **kw: None)
    assert cd._pace_sort(['gemini', 'codex'], lambda x: x, {'gemini': gem}, None, None, now, None) == ['codex', 'gemini']


def test_agy3p_past_reset_keeps_used_until_new_usage(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(cd, 'control_root', lambda: tmp_path)
    raw = {'status': 'SUCCESS', 'command': {'data': {'groups': [{'buckets': [
        {'id': '3p-5h', 'window': '5h', 'remaining_fraction': 0.05, 'reset_time': '2020-01-01T00:00:00Z'},
        {'id': '3p-weekly', 'window': 'weekly', 'remaining_fraction': 0.02, 'reset_time': '1970-01-01T00:00:00Z'},
    ]}]}}}
    result = cd.read_agy_usage(lambda cmd, **kw: SimpleNamespace(returncode=0, stdout=json.dumps(raw)))
    lim = result['agy3p']
    now = 2_000_000_000.0
    assert round(lim.five_hour.effective_used(now)) == 95
    assert round(lim.weekly.effective_used(now)) == 98
    assert cd.budget_state(lim, now)[0] == 'stop'
    # 新嘅 /usage 讀數先會清零
    (tmp_path / 'agy_usage_cache.json').unlink()
    fresh = {'status': 'SUCCESS', 'command': {'data': {'groups': [{'buckets': [
        {'id': '3p-5h', 'window': '5h', 'remaining_fraction': 1.0, 'reset_time': '2033-05-18T05:00:00Z'},
        {'id': '3p-weekly', 'window': 'weekly', 'remaining_fraction': 1.0, 'reset_time': '2033-05-21T00:00:00Z'},
    ]}]}}}
    fresh_lim = cd.read_agy_usage(lambda cmd, **kw: SimpleNamespace(returncode=0, stdout=json.dumps(fresh)))['agy3p']
    assert fresh_lim.five_hour.effective_used(now) == 0.0
    assert cd.budget_state(fresh_lim, now)[0] == 'normal'


def test_agy3p_excluded_from_big_tasks_and_never_surplus(monkeypatch):
    now = 2_000_000_000.0
    for table in (cd.ROUTES, cd.GEMINI_ORCH_ROUTES):
        for task in ('big-read', 'batch-llm'):
            assert all(prov != 'agy' for _, prov in table[task][1])
    monkeypatch.setattr(cd, 'read_agy_usage', lambda: None)
    monkeypatch.setattr(cd, 'read_colab_usage', lambda: None)
    monkeypatch.setattr(cd, 'gemini_paused_until', lambda **kw: None)
    monkeypatch.setattr(cd, 'candidate_problem', lambda role, provider, *a, **kw: 'off' if provider in ('gemini', 'codex', 'colab') else None)
    assert cd.route('big-read', None, 'stop', 'off')['provider'] != 'agy'
    assert cd.route('batch-llm', None, 'stop', 'off')['provider'] != 'agy'
    assert cd.pool_surplus('agy3p', 10.0, now + 86400, 7 * 86400, now) is None
    agy_lim = cd.Limits(None, cd.Window(10.0, 10080, now + 86400, auto_reset=False), now)
    assert cd._pace_sort(['gemini', 'codex', 'agy3p'], lambda x: x, {'agy3p': agy_lim}, None, None, now, None) == ['gemini', 'codex', 'agy3p']


def test_automation_order_logs_exception_to_stderr(monkeypatch, capsys):
    def boom():
        raise RuntimeError('agy boom')
    monkeypatch.setattr(cd, 'read_agy_usage', boom)
    assert cd.automation_order(['hydrogen', 'luna']) == ['hydrogen', 'luna']
    assert 'agy boom' in capsys.readouterr().err


class ArchiveAccessTest(unittest.TestCase):
    """Kelvin 2026-12-08：外置碟數據資料夾唯讀、scratch 可寫；私人資料夾唔開。"""

    def test_unmounted_archive_adds_nothing(self):
        with mock.patch.object(cd, "ARCHIVE_ROOT", Path("/nonexistent/WongChoi-Archive")):
            self.assertEqual(cd.archive_read_dirs(), [])
            self.assertIsNone(cd.archive_write_dir())
            cmd = cd.build_command("grunt", Path(tempfile.mkdtemp()), Path("/tmp/out.md"), model="m")
            self.assertNotIn("WongChoi-Archive", " ".join(cmd))

    def test_only_allowlisted_dirs_are_exposed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "WongChoi-Archive"
            for name in ("hkjc-history", "scratch", "gdrive-export-20261121", "backups"):
                (root / name).mkdir(parents=True)
            with mock.patch.object(cd, "ARCHIVE_ROOT", root):
                names = {p.name for p in cd.archive_read_dirs()}
                self.assertEqual(names, {"hkjc-history", "scratch"})
                cmd = cd.build_command("grunt", Path(tmp), Path(tmp) / "out.md", model="m")
                self.assertIn(str(root / "scratch"), cmd)
                self.assertNotIn(str(root / "backups"), cmd)
                ro = cd.build_command("review", Path(tmp), Path(tmp) / "out.md", model="m", read_only=True)
                self.assertNotIn(str(root / "scratch"), ro)


def test_agy_reference_staging(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    exclude = tmp_path / "exclude"
    monkeypatch.setattr(cd, "_git_out", lambda *args: str(exclude))
    good = tmp_path / "reference.txt"
    good.write_text("reference", encoding="utf-8")
    large = tmp_path / "large.txt"
    large.write_bytes(b"x" * (200 * 1024 + 1))
    secret = tmp_path / "credentials.json"
    secret.write_text("secret")
    link = tmp_path / "linked.txt"
    link.symlink_to(good)
    missing = tmp_path / "missing.txt"
    task = " ".join(map(str, (good, large, secret, link, missing)))
    result = cd.stage_agy_refs(task, worktree)
    refs = list((worktree / ".agy_refs").iterdir())
    assert len(refs) == 1
    assert refs[0].read_text() == "reference"
    assert refs[0].stat().st_mode & 0o222 == 0
    assert f"{good} → .agy_refs/{refs[0].name}" in result
    assert "/.agy_refs/" in exclude.read_text().splitlines()
    assert cd.stage_agy_refs(task, worktree) == result


def test_agy_sensitive_and_tilde_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    monkeypatch.setattr(cd, "_git_out", lambda *args: str(tmp_path / "exclude"))
    (tmp_path / "reference.txt").write_text("ok")
    assert "~/reference.txt → .agy_refs/" in cd.stage_agy_refs("~/reference.txt", worktree)
    for name in (".wongchoi_data_root", ".env.local", "api_key.txt", "holdout.csv"):
        path = tmp_path / name
        path.write_text("private")
        assert not cd._agy_safe_ref(path)
    directory = tmp_path / "linked_dir"
    directory.symlink_to(tmp_path, target_is_directory=True)
    assert not cd._agy_safe_ref(directory / ".env.local")


def test_codex_command_does_not_stage_agy_references(tmp_path, monkeypatch):
    monkeypatch.setattr(cd, "stage_agy_refs", lambda *args: (_ for _ in ()).throw(AssertionError()))
    cd.build_command("grunt", tmp_path, tmp_path / "out", model="terra")
    assert not (tmp_path / ".agy_refs").exists()


def test_no_agy_refs_flag_keeps_untrusted_paths_out_of_the_worktree(tmp_path, monkeypatch):
    brief = tmp_path / "brief.md"
    brief.write_text("log: /Users/someone/data.txt", encoding="utf-8")
    seen = {}
    monkeypatch.setattr(cd, "cmd_run", lambda args: seen.update(flag=args.no_agy_refs) or 0)
    assert cd.main(["run", "work", "--prompt-file", str(brief), "--no-agy-refs"]) == 0
    assert seen["flag"] is True
    import inspect
    assert 'not getattr(args, "no_agy_refs", False)' in inspect.getsource(cd.cmd_run_gemini)


def test_failure_summary_and_timeout_alert(tmp_path):
    brief = tmp_path / 'brief'
    brief.write_text('任務')
    out = tmp_path / 'out'
    def fail(args):
        args._timed_out = True
        print('timeout after 10s', file=sys.stderr)
        return 1
    with mock.patch.object(cd, '_cmd_run', side_effect=fail), \
         mock.patch.object(cd, 'changed_files', return_value=['a.py', 'b.py']), \
         mock.patch.object(cd, 'alert') as alert:
        assert cd.main(['run', 'grunt', '--cd', str(tmp_path), '--prompt-file', str(brief), '--out', str(out)]) == cd.EXIT_TIMEOUT
    result = out.read_text()
    assert all(x in result for x in ('## ❌ 派工失敗', 'timeout', '用時', 'a.py', 'b.py', '建議重派命令'))
    alert.assert_called_once()
    assert 'worktree 有半成品 2 個檔' in alert.call_args.args[0]


def test_failure_exception_and_nonzero_summary(tmp_path):
    out = tmp_path / 'out'
    for effect, reason in [(RuntimeError('broken'), 'broken'), (3, '退出碼 3')]:
        with mock.patch.object(cd, '_cmd_run', side_effect=effect if isinstance(effect, Exception) else None, return_value=effect), \
             mock.patch.object(cd, 'changed_files', return_value=[]), mock.patch.object(cd, 'alert') as alert:
            assert cd.main(['run', 'grunt', '--out', str(out)]) != 0
            assert reason in out.read_text()
            alert.assert_not_called()


def test_default_timeout_for_write_xhigh_and_explicit_override():
    seen = []
    with mock.patch.object(cd, '_cmd_run', side_effect=lambda a: seen.append(a.timeout) or 0):
        for options in (['grunt', '--effort', 'xhigh'], ['grunt', '--effort', 'max'],
                        ['grunt', '--effort', 'high'], ['deep', '--effort', 'xhigh'],
                        ['grunt', '--effort', 'xhigh', '--timeout', '42']):
            assert cd.main(['run'] + options) == 0
    assert seen == [3600, 3600, 1800, 1800, 42]


def test_release_gate_count_deduplicated():
    responses = [mock.Mock(returncode=0, stdout='10\n11\n'), mock.Mock(returncode=0, stdout='11\n')]
    with mock.patch.object(cd.subprocess, 'run', side_effect=responses):
        assert '2 個' in cd.warn_release_gates()
    responses = [mock.Mock(returncode=0, stdout='10\n'), mock.Mock(returncode=0, stdout='10\n')]
    with mock.patch.object(cd.subprocess, 'run', side_effect=responses):
        assert cd.warn_release_gates() is None


def test_codex_timeout_records_gate_and_writes_summary(tmp_path):
    brief = tmp_path / 'brief'
    brief.write_text('任務')
    out = tmp_path / 'out'
    ledger = []
    def run(cmd, **kwargs):
        assert cd.WRITE_TEST_RULES.strip() in kwargs['input']
        raise cd.subprocess.TimeoutExpired(cmd, kwargs['timeout'])
    with mock.patch.object(cd, 'check_model_versions'), mock.patch.object(cd, 'read_limits', return_value=None), \
         mock.patch.object(cd, 'write_target_problem', return_value=None), \
         mock.patch.object(cd, 'latest_model', return_value='model'), \
         mock.patch.object(cd, 'warn_release_gates', return_value='2 gates'), \
         mock.patch.object(cd, 'changed_files', return_value=['partial.py']), \
         mock.patch.object(cd, 'append_ledger', side_effect=lambda entry: ledger.append(entry) or tmp_path), \
         mock.patch.object(cd, 'note_run_health'), mock.patch.object(cd, 'alert') as alert, \
         mock.patch.object(cd.subprocess, 'run', side_effect=run):
        assert cd.main(['run', 'grunt', '--provider', 'codex', '--cd', str(tmp_path),
                        '--prompt-file', str(brief), '--out', str(out), '--timeout', '10']) == cd.EXIT_TIMEOUT
    assert ledger[0]['release_gate_warning'] == '2 gates'
    assert 'timeout after 10s' in out.read_text()
    alert.assert_called_once()


def test_helium_gate_and_tiers():
    models = ["gemini-helium-high", "gemini-helium-low", "gemini-4-hydrogen-high", "gemini-4-neon-high", "gemini-flash-high", "gemini-4-lite-high"]
    assert cd.eligible_gemini(models) == models[:4]
    assert cd.latest_gemini("high", models, tier="helium") == "gemini-helium-high"
    assert cd.latest_gemini("high", models, tier="neon") == "gemini-4-neon-high"
    assert cd.latest_gemini("high", models[2:], tier="helium") == "gemini-4-hydrogen-high"

def test_helium_429_scoped_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(cd, "gemini_catalog", lambda: ["gemini-helium-high", "gemini-4-hydrogen-high"])
    monkeypatch.setattr(cd, "model_is_bad", lambda m: None)
    cd.gemini_quota_file().write_text(json.dumps({"exhausted_until": time.time() + 60, "tier": "helium"}))
    assert cd.gemini_paused_until() is None
    assert cd.gemini_paused_until(tier="helium")
    assert cd.role_gemini_model("work", "high") == "gemini-4-hydrogen-high"
    assert cd.role_gemini_model("b_review", "high") == "gemini-4-neon-high"

def test_helium_route_order():
    for task in ("edit", "feature", "heavy"):
        chain = cd.ROUTES[task][1]
        assert chain[0][1] == "gemini"
        assert chain[1] == (("chore", "codex") if task == "edit" else ("grunt", "codex"))
    assert cd.GEMINI_ROLE_TIER["b_review"] == "neon"
    assert cd.GEMINI_ROLE_TIER["work"] == "helium"


def test_independent_gemini_cooldowns(tmp_path):
    base = tmp_path / 'gemini_quota.json'
    (tmp_path / 'gemini_quota_helium.json').write_text(json.dumps({'tier': 'helium', 'exhausted_until': 200}))
    (tmp_path / 'gemini_quota_hydrogen.json').write_text(json.dumps({'tier': 'hydrogen', 'exhausted_until': 300}))
    assert cd.gemini_paused_until(now=100, path=base, tier='helium') == 200
    assert cd.gemini_paused_until(now=100, path=base, tier='hydrogen') == 300
    assert cd.gemini_paused_until(now=100, path=base) == 200
    base.write_text(json.dumps({'exhausted_until': 400}))
    assert cd.gemini_paused_until(now=100, path=base, tier='hydrogen') == 400


def test_retry_helium_then_hydrogen_and_codex(tmp_path, monkeypatch):
    brief = tmp_path / 'brief'
    brief.write_text('task')
    attempts = []
    def run_gemini(args):
        attempts.append(args.model or 'helium')
        args._gemini_task = 'task'
        args._quota_tier = 'helium' if len(attempts) == 1 else 'hydrogen'
        return 1
    monkeypatch.setattr(cd, 'cmd_run_gemini', run_gemini)
    monkeypatch.setattr(cd, 'gemini_unavailable', lambda: None)
    monkeypatch.setattr(cd, 'gemini_catalog', lambda: ['gemini-4-hydrogen-low'])
    monkeypatch.setattr(cd, 'latest_gemini', lambda effort, slugs=None, tier=None: 'gemini-4-hydrogen-low')
    monkeypatch.setattr(cd, 'check_model_versions', lambda: None)
    monkeypatch.setattr(cd, 'read_limits', lambda: None)
    monkeypatch.setattr(cd, 'budget_state', lambda *a: ('stop', 'test'))
    monkeypatch.setattr(cd, 'refresh_if_stale', lambda before, state: before)
    assert cd.main(['run', 'quick', '--prompt-file', str(brief)]) == 3
    assert attempts == ['helium', 'gemini-4-hydrogen-low']


def test_probe_429_does_not_retry_or_fallback(tmp_path, monkeypatch):
    brief = tmp_path / 'brief'
    brief.write_text('task')
    attempts = []
    def run_gemini(args):
        attempts.append(args.model)
        args._quota_tier = 'helium'
        return 1
    monkeypatch.setenv('WC_MODEL_PROBE', '1')
    monkeypatch.setattr(cd, 'cmd_run_gemini', run_gemini)
    monkeypatch.setattr(cd, 'gemini_unavailable', lambda: None)
    monkeypatch.setattr(cd, 'check_model_versions', lambda: None)
    assert cd.main(['run', 'quick', '--provider', 'gemini', '--model', 'gemini-helium-low', '--prompt-file', str(brief)]) == 1
    assert attempts == ['gemini-helium-low']


def test_helium_429_without_hydrogen_goes_to_codex(tmp_path, monkeypatch):
    brief = tmp_path / 'brief'
    brief.write_text('task')
    attempts = []
    def run_gemini(args):
        attempts.append(args.model)
        args._quota_tier = 'helium'
        return 1
    monkeypatch.setattr(cd, 'cmd_run_gemini', run_gemini)
    monkeypatch.setattr(cd, 'gemini_unavailable', lambda: None)
    monkeypatch.setattr(cd, 'gemini_catalog', lambda: ['gemini-helium-low', 'gemini-4-neon-low'])
    monkeypatch.setattr(cd, 'check_model_versions', lambda: None)
    monkeypatch.setattr(cd, 'read_limits', lambda: None)
    monkeypatch.setattr(cd, 'budget_state', lambda *a: ('stop', 'test'))
    monkeypatch.setattr(cd, 'refresh_if_stale', lambda before, state: before)
    assert cd.main(['run', 'quick', '--prompt-file', str(brief)]) == 3
    assert attempts == [None]
    assert cd.latest_gemini('low', ['gemini-helium-low'], tier='hydrogen') == 'gemini-4-hydrogen-low'


@pytest.mark.parametrize('role, tiers', [('work', ['helium', 'hydrogen']), ('b_review', ['neon'])])
@pytest.mark.parametrize('down', [True, False])
def test_no_fallback_never_switches_company(tmp_path, monkeypatch, role, tiers, down):
    """自動維修要知真正邊個家族寫過：Gemini 開工前唔得、或者跑到一半 429，都唔准轉 Codex，退出碼一律 3。"""
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path / 'state'))
    brief = tmp_path / 'brief'
    brief.write_text('task')
    models, real_run = [], subprocess.run
    def run(cmd, **kwargs):      # 真 cmd_run_gemini，淨係假 agy 答 429
        if cmd[0] != 'agy':
            return real_run(cmd, **kwargs)
        models.append(cmd[cmd.index('--model') + 1].split('-')[-2])
        return subprocess.CompletedProcess(cmd, 1, '{"status": "ERROR", "error": "429 quota exceeded"}', '')
    monkeypatch.setattr(cd.subprocess, 'run', run)
    monkeypatch.setattr(cd, 'gemini_catalog', lambda: ['gemini-helium-high', 'gemini-4-hydrogen-high', 'gemini-4-neon-high'])
    monkeypatch.setattr(cd, 'write_target_problem', lambda cwd: None)
    monkeypatch.setattr(cd, 'gemini_unavailable', lambda: '429' if down else None)
    monkeypatch.setattr(cd, 'check_model_versions', lambda: None)
    monkeypatch.setattr(cd, 'read_limits', lambda: (_ for _ in ()).throw(AssertionError('went to Codex')))
    assert cd.main(['run', role, '--provider', 'gemini', '--no-fallback', '--cd', str(tmp_path), '--prompt-file', str(brief),
                    '--out', str(tmp_path / 'out')]) == 3
    assert models == ([] if down else tiers)


def _run_with_agy(tmp_path, monkeypatch, role, agy, *flags):
    """真 cmd_run_gemini，淨係假 agy。回 (退出碼, 試過邊啲模型)。"""
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path / 'state'))
    brief = tmp_path / 'brief'
    brief.write_text('task')
    models, real_run = [], subprocess.run
    def run(cmd, **kwargs):
        if cmd[0] != 'agy':
            return real_run(cmd, **kwargs)
        models.append(cmd[cmd.index('--model') + 1])
        return subprocess.CompletedProcess(cmd, *agy(), '')
    monkeypatch.setattr(cd.subprocess, 'run', run)
    monkeypatch.setattr(cd, 'gemini_catalog', lambda: ['gemini-helium-high', 'gemini-4-hydrogen-high', 'gemini-4-neon-high'])
    monkeypatch.setattr(cd, 'write_target_problem', lambda cwd: None)
    monkeypatch.setattr(cd, 'gemini_unavailable', lambda: None)
    monkeypatch.setattr(cd, 'check_model_versions', lambda: None)
    monkeypatch.setattr(cd, 'read_limits', lambda: (_ for _ in ()).throw(AssertionError('went to Codex')))
    rc = cd.main(['run', role, '--provider', 'gemini', '--cd', str(tmp_path), '--prompt-file', str(brief),
                  '--out', str(tmp_path / 'out'), '--timeout', '100', *flags])
    return rc, models


@pytest.mark.parametrize('reply', [(1, '{"status": "ERROR", "error": "429 quota exceeded"}'), (0, '{"status": "SUCCESS", "response": ""}')])
def test_gemini_timeout_uses_a_steady_clock_and_never_starts_another_model(tmp_path, monkeypatch, reply):
    """時鐘中途調慢一個鐘都要認到逾時；逾時夾 429、或者扮成功但冇答覆，都唔准換人。"""
    offset = {'wall': 0, 'steady': 0}
    wall, steady = time.time, time.monotonic
    monkeypatch.setattr(cd.time, 'time', lambda: wall() + offset['wall'])
    monkeypatch.setattr(cd.time, 'monotonic', lambda: steady() + offset['steady'])
    def agy():
        offset.update(wall=-3600, steady=101)
        return reply
    assert _run_with_agy(tmp_path, monkeypatch, 'work', agy) == (cd.EXIT_TIMEOUT, ['gemini-helium-high'])


def test_quota_midway_is_exit_3_even_for_a_role_without_a_fallback(tmp_path, monkeypatch):
    quota = lambda: (1, '{"status": "ERROR", "error": "429 quota exceeded"}')      # noqa: E731
    assert _run_with_agy(tmp_path, monkeypatch, 'third', quota, '--no-fallback') == (3, ['gemini-helium-high', 'gemini-4-hydrogen-high'])


def test_agy_claude_daily_probe_recovers_bad_models(tmp_path, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, 'check_claude_login', lambda: 'ok')
    monkeypatch.setattr(cd, 'check_model_versions', lambda **kw: [])
    monkeypatch.setattr(cd, 'latest_agy_claude', lambda role: {'agy_opus': 'claude-opus-6-1-high', 'agy_sonnet': 'claude-sonnet-6-1-medium'}[role])
    monkeypatch.setattr(cd, 'alert', lambda *a: True)
    monkeypatch.setattr(cd.subprocess, 'run', lambda *a, **kw: mock.Mock(returncode=0, stdout='', stderr=''))
    slugs = [cd.latest_agy_claude(role) for role in ('agy_opus', 'agy_sonnet')]
    cd.update_health(lambda s, new={'models': {slug: {'status': 'bad', 'error': 'crash'} for slug in slugs}}: (s.clear(), s.update(new)))
    assert cd.main(['health', '--probe']) == 0
    results = json.loads((tmp_path / 'model_probe' / 'latest.json').read_text())['results']
    assert all(any(r['slug'] == slug and r['status'] == 'ok' for r in results) for slug in slugs)
    assert all(cd.model_is_bad(slug) is None for slug in slugs)


def test_neon_quota_write_failure_still_returns_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(cd, 'gemini_quota_file', lambda pool='gemini': tmp_path / 'not-a-directory' / 'quota.json')
    (tmp_path / 'not-a-directory').write_text('blocks directory creation')
    quota = lambda: (1, '{"status": "ERROR", "error": "429 quota exceeded"}')
    assert _run_with_agy(tmp_path, monkeypatch, 'b_review', quota, '--no-fallback') == (3, ['gemini-4-neon-high'])


def test_route_tells_a_broken_model_from_missing_quota(tmp_path, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, 'gemini_catalog', lambda: [])
    monkeypatch.setattr(cd, 'model_catalog', lambda: [])
    cd.update_health(lambda s, new={'models': {cd.latest_model('astra'): {'status': 'bad', 'error': 'crash'}}}: (s.clear(), s.update(new)))
    assert cd.route('review', None, 'normal', '429')['unhealthy'] == [['review', 'codex']]
    assert cd.route('review', None, 'stop', '429')['unhealthy'] == []


def test_route_lists_everyone_usable_and_skips_a_paused_neon(monkeypatch):
    monkeypatch.setattr(cd, 'read_agy_usage', lambda: None)
    monkeypatch.setattr(cd, 'read_colab_usage', lambda *a: None)
    monkeypatch.setattr(cd, 'agy_unavailable', lambda pool='gemini': 'off')
    monkeypatch.setattr(cd, 'gemini_catalog', lambda: [])
    monkeypatch.setattr(cd, 'model_catalog', lambda: [])
    monkeypatch.setattr(cd, 'model_is_bad', lambda model: None)
    monkeypatch.setattr(cd, 'over_budget', lambda *a: None)
    monkeypatch.setattr(cd, 'gemini_paused_until', lambda *a, tier=None, **k: None)
    found = cd.route('review', None, 'normal', None)
    assert found['available'] == [['review', 'codex'], ['review_sol', 'codex'], ['b_review', 'gemini'], ['opus', 'claude']]
    assert (found['role'], found['skipped']) == ('review', [])
    monkeypatch.setattr(cd, 'gemini_paused_until', lambda *a, tier=None, **k: 9e9 if tier == 'neon' else None)
    assert ['b_review', 'gemini'] not in cd.route('review', None, 'normal', None)['available']

@pytest.mark.parametrize('role', ['b_review', 'agy_opus', 'agy_sonnet'])
def test_probe_long_quota_returns_explicit_skip(tmp_path, monkeypatch, role):
    monkeypatch.setenv('WC_MODEL_PROBE', '1')
    if role in cd.AGY_ROLES:
        monkeypatch.setattr(cd, 'agy_unavailable', lambda *a: None)
    quota = lambda: (1, json.dumps({'status': 'ERROR', 'error': '429 quota exceeded ' + 'x' * 400}))
    if role in cd.AGY_ROLES:
        monkeypatch.setattr(cd, 'gemini_unavailable', lambda: None)
        # Helper specifies Gemini provider; exercise agy directly with its actual provider.
        orig = cd.main
        monkeypatch.setattr(cd, 'main', lambda args: orig([('agy' if x == 'gemini' and i and args[i-1] == '--provider' else x) for i, x in enumerate(args)]))
    assert _run_with_agy(tmp_path, monkeypatch, role, quota)[0] == 3


def test_probe_pins_agy_model(monkeypatch):
    monkeypatch.setattr(cd, 'PROBES', [('Opus', ['agy_opus'])])
    monkeypatch.setattr(cd, 'latest_agy_claude', lambda role: 'claude-opus-6-1-high')
    commands = []
    def run(cmd, **kwargs):
        commands.append(cmd)
        return mock.Mock(returncode=0, stdout='', stderr='')
    monkeypatch.setattr(cd.subprocess, 'run', run)
    result = cd._probe_once()
    cmd = commands[-1]
    assert cmd[cmd.index('--model') + 1] == result[0]['slug'] == 'claude-opus-6-1-high'


def test_no_fallback_does_not_replace_writer_after_edit(tmp_path, monkeypatch):
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    def quota():
        (tmp_path / 'partial.py').write_text('partial')
        return 1, json.dumps({'status': 'ERROR', 'error': '429 quota exceeded'})
    rc, models = _run_with_agy(tmp_path, monkeypatch, 'work', quota, '--no-fallback')
    assert rc == 3 and models == ['gemini-helium-high']


def test_probe_long_quota_at_timeout_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setenv('WC_MODEL_PROBE', '1')
    steady = time.monotonic
    offset = {'value': 0}
    monkeypatch.setattr(cd.time, 'monotonic', lambda: steady() + offset['value'])
    def quota():
        offset['value'] = 101
        return 1, json.dumps({'status': 'ERROR', 'error': '429 quota exceeded ' + 'x' * 400})
    assert _run_with_agy(tmp_path, monkeypatch, 'b_review', quota)[0] == 3


def test_codex_long_quota_does_not_count_as_crash(tmp_path, monkeypatch):
    brief = tmp_path / 'brief'
    brief.write_text('任務')
    health, ledger = [], []
    monkeypatch.setattr(cd, 'check_model_versions', lambda: None)
    monkeypatch.setattr(cd, 'read_limits', lambda: None)
    monkeypatch.setattr(cd, 'warn_release_gates', lambda: None)
    monkeypatch.setattr(cd, 'append_ledger', lambda entry: ledger.append(entry) or True)
    monkeypatch.setattr(cd, 'note_run_health', lambda *args, **kwargs: health.append((args, kwargs)))
    monkeypatch.setattr(cd.subprocess, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, '', "You've hit your usage limit. " + 'x' * 400))
    assert cd.main(['run', 'review', '--provider', 'codex', '--cd', str(tmp_path), '--prompt-file', str(brief)]) != 0
    args, kwargs = health[-1]
    assert cd.quota_failure(args[2]) or kwargs.get('fault') is True
    assert ledger[-1]['caller_fault'] is True


def test_k221_uncertain_model_notice_does_not_resend(tmp_path, monkeypatch):
    """真 alert 路徑：逾時（結果不明）連續兩次呼叫只傳輸一次，狀態停喺 pending。"""
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    T = cd._telegram()
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    monkeypatch.setattr(T, 'telegram_credentials', lambda: ('tok', 'chat'))
    monkeypatch.setattr(T, 'telegram_targets', lambda audience='primary': ['chat'])
    monkeypatch.setattr(T, '_record_notice', lambda *a: None)
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    calls = []

    def timeout(*a, **k):
        calls.append(1)
        raise TimeoutError('timed out')
    monkeypatch.setattr(T, '_open_post', timeout)
    entries = [{'model': 'm', 'ok': False}, {'model': 'm', 'ok': False}]
    cd.note_run_health('m', False, 'x', entries)
    cd.note_run_health('m', False, 'x', entries)
    assert len(calls) == 1
    assert cd._load_health()['models']['m']['alerted'] == 'pending'


def test_health_read_error_does_not_overwrite_other_models(tmp_path, monkeypatch):
    path = tmp_path / 'model_health.json'
    path.write_text('{"models": {"other": {"status": "bad"}}}')
    monkeypatch.setattr(cd, 'health_file', lambda: path)
    original = Path.read_text
    def fail_read(self, *args, **kwargs):
        if self == path:
            raise PermissionError('blocked')
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', fail_read)
    cd.update_health(lambda state: state.update({'test': True}))
    assert original(path) == '{"models": {"other": {"status": "bad"}}}'


def test_version_changes_during_pending_have_distinct_notices(tmp_path, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    current = dict(cd.FALLBACK_MODELS)
    monkeypatch.setattr(cd, 'latest_model', lambda fam: current[fam])
    monkeypatch.setattr(cd, 'model_catalog', lambda: [{'slug': 'x'}])
    monkeypatch.setattr(cd, 'gemini_unavailable', lambda: 'missing')
    monkeypatch.setattr(cd, 'gemini_catalog', lambda: [])
    monkeypatch.setattr(cd, 'shutil_which', lambda _: None)
    sent = []
    def send(text, **kwargs):
        sent.append(text)
        return {'status': 'request_failed'} if len(sent) == 1 else dict(CONFIRMED)
    monkeypatch.setattr(cd._telegram(), 'send_message', send)
    REAL_CHECK_VERSIONS(force=True)
    old = current['sol']
    current['sol'] = 'gpt-6.3-sol'
    REAL_CHECK_VERSIONS(force=True)
    pending = cd._telegram().pending_notices(state_dir=tmp_path / 'notify_once')
    cd._telegram().resolve_notice(pending[0]['key'], 'sent', state_dir=tmp_path / 'notify_once')
    current['sol'] = old
    REAL_CHECK_VERSIONS(force=True)
    current['sol'] = 'gpt-6.3-sol'
    REAL_CHECK_VERSIONS(force=True)
    assert len(sent) == 3


def test_probe_second_incident_same_day_not_suppressed(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    monkeypatch.setattr(cd, '_probe_once', lambda: [{'model': 'A', 'slug': 'a', 'status': result[0], 'detail': 'failure'}])
    monkeypatch.setattr(cd._telegram(), 'send_message', lambda text, **kw: sent.append(text) or dict(CONFIRMED))
    result, sent = ['failed'], []
    for value in ['failed', 'ok', 'failed', 'ok']:
        result[0] = value
        cd.cmd_health(SimpleNamespace(probe=True))
    assert len(sent) == 4


def test_version_notification_cleanup_write_failure_does_not_resend(tmp_path, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    current = dict(cd.FALLBACK_MODELS)
    monkeypatch.setattr(cd, 'latest_model', lambda fam: current[fam])
    monkeypatch.setattr(cd, 'model_catalog', lambda: [{'slug': 'x'}])
    monkeypatch.setattr(cd, 'gemini_unavailable', lambda: 'missing')
    monkeypatch.setattr(cd, 'gemini_catalog', lambda: [])
    monkeypatch.setattr(cd, 'shutil_which', lambda _: None)
    sent = []
    monkeypatch.setattr(cd._telegram(), 'send_message', lambda text, **kw: sent.append(text) or dict(CONFIRMED))
    REAL_CHECK_VERSIONS(force=True)
    current['sol'] = 'gpt-6.3-sol'
    real_update = cd.update_health
    count = [0]
    def update(mutate):
        count[0] += 1
        if count[0] == 3:
            return cd._load_health()
        return real_update(mutate)
    monkeypatch.setattr(cd, 'update_health', update)
    REAL_CHECK_VERSIONS(force=True)
    monkeypatch.setattr(cd, 'update_health', real_update)
    REAL_CHECK_VERSIONS(force=True)
    assert len(sent) == 1


def _version_env(tmp_path, monkeypatch, current):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    monkeypatch.setattr(cd, 'latest_model', lambda fam: current[fam])
    monkeypatch.setattr(cd, 'model_catalog', lambda: [{'slug': 'x'}])
    monkeypatch.setattr(cd, 'gemini_unavailable', lambda: 'missing')
    monkeypatch.setattr(cd, 'gemini_catalog', lambda: [])
    monkeypatch.setattr(cd, 'shutil_which', lambda _: None)


def test_stale_version_notice_never_reports_superseded_model(tmp_path, monkeypatch):
    """覆核甲 2：6.3→6.2 逾時 pending；之後返 6.3；人手改 unsent；再查都唔可以報「已轉用 6.2」。"""
    current = dict(cd.FALLBACK_MODELS, astra='gpt-6.3-astra')   # 健康帳真實型號；後備係 6.2
    _version_env(tmp_path, monkeypatch, current)
    sent = []
    def send(text, **kw):
        sent.append(text)
        return {'ok': False, 'status': 'request_failed'} if len(sent) == 1 else dict(CONFIRMED)
    monkeypatch.setattr(cd._telegram(), 'send_message', send)
    T, notices_dir = cd._telegram(), tmp_path / 'notify_once'
    REAL_CHECK_VERSIONS(force=True)                     # 只記低 6.3
    current['astra'] = 'gpt-6.2-astra'
    REAL_CHECK_VERSIONS(force=True)                     # 1：6.3 → 6.2，逾時
    stale_key = T.pending_notices(state_dir=notices_dir)[0]['key']
    current['astra'] = 'gpt-6.3-astra'
    REAL_CHECK_VERSIONS(force=True)                     # 2：6.2 → 6.3，正常
    T.resolve_notice(stale_key, 'unsent', state_dir=notices_dir)   # 3：人手確認第一條冇收到
    REAL_CHECK_VERSIONS(force=True)                     # 4：仍然 6.3
    assert cd._load_health()['latest']['astra'] == 'gpt-6.3-astra'
    assert 'gpt-6.3-astra（已自動轉用）' in sent[-1]
    assert not any('→ gpt-6.2-astra' in text for text in sent[1:])
    assert cd._load_health().get('version_notices') == {}


def test_unsent_version_notice_retries_with_current_model(tmp_path, monkeypatch):
    """確定未送出嘅舊通知補發：按目前型號報，唔係原文。"""
    current = dict(cd.FALLBACK_MODELS)
    _version_env(tmp_path, monkeypatch, current)
    replies = [{'ok': False, 'status': 'rejected'}]
    sent = []
    monkeypatch.setattr(cd._telegram(), 'send_message',
                        lambda text, **kw: sent.append(text) or (replies.pop(0) if replies else dict(CONFIRMED)))
    REAL_CHECK_VERSIONS(force=True)
    current['sol'] = 'gpt-6.3-sol'
    REAL_CHECK_VERSIONS(force=True)                     # 被拒 → unsent
    REAL_CHECK_VERSIONS(force=True)                     # 補發
    REAL_CHECK_VERSIONS(force=True)                     # 已 sent，唔再發
    assert len(sent) == 2 and 'gpt-6.2-sol → gpt-6.3-sol' in sent[-1]


def test_legacy_alerted_survives_disabled_migration(tmp_path, monkeypatch):
    """覆核甲 3：舊 alerted=True，遷移嗰次通知停用 → 唔可以蓋成 unsent；之後正常執行都唔重發。"""
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    m = 'gpt-6.2-sol'
    cd.update_health(lambda s: s.setdefault('models', {}).__setitem__(
        m, {'status': 'bad', 'since': 100.0, 'error': 'x', 'alerted': True}))
    entries = [{'model': m, 'ok': False}, {'model': m, 'ok': False}]
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: True)
    cd.note_run_health(m, False, 'x', entries)
    assert cd._load_health()['models'][m]['alerted'] is True
    sent = []
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    monkeypatch.setattr(cd._telegram(), 'send_message', lambda text, **kw: sent.append(text) or dict(CONFIRMED))
    cd.note_run_health(m, False, 'x', entries)
    assert sent == [] and cd._load_health()['models'][m]['alerted'] == 'sent'


def test_probe_and_delegate_alternating_each_incident_notified(tmp_path, monkeypatch):
    """覆核甲 4：探測壞 → 一般委派恢復 → 再探測壞 → 再委派恢復，同日四次都要真傳輸。"""
    from types import SimpleNamespace
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    slug = 'gpt-6.2-sol'
    monkeypatch.setattr(cd, '_probe_once', lambda: [{'model': 'Sol', 'slug': slug, 'status': 'failed', 'detail': 'boom'}])
    sent = []
    monkeypatch.setattr(cd._telegram(), 'send_message', lambda text, **kw: sent.append(text) or dict(CONFIRMED))
    for step in range(2):
        cd.cmd_health(SimpleNamespace(probe=True))
        assert len(sent) == 2 * step + 1 and '唔正常' in sent[-1]
        assert cd._load_health()['models'][slug]['alerted'] == 'sent'
        cd.note_run_health(slug, True, None, [])
        assert len(sent) == 2 * step + 2 and '已恢復' in sent[-1]
    cd.cmd_health(SimpleNamespace(probe=True))          # 第三次壞
    cd.cmd_health(SimpleNamespace(probe=True))          # 同一次故障同日重跑：唔重發
    assert len(sent) == 5


def test_version_save_failure_does_not_send_stale_notice(tmp_path, monkeypatch):
    current = dict(cd.FALLBACK_MODELS, astra='gpt-6.3-astra')
    _version_env(tmp_path, monkeypatch, current)
    sent = []
    monkeypatch.setattr(cd._telegram(), 'send_message', lambda text, **kw: sent.append(text) or {'ok': False, 'status': 'rejected'})
    REAL_CHECK_VERSIONS(force=True)
    current['astra'] = 'gpt-6.2-astra'
    REAL_CHECK_VERSIONS(force=True)
    sent.clear()
    current['astra'] = 'gpt-6.3-astra'
    original = cd.update_health
    def fail_versions(mutate):
        if mutate.__name__ == 'record_versions':
            return cd._load_health()
        return original(mutate)
    monkeypatch.setattr(cd, 'update_health', fail_versions)
    REAL_CHECK_VERSIONS(force=True)
    assert sent == []


def test_delegate_incidents_within_second_have_unique_keys(tmp_path, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    monkeypatch.setattr(cd.time, 'time', lambda: 1000.125)
    sent = []
    monkeypatch.setattr(cd._telegram(), 'send_message', lambda text, **kw: sent.append(text) or dict(CONFIRMED))
    model = 'gpt-6.2-sol'
    entries = [{'model': model, 'ok': False}, {'model': model, 'ok': False}]
    for _ in range(2):
        cd.note_run_health(model, False, 'failure', entries)
        cd.note_run_health(model, True, None, [])
    assert len(sent) == 4


def test_probe_failed_batch_does_not_share_individual_keys(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    monkeypatch.setattr(cd, '_probe_once', lambda: [
        {'model': 'Astra', 'slug': 'astra', 'status': 'failed', 'detail': 'bad'},
        {'model': 'Sol', 'slug': 'sol', 'status': 'failed', 'detail': 'bad'},
        {'model': 'Luna', 'slug': 'luna', 'status': 'ok', 'detail': ''}])
    sent = []
    def send(text, **kw):
        sent.append(text)
        return {'ok': False, 'status': 'rejected'} if len(sent) <= 2 else dict(CONFIRMED)
    monkeypatch.setattr(cd._telegram(), 'send_message', send)
    cd.cmd_health(SimpleNamespace(probe=True))
    entries = [{'model': 'astra', 'ok': False}, {'model': 'astra', 'ok': False}]
    cd.note_run_health('astra', False, 'bad', entries)
    entries = [{'model': 'sol', 'ok': False}, {'model': 'sol', 'ok': False}]
    cd.note_run_health('sol', False, 'bad', entries)
    assert cd._load_health()['models']['sol']['alerted'] == 'sent'
    assert any('sol' in text.lower() for text in sent[2:])


def test_probe_reports_missing_slug_once_per_day(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from datetime import date, timedelta
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    day = [date.today().isoformat()]
    real_strftime = cd.time.strftime
    monkeypatch.setattr(cd.time, 'strftime', lambda fmt, *args: day[0] if fmt == '%Y-%m-%d' else real_strftime(fmt, *args))
    monkeypatch.setattr(cd, '_probe_once', lambda: [
        {'model': 'Sol', 'slug': 'gpt-6.2-sol', 'status': 'failed', 'detail': 'missing'},
        {'model': 'Mystery', 'slug': None, 'status': 'failed', 'detail': 'unknown'},
        {'model': 'Astra', 'slug': 'astra', 'status': 'ok', 'detail': ''}])
    sent = []
    monkeypatch.setattr(cd._telegram(), 'send_message', lambda text, **kw: sent.append(text) or dict(CONFIRMED))
    cd.cmd_health(SimpleNamespace(probe=True))
    cd.cmd_health(SimpleNamespace(probe=True))
    assert len(sent) == 2
    day[0] = (date.fromisoformat(day[0]) + timedelta(days=1)).isoformat()
    cd.cmd_health(SimpleNamespace(probe=True))
    assert len(sent) == 4
    assert 'Sol' in sent[-2] and 'Mystery' in sent[-1]


def test_daily_probe_pending_is_not_resent_next_day(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from datetime import date, timedelta
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    day = [date.today().isoformat()]
    real_strftime = cd.time.strftime
    monkeypatch.setattr(cd.time, 'strftime', lambda fmt, *args: day[0] if fmt == '%Y-%m-%d' else real_strftime(fmt, *args))
    monkeypatch.setattr(cd, '_probe_once', lambda: [
        {'model': 'Sol', 'slug': 'sol', 'status': 'failed', 'detail': 'bad'},
        {'model': 'Astra', 'slug': 'astra', 'status': 'ok', 'detail': ''}])
    sent = []
    monkeypatch.setattr(cd._telegram(), 'send_message', lambda text, **kw: sent.append(text) or {'ok': False, 'status': 'request_failed'})
    cd.cmd_health(SimpleNamespace(probe=True))
    day[0] = (date.fromisoformat(day[0]) + timedelta(days=1)).isoformat()
    cd.cmd_health(SimpleNamespace(probe=True))
    assert len(sent) == 1


def test_probe_interrupted_after_send_reuses_identity(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(cd, '_alerts_disabled', lambda: False)
    monkeypatch.setattr(cd, '_probe_once', lambda: [{'model': 'A', 'slug': 'a', 'status': 'failed', 'detail': 'failure'}])
    sent = []
    monkeypatch.setattr(cd._telegram(), 'send_message', lambda text, **kw: sent.append(text) or dict(CONFIRMED))
    original = cd._record_alert
    monkeypatch.setattr(cd, '_record_alert', lambda *a: (_ for _ in ()).throw(RuntimeError('interrupted')))
    with pytest.raises(RuntimeError, match='interrupted'):
        cd.cmd_health(SimpleNamespace(probe=True))
    monkeypatch.setattr(cd, '_record_alert', original)
    cd.cmd_health(SimpleNamespace(probe=True))
    assert len(sent) == 1


def test_recovery_flush_rechecks_each_notice_after_concurrent_failure(tmp_path, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    def recovered(model):
        return {'status': 'ok', 'recovery_key': f'delegate-model-ok:{model}:incident',
                'recovery_text': f'{model} recovered'}
    cd.update_health(lambda s: s.update(models={'sol': recovered('sol'), 'terra': recovered('terra')}))
    sent = []
    def notify(key, text, **kwargs):
        sent.append(text)
        if text == 'sol recovered':
            cd.update_health(lambda s: s['models'].__setitem__('terra', {'status': 'bad', 'alert_key': 'new'}))
        return 'sent'
    monkeypatch.setattr(cd, '_notify', notify)
    cd._flush_recoveries()
    assert sent == ['sol recovered']
    assert cd._load_health()['models']['terra']['status'] == 'bad'
