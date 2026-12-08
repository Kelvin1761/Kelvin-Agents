"""wongchoi_deep_research：gap_report 提示生成、pytest 防線、Interactions API 輪詢、預算硬上限。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import colab_llm as cl  # noqa: E402
import wongchoi_deep_research as dr  # noqa: E402


class DeepResearchTest(unittest.TestCase):
    def test_load_gap_context_and_prompt_builder(self):
        with tempfile.TemporaryDirectory() as tmp:
            gp = Path(tmp) / "gap_report.json"
            gp.write_text(json.dumps({
                "date": "2026-12-02",
                "domains": {
                    "tennis": {
                        "gaps": [{"field": "serve_pct", "issue": "fill_rate=0.0"}],
                        "old_rejects": [{"id": "EXP-1", "text": "rejected idea"}],
                    },
                },
                "watching_hypotheses": [{"domain": "tennis", "title": "Surface fallback check"}],
            }, ensure_ascii=False), encoding="utf-8")
            ctx = dr.load_gap_context("tennis", gap_path=gp)
            self.assertTrue(ctx["found"])
            self.assertEqual(ctx["gaps"], ["[tennis] serve_pct (fill_rate=0.0)"])
            prompt = dr.build_research_prompt("tennis", gap_ctx=ctx)
            self.assertIn("FREE DATA SOURCES ONLY", prompt)
            self.assertIn("ZERO POST-EVENT LEAKAGE", prompt)
            self.assertIn("serve_pct", prompt)
            self.assertIn("Surface fallback check", prompt)

    def test_pytest_guard_blocks_live_api(self):
        with self.assertRaises(RuntimeError):
            dr.run_deep_research_api("test")

    def test_interactions_post_and_poll_with_usage_recording(self):
        calls = []

        class FakeResp:
            def __init__(self, payload: dict):
                self._payload = payload

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(self._payload).encode("utf-8")

        def fake_open(req, timeout=60):
            calls.append((req.get_method(), req.full_url, req.get_header("X-goog-api-key")))
            if req.get_method() == "POST":
                return FakeResp({"id": "int-123", "status": "processing"})
            if len(calls) == 2:
                return FakeResp({"id": "int-123", "status": "processing"})
            return FakeResp({
                "id": "int-123",
                "status": "completed",
                "outputs": [{"text": "## Free Sources\n- Official ATP schedule"}],
            })

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict("os.environ", {"WONGCHOI_GEMINI_API_KEY": "key-abc"}):
            usage_file = Path(tmp) / "usage.jsonl"
            report, err = dr.run_deep_research_api(
                "Find free tennis stats",
                usage_path=usage_file,
                opener=fake_open,
                sleeper=lambda _: None,
            )
            self.assertEqual(err, "")
            self.assertIn("Official ATP schedule", report)
            self.assertEqual([c[0] for c in calls], ["POST", "GET", "GET"])
            self.assertEqual(calls[0][2], "key-abc")
            self.assertEqual(cl.gemini_api_spend_summary(path=usage_file)["month_calls"], 1)

    def test_budget_cap_blocks_and_http_error_redacts_key(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict("os.environ", {
                 "WONGCHOI_GEMINI_API_KEY": "secret-deep-key",
                 "WONGCHOI_GEMINI_API_BUDGET_AUD": "0.5",
             }):
            usage_file = Path(tmp) / "usage.jsonl"
            report, err = dr.run_deep_research_api(
                "hi",
                usage_path=usage_file,
                opener=lambda *a, **k: self.fail("預算不足唔應該送 request"),
            )
            self.assertEqual(report, "")
            self.assertIn("--prompt-only", err)

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict("os.environ", {"WONGCHOI_GEMINI_API_KEY": "secret-deep-key"}):
            usage_file = Path(tmp) / "usage.jsonl"

            def boom(req, timeout=60):
                raise urllib.error.HTTPError(
                    req.full_url, 403, "Forbidden", {},
                    io.BytesIO(json.dumps({"error": {"message": "bad secret-deep-key"}}).encode("utf-8")),
                )

            report, err = dr.run_deep_research_api("hi", usage_path=usage_file, opener=boom)
            self.assertEqual(report, "")
            self.assertIn("HTTP 403", err)
            self.assertNotIn("secret-deep-key", err)


if __name__ == "__main__":
    unittest.main()
