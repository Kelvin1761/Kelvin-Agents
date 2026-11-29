"""配對重播翻轉報告單元測試。全部用合成數據，唔讀真實資料。"""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SCRIPTS = ROOT / ".agents" / "skills" / "shared_racing" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import paired_flip_report as PFR  # noqa: E402


def _race_entry(date: str, meeting: str, race: int, picks: list[int], finish: dict[int, int]) -> dict:
    return {
        "date": date,
        "meeting": meeting,
        "race": race,
        "ranks": {h: i for i, h in enumerate(picks, 1)},
        "finish": dict(finish),
    }


def _write_au_meeting(
    meeting_dir: Path,
    races: dict[int, list[dict]],
    results: dict[int, list[dict]],
    *,
    snapshot_name: str | None = None,
    snapshot_created_at: str | None = None,
    snapshot_races: dict[int, list[dict]] | None = None,
) -> None:
    meeting_dir.mkdir(parents=True, exist_ok=True)
    results_payload = {
        "events": {str(rno): {"race_number": rno} for rno in results},
        "results": {str(rno): rows for rno, rows in results.items()},
    }
    (meeting_dir / "Race_Results_Synthetic.json").write_text(
        json.dumps(results_payload, ensure_ascii=False),
        encoding="utf-8",
    )

    def _write_csvs(target_dir: Path, race_map: dict[int, list[dict]]) -> None:
        fields = ["race_number", "horse_number", "horse_name", "rank", "ability_score"]
        for rno, rows in race_map.items():
            with (target_dir / f"Race_{rno}_Auto_Scoring.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for row in rows:
                    writer.writerow(
                        {
                            "race_number": rno,
                            "horse_number": row["horse_number"],
                            "horse_name": row.get("horse_name", f"Horse{row['horse_number']}"),
                            "rank": "" if row.get("rank") is None else row["rank"],
                            "ability_score": row["ability_score"],
                        }
                    )

    _write_csvs(meeting_dir, races)
    if snapshot_name and snapshot_created_at and snapshot_races is not None:
        snap_dir = meeting_dir / "_prediction_snapshots" / snapshot_name
        snap_dir.mkdir(parents=True, exist_ok=True)
        (snap_dir / "manifest.json").write_text(
            json.dumps({"created_at": snapshot_created_at}),
            encoding="utf-8",
        )
        _write_csvs(snap_dir, snapshot_races)


class FlipMetricsTests(unittest.TestCase):
    def test_all_four_flip_buckets_for_both_metrics(self) -> None:
        # 設計 4 場賽事，分別覆蓋：
        # R1: 首選贏 both_right（#1 贏）；三匹上名全入頭四 both_right（頭三 1,2,3 全入頭四）
        # R2: 首選贏 wrong_to_right（base #2 贏、cand 升到 #1 贏）；頭四全包 wrong_to_right（#3 原本排第 5 升入頭四）
        # R3: 首選贏 right_to_wrong（base #1 贏、cand 跌去 #2）；頭四全包 right_to_wrong（#3 跌出頭四）
        # R4: 首選贏 both_wrong（頭馬 #6 兩邊都唔係 #1）；頭四全包 both_wrong（#6 兩邊都冇入頭四）
        fin = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6}
        fin_r4 = {6: 1, 2: 2, 3: 3, 1: 4, 4: 5, 5: 6}

        base = {
            ("2026-11-20_ST", 1): _race_entry("2026-11-20", "2026-11-20_ST", 1, [1, 2, 3, 4, 5, 6], fin),
            ("2026-11-20_ST", 2): _race_entry("2026-11-20", "2026-11-20_ST", 2, [2, 1, 4, 5, 3, 6], fin),
            ("2026-11-20_ST", 3): _race_entry("2026-11-20", "2026-11-20_ST", 3, [1, 2, 3, 4, 5, 6], fin),
            ("2026-11-20_ST", 4): _race_entry("2026-11-20", "2026-11-20_ST", 4, [2, 3, 4, 5, 1, 6], fin_r4),
        }
        cand = {
            ("2026-11-20_ST", 1): _race_entry("2026-11-20", "2026-11-20_ST", 1, [1, 2, 3, 4, 5, 6], fin),
            ("2026-11-20_ST", 2): _race_entry("2026-11-20", "2026-11-20_ST", 2, [1, 2, 3, 4, 5, 6], fin),
            ("2026-11-20_ST", 3): _race_entry("2026-11-20", "2026-11-20_ST", 3, [2, 1, 5, 4, 3, 6], fin),
            ("2026-11-20_ST", 4): _race_entry("2026-11-20", "2026-11-20_ST", 4, [3, 2, 4, 1, 5, 6], fin_r4),
        }

        rep = PFR.compare(base, cand)
        for key in ("first_pick_wins", "top3_all_in_top4"):
            m = rep["metrics"][key]
            self.assertEqual(m["evaluable_races"], 4)
            self.assertEqual(
                m["counts"],
                {"wrong_to_right": 1, "right_to_wrong": 1, "both_right": 1, "both_wrong": 1},
            )
            self.assertEqual(m["base_hits"], 2)
            self.assertEqual(m["cand_hits"], 2)
            self.assertEqual(m["net_delta"], 0)
            dirs = {f["race"]: f["direction"] for f in m["flipped_races"]}
            self.assertEqual(dirs, {2: "wrong_to_right", 3: "right_to_wrong"})

        self.assertEqual(rep["identical_topk"]["identical_count"], 1)
        self.assertEqual(rep["identical_topk"]["changed_count"], 3)


class TieAndAdapterTests(unittest.TestCase):
    def test_hkjc_jsonl_derives_ranks_and_breaks_ties_stably_by_horse_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "hkjc.jsonl"
            lines = [
                # per-race format without rank; horse 5 and 2 tie at 70.0 -> horse 2 must rank ahead of horse 5
                json.dumps(
                    {
                        "date": "2026-11-22",
                        "meeting": "2026-11-22_ShaTin",
                        "race": 1,
                        "horses": [
                            {"n": 5, "raw": 70.0, "pos": 2},
                            {"n": 2, "raw": 70.0, "pos": 1},
                            {"n": 9, "raw": 75.0, "pos": 3},
                            {"n": 4, "raw": 60.0, "pos": 4},
                        ],
                    }
                ),
                # error row must be skipped
                json.dumps({"meeting": "2026-11-22_ShaTin", "race": 2, "error": "boom"}),
                # per-horse format with string horse_id and ties at 80.0 -> "H1" < "H3"
                json.dumps({"date": "2026-11-22", "meeting": "2026-11-22_ShaTin", "race": 3, "horse_id": "H3", "raw": 80.0, "pos": 2}),
                json.dumps({"date": "2026-11-22", "meeting": "2026-11-22_ShaTin", "race": 3, "horse_id": "H1", "raw": 80.0, "pos": 1}),
                json.dumps({"date": "2026-11-22", "meeting": "2026-11-22_ShaTin", "race": 3, "horse_id": "H2", "raw": 65.0, "pos": 3}),
            ]
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")

            loaded = PFR.load_hkjc_replay_jsonl(p)
            self.assertEqual(set(loaded.keys()), {("2026-11-22_ShaTin", 1), ("2026-11-22_ShaTin", 3)})
            r1 = loaded[("2026-11-22_ShaTin", 1)]
            self.assertEqual(r1["ranks"], {9: 1, 2: 2, 5: 3, 4: 4})
            self.assertEqual(r1["finish"], {5: 2, 2: 1, 9: 3, 4: 4})

            r3 = loaded[("2026-11-22_ShaTin", 3)]
            self.assertEqual(r3["ranks"], {"H1": 1, "H3": 2, "H2": 3})

    def test_au_adapter_ties_scratched_and_snapshot_toggle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "2026-11-22 Flemington"
            # dir CSV has missing rank & tie on horses 4 and 2 (72.0), plus scratched horse 1 (90.0)
            dir_races = {
                1: [
                    {"horse_number": 1, "rank": None, "ability_score": 90.0},
                    {"horse_number": 4, "rank": None, "ability_score": 72.0},
                    {"horse_number": 2, "rank": None, "ability_score": 72.0},
                    {"horse_number": 3, "rank": None, "ability_score": 68.0},
                    {"horse_number": 5, "rank": None, "ability_score": 60.0},
                ]
            }
            # pre-race snapshot (09:00+11:00 < 11:30 cutoff) has explicit rank swap (3 ahead of 2)
            snap_races = {
                1: [
                    {"horse_number": 1, "rank": 1, "ability_score": 90.0},
                    {"horse_number": 3, "rank": 2, "ability_score": 68.0},
                    {"horse_number": 2, "rank": 3, "ability_score": 72.0},
                    {"horse_number": 4, "rank": 4, "ability_score": 72.0},
                    {"horse_number": 5, "rank": 5, "ability_score": 60.0},
                ]
            }
            results = {
                1: [
                    {"competitor_number": 1, "horse_name": "Horse1", "is_scratched": True, "finish_position": None},
                    {"competitor_number": 2, "horse_name": "Horse2", "is_scratched": False, "finish_position": 1},
                    {"competitor_number": 3, "horse_name": "Horse3", "is_scratched": False, "finish_position": 2},
                    {"competitor_number": 4, "horse_name": "Horse4", "is_scratched": False, "finish_position": 3},
                    {"competitor_number": 5, "horse_name": "Horse5", "is_scratched": False, "finish_position": 4},
                ]
            }
            _write_au_meeting(
                md,
                dir_races,
                results,
                snapshot_name="20261122T0900",
                snapshot_created_at="2026-11-22T09:00:00+11:00",
                snapshot_races=snap_races,
            )

            no_snap = PFR.load_au_scoring_dirs([md], use_snapshot=False)
            r1_dir = no_snap[("2026-11-22 Flemington", 1)]
            # horse 1 scratched; horses 2 & 4 tie at 72.0 -> 2 beats 4 -> {2: 1, 4: 2, 3: 3, 5: 4}
            self.assertEqual(r1_dir["ranks"], {2: 1, 4: 2, 3: 3, 5: 4})
            self.assertEqual(r1_dir["finish"], {2: 1, 3: 2, 4: 3, 5: 4})

            with_snap = PFR.load_au_scoring_dirs([md], use_snapshot=True)
            r1_snap = with_snap[("2026-11-22 Flemington", 1)]
            # snapshot explicit rank respected; scratched #1 removed -> {3: 1, 2: 2, 4: 3, 5: 4}
            self.assertEqual(r1_snap["ranks"], {3: 1, 2: 2, 4: 3, 5: 4})


class MissingAndProtectedTests(unittest.TestCase):
    def test_missing_races_never_silently_dropped_and_protected_unchanged_proven(self) -> None:
        fin = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5}
        base = {
            # protected day 2026-11-22: top-4 identical ([1, 2, 3, 4]), only #5 vs #6 swapped outside top-4
            ("2026-11-22_ST", 1): _race_entry("2026-11-22", "2026-11-22_ST", 1, [1, 2, 3, 4, 5, 6], fin),
            # non-protected day: cand missing R2, base missing R3, R4 missing results
            ("2026-11-24_HV", 2): _race_entry("2026-11-24", "2026-11-24_HV", 2, [1, 2, 3, 4], fin),
            ("2026-11-24_HV", 4): _race_entry("2026-11-24", "2026-11-24_HV", 4, [1, 2, 3, 4], {}),
        }
        cand = {
            ("2026-11-22_ST", 1): _race_entry("2026-11-22", "2026-11-22_ST", 1, [1, 2, 3, 4, 6, 5], fin),
            ("2026-11-24_HV", 3): _race_entry("2026-11-24", "2026-11-24_HV", 3, [1, 2, 3, 4], fin),
            ("2026-11-24_HV", 4): _race_entry("2026-11-24", "2026-11-24_HV", 4, [1, 2, 3, 4], {}),
        }

        rep = PFR.compare(base, cand, protected_days=["2026-11-22"], top_k=4)
        cov = rep["coverage"]
        self.assertEqual(cov["base_total"], 3)
        self.assertEqual(cov["cand_total"], 3)
        self.assertEqual(cov["paired_total"], 2)
        self.assertEqual([r["race"] for r in cov["missing_in_cand"]], [2])
        self.assertEqual([r["race"] for r in cov["missing_in_base"]], [3])
        self.assertEqual([r["race"] for r in cov["unevaluable_winner"]], [4])
        self.assertEqual([r["race"] for r in cov["unevaluable_top3"]], [4])

        prot = rep["protected"]
        self.assertIsNotNone(prot)
        self.assertTrue(prot["unchanged_proven"])
        self.assertEqual(prot["identical_topk"]["changed_races"], [])
        self.assertEqual(prot["identical_topk"]["identical_count"], 1)

        md = PFR.render_markdown(rep, platform="hkjc")
        self.assertIn("唔係", md)
        self.assertIn("唔再係保護日", md)
        self.assertIn("已證明保護日有序前 4 完全不變", md)
        self.assertIn("2026-11-24_HV 第2場", md)
        self.assertIn("2026-11-24_HV 第3場", md)

    def test_protected_day_changed_or_missing_fails_proof(self) -> None:
        fin = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5}
        # #3 and #4 swapped inside top-4 -> outcomes (champion, gold) stay identical,
        # YET ordered top-4 changed so protected unchanged_proven MUST be False!
        base = {("2026-11-22_ST", 1): _race_entry("2026-11-22", "2026-11-22_ST", 1, [1, 2, 3, 4, 5], fin)}
        cand = {("2026-11-22_ST", 1): _race_entry("2026-11-22", "2026-11-22_ST", 1, [1, 2, 4, 3, 5], fin)}

        rep = PFR.compare(base, cand, protected_days="2026-11-22", top_k=4)
        self.assertEqual(rep["metrics"]["first_pick_wins"]["flipped_races"], [])
        self.assertEqual(rep["metrics"]["top3_all_in_top4"]["flipped_races"], [])
        self.assertFalse(rep["protected"]["unchanged_proven"])
        self.assertEqual(len(rep["protected"]["identical_topk"]["changed_races"]), 1)

        md = PFR.render_markdown(rep, platform="hkjc")
        self.assertIn("未能證明保護日有序前 4 完全不變", md)

        # Missing protected day -> also False
        rep_missing_day = PFR.compare(base, cand, protected_days=["2026-11-22", "2026-11-25"])
        self.assertFalse(rep_missing_day["protected"]["unchanged_proven"])
        self.assertEqual(rep_missing_day["protected"]["missing_days"], ["2026-11-25"])

    def test_cli_hkjc_and_au_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # HKJC CLI
            base_j = root / "base.jsonl"
            cand_j = root / "cand.jsonl"
            out_json = root / "hkjc_out.json"
            out_md = root / "hkjc_out.md"
            base_j.write_text(
                json.dumps(
                    {
                        "date": "2026-11-22",
                        "meeting": "2026-11-22_ST",
                        "race": 1,
                        "horses": [
                            {"n": 1, "raw": 80, "pos": 2},
                            {"n": 2, "raw": 75, "pos": 1},
                            {"n": 3, "raw": 70, "pos": 3},
                            {"n": 4, "raw": 65, "pos": 4},
                        ],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            cand_j.write_text(
                json.dumps(
                    {
                        "date": "2026-11-22",
                        "meeting": "2026-11-22_ST",
                        "race": 1,
                        "horses": [
                            {"n": 2, "raw": 82, "pos": 1},
                            {"n": 1, "raw": 75, "pos": 2},
                            {"n": 3, "raw": 70, "pos": 3},
                            {"n": 4, "raw": 65, "pos": 4},
                        ],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            rc = PFR.main(
                [
                    "--platform",
                    "hkjc",
                    "--base",
                    str(base_j),
                    "--cand",
                    str(cand_j),
                    "--protected-days",
                    "2026-11-22",
                    "--json",
                    str(out_json),
                    "--md",
                    str(out_md),
                ]
            )
            self.assertEqual(rc, 0)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(payload["metrics"]["first_pick_wins"]["counts"]["wrong_to_right"], 1)
            self.assertFalse(payload["protected"]["unchanged_proven"])
            self.assertIn("首選贏", out_md.read_text(encoding="utf-8"))

            # AU CLI
            au_base = root / "au_base" / "2026-11-22 Randwick"
            au_cand = root / "au_cand" / "2026-11-22 Randwick"
            au_res = {
                1: [
                    {"competitor_number": 1, "horse_name": "H1", "is_scratched": False, "finish_position": 1},
                    {"competitor_number": 2, "horse_name": "H2", "is_scratched": False, "finish_position": 2},
                    {"competitor_number": 3, "horse_name": "H3", "is_scratched": False, "finish_position": 3},
                    {"competitor_number": 4, "horse_name": "H4", "is_scratched": False, "finish_position": 4},
                ]
            }
            au_scores = {
                1: [
                    {"horse_number": 1, "rank": 1, "ability_score": 80},
                    {"horse_number": 2, "rank": 2, "ability_score": 75},
                    {"horse_number": 3, "rank": 3, "ability_score": 70},
                    {"horse_number": 4, "rank": 4, "ability_score": 65},
                ]
            }
            _write_au_meeting(au_base, au_scores, au_res)
            _write_au_meeting(au_cand, au_scores, au_res)
            au_json = root / "au_out.json"
            au_md = root / "au_out.md"
            rc_au = PFR.main(
                [
                    "--platform",
                    "au",
                    "--base-dirs",
                    str(au_base),
                    "--cand-dirs",
                    str(au_cand),
                    "--protected-days",
                    "2026-11-22",
                    "--json",
                    str(au_json),
                    "--md",
                    str(au_md),
                ]
            )
            self.assertEqual(rc_au, 0)
            au_payload = json.loads(au_json.read_text(encoding="utf-8"))
            self.assertTrue(au_payload["protected"]["unchanged_proven"])
            self.assertIn("已證明保護日有序前 4 完全不變", au_md.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
