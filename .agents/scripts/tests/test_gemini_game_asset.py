"""gemini_game_asset：Flow/Canvas 提示、dry-run、pytest 防線、PNG 解碼、共用預算上限。"""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

GAME_SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "horserace_game_developers" / "scripts"
sys.path.insert(0, str(GAME_SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import colab_llm as cl  # noqa: E402
import gemini_game_asset as gga  # noqa: E402


class GeminiGameAssetTest(unittest.TestCase):
    def test_flow_and_canvas_prompts(self):
        fp = gga.build_flow_prompt("concept", "Happy Valley neon")
        self.assertIn("Happy Valley neon", fp)
        self.assertIn("#00FFFF", fp)
        cp = gga.build_canvas_prompt("dashboard", "tabular odds")
        self.assertIn("tabular-nums", cp)
        self.assertIn("tabular odds", cp)

    def test_dry_run_and_pytest_guard(self):
        dest, msg = gga.generate_image("horse", "/tmp/x.png", dry_run=True)
        self.assertEqual(dest, Path("/tmp/x.png"))
        self.assertIn("DRY-RUN", msg)
        with self.assertRaises(RuntimeError):
            gga.generate_image("horse", "/tmp/x.png")

    def test_generate_image_decodes_png_and_enforces_budget(self):
        png_stub = b"\x89PNG\r\n\x1a\ntest"
        b64 = base64.b64encode(png_stub).decode("ascii")

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({
                    "candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": b64}}]}}],
                    "usageMetadata": {"promptTokenCount": 200, "candidatesTokenCount": 1000},
                }).encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict("os.environ", {"WONGCHOI_GEMINI_API_KEY": "test-key"}):
            out = Path(tmp) / "assets" / "horse.png"
            usage_file = Path(tmp) / "usage.jsonl"
            dest, err = gga.generate_image("pixel horse", out, usage_path=usage_file, opener=lambda *a, **k: FakeResp())
            self.assertEqual(err, "")
            self.assertEqual(dest, out)
            self.assertEqual(out.read_bytes(), png_stub)
            self.assertEqual(cl.gemini_api_spend_summary(path=usage_file)["month_calls"], 1)

            # 預算設 0.05 AUD → 低過當前開支，應該拒發
            with mock.patch.dict("os.environ", {"WONGCHOI_GEMINI_API_BUDGET_AUD": "0.02"}):
                dest2, err2 = gga.generate_image(
                    "pixel horse 2",
                    out,
                    usage_path=usage_file,
                    opener=lambda *a, **k: self.fail("超出上限唔應該 call API"),
                )
                self.assertIsNone(dest2)
                self.assertIn("Google Flow", err2)


if __name__ == "__main__":
    unittest.main()
