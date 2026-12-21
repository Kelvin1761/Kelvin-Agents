"""AU 19:00 預熱場次（`.prewarm_only`）唔准經 dashboard 任何入口上板（Astra 2026-12-21 第九輪）。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

DASHBOARD_DIR = Path(__file__).resolve().parents[1]
if str(DASHBOARD_DIR) not in sys.path:
    sys.path.insert(0, str(DASHBOARD_DIR))

import generate_static  # noqa: E402
from backend.services import meeting_detector  # noqa: E402


class PrewarmNotPublishedTests(unittest.TestCase):
    def _folders(self, root: Path):
        ok = root / "2026-12-22 Randwick Race 1-1"
        warm = root / "2026-12-22 Flemington Race 1-1"
        for d in (ok, warm):
            d.mkdir()
            (d / "Race_1_Auto_Analysis.md").write_text("# r1\n", encoding="utf-8")
        (warm / ".prewarm_only").write_text("Prewarm 19:00 analysis only\n", encoding="utf-8")
        return ok, warm

    def test_full_scan_skips_prewarm(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._folders(Path(tmp))
            venues = {m.venue for m in meeting_detector.discover_meetings(tmp)}
        self.assertTrue(any("Randwick" in v for v in venues))
        self.assertFalse(any("Flemington" in v for v in venues))

    def test_incremental_merge_skips_prewarm(self):
        with tempfile.TemporaryDirectory() as tmp:
            _ok, warm = self._folders(Path(tmp))
            data = {"meetings": [], "races": {}, "consensus": {}}
            with patch.object(generate_static, "_meeting_from_directory",
                              side_effect=AssertionError("must not parse prewarm")):
                self.assertIs(generate_static._merge_incremental_meeting(data, warm), data)
            self.assertEqual(data["meetings"], [])


if __name__ == "__main__":
    unittest.main()
