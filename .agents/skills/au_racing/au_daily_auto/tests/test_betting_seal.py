#!/usr/bin/env python3
"""AU-2：早更正式出單封存注單，結算照封存；I379 漏馬唔等於退注；ROI 未結算唔當 0。

全部喺暫存資料夾砌場次，唔讀寫 ~/WongChoiData。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (HERE.parents[4], HERE.parents[3] / "scripts", HERE.parents[2],       # repo 根、.agents/scripts、skills
           HERE.parents[2] / "shared_racing" / "scripts", HERE.parent):         # wongchoi_roi、au_daily_auto
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import au_betting as B  # noqa: E402
import wongchoi_paths  # noqa: E402

DAY = "2026-12-27"
ANALYSIS = """## 全場綜合戰力排名
| 排名 | 馬號 | 馬名 | 分 |
|---|---|---|---|
| 1 | 4 | Alpha | 80 |
| 2 | 7 | Bravo | 70 |

| 出馬數 | 9 |
"""
PRICES = {**{str(i): [10.0, 3.0] for i in range(1, 10)},
          "4": [6.0, 2.5], "7": [9.0, 3.5], "5": [8.0, 4.0]}


def write_odds(folder: Path, prices: dict, when: str = f"{DAY}T10:05:00|morning-refresh", race: int = 1) -> None:
    path = folder / "odds_history.json"
    hist = json.loads(path.read_text()) if path.exists() else {}
    hist.setdefault(str(race), {})[when] = prices
    path.write_text(json.dumps(hist), encoding="utf-8")


def results(order: list[int], extra: str = "", race: int = 1) -> str:
    suffix = {1: "st", 2: "nd", 3: "rd"}
    lines = [f"{p}{suffix.get(p, 'th')}: #{n} Horse {n} SP$5.00" for p, n in enumerate(order, 1)]
    return f"## Race {race}\n" + "\n".join(lines) + "\n" + extra


def meeting(root: Path, venue: str = "Randwick", *, analysed: bool = True, races: int = 1) -> Path:
    folder = root / f"{DAY} {venue} Race 1-{races}"
    folder.mkdir()
    for race in range(1, races + 1):
        if analysed:
            (folder / f"Race_{race}_Auto_Analysis.md").write_text(ANALYSIS, encoding="utf-8")
        (folder / f"{venue} Race {race} Racecard.md").write_text(
            "".join(f"{i}. Horse {i} ({i})\n" for i in range(1, 10)), encoding="utf-8")
        write_odds(folder, PRICES, race=race)
    return folder


FULL = [4, 1, 2, 3, 5, 6, 7, 8, 9]          # Alpha 冠、Bravo 第七


class SealTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        patcher = mock.patch.object(wongchoi_paths, "AU_RACING", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)

    def issue(self, problems=None):
        return B.bet_list(DAY, "last", seal=True, problems=problems)


class IssueTests(SealTestCase):
    def test_normal_day_seals_once_and_settles_from_the_seal(self):
        folder = meeting(self.root)
        text = self.issue()
        self.assertIn("R1 ①#4 Alpha @2.5", text)
        self.assertIn("R1 ②#7 Bravo @3.5", text)
        slip = B._seal_api().load(folder / B.SLIP_NAME)
        race = slip["races"][0]
        self.assertEqual(slip["meeting"], folder.name)
        self.assertEqual(slip["strategy"], B.STRATEGY_VERSION)
        self.assertEqual(race["bets"], [[4, "Alpha", 2.5], [7, "Bravo", 3.5]])
        self.assertEqual(race["field"], list(range(1, 10)))
        self.assertEqual(race["places"], 3)
        self.assertEqual(race["prices"]["5"], [8.0, 4.0])       # 成場價表都封咗
        (folder / "Race_Results_Reflector.md").write_text(results(FULL), encoding="utf-8")
        data = B.settle_data(DAY)
        self.assertTrue(data["sealed"])
        self.assertEqual(data["pending"], [])
        self.assertEqual((data["stake"], data["ret"], data["hits"]), (2.0, 2.5, 1))

    def test_preview_never_seals(self):
        folder = meeting(self.root)
        self.assertIn("Alpha", B.bet_list(DAY, "last"))
        self.assertIn("Alpha", B.bet_list(DAY, "first"))
        self.assertFalse((folder / B.SLIP_NAME).exists())
        with self.assertRaises(ValueError):
            B.bet_list(DAY, "first", seal=True)

    def test_same_day_rerun_reuses_the_seal_and_never_swaps_bets(self):
        folder = meeting(self.root)
        self.issue()
        before = (folder / B.SLIP_NAME).read_bytes()
        # 午間價變：Alpha 位賠跌到 1.5，重新揀就唔會落佢
        write_odds(folder, {**PRICES, "4": [3.0, 1.5]}, when=f"{DAY}T12:00:00|morning-refresh")
        self.assertNotIn("①#4 Alpha @", B.bet_list(DAY, "last"))       # 預覽照睇最新價
        again = self.issue()
        self.assertIn("R1 ①#4 Alpha @2.5", again)
        self.assertEqual((folder / B.SLIP_NAME).read_bytes(), before)

    def test_batched_issue_seals_each_meeting_when_it_first_goes_out(self):
        a = meeting(self.root, "Randwick")
        b = meeting(self.root, "Flemington", analysed=False)       # 第一轉未分析完：唔出、唔封
        first = self.issue()
        self.assertIn("Randwick", first)
        self.assertNotIn("Flemington", first)
        self.assertFalse((b / B.SLIP_NAME).exists())
        sealed_a = (a / B.SLIP_NAME).read_bytes()
        (b / "Race_1_Auto_Analysis.md").write_text(ANALYSIS, encoding="utf-8")
        second = self.issue()
        self.assertIn("Randwick", second)
        self.assertIn("Flemington", second)
        self.assertTrue((b / B.SLIP_NAME).exists())
        self.assertEqual((a / B.SLIP_NAME).read_bytes(), sealed_a)
        for f in (a, b):
            (f / "Race_Results_Reflector.md").write_text(results(FULL), encoding="utf-8")
        data = B.settle_data(DAY)
        self.assertEqual((data["stake"], data["hits"], data["pending"]), (4.0, 2, []))

    def test_seal_failure_is_loud_but_still_issues(self):
        meeting(self.root)
        problems = []
        with mock.patch.object(B._seal_api(), "seal", side_effect=OSError("disk full")):
            text = self.issue(problems)
        self.assertIn("Alpha", text)
        self.assertTrue(any("封存失敗" in p for p in problems))

    def test_broken_seal_file_is_loud_and_leaves_the_day_pending(self):
        folder = meeting(self.root)
        self.issue()
        path = folder / B.SLIP_NAME
        os.chmod(path, 0o644)
        path.write_text(path.read_text().replace("2.5", "9.5"), encoding="utf-8")
        problems = []
        text = self.issue(problems)
        self.assertTrue(text is None or "Randwick" not in text)       # 唔准用新價換注
        self.assertTrue(any("讀唔到" in p for p in problems))
        (folder / "Race_Results_Reflector.md").write_text(results(FULL), encoding="utf-8")
        data = B.settle_data(DAY)
        self.assertEqual(data["stake"], 0.0)
        self.assertIn("封存檔讀唔到", data["pending"][0][3])


class SettleTests(SealTestCase):
    def sealed(self, result_text: str) -> Path:
        folder = meeting(self.root)
        self.issue()
        (folder / "Race_Results_Reflector.md").write_text(result_text, encoding="utf-8")
        return folder

    def test_other_horse_missing_does_not_block_the_bets(self):
        """真賽果約 14% 場次漏咗其他馬：注嗰匹有名次就照結，漏咗嗰匹唔當退出、唔扣減。"""
        self.sealed(results([4, 1, 2, 3, 6, 7, 8, 9]))          # 冇 #5、冇退出證據
        data = B.settle_data(DAY)
        self.assertEqual((data["stake"], data["ret"], data["pending"], data["refunds"]), (2.0, 2.5, [], []))

    def test_place_count_unknown_only_blocks_the_borderline_finish(self):
        self.sealed(results([1, 2, 7, 4, 3, 6]))                 # 封存 9 匹派三個位；賽果得 6 匹 = 派兩個位
        data = B.settle_data(DAY)
        self.assertEqual([(x[2], x[3][:4]) for x in data["pending"]], [("Bravo", "跑第 3")])
        self.assertEqual((data["stake"], data["ret"]), (1.0, 0.0))   # Alpha 第四：點計都輸

    def test_bet_horse_missing_without_evidence_is_pending(self):
        self.sealed(results([4, 1, 2, 3, 5, 6, 8, 9]))          # 冇 #7（Bravo）
        data = B.settle_data(DAY)
        self.assertEqual(data["refunds"], [])
        self.assertEqual((data["stake"], data["ret"]), (1.0, 2.5))   # Alpha 照結
        self.assertEqual([x[2] for x in data["pending"]], ["Bravo"])
        self.assertIn("冇退出證據", data["pending"][0][3])

    def test_day_with_nothing_settled_is_not_written_as_zero(self):
        self.sealed(results([1, 2, 3, 5, 6, 8, 9]))              # 兩注都唔見
        entry = B.record_roi(DAY, path=self.root / "roi_board.json")
        self.assertIn(DAY, entry["pending"])
        self.assertNotIn(DAY, entry["days"])

    def test_racecard_scratching_deducts_the_winner(self):
        folder = self.sealed(results([4, 1, 2, 3, 6, 7, 8, 9]))
        card = folder / "Randwick Race 1 Racecard.md"
        card.write_text(card.read_text().replace("5. Horse 5 (5)", "5. Horse 5 - status:Scratched"))
        data = B.settle_data(DAY)
        ded = (1 / 4.0) / 3                                       # 9→8 匹仍派三位
        self.assertEqual(data["pending"], [])
        self.assertEqual(data["stake"], 2.0)
        self.assertAlmostEqual(data["ret"], 1 + 1.5 * (1 - ded))
        self.assertEqual(data["deducted"][0][:2], (1, "Alpha"))

    def test_odds_scratching_of_bet_horse_is_a_refund_with_deduction(self):
        folder = self.sealed(results([4, 1, 2, 3, 5, 6, 8, 9]))
        (folder / "Odds.json").write_text(json.dumps({"snapshots": [
            {"captured_at": f"{DAY}T12:00:00+11:00", "field": {"1": {"runners": list(range(1, 10)), "scratched": [7]}}}]}))
        data = B.settle_data(DAY)
        self.assertEqual(data["refunds"], [(1, "Bravo")])
        self.assertEqual(data["stake"], 1.0)
        self.assertAlmostEqual(data["ret"], 1 + 1.5 * (1 - (1 / 3.5) / 3))

    def test_result_listing_a_scratching_counts_as_evidence(self):
        self.sealed(results([4, 1, 2, 3, 6, 7, 8, 9], extra="#5 Horse 5 Scratched\n"))
        data = B.settle_data(DAY)
        self.assertEqual(data["pending"], [])
        self.assertEqual(data["stake"], 2.0)

    def _timetable(self, folder: Path, abandoned: list[int], strict: bool = True) -> None:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        epoch = int(datetime(2026, 12, 27, 15, 0, tzinfo=ZoneInfo("Australia/Sydney")).timestamp())
        doc = {"races": {"2": epoch}, "abandoned": abandoned}
        if strict:                                    # 同 sportsbet_race_times 寫出嚟嘅格式一樣
            doc.update(source="sportsbet-allracing", venue="Randwick", fetched_at=f"{DAY}T09:00:00+11:00",
                       events={"1": {"id": 11}, "2": {"id": 12}})
        (folder / "Race_Start_Times.json").write_text(json.dumps(doc))

    def test_abandoned_race_refunds_its_bets_and_settles_the_rest(self):
        folder = meeting(self.root, races=2)
        self.issue()
        self._timetable(folder, [1])
        (folder / "Race_Results_Reflector.md").write_text(results(FULL, race=2), encoding="utf-8")
        data = B.settle_data(DAY)
        self.assertEqual(data["pending"], [])
        self.assertEqual(data["refunds"], [(1, "Alpha"), (1, "Bravo")])
        self.assertEqual((data["stake"], data["ret"]), (2.0, 2.5))

    def test_abandoned_list_without_full_evidence_stays_pending(self):
        folder = meeting(self.root, races=2)
        self.issue()
        self._timetable(folder, [1], strict=False)    # 淨係有 abandoned、冇來源／場地／event：唔算證據
        (folder / "Race_Results_Reflector.md").write_text(results(FULL, race=2), encoding="utf-8")
        data = B.settle_data(DAY)
        self.assertEqual(data["refunds"], [])
        self.assertEqual([p[1] for p in data["pending"]], [1, 1])
        self.assertIn("未有賽果", data["pending"][0][3])

    def test_sealed_meeting_later_marked_pending_is_still_settled(self):
        folder = meeting(self.root)
        self.issue()
        (folder / ".analysis_pending").write_text("")
        (folder / "Race_Results_Reflector.md").write_text(results(FULL), encoding="utf-8")
        data = B.settle_data(DAY)
        self.assertEqual((data["stake"], data["hits"], data["pending"]), (2.0, 1, []))

    def test_void_meeting_marker_refunds_and_unverified_stays_pending(self):
        from au_research_evidence import SETTLEMENT_STATUS_NAME, SETTLEMENT_STATUS_SCHEMA
        folder = meeting(self.root)
        self.issue()
        marker = folder / SETTLEMENT_STATUS_NAME
        doc = {"schema_version": SETTLEMENT_STATUS_SCHEMA, "event_id": folder.name, "settlement_state": "void"}
        marker.write_text(json.dumps(doc))
        self.assertIsNone(B.settle_data(DAY))                    # 整個場次取消：全部退注 = 真零注日
        ledger = self.root / "roi_board.json"
        entry = B.record_roi(DAY, path=ledger)
        self.assertEqual(entry["pending"], {})
        self.assertEqual(entry["days"][DAY]["bets"], 0)
        os.unlink(ledger)
        marker.write_text(json.dumps({**doc, "settlement_state": "unverified"}))
        self.assertIn("逾期未核實", B.settle_data(DAY)["pending"][0][3])
        # unverified 只掛冇賽果嘅場：有賽果照結
        (folder / "Race_Results_Reflector.md").write_text(results(FULL), encoding="utf-8")
        self.assertEqual(B.settle_data(DAY)["pending"], [])


class LegacyTests(SealTestCase):
    def test_unsealed_day_settles_exactly_as_before(self):
        """冇封存 = 舊路：漏咗嘅注馬當退注、價表有而賽果冇嘅馬計扣減（同改之前逐數一樣）。"""
        folder = meeting(self.root)
        (folder / "Race_Results_Reflector.md").write_text(results([4, 1, 2, 3, 5, 6, 8, 9]), encoding="utf-8")
        data = B.settle_data(DAY)
        self.assertEqual(set(data), {"rows", "stake", "ret", "refunds", "unsettled", "deducted",
                                     "stale_tags", "hits"})
        self.assertEqual(data["refunds"], [(1, "Bravo")])
        self.assertEqual((data["stake"], data["hits"]), (1.0, 1))
        self.assertAlmostEqual(data["ret"], 1 + 1.5 * (1 - (1 / 3.5) / 3))
        self.assertFalse((folder / B.SLIP_NAME).exists())


class RoiTests(SealTestCase):
    def test_mixed_days_never_shrink_and_pending_is_written_once_settled(self):
        import wongchoi_roi
        ledger = self.root / "roi_board.json"
        old = {"bets": 3, "hits": 1, "stake": 3.0, "pnl": -1.0}
        wongchoi_roi.record_days("au", {"2026-12-20": old}, day="2026-12-20", since=B.ROI_SINCE, path=ledger)
        folder = meeting(self.root)
        self.issue()
        (folder / "Race_Results_Reflector.md").write_text(results([1, 2, 3, 5, 6, 8, 9]), encoding="utf-8")
        entry = B.record_roi(DAY, path=ledger)
        self.assertIn(DAY, entry["pending"])
        self.assertNotIn(DAY, entry["days"])
        self.assertNotEqual(entry["day"], DAY)                   # 板上「最近結算日」唔指住未結算日（唔顯示成 0 注）
        self.assertEqual(entry["days"]["2026-12-20"], wongchoi_roi.make_row(**old))
        self.assertEqual(entry["cumulative"]["bets"], 3)
        (folder / "Race_Results_Reflector.md").write_text(results([4, 1, 2, 3, 5, 6, 8, 9]), encoding="utf-8")
        entry = B.record_roi(DAY, path=ledger)                   # 一注結到、一注未：結到嗰注照入
        self.assertIn(DAY, entry["pending"])
        self.assertEqual((entry["day"], entry["days"][DAY]["bets"], entry["cumulative"]["bets"]), (DAY, 1, 4))
        (folder / "Race_Results_Reflector.md").write_text(results(FULL), encoding="utf-8")
        entry = B.record_roi(DAY, path=ledger)
        self.assertEqual(entry["pending"], {})
        self.assertEqual(entry["days"][DAY]["bets"], 2)
        self.assertEqual(entry["days"]["2026-12-20"], wongchoi_roi.make_row(**old))
        self.assertEqual(entry["cumulative"]["bets"], 5)


class SchedulePushTests(unittest.TestCase):
    def _push(self, mode, **kw):
        import au_daily_schedule as S
        runlog = mock.MagicMock()
        runlog.notify_enabled = True
        calls = []

        def bet_list(day, which="first", **kwargs):
            calls.append((which, kwargs))
            if kwargs.get("seal"):
                kwargs["problems"].append("X：封存失敗")
            return "slip"
        fake_bet = mock.MagicMock()
        fake_bet.bet_list = bet_list
        fake_notify = mock.MagicMock()
        fake_notify.push.return_value = ["telegram: ok"]
        with mock.patch.dict(sys.modules, {"au_betting": fake_bet, "au_notify": fake_notify}):
            S.push_betting(runlog, DAY, mode, **kw)
        return calls, runlog

    def test_only_the_official_morning_update_seals_and_problems_are_loud(self):
        calls, runlog = self._push("update", seal=True)
        self.assertEqual(calls, [("last", {"seal": True, "problems": ["X：封存失敗"]})])
        runlog.warn.assert_called_once()
        calls, runlog = self._push("update")                  # 冇 seal（例如 --skip-deploy）：照舊唔封
        self.assertEqual(calls, [("last", {})])
        runlog.warn.assert_not_called()

    def test_pending_day_is_loud_and_not_published(self):
        import au_daily_schedule as S
        runlog = mock.MagicMock()
        fake_bet, fake_roi = mock.MagicMock(), mock.MagicMock()
        fake_bet.record_roi.return_value = {"pending": {DAY: [(f"{DAY} Randwick Race 1-1", 1, "Alpha", "對唔上")]},
                                            "day": "2026-12-26", "latest": {"bets": 3}}
        with mock.patch.dict(sys.modules, {"au_betting": fake_bet, "wongchoi_roi": fake_roi}):
            S.push_roi_board(runlog, DAY)
        self.assertIn("未結算", runlog.warn.call_args[0][0])
        fake_roi.publish.assert_not_called()
        self.assertEqual(runlog.step.call_args[0][:2], ("roi-board", "skipped"))


if __name__ == "__main__":
    unittest.main()
