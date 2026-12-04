"""colab_llm：pytest 防線、CU 餘額閘、delimiter 抽回覆、colab run --gpu 指令、Gemini API 休眠機制。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import colab_llm as cl  # noqa: E402


class ColabLlmTest(unittest.TestCase):
    def test_pytest_guard_blocks_live_colab_run(self):
        with self.assertRaises(RuntimeError):
            cl.run_colab_llm("hi")

    def test_colab_available_checks_cu_reserve_and_disable_flag(self):
        with mock.patch.dict("os.environ", {"WC_DISABLE_COLAB_LLM": "1"}):
            ok, why = cl.colab_available(usage={"balance": 200.0})
            self.assertFalse(ok)
            self.assertIn("停用", why)
        with mock.patch.object(cl.shutil, "which", return_value="/usr/local/bin/colab"):
            ok, why = cl.colab_available(usage={"balance": 3.0})
            self.assertFalse(ok)
            self.assertIn("< 最低保留", why)
            ok2, _ = cl.colab_available(usage={"balance": 25.0})
            self.assertTrue(ok2)

    def test_extract_delimited_reply(self):
        raw = (
            "downloading weights...\n"
            f"{cl.START_MARKER}\n"
            '{"narrative": "今日穩定。"}\n'
            f"{cl.END_MARKER}\n"
            "closing VM"
        )
        self.assertEqual(cl.extract_delimited_reply(raw), '{"narrative": "今日穩定。"}')
        self.assertEqual(cl.extract_delimited_reply("no markers"), "")

    def test_run_colab_llm_builds_gpu_cmd_and_parses_output(self):
        seen = {}

        def fake_runner(cmd, **kw):
            seen["cmd"] = cmd
            seen["script"] = Path(cmd[-1]).read_text(encoding="utf-8")
            return mock.Mock(
                returncode=0,
                stdout=f"noise\n{cl.START_MARKER}\nOK回覆\n{cl.END_MARKER}\n",
                stderr="",
            )

        reply, err = cl.run_colab_llm("analyse", files={"a.json": '{"x":1}'}, tier="fast", runner=fake_runner)
        self.assertEqual(err, "")
        self.assertEqual(reply, "OK回覆")
        self.assertEqual(seen["cmd"][:4], ["colab", "run", "--gpu", "T4"])
        self.assertIn("Qwen/Qwen2.5-7B-Instruct-GGUF", seen["script"])

    def test_gemini_api_skips_cleanly_without_key_and_parses_response(self):
        import tempfile
        with mock.patch.dict("os.environ", {}, clear=False):
            text, err = cl.run_gemini_api("hi", env_path=Path("/nonexistent/gemini_api.env"))
            self.assertEqual(text, "")
            self.assertIn("跳過", err)

        seen = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({
                    "candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}],
                    "usageMetadata": {"promptTokenCount": 50000, "candidatesTokenCount": 10000},
                }).encode("utf-8")

        def fake_open(req, timeout=180):
            seen["url"] = req.full_url
            return FakeResp()

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict("os.environ", {"WONGCHOI_GEMINI_API_KEY": "test-key"}):
            usage_file = Path(tmp) / "usage.jsonl"
            text, err = cl.run_gemini_api("hi", opener=fake_open, usage_path=usage_file)
            self.assertEqual(err, "")
            self.assertEqual(text, '{"ok": true}')
            self.assertIn(f"/models/{cl.DEFAULT_GEMINI_API_MODEL}:generateContent", seen["url"])
            summary = cl.gemini_api_spend_summary(path=usage_file)
            self.assertEqual(summary["month_calls"], 1)
            self.assertEqual(summary["day_calls"], 1)
            self.assertAlmostEqual(summary["month_aud"], 0.4, places=3)

    def test_gemini_api_hard_caps_and_redacts_key_on_http_error(self):
        import io
        import tempfile
        import urllib.error

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict("os.environ", {
                 "WONGCHOI_GEMINI_API_KEY": "secret-xyz",
                 "WONGCHOI_GEMINI_API_BUDGET_AUD": "1.0",
                 "WONGCHOI_GEMINI_API_MAX_DAILY_CALLS": "2",
             }):
            usage_file = Path(tmp) / "usage.jsonl"
            cl._record_gemini_api_usage("gemini-4-hydrogen",
                                        {"promptTokenCount": 250000, "candidatesTokenCount": 0},
                                        path=usage_file)
            called = []
            text, err = cl.run_gemini_api("hi", opener=lambda *a, **k: called.append(1), usage_path=usage_file)
            self.assertEqual(text, "")
            self.assertIn("本機硬上限", err)
            self.assertEqual(called, [])

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict("os.environ", {"WONGCHOI_GEMINI_API_KEY": "secret-xyz"}):
            usage_file = Path(tmp) / "usage.jsonl"

            def boom(req, timeout=180):
                raise urllib.error.HTTPError(
                    req.full_url, 402, "Payment Required", {},
                    io.BytesIO(json.dumps({"error": {"message": "Prepayment depleted secret-xyz"}}).encode("utf-8")),
                )

            text, err = cl.run_gemini_api("hi", opener=boom, usage_path=usage_file)
            self.assertEqual(text, "")
            self.assertIn("HTTP 402", err)
            self.assertNotIn("secret-xyz", err)


if __name__ == "__main__":
    unittest.main()
