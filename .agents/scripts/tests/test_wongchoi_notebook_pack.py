"""wongchoi_notebook_pack：domain 分組、字數上限分卷、manifest SHA256 增量檢查。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wongchoi_notebook_pack as npk  # noqa: E402


class NotebookPackTest(unittest.TestCase):
    def test_packs_splits_and_tracks_manifest_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            ctrl = root / "ctrl"
            out = root / "bundle"
            (repo / "docs" / "experiments").mkdir(parents=True)
            (repo / "Wong Choi 模型說明").mkdir(parents=True)
            (ctrl / "learning" / "deep_research").mkdir(parents=True)

            (repo / "AGENTS.md").write_text("# AGENTS\nRule 1\n", encoding="utf-8")
            (repo / "docs" / "model-evaluation-contract.md").write_text("# Contract\n", encoding="utf-8")
            (repo / "Wong Choi 模型說明" / "AU.md").write_text("# AU Model\n", encoding="utf-8")
            (repo / "docs" / "experiments" / "INDEX.md").write_text("| EXP |\n", encoding="utf-8")
            (repo / "docs" / "experiments" / "EXP-20261201-01-au-a.md").write_text("AU test A " * 20, encoding="utf-8")
            (repo / "docs" / "experiments" / "EXP-20261201-02-au-b.md").write_text("AU test B " * 20, encoding="utf-8")
            (repo / "docs" / "experiments" / "EXP-20261201-03-nba-c.md").write_text("NBA SGM test", encoding="utf-8")
            (ctrl / "learning" / "hypotheses.jsonl").write_text(
                json.dumps({"id": "H-1", "domain": "au", "state": "watching", "born": "2026-12-01",
                            "title": "Test", "cohort": ["tag:x"], "direction": "model_under"}) + "\n",
                encoding="utf-8",
            )
            (ctrl / "learning" / "deep_research" / "2026-12-04-au.md").write_text("# DR Report\n", encoding="utf-8")

            m1 = npk.pack_notebook_bundles(repo_root=repo, control_root=ctrl, out_dir=out, max_chars=260)
            self.assertGreater(len(m1["changes"]["new"]), 4)
            # AU experiments exceeding 260 chars split cleanly into _part1 / _part2
            self.assertTrue((out / "10_experiments_au_part1.md").is_file())
            self.assertTrue((out / "10_experiments_au_part2.md").is_file())
            self.assertTrue((out / "10_experiments_nba.md").is_file())

            # Second run with no changes -> all unchanged
            m2 = npk.pack_notebook_bundles(repo_root=repo, control_root=ctrl, out_dir=out, max_chars=260)
            self.assertEqual(m2["changes"]["new"], [])
            self.assertEqual(m2["changes"]["changed"], [])
            self.assertEqual(len(m2["changes"]["unchanged"]), m2["bundle_count"])

            # Edit NBA doc -> only 10_experiments_nba.md marked changed
            (repo / "docs" / "experiments" / "EXP-20261201-03-nba-c.md").write_text("NBA SGM updated", encoding="utf-8")
            m3 = npk.pack_notebook_bundles(repo_root=repo, control_root=ctrl, out_dir=out, max_chars=260)
            self.assertEqual(m3["changes"]["changed"], ["10_experiments_nba.md"])


if __name__ == "__main__":
    unittest.main()
