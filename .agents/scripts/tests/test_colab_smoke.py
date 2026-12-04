"""Offline unit tests for wongchoi-colab wrapper and colab_smoke."""

import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SCRIPTS_DIR.parents[1]
WRAPPER = REPO_ROOT / "wongchoi-colab"

sys.path.insert(0, str(SCRIPTS_DIR))
import colab_smoke  # noqa: E402


class WrapperCliTest(unittest.TestCase):
    """Test ./wongchoi-colab argument validation and forwarding."""

    def _run_wrapper(self, *args, env_override=None):
        env = os.environ.copy()
        if env_override:
            env.update(env_override)
        return subprocess.run(
            [str(WRAPPER), *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def _make_stub_colab(self, tmpdir):
        bin_dir = Path(tmpdir) / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        stub = bin_dir / "colab"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import json, sys\n"
            "print(json.dumps(sys.argv[1:]))\n"
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
        return bin_dir

    def test_help_prints_subcommands(self):
        proc = self._run_wrapper("--help")
        self.assertEqual(proc.returncode, 0)
        for cmd in ("login", "smoke", "qwen-smoke"):
            self.assertIn(cmd, proc.stdout)

    def test_invalid_invocations_exit_2(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bin_dir = self._make_stub_colab(tmpdir)
            env = {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}
            for bad_args in (
                ("login", "extra"),
                ("smoke", "extra"),
                ("qwen-smoke", "A100"),
            ):
                proc = self._run_wrapper(*bad_args, env_override=env)
                self.assertEqual(proc.returncode, 2, msg=f"args={bad_args}")

    def test_forwarding_passthrough_and_qwen_smoke_l4(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bin_dir = self._make_stub_colab(tmpdir)
            env = {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}

            proc = self._run_wrapper("upload", "-s", "wc-study", "my file.json", "/content/my file.json", env_override=env)
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(
                json.loads(proc.stdout),
                ["upload", "-s", "wc-study", "my file.json", "/content/my file.json"],
            )

            proc_l4 = self._run_wrapper("qwen-smoke", "L4", env_override=env)
            self.assertEqual(proc_l4.returncode, 0)
            self.assertEqual(
                json.loads(proc_l4.stdout),
                ["run", "--gpu", "L4", "--timeout", "480", str(SCRIPTS_DIR / "colab_smoke.py"), "L4"],
            )


class ColabSmokeTest(unittest.TestCase):
    """Test colab_smoke CPU and GPU logic offline."""

    def test_cpu_main_outputs_expected_json(self):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["colab_smoke.py"]), redirect_stdout(out):
            colab_smoke.main()
        payload = json.loads(out.getvalue().strip())
        self.assertIn("status", payload)
        self.assertEqual(payload["races"], 4)
        self.assertEqual(payload["missing_sectionals"], 2)

    def test_load_and_generate_happy_path(self):
        def fake_api(endpoint, payload=None, timeout=10):
            if endpoint == "generate":
                return {"done": True}
            if endpoint == "ps":
                return {"models": [{"name": "qwen3:8b", "size": 5_000_000_000, "size_vram": 5_000_000_000}]}
            if endpoint == "chat":
                return {
                    "message": {
                        "content": json.dumps({
                            "races": 4,
                            "missing_sectionals": 2,
                            "summary": "今次共 4 場賽事，當中 2 場缺分段時間。",
                        }, ensure_ascii=False)
                    }
                }
            raise AssertionError(f"Unexpected endpoint: {endpoint}")

        out = io.StringIO()
        with mock.patch.object(colab_smoke, "ollama_api", side_effect=fake_api), redirect_stdout(out):
            colab_smoke.load_and_generate("qwen3:8b")

        lines = [line for line in out.getvalue().splitlines() if line.strip()]
        result = json.loads(lines[-1])
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["model"], "qwen3:8b")
        self.assertEqual(result["result"]["races"], 4)
        self.assertEqual(result["result"]["missing_sectionals"], 2)
        self.assertTrue(result["result"]["summary"])

    def test_load_and_generate_partial_offload_raises(self):
        def fake_api(endpoint, payload=None, timeout=10):
            if endpoint == "generate":
                return {"done": True}
            if endpoint == "ps":
                return {"models": [{"name": "qwen3:8b", "size": 5_000_000_000, "size_vram": 4_000_000_000}]}
            raise AssertionError(f"Unexpected endpoint: {endpoint}")

        with mock.patch.object(colab_smoke, "ollama_api", side_effect=fake_api), redirect_stdout(io.StringIO()):
            with self.assertRaises(RuntimeError):
                colab_smoke.load_and_generate("qwen3:8b")

    def test_load_and_generate_invalid_values_raise(self):
        bad_contents = [
            json.dumps({"races": 99, "missing_sectionals": 2, "summary": "ok"}),
            json.dumps({"races": 4, "missing_sectionals": 2, "summary": "   "}),
        ]
        for content in bad_contents:
            def fake_api(endpoint, payload=None, timeout=10, reply=content):
                if endpoint == "generate":
                    return {"done": True}
                if endpoint == "ps":
                    return {"models": [{"name": "qwen3:8b", "size": 1000, "size_vram": 1000}]}
                if endpoint == "chat":
                    return {"message": {"content": reply}}
                raise AssertionError(f"Unexpected endpoint: {endpoint}")

            with mock.patch.object(colab_smoke, "ollama_api", side_effect=fake_api), redirect_stdout(io.StringIO()):
                with self.assertRaises(ValueError):
                    colab_smoke.load_and_generate("qwen3:8b")


if __name__ == "__main__":
    unittest.main()
