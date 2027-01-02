"""馬匹往績索引（賽績線嘅對手查冊）。

兩件事要封死：
  1. 輸出格式同 `claw_profile_scraper.py` 逐個 key 一樣，否則
     `compute_form_lines_via_api` 會靜靜當成查唔到。
  2. **as-of 閘。**索引係由賽後頁面砌，入面有埋當日賽果。賽績線數嘅係
     「對手喺呢條往績行之後有冇贏」，所以唔設上限的話，對手今日贏咗嗰場
     會被當成後續走勢 —— 同表格頁嗰個賽後洩漏一模一樣，由另一道門入。
"""
from __future__ import annotations

import sys
import random
import json
import pytest
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
AU_RACING = ROOT / ".agents" / "skills" / "au_racing"
sys.path.insert(0, str(AU_RACING))

import sb_horse_index as IDX  # noqa: E402


def test_ambiguous_duplicate_observation_batch_and_stream():
    base = {'date': '2026-10-01', 'venue': 'Launceston', 'finish': 1}
    observations = [{**base, 'race_no': '', 'partial': True},
                    {**base, 'race_no': '1', 'distance': '1200'},
                    {**base, 'race_no': '5', 'distance': '1400'}]
    entry = {'runs': []}
    for rec in observations + [observations[0]]:
        IDX._merge(entry, rec)
    batch, removed, _ = IDX.dedupe_runs(observations + [observations[0]])
    assert removed == 1
    assert entry['runs'] == batch
    assert len(batch) == 3
    assert len(IDX.counting_runs(batch)) == 1
    assert IDX.counting_runs(batch)[0]['finish'] == 1


def test_counting_properties_for_permutations_and_duplicates():
    rng = random.Random(20261214)
    for _ in range(100):
        a = {'date': '2026-10-01', 'venue': 'Launceston', 'finish': 1,
             'partial': True, 'distance': '1200'}
        b = {**a, 'finish': rng.choice([2, 4]), 'partial': False, 'distance': '1400'}
        c = {**a, 'venue': 'Hobart', 'finish': 2}
        records = [a, b, c] + rng.choices([a, b, c], k=4)
        rng.shuffle(records)
        entry = {'runs': []}
        for record in records:
            IDX._merge(entry, record)
        batch, _, _ = IDX.dedupe_runs(records)
        assert entry['runs'] == batch
        counted = IDX.counting_runs(batch)
        assert len(counted) == 2
        assert sum(r['finish'] == 1 for r in counted) == 1
        launceston = next(r for r in counted if r['venue'] == 'Launceston')
        assert launceston['_complete_placed'] == (b['finish'] <= 3)

# claw_profile_scraper 出嘅每條 run 都有呢啲 key，缺一個上游就會靜靜計錯
RUN_KEYS = {"date", "date_full", "venue", "finish", "starters", "is_placed", "class"}


def _blk(name, runs):
    return {"name": name, "runs": [
        {"header": {"track": v, "date": d, "race": "3", "dist": "1400"},
         "pos": str(p), "field": str(f)} for d, v, p, f in runs]}


def test_unreadable_index_is_never_overwritten(tmp_path):
    path = tmp_path / "index.json"
    path.write_text('{"old-horse": ', encoding="utf-8")
    with pytest.raises(ValueError):
        IDX.update([], path=path)
    assert path.read_text(encoding="utf-8") == '{"old-horse": '
    path.unlink()
    IDX.update([], path=path)
    assert json.loads(path.read_text(encoding="utf-8")) == {}


def test_stat_error_is_not_treated_as_a_missing_index(tmp_path, monkeypatch):
    path = tmp_path / "index.json"
    path.write_text('{"old-horse": {"runs": []}}', encoding="utf-8")
    before, real = path.read_bytes(), IDX.os.lstat

    def broken(target, *args, **kwargs):
        if str(target) == str(path):
            raise OSError(5, "Input/output error")
        return real(target, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(IDX.os, "lstat", broken)
        with pytest.raises(OSError):
            IDX.update([], path=path)
    assert path.read_bytes() == before


class SlugTest(unittest.TestCase):
    def test_matches_the_old_scraper_slug_exactly(self):
        self.assertEqual(IDX.build_slug("Stage 'n' Screen (NZL)"), "stage-n-screen")
        self.assertEqual(IDX.build_slug("Smokin' Princess"), "smokin-princess")

    def test_metro_and_country_split(self):
        self.assertEqual(IDX.infer_class("Flemington"), "Metro")
        self.assertEqual(IDX.infer_class("Mornington"), "省賽")
        self.assertEqual(IDX.infer_class(""), "-")


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "idx.json"

    def _build(self):
        IDX.update([_blk("Stage 'n' Screen", [
            ("01/08/2026", "Flemington", 1, 11),
            ("08/07/2026", "Sandown Lakeside", 6, 13),
            ("08/06/2026", "Mornington", 3, 9)])], path=self.path)

    def test_run_shape_matches_the_old_scraper(self):
        self._build()
        run = IDX.lookup(["Stage 'n' Screen"], self.path)["stage-n-screen"]["runs"][0]
        self.assertEqual(set(run), RUN_KEYS | {"race_no", "is_trial", "distance"})
        self.assertEqual(run["finish"], 1)
        self.assertTrue(run["is_placed"])

    def test_unknown_horse_errors_rather_than_reporting_no_runs(self):
        # 「查唔到」同「查到但冇後續出賽」係兩回事 —— 後者會扣分。
        self._build()
        self.assertIn("error", IDX.lookup(["Nobody"], self.path)["nobody"])

    def test_as_of_drops_the_race_being_predicted(self):
        self._build()
        runs = IDX.lookup(["Stage 'n' Screen"], self.path,
                          as_of="2026-08-01")["stage-n-screen"]["runs"]
        self.assertEqual([r["date"] for r in runs], ["2026-07-08", "2026-06-08"])

    def test_without_as_of_the_same_day_run_is_still_there(self):
        """呢個唔係「應該咁」—— 係記低個預設係唔設閘，所以呼叫者一定要傳。"""
        self._build()
        runs = IDX.lookup(["Stage 'n' Screen"], self.path)["stage-n-screen"]["runs"]
        self.assertEqual(runs[0]["date"], "2026-08-01")

    def test_rebuilding_is_idempotent(self):
        self._build()
        self._build()
        runs = IDX.lookup(["Stage 'n' Screen"], self.path)["stage-n-screen"]["runs"]
        self.assertEqual(len(runs), 3)

    def test_a_second_meeting_extends_the_same_horse(self):
        self._build()
        IDX.update([_blk("Stage 'n' Screen",
                         [("15/05/2026", "Caulfield", 2, 10)])], path=self.path)
        runs = IDX.lookup(["Stage 'n' Screen"], self.path)["stage-n-screen"]["runs"]
        self.assertEqual(len(runs), 4)
        self.assertEqual([r["date"] for r in runs], sorted(
            (r["date"] for r in runs), reverse=True), "要由新到舊")


class InjectorWiringTest(unittest.TestCase):
    """`inject_fact_anchors` 要識由路徑抽場次日期做 as-of。"""

    def test_derives_the_meeting_date_from_the_racecard_path(self):
        sys.path.insert(0, str(ROOT / ".agents" / "scripts"))
        from inject_fact_anchors import _derive_as_of
        self.assertEqual(_derive_as_of(
            "/x/2026-08-01 Flemington Race 1-9/08-01 Race 5 Racecard.md"),
            "2026-08-01")

    def test_returns_empty_when_the_path_carries_no_date(self):
        sys.path.insert(0, str(ROOT / ".agents" / "scripts"))
        from inject_fact_anchors import _derive_as_of
        self.assertEqual(_derive_as_of("/tmp/whatever/Racecard.md"), "")


if __name__ == "__main__":
    unittest.main()


class OpponentDerivedRecordsTests(unittest.TestCase):
    """對手名單砌出嚟嘅記錄（2026-08-04）。

    呢批記錄令對手命中由 12.8% 升到 99.9%，零額外請求。但佢哋有**系統性偏差**
    —— 只喺對手入前三嗰陣先見到佢 —— 所以一定要標記 `partial`，
    否則下游算上名率會永遠得出 100%，每隻對手都變「中組」以上。
    """

    def _blocks(self):
        return [{
            "name": "Our Runner",
            "runs": [{
                "pos": "6", "field": "8",
                "header": {"track": "Flemington", "date": "06/03/2026", "race": "7"},
                "opponents": [
                    {"ord": "1st", "name": "Emery"},
                    {"ord": "2nd", "name": "Beaumista"},
                    {"ord": "3rd", "name": "Gogmagog"},
                ],
            }],
        }]

    def test_opponents_become_dated_run_records(self):
        idx = {}
        stats = IDX.update(self._blocks(), index=idx, save_now=False)
        self.assertEqual(stats["opponent_runs_added"], 3)
        self.assertIn("emery", idx)
        run = idx["emery"]["runs"][0]
        self.assertEqual(run["finish"], 1)
        self.assertEqual(run["date"], "2026-03-06")
        self.assertEqual(run["venue"], "Flemington")

    def test_opponent_records_are_marked_partial(self):
        """冇呢個 flag，下游就會把「見到佢入前三 3 次」當成「出賽 3 次全部上名」。"""
        idx = {}
        IDX.update(self._blocks(), index=idx, save_now=False)
        self.assertTrue(all(r.get("partial") for r in idx["emery"]["runs"]))
        self.assertFalse(idx["our-runner"]["runs"][0].get("partial"))

    def test_a_complete_record_replaces_the_partial_one(self):
        """同一場如果之後抓到嗰匹馬自己嘅 runner block，要升級 —— 唔可以留住
        個 partial 版，否則佢個真實名次（可能係第 8）永遠見唔到。"""
        idx = {}
        IDX.update(self._blocks(), index=idx, save_now=False)
        self.assertTrue(idx["emery"]["runs"][0]["partial"])
        IDX.update([{
            "name": "Emery",
            "runs": [{"pos": "1", "field": "8",
                      "header": {"track": "Flemington", "date": "06/03/2026", "race": "7"},
                      "opponents": []}],
        }], index=idx, save_now=False)
        runs = IDX.lookup(["Emery"], index=idx)["emery"]["runs"]
        self.assertEqual(len(runs), 1, "同一場唔應該有兩條記錄")
        self.assertFalse(runs[0].get("partial"))

    def test_opponents_can_be_switched_off(self):
        idx = {}
        stats = IDX.update(self._blocks(), index=idx, save_now=False,
                                      opponents=False)
        self.assertEqual(stats["opponent_runs_added"], 0)
        self.assertNotIn("emery", idx)


class OpponentFollowupStringTests(unittest.TestCase):
    """對手後續走勢字串有兩種寫法，四處 regex 一定要兩種都認。

    2026-08-04 加咗「見前三 N 次」呢個寫法畀 partial 記錄用（因為講「出 N 次」
    對只由對手名單推導出嚟嘅記錄係講大話）。加嗰陣四處獨立 regex 一齊變成
    只認舊寫法 —— 即係新增嗰 12,737 隻對手會**靜靜咁**被當成「冇後續走勢」。
    呢個 repo 已經有五次同款缺陷，所以釘死佢。
    """

    def test_both_wordings_yield_the_win_count(self):
        import sys as _sys
        from pathlib import Path as _P
        _sys.path.insert(0, str(_P(__file__).resolve().parents[1]
                                / "scripts"))
        from au_racing_engine.engine_core import RE_OPP_FOLLOWUP

        for text, expected in (("出 3 次: 1 勝", "1"),
                               ("見前三 2 次: 2 勝", "2"),
                               ("出 10 次: 0 勝", "0")):
            with self.subTest(text=text):
                m = RE_OPP_FOLLOWUP.search(text)
                self.assertIsNotNone(m, f"讀唔到「{text}」")
                self.assertEqual(m.group(1), expected)

    def test_no_evidence_wordings_do_not_match(self):
        """「未見前三」同「查冊失敗」都唔可以當成 0 勝 —— 冇證據唔係壞成績。"""
        import sys as _sys
        from pathlib import Path as _P
        _sys.path.insert(0, str(_P(__file__).resolve().parents[1]
                                / "scripts"))
        from au_racing_engine.engine_core import RE_OPP_FOLLOWUP

        for text in ("未見前三", "查冊失敗", "查冊不可用", "未有出賽"):
            with self.subTest(text=text):
                self.assertIsNone(RE_OPP_FOLLOWUP.search(text))


class LiveBootstrapTests(unittest.TestCase):
    """live 場次要自己搞掂賽績線，唔可以靠我哋部機上面嗰份歷史索引。

    `.sb_horse_index.json` 係 gitignore 嘅本機檔（14MB）。喺一部乾淨機、
    或者第一次跑嗰陣，佢係空嘅。所以「抽一個場次之後賽績線查唔查到」
    係一個真實嘅 live 問題，唔係理論問題。

    實測（2026-08-01 Flemington，116 匹、1,546 隻要查嘅對手）：
        只索引跑手本身   → 命中 7.5%
        連對手名單一齊索引 → 命中 **100%**
    """

    def test_a_single_meeting_indexes_the_opponents_it_will_ask_about(self):
        """抽取當刻就要把往績行入面嘅對手一併入索引 —— 因為跟住嗰步
        （`inject_fact_anchors`）就係攞嗰批名去查。"""
        blocks = [{
            "name": "Today Runner",
            "runs": [{
                "pos": "5", "field": "9",
                "header": {"track": "Randwick", "date": "10/05/2026", "race": "3"},
                "opponents": [{"ord": "1st", "name": "Later Winner"},
                              {"ord": "2nd", "name": "Second Horse"}],
            }],
        }]
        idx = {}
        IDX.update(blocks, index=idx, save_now=False)
        # 跑手本身 + 兩隻對手
        self.assertEqual(len(idx), 3)
        for slug in ("today-runner", "later-winner", "second-horse"):
            self.assertIn(slug, idx, f"{slug} 應該喺索引")

    def test_opponents_default_to_on(self):
        """live 抽取（`claw_sportsbet_form`）call `update()` 冇畀 kwarg，
        所以預設一定要係開。關咗就等於賽績線靜靜咁退回 7.5% 命中。"""
        import inspect
        sig = inspect.signature(IDX.update)
        self.assertIs(sig.parameters["opponents"].default, True)


def test_no_race_number_stream_matches_batch():
    import sb_horse_index as m
    entry = {"runs": []}
    r1 = {"date": "2026-12-01", "venue": "Launceston", "finish": 1, "distance": "1200", "partial": True, "race_no": None}
    r5 = {"date": "2026-12-01", "venue": "Launceston", "finish": 1, "distance": "1200", "partial": False, "race_no": None}
    m._merge(entry, r1); m._merge(entry, r5)
    assert entry["runs"] == m.dedupe_runs([r1, r5])[0]


def test_strong_pair_and_idempotence():
    base = {"date": "2026-12-01", "venue": "Launceston", "finish": 2,
            "distance": "1100", "is_trial": False}
    partial = {**base, "partial": True, "race_no": "1"}
    full = {**base, "race_no": None}
    index = {"horse": {"runs": [partial, full]}}
    cleaned, stats = IDX.dedupe_existing(index)
    assert stats["merged_groups"] == 1
    assert len(cleaned["horse"]["runs"]) == 1
    assert IDX.dedupe_existing(cleaned)[0] == cleaned
    assert IDX.lookup(["horse"], index=index) == IDX.lookup(["horse"], index=cleaned)


def test_pending_reasons_and_ambiguous_idempotence():
    base = {"date": "2026-12-01", "venue": "Launceston", "finish": 1,
            "race_no": "1", "is_trial": False}
    partial = {**base, "partial": True}
    missing = {k: v for k, v in base.items() if k != "is_trial"}
    merged, n, _ = IDX.dedupe_runs([partial, missing])
    assert n == 1 and merged[0]["is_trial"] is False
    for runs, reason in [([partial, {**base, "is_trial": True}], "trial_flag_conflict"),
                         ([partial, {**base, "race_no": "2"}], "race_no_conflict"),
                         ([partial, {**base, "finish": 2}], "different_finish")]:
        cleaned, n, counts = IDX.dedupe_runs(runs)
        assert n == 0 and cleaned == runs and counts[reason] == 1
        assert IDX.dedupe_runs(cleaned)[0] == cleaned
    cleaned, n, _ = IDX.dedupe_runs([partial, base, {**base, "race_no": "2"}])
    assert n == 1 and len(cleaned) == 2
    assert IDX.dedupe_runs([{**partial, "race_no": None}, {**base, "race_no": None}])[1] == 1


def test_writer_waits_for_lock(tmp_path):
    import subprocess
    import sys
    import time
    path = tmp_path / "index.json"
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import sb_horse_index as m; "
            "m.update([], path=sys.argv[2])")
    with IDX._write_lock(path):
        proc = subprocess.Popen([sys.executable, "-c", code, str(Path(IDX.__file__).parent), str(path)])
        time.sleep(0.4)
        assert proc.poll() is None
        assert not path.exists()
    assert proc.wait(timeout=10) == 0
    assert path.exists()


def test_placeholder_race_no_does_not_overwrite_known_race_no():
    """Sol r2：完整記錄 race_no 係「?」／「-」唔可以蓋過 partial 已知嘅 7。"""
    import sb_horse_index as s
    for placeholder in ("?", "-"):
        runs = [{"date": "2026-02-28", "venue": "Wangaratta", "finish": 1, "race_no": "7", "partial": True},
                {"date": "2026-02-28", "venue": "Wangaratta", "finish": 1, "race_no": placeholder}]
        merged, removed, _ = s.dedupe_runs(runs)
        assert removed == 1 and merged[0]["race_no"] == "7"


def test_sparse_opponent_records_merge_without_partial_requirement():
    for date, venue, finish, partial in [("2026-12-03", "Gosford", 1, True),
                                         ("2026-05-24", "Hobart", 5, None)]:
        sparse = {"date": date, "venue": venue, "finish": finish, "partial": partial}
        rich = {**sparse, "race_no": "5", "distance": "1600", "is_trial": False}
        merged, n, _ = IDX.dedupe_runs([sparse, rich])
        assert n == 1 and merged == [{**rich, "partial": partial is True}]
        assert IDX.dedupe_runs(merged)[0] == merged


def test_first_start_three_records_merge():
    base = {"date": "2026-10-11", "venue": "Mindarie Halidon", "finish": 3}
    prefixed = {**base, "venue": "First Start Mindarie Halidon", "partial": True}
    rich = {**prefixed, "race_no": "1", "distance": "1380"}
    merged, n, _ = IDX.dedupe_runs([base, prefixed, rich])
    assert n == 2
    assert merged == [{**rich, "venue": "Mindarie Halidon", "partial": False, "merge_conflicts": {"venue": ["First Start Mindarie Halidon", "Mindarie Halidon"]}}]


def test_sparse_ambiguous_and_trial_records_are_kept():
    sparse = {"date": "2026-12-03", "venue": "Gosford", "finish": 1, "partial": True}
    rich = {**sparse, "race_no": "4", "distance": "1200", "is_trial": False}
    for runs, reason in [([sparse, {**rich, "finish": 2}], "different_finish"),
                         ([sparse, rich, {**rich, "race_no": "5"}], "multiple_candidates"),
                         ([{**sparse, "is_trial": True}, rich], "trial_flag_conflict")]:
        cleaned, n, counts = IDX.dedupe_runs(runs)
        assert sorted(map(str, cleaned)) == sorted(map(str, runs)) and n == 0 and counts[reason] == 1
    runs = [sparse, {**rich, "venue": "Barrier Trial Gosford"}]
    cleaned, n, _ = IDX.dedupe_runs(runs)
    assert sorted(map(str, cleaned)) == sorted(map(str, runs)) and n == 0


def test_sparse_merge_preserves_known_values_and_starters_conflicts():
    sparse = {"date": "2026-12-03", "venue": "Gosford", "finish": 1,
              "is_trial": True, "starters": 5, "extra": "known"}
    rich = {**sparse, "race_no": "4", "distance": "1200", "is_trial": None,
            "starters": None, "extra": ""}
    merged, n, _ = IDX.dedupe_runs([sparse, rich])
    assert n == 1
    assert (merged[0]["is_trial"], merged[0]["starters"], merged[0]["extra"]) == (True, 5, "known")
    partial = {**rich, "is_trial": True, "starters": 5, "partial": True}
    full = {**rich, "is_trial": True, "starters": 12, "partial": False}
    merged, n, _ = IDX.dedupe_runs([partial, full])
    assert n == 1 and merged[0]["starters"] == 12
    assert merged[0]["merge_conflicts"]["starters"] == [5, 12]


def test_sparse_shuffles_have_stable_results_and_counts():
    base = {"date": "2026-12-03", "venue": "Gosford"}
    scenarios = [
        [{**base, "race_no": "4", "finish": 1},
         {**base, "finish": None}, {**base, "finish": 2}],
        [{**base, "race_no": "4", "finish": 1, "is_trial": None},
         {**base, "finish": 1, "extra": "a"},
         {**base, "finish": 1, "is_trial": False, "extra": "b"}],
    ]
    scenarios.extend([
        [{**base, "race_no": "4", "finish": 1, "is_trial": None, "starters": 8},
         {**base, "venue": "First Start Gosford", "race_no": "4", "finish": 1, "is_trial": False}],
        [{**base, "race_no": "4", "finish": 1, "starters": 8},
         {**base, "venue": "First Start Gosford", "race_no": "4", "finish": 1, "starters": 9}],
    ])
    rng = random.Random(20261214)
    for records in scenarios:
        expected = IDX.dedupe_runs(records)
        for _ in range(100):
            assert IDX.dedupe_runs(rng.sample(records, len(records))) == expected


def test_lookup_does_not_duplicate_streamed_launceston_race():
    entry = {"runs": []}
    for venue in ("Launceston", "First Start Launceston"):
        IDX._merge(entry, {"date": "2026-12-09", "venue": venue,
                           "race_no": "3", "finish": 1, "is_trial": False})
    result = IDX.lookup(["Example"], index={"example": entry})
    assert len(result["example"]["runs"]) == 1


def test_rich_same_identity_merges_and_preserves_known_values():
    base = {"date": "2026-12-09", "venue": "Launceston", "race_no": "3", "finish": 1}
    records = [{**base, "is_trial": None, "starters": 9, "extra": "known"},
               {**base, "venue": "First Start Launceston", "is_trial": False,
                "starters": None, "extra": None}]
    merged, n, _ = IDX.dedupe_runs(records)
    assert n == 1
    assert merged == [{**base, "is_trial": False, "starters": 9, "extra": "known",
                       "merge_conflicts": {"venue": ["First Start Launceston", "Launceston"]}}]
    assert IDX.dedupe_runs(merged)[1] == 0
    for field, value, reason in [("finish", 2, "different_finish"),
                                  ("is_trial", True, "trial_flag_conflict")]:
        a = {**records[0], "is_trial": False}
        b = {**records[1], field: value}
        cleaned, n, counts = IDX.dedupe_runs([a, b])
        assert n == 0 and len(cleaned) == 2 and counts[reason] == 1


def test_r6_rich_duplicates_and_distinct_distance():
    base = {"date": "2026-12-09", "venue": "Launceston", "finish": 1}
    r3 = {**base, "race_no": "3", "distance": "1000"}
    records = [r3, {**r3, "venue": "First Start Launceston"},
               {**base, "race_no": "4", "partial": True}]
    out, n, _ = IDX.dedupe_runs(records)
    assert n == 1 and len(out) == 2
    out, n, counts = IDX.dedupe_runs([{**base, "distance": "1000"},
                                       {**base, "distance": "1200"}])
    assert n == 0 and len(out) == 2 and counts["distance_conflict"] == 1


def test_merged_records_have_stable_order():
    base = {"date": "2026-12-09", "venue": "Launceston", "finish": 1}
    records = [{**base, "race_no": "3", "partial": False},
               {**base, "race_no": "3", "partial": True, "distance": "1000"},
               {**base, "race_no": "4", "partial": False, "distance": "1200"}]
    from itertools import permutations
    expected = IDX.dedupe_runs(records)[0]
    for permutation in permutations(records):
        result = IDX.dedupe_runs(permutation)[0]
        assert result == expected
        assert IDX.dedupe_runs(result)[0] == result


def test_r6_random_pairwise_invariants():
    rng = random.Random(20261214)
    for _ in range(500):
        records = []
        for i in range(rng.randint(1, 8)):
            records.append({"date": "2026-12-09", "venue": rng.choice(["Launceston", "First Start Launceston"]),
                            "finish": rng.choice([1, 2, None]), "race_no": rng.choice([None, "3", "4"]),
                            "distance": rng.choice([None, "1000", "1200"]),
                            "starters": rng.choice([None, 8, 10]), "is_trial": rng.choice([None, True, False]),
                            "partial": rng.choice([True, False]), f"origin_{i}": True})
        out, _, counts = IDX.dedupe_runs(records)
        assert IDX.dedupe_runs(out)[0] == out
        assert IDX.dedupe_runs(rng.sample(records, len(records))) == (out, len(records) - len(out), counts)
        origins = [[i for i in range(len(records)) if row.get(f"origin_{i}")] for row in out]
        assert sorted(i for group in origins for i in group) == list(range(len(records)))
        assert all(IDX._conflict(records[i], records[j]) is None
                   for group in origins for i in group for j in group if i != j)
        ambiguous = {i for i in range(len(records)) if any(
            IDX._conflict(records[i], records[j]) is None and
            IDX._conflict(records[i], records[k]) is None and
            IDX._conflict(records[j], records[k]) is not None
            for j in range(len(records)) for k in range(j + 1, len(records)) if i not in (j, k))}
        assert all(IDX._group_distance_conflict(records) or IDX._conflict(out[i], out[j]) is not None or
                   any(k in ambiguous for k in origins[i] + origins[j])
                   for i in range(len(out)) for j in range(i + 1, len(out)))


def test_streaming_preserves_starters_conflict_and_repeated_input():
    partial = {"date": "2026-01-01", "venue": "Randwick", "race_no": "3",
               "finish": 1, "is_trial": False, "starters": 5, "partial": True}
    full = {**partial, "starters": 12, "partial": False}
    entry = {"runs": [partial]}
    IDX._merge(entry, full)
    assert len(entry["runs"]) == 1
    assert entry["runs"][0]["starters"] == 12
    assert entry["runs"][0]["merge_conflicts"]["starters"] == [5, 12]
    expected = entry["runs"].copy()
    IDX._merge(entry, full)
    assert entry["runs"] == expected
    reverse = {"runs": [full]}
    IDX._merge(reverse, partial)
    assert reverse["runs"] == expected
    assert IDX.dedupe_runs(expected)[0] == expected


@pytest.mark.parametrize("full_starters", [12, None, "", "   "])
def test_streaming_starters_survive_json_roundtrip_and_replay(full_starters):
    partial = {"date": "2026-12-09", "venue": "Randwick", "race_no": "3",
               "finish": 1, "distance": "1200", "starters": 5, "partial": True}
    full = {**partial, "starters": full_starters, "partial": False}
    for records in ((partial, full), (full, partial)):
        entry = {"runs": []}
        for rec in records:
            IDX._merge(entry, rec)
        expected = json.loads(json.dumps(entry))
        run = expected["runs"][0]
        assert len(expected["runs"]) == 1
        assert run["starters"] == (12 if full_starters == 12 else 5)
        if full_starters == 12:
            assert run["merge_conflicts"]["starters"] == [5, 12]
        for rec in records:
            IDX._merge(entry, rec)
        assert entry == expected
        assert IDX.dedupe_runs(expected["runs"])[0] == expected["runs"]


def test_streaming_distance_conflict_keeps_both_and_marks_it():
    partial = {"date": "2026-12-09", "venue": "Balaklava", "race_no": "6",
               "finish": 1, "is_trial": True, "distance": "1000", "partial": True}
    full = {**partial, "distance": "1300", "partial": False}
    for first, second in ((partial, full), (full, partial)):
        entry = {"runs": [first]}
        assert IDX._merge(entry, second)
        assert entry["runs"] == IDX.dedupe_runs([first, second])[0]
        assert entry["merge_conflicts"][0]["reason"] == "distance_conflict"
        assert not IDX._merge(entry, second)
        assert len(entry["merge_conflicts"]) == 1
        _, removed, counts = IDX.dedupe_runs(entry["runs"])
        assert removed == 0 and counts["distance_conflict"] == 1


def test_streaming_and_batch_distance_pair_decisions_agree():
    from itertools import product
    base = {"date": "2026-12-09", "venue": "Balaklava", "race_no": "6",
            "finish": 1, "is_trial": False}
    distances = (None, "", "1000", "1000.0", "1300")
    for a, b, reverse in product(distances, distances, (False, True)):
        partial = {**base, "distance": a, "partial": True}
        full = {**base, "distance": b, "partial": False}
        records = [full, partial] if reverse else [partial, full]
        entry = {"runs": [records[0]]}
        IDX._merge(entry, records[1])
        _, removed, _ = IDX.dedupe_runs(records)
        assert (len(entry["runs"]) == 1) == (removed == 1)


def test_three_observations_restore_after_late_distance_conflict():
    from itertools import permutations
    base = {"date": "2026-12-09", "venue": "Balaklava", "race_no": "6",
            "finish": 1, "is_trial": True}
    records = [{**base, "distance": "1000", "partial": True},
               {**base, "distance": None, "partial": False},
               {**base, "distance": "1300", "partial": True}]
    expected, removed, counts = IDX.dedupe_runs(records)
    assert removed == 0 and len(expected) == 3
    assert counts["distance_conflict"] == 1 and counts["multiple_candidates"] == 3
    cleaned, _ = IDX.dedupe_existing({"horse": {"runs": records}})
    assert cleaned["horse"]["merge_conflicts"][0]["ambiguous"] is True
    cleaned_first, _ = IDX.dedupe_existing({"horse": {"runs": records[:2]}})
    IDX._merge(cleaned_first["horse"], records[2])
    assert cleaned_first["horse"]["runs"] == expected
    for order in permutations(records):
        entry = {"runs": []}
        for rec in order:
            IDX._merge(entry, rec)
            entry = json.loads(json.dumps(entry))
        assert entry["runs"] == expected
        assert entry["merge_conflicts"][0]["ambiguous"] is True


def test_stream_batch_randomized_groups():
    rng = random.Random(20261214)
    base = {"date": "2026-12-09", "venue": "Balaklava", "race_no": "6",
            "finish": 1, "is_trial": True}
    for _ in range(500):
        records = [{**base, "distance": rng.choice([None, "1000", "1300"]),
                    "partial": rng.choice([True, False]), "source": i}
                   for i in range(rng.randint(1, 6))]
        expected = IDX.dedupe_runs(records)[0]
        rng.shuffle(records)
        entry = {"runs": []}
        for rec in records:
            IDX._merge(entry, rec)
            entry = json.loads(json.dumps(entry))
        assert entry["runs"] == expected


def test_three_balaklava_trial_pairs_remain_separate():
    for finish in (1, 2, 3):
        base = {"date": "2026-12-09", "venue": "Balaklava", "finish": finish,
                "is_trial": True, "partial": True}
        records = [{**base, "distance": "1000"}, {**base, "distance": "1300"}]
        result, removed, counts = IDX.dedupe_runs(records)
        assert len(result) == 2 and removed == 0 and counts["distance_conflict"] == 1


def test_streaming_full_blanks_preserve_all_known_fields():
    partial = {"date": "2026-01-01", "venue": "Randwick", "race_no": "3",
               "finish": 1, "is_trial": False, "starters": 5, "extra": "known",
               "class": "Metro", "partial": True}
    full = {**partial, "starters": None, "extra": "", "class": None, "partial": False}
    entry = {"runs": [partial]}
    IDX._merge(entry, full)
    assert entry["runs"] == [{**partial, "partial": False}]


def test_streaming_merge_known_values_and_idempotence_randomized():
    rng = random.Random(314159)
    base = {"date": "2026-01-01", "venue": "Randwick", "race_no": "3",
            "finish": 1, "is_trial": False}
    for _ in range(500):
        partial = {**base, "partial": True}
        full = {**base, "partial": False}
        for field in ("starters", "extra", "class"):
            partial[field] = rng.choice([None, "", 5, 12])
            full[field] = rng.choice([None, "", 5, 12])
        entry = {"runs": [partial]}
        IDX._merge(entry, full)
        before = [dict(r) for r in entry["runs"]]
        IDX._merge(entry, full)
        assert entry["runs"] == before
        if IDX._conflict(partial, full):
            assert entry["runs"] == [partial, full]
        else:
            merged = entry["runs"][0]
            reverse = {"runs": [full]}
            IDX._merge(reverse, partial)
            assert reverse["runs"] == entry["runs"]
            for field in ("starters", "extra", "class"):
                expected = full[field] if not IDX._blank(field, full[field]) else partial[field]
                if not IDX._blank(field, expected):
                    assert merged[field] == expected
                a, b = partial[field], full[field]
                if not IDX._blank(field, a) and not IDX._blank(field, b) and a != b:
                    assert merged["merge_conflicts"][field] == [a, b]


def test_streaming_random_fields_preserve_all_conflicts():
    rng = random.Random(20261214)
    base = {"date": "2026-01-01", "venue": "Randwick", "race_no": "3",
            "finish": 1, "is_trial": False}
    for _ in range(1000):
        partial = {**base, "partial": True}
        full = {**base, "partial": False}
        for field in ("starters", "class", "margin", "weight", "extra"):
            for record in (partial, full):
                if rng.choice((True, False)):
                    record[field] = rng.choice((None, "", 0, 5, 12))
        entry = {"runs": [partial]}
        IDX._merge(entry, full)
        merged = entry["runs"][0]
        for field in (partial.keys() | full.keys()) - {"partial"}:
            a, b = partial.get(field), full.get(field)
            if not IDX._blank(field, b):
                assert merged[field] == b
            elif not IDX._blank(field, a):
                assert merged[field] == a
            if not IDX._blank(field, a) and not IDX._blank(field, b) and a != b:
                assert merged["merge_conflicts"][field] == [a, b]


def test_dubbo_conflict_lookup_counts_one_win(monkeypatch):
    from datetime import datetime
    import inject_fact_anchors as facts
    partial = {"date": "2026-10-31", "venue": "Dubbo", "race_no": "3",
               "finish": 1, "is_trial": False, "starters": 5, "partial": True}
    full = {**partial, "starters": 12, "partial": False}
    for records in ((partial, full), (full, partial)):
        entry = {"runs": []}
        for record in records:
            IDX._merge(entry, record)
        assert len(entry["runs"]) == 1
        monkeypatch.setattr(facts, "_sb_index_lookup", lambda names, as_of: IDX.lookup(names, index={"winner": entry}))
        monkeypatch.setattr(facts, "_AS_OF", "2026-12-10")
        result = facts.compute_form_lines_via_api([{"is_trial": False,
            "result_line": "1-Winner (57kg)", "finish_pos": 2,
            "date_dt": datetime(2026, 1, 1)}])
        assert "出 1 次: 1 勝" in result["table_lines"][0]
        assert len(result["evidence"]["rows"][0]["followups"]) == 1
