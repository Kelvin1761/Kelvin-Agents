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


def syd(hh: int, mm: int = 0, ss: int = 0):
    """DAY 當日悉尼時間（有時區）。唔用真「今日」：時鐘一律經 B._now 換走。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.fromisoformat(DAY).replace(hour=hh, minute=mm, second=ss, tzinfo=ZoneInfo("Australia/Sydney"))


SEAL_CLOCK = syd(10, 5, 30)                  # 早更封存嗰刻：快照（10:05）之後、開跑之前


def meeting(root: Path, venue: str = "Randwick", *, analysed: bool = True, races: int = 1) -> Path:
    folder = root / f"{DAY} {venue} Race 1-{races}"
    folder.mkdir()
    for race in range(1, races + 1):
        if analysed:
            (folder / f"Race_{race}_Auto_Analysis.md").write_text(ANALYSIS, encoding="utf-8")
        (folder / f"{venue} Race {race} Racecard.md").write_text(
            "".join(f"{i}. Horse {i} ({i})\n" for i in range(1, 10)), encoding="utf-8")
        write_odds(folder, PRICES, race=race)
    (folder / "Odds.json").write_text('{"snapshots": []}')
    # I398：冇開跑時間唔准封，所以每個場次都要有時間表（同 sportsbet_race_times 一樣用 epoch）
    (folder / "Race_Start_Times.json").write_text(json.dumps({"races": {
        str(race): int(syd(12, race).timestamp()) for race in range(1, races + 1)}}))
    return folder


FULL = [4, 1, 2, 3, 5, 6, 7, 8, 9]          # Alpha 冠、Bravo 第七


class SealTestCase(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(B, "SEALED_SINCE", DAY)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(B, "_now", return_value=SEAL_CLOCK)
        self.clock = patcher.start()
        self.addCleanup(patcher.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        patcher = mock.patch.object(wongchoi_paths, "AU_RACING", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)
        self._seal_tmp = tempfile.TemporaryDirectory()        # I429 落注價封存：唔准寫真資料根
        self.addCleanup(self._seal_tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"WC_BET_PRICE_SEAL_ROOT": self._seal_tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def issue(self, problems=None):
        return B.bet_list(DAY, "last", seal=True, problems=problems)


class IssueTests(SealTestCase):
    def test_meeting_read_error_does_not_hide_other_sealed_slips(self):
        a = meeting(self.root, "Flemington")
        b = meeting(self.root, "Randwick")
        original = B._racecard
        def read(folder, race):
            if folder == b:
                raise OSError("讀唔到")
            return original(folder, race)
        problems = []
        with mock.patch.object(B, "_racecard", side_effect=read):
            text = self.issue(problems)
        self.assertIn("Flemington", text)
        self.assertTrue((a / B.SLIP_NAME).exists())
        self.assertFalse((b / B.SLIP_NAME).exists())
        self.assertTrue(problems)

    def test_pending_meeting_seal_stat_failure_does_not_block_other_issue(self):
        good = meeting(self.root, "Flemington")
        bad = meeting(self.root, "Randwick")
        (bad / ".analysis_pending").touch()
        original = Path.stat
        def stat(path, *args, **kwargs):
            if path == bad / B.SLIP_NAME:
                raise OSError("故障")
            return original(path, *args, **kwargs)
        problems = []
        with mock.patch.object(Path, "stat", stat):
            text = self.issue(problems)
        self.assertIn("Flemington", text)
        self.assertTrue((good / B.SLIP_NAME).exists())
        self.assertTrue(problems)

    def test_transient_odds_error_and_missing_card_do_not_seal(self):
        folder = meeting(self.root, races=2)
        original = Path.read_text
        count = 0
        def read(path, *args, **kwargs):
            nonlocal count
            if path == folder / "odds_history.json":
                count += 1
                if count == 1:
                    raise OSError("暫時讀唔到")
            return original(path, *args, **kwargs)
        problems = []
        with mock.patch.object(Path, "read_text", read):
            self.assertIsNone(self.issue(problems))
        self.assertTrue(problems)
        self.assertFalse((folder / B.SLIP_NAME).exists())
        (folder / "Randwick Race 2 Racecard.md").unlink()
        problems = []
        self.assertIsNone(self.issue(problems))
        self.assertTrue(problems)
        self.assertFalse((folder / B.SLIP_NAME).exists())
        (folder / "Randwick Race 2 Racecard.md").write_text("".join(f"{i}. Horse {i} ({i})\n" for i in range(1, 10)))
        self.assertIn("R2", self.issue())

    def test_stat_failure_isolated_and_preview_does_not_read_card_twice(self):
        meeting(self.root, "Flemington")
        bad = meeting(self.root, "Randwick")
        original = Path.exists
        def exists(path):
            if path == bad / B.SLIP_NAME:
                raise OSError("讀唔到")
            return original(path)
        problems = []
        with mock.patch.object(Path, "exists", exists):
            self.assertIn("Flemington", self.issue(problems))
        self.assertTrue(problems)
        with mock.patch.object(B, "_racecard", side_effect=OSError("唔應該讀")):
            self.assertIn("Randwick", B.bet_list(DAY, "first"))

    def test_odds_file_read_once_per_meeting(self):
        folder = meeting(self.root, races=2)
        original = Path.read_text
        count = 0
        def read(path, *args, **kwargs):
            nonlocal count
            if path == folder / "odds_history.json":
                count += 1
                if count > 1:
                    raise FileNotFoundError("暫時消失")
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, "read_text", read):
            self.assertIn("R2", self.issue())
        self.assertEqual(count, 1)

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

    def test_first_issue_seals_bet_prices_once(self):
        from shared_wong_choi import bet_price_seal
        folder = meeting(self.root)
        self.issue()
        self.issue()                                   # 同日再出：用封存單，落注價唔會再寫
        seals, _ = bet_price_seal.load("au", DAY)
        self.assertEqual(sorted(seals), [f"{folder.name}|R1|#4", f"{folder.name}|R1|#7"])
        row = seals[f"{folder.name}|R1|#4"]
        self.assertEqual((row["price"], row["source"], row["side"]), (2.5, "sportsbet_place", "place"))
        self.assertEqual(row["quoted_at"], syd(10, 5).isoformat())
        self.assertEqual(row["start"], syd(12, 1).isoformat())
        self.assertEqual(row["model_version"], B.STRATEGY_VERSION)
        self.assertIn("missing", row["second_quote"])
        self.assertEqual({c["number"] for c in row["candidates"]}, {4, 7})

    def test_bet_price_seal_failure_never_blocks_issue(self):
        """診斷封存失敗只寫 log：唔入 problems（problems 非空會令 betting-seal failed、擋混合排名補算）。"""
        import contextlib
        import io
        from shared_wong_choi import bet_price_seal
        folder = meeting(self.root)
        problems, err = [], io.StringIO()
        with mock.patch.object(bet_price_seal, "seal", side_effect=OSError("寫唔到")), \
                contextlib.redirect_stderr(err):
            text = self.issue(problems)
        self.assertIn("R1 ①#4 Alpha @2.5", text)
        self.assertTrue((folder / B.SLIP_NAME).exists())
        self.assertEqual(problems, [])
        self.assertIn("落注價封存失敗", err.getvalue())

    def test_diagnostic_seal_and_stderr_failure_do_not_block_issue(self):
        from shared_wong_choi import bet_price_seal
        meeting(self.root)
        problems = []
        with mock.patch.object(bet_price_seal, "seal", side_effect=OSError("disk full")), \
                mock.patch("sys.stderr.write", side_effect=OSError("disk full")):
            text = self.issue(problems)
        self.assertIn("R1 ①#4 Alpha @2.5", text)
        self.assertEqual(problems, [])

    def test_bet_price_seal_failure_does_not_mark_betting_seal_failed(self):
        import au_daily_schedule as S
        import au_notify
        from shared_wong_choi import bet_price_seal
        meeting(self.root)
        runlog = mock.MagicMock()
        runlog.notify_enabled = True
        runlog.data = {"meetings_processed": [], "races_added": []}
        with mock.patch.object(bet_price_seal, "seal", side_effect=OSError("寫唔到")), \
                mock.patch.object(au_notify, "push", return_value=[]):
            S.push_betting(runlog, DAY, "update", seal=True)
        steps = [c[0][:2] for c in runlog.step.call_args_list]
        self.assertNotIn(("betting-seal", "failed"), steps)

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

    def test_seal_failure_is_loud_and_blocks_issue(self):
        meeting(self.root)
        problems = []
        with mock.patch.object(B._seal_api(), "seal", side_effect=OSError("disk full")):
            text = self.issue(problems)
        self.assertTrue(text is None or "Alpha" not in text)
        self.assertTrue(any("封存失敗" in p for p in problems))

    def test_failed_seal_never_falls_back_to_legacy(self):
        folder = meeting(self.root)
        with mock.patch.object(B._seal_api(), "seal", side_effect=OSError("disk full")):
            self.issue([])
        (folder / "Race_Results_Reflector.md").write_text(results(FULL))
        data = B.settle_data(DAY)
        self.assertEqual(data["stake"], 0)
        self.assertTrue(data["pending"])
        self.assertNotIn(DAY, B.record_roi(DAY, path=self.root / "roi.json")["days"])

    def test_unopened_meeting_waits_for_prices(self):
        folder = meeting(self.root)
        (folder / "odds_history.json").unlink()
        self.assertIsNone(self.issue())
        self.assertFalse((folder / B.SLIP_NAME).exists())
        write_odds(folder, PRICES)
        self.assertIn("Alpha", self.issue())

    def test_zero_price_table_is_unopened(self):
        folder = meeting(self.root)
        (folder / "odds_history.json").unlink()
        write_odds(folder, {str(i): [0, 0] for i in range(1, 10)})
        self.assertIsNone(self.issue())
        self.assertFalse((folder / B.SLIP_NAME).exists())

    def test_stale_race_does_not_block_other_races(self):
        folder = meeting(self.root, races=2)
        (folder / "Race_Start_Times.json").write_text(json.dumps({"races": {
            "1": f"{DAY}T10:05:00+11:00", "2": f"{DAY}T10:06:00+11:00"}}))
        problems = []
        text = self.issue(problems)
        self.assertNotIn("R1 ①", text)
        self.assertIn("R2 ①", text)
        self.assertTrue(problems)

    def test_start_time_boundary_blocks_new_seal_but_accepts_earlier_price(self):
        folder = meeting(self.root)
        (folder / "Race_Start_Times.json").write_text(json.dumps({"races": {"1": f"{DAY}T10:05:00+11:00"}}))
        problems = []
        self.assertIsNone(self.issue(problems))
        self.assertFalse((folder / B.SLIP_NAME).exists())
        self.assertTrue(problems)
        (folder / "Race_Start_Times.json").write_text(json.dumps({"races": {"1": f"{DAY}T10:06:00+11:00"}}))
        self.assertIn("Alpha", self.issue())

    def _not_sealed(self, folder: Path, problems: list[str], why: str) -> None:
        self.assertFalse((folder / B.SLIP_NAME).exists())
        self.assertFalse((folder / B.SLIP_ATTEMPT).exists())      # 未試封：之後核實到仲可以再封
        self.assertTrue(any(why in p for p in problems), problems)

    def test_race_already_started_at_first_seal_is_not_sealed(self):
        """I398：價表喺開跑前攞，但封存嗰刻已經開跑 = 唔係賽前注單（12-06 模擬 21 注有 14 注係咁）。"""
        folder = meeting(self.root)                                # R1 12:01 開跑；快照 10:05
        self.clock.return_value = syd(12, 30)
        problems = []
        self.assertIsNone(self.issue(problems))
        self._not_sealed(folder, problems, "封存時已經開跑")

    def test_started_race_does_not_block_unstarted_races(self):
        folder = meeting(self.root, races=2)                      # R1 12:01、R2 12:02
        self.clock.return_value = syd(12, 1, 30)
        problems = []
        text = self.issue(problems)
        self.assertNotIn("R1 ①", text)
        self.assertIn("R2 ①", text)
        self.assertTrue(any("R1" in p and "封存時已經開跑" in p for p in problems))
        sealed = B._seal_api().load(folder / B.SLIP_NAME)["races"]
        self.assertEqual(sealed[0]["bets"], [])
        self.assertEqual(sealed[1]["bets"], [[4, "Alpha", 2.5], [7, "Bravo", 3.5]])

    def test_missing_or_timezone_less_start_is_unverified(self):
        for name, races in (("冇呢場", {}), ("冇時區", {"1": f"{DAY}T12:00:00"}),
                            ("唔係時間", {"1": True})):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                with mock.patch.object(wongchoi_paths, "AU_RACING", Path(tmp)):
                    folder = meeting(Path(tmp))
                    (folder / "Race_Start_Times.json").write_text(json.dumps({"races": races}))
                    problems = []
                    self.assertIsNone(self.issue(problems))
                    self._not_sealed(folder, problems, "未能核實係賽前")

    def test_unreadable_timetable_is_loud_and_retried_later(self):
        for broken in ("missing", "corrupt", "not_object"):
            with self.subTest(broken), tempfile.TemporaryDirectory() as tmp:
                with mock.patch.object(wongchoi_paths, "AU_RACING", Path(tmp)):
                    folder = meeting(Path(tmp))
                    table = folder / "Race_Start_Times.json"
                    good = table.read_text()
                    if broken == "missing":
                        table.unlink()
                    else:
                        table.write_text("{" if broken == "corrupt" else "[]")
                    problems = []
                    self.assertIsNone(self.issue(problems))
                    self._not_sealed(folder, problems, "開跑時間未核實")
                    table.write_text(good)
                    self.assertIn("R1 ①#4 Alpha @2.5", self.issue())

    def test_existing_seal_is_reused_and_settled_unchanged_after_jump(self):
        """已封存嘅單唔再重核：開跑後、時間表冇咗都照封存內容出文字同結算，數字唔變。"""
        folder = meeting(self.root)
        first = self.issue()
        before = (folder / B.SLIP_NAME).read_bytes()
        (folder / "Race_Start_Times.json").unlink()
        self.clock.return_value = syd(18)
        problems = []
        self.assertEqual(self.issue(problems), first)
        self.assertEqual(problems, [])
        self.assertEqual((folder / B.SLIP_NAME).read_bytes(), before)
        (folder / "Race_Results_Reflector.md").write_text(results(FULL), encoding="utf-8")
        data = B.settle_data(DAY)
        self.assertEqual((data["stake"], data["ret"], data["hits"], data["pending"]), (2.0, 2.5, 1, []))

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

    def test_unreadable_odds_keeps_existing_ledger(self):
        folder = self.sealed(results([4, 1, 2, 3, 6, 7, 8, 9]))
        odds = folder / "Odds.json"
        odds.write_text(json.dumps({"snapshots": [{"field": {"1": {"scratched": [5]}}}]}))
        ledger = self.root / "roi.json"
        before = B.record_roi(DAY, path=ledger)["days"][DAY]
        original = Path.read_text
        def read(path, *args, **kwargs):
            if path == odds:
                raise OSError("讀唔到")
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, "read_text", read):
            entry = B.record_roi(DAY, path=ledger)
        self.assertTrue(entry["pending"])
        self.assertEqual(entry["days"][DAY], before)

    def test_missing_previously_used_odds_keeps_existing_ledger(self):
        folder = self.sealed(results([4, 1, 2, 3, 6, 7, 8, 9]))
        odds = folder / "Odds.json"
        odds.write_text(json.dumps({"snapshots": [{"field": {"1": {"scratched": [5]}}}]}))
        ledger = self.root / "roi.json"
        before = B.record_roi(DAY, path=ledger)["days"][DAY]
        odds.unlink()
        entry = B.record_roi(DAY, path=ledger)
        self.assertTrue(entry["pending"])
        self.assertEqual(entry["days"][DAY], before)

    def test_missing_evidence_skips_affected_bets_until_restored(self):
        for missing in ("card", "empty_card", "odds"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as tmp:
                with mock.patch.object(wongchoi_paths, "AU_RACING", Path(tmp)):
                    folder = meeting(Path(tmp), races=2)
                    self.issue()
                    (folder / "Race_Results_Reflector.md").write_text(
                        results([4, 1, 2, 3, 6, 7, 8, 9]) + results(FULL, race=2))
                    card = folder / "Randwick Race 1 Racecard.md"
                    card.write_text(card.read_text().replace("5. Horse 5 (5)", "5. Horse 5 - status:Scratched"))
                    target = folder / "Odds.json" if missing == "odds" else card
                    original = target.read_text()
                    if missing == "empty_card":
                        target.write_text("")
                    else:
                        target.unlink()
                    ledger = Path(tmp) / "roi.json"
                    entry = B.record_roi(DAY, path=ledger)
                    self.assertIn(DAY, entry["pending"])
                    self.assertEqual(entry["days"].get(DAY, {}).get("bets", 0), 0 if missing == "odds" else 2)
                    target.write_text(original)
                    entry = B.record_roi(DAY, path=ledger)
                    self.assertNotIn(DAY, entry["pending"])
                    self.assertEqual(entry["days"][DAY]["bets"], 4)
                    self.assertAlmostEqual(entry["days"][DAY]["pnl"], 0.875)

    def test_partial_abandonment_missing_results_preserves_old_ledger(self):
        import au_timetable_evidence as T
        folder = meeting(self.root, races=2)
        self.issue()
        result = folder / "Race_Results_Reflector.md"
        result.write_text(results(FULL) + results(FULL, race=2))
        ledger = self.root / "roi.json"
        before = B.record_roi(DAY, path=ledger)["days"][DAY]
        result.unlink()
        with mock.patch.object(T, "confirmed_abandoned", return_value={1}), mock.patch.object(B, "_meeting_state", return_value="normal"):
            data = B.settle_data(DAY)
            self.assertTrue(data["read_errors"])
            entry = B.record_roi(DAY, path=ledger)
        self.assertIn(DAY, entry["pending"])
        self.assertEqual(entry["days"][DAY], before)

    def test_tie_crosses_possible_lower_place_boundary(self):
        self.sealed("## Race 1\n1st: #1 Horse\n2nd: #4 Alpha\n2nd: #7 Bravo\n4th: #2 Horse\n5th: #3 Horse\n6th: #5 Horse\n7th: #6 Horse\n")
        data = B.settle_data(DAY)
        self.assertEqual(len(data["pending"]), 2)
        self.assertEqual(data["stake"], 0)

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

    def test_conflicting_scratch_and_finish_does_not_refund_or_deduct(self):
        folder = self.sealed(results(FULL))
        (folder / "Odds.json").write_text(json.dumps({"snapshots": [{"field": {"1": {"scratched": [7]}}}]}))
        data = B.settle_data(DAY)
        self.assertEqual(data["refunds"], [])
        self.assertEqual([p[2] for p in data["pending"]], ["Bravo"])
        self.assertEqual(data["ret"], 2.5)

    def test_tied_first_affecting_one_place_is_pending(self):
        folder = self.sealed("## Race 1\n1st: #4 Alpha\n1st: #7 Bravo\n3rd: #1 Horse\n4th: #2 Horse\n")
        slip = B._seal_api().load(folder / B.SLIP_NAME)
        # 四匹出賽，只派一位
        with mock.patch.object(B._seal_api(), "load", return_value={**slip, "races": [{**slip["races"][0], "field": [1, 2, 4, 7]}]}):
            data = B.settle_data(DAY)
        self.assertEqual(len(data["pending"]), 2)
        self.assertEqual(data["stake"], 0)

    def test_tie_wholly_inside_places_is_settled(self):
        self.sealed("## Race 1\n1st: #1 Horse\n2nd: #4 Alpha\n2nd: #7 Bravo\n4th: #2 Horse\n5th: #3 Horse\n6th: #5 Horse\n7th: #6 Horse\n8th: #8 Horse\n9th: #9 Horse\n")
        data = B.settle_data(DAY)
        self.assertEqual((data["stake"], data["hits"], data["pending"]), (2, 2, []))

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
        from datetime import datetime
        from zoneinfo import ZoneInfo
        import au_timetable_evidence  # 確保 mock 前已載入，避免污染 isinstance
        with mock.patch("datetime.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 28, 1, tzinfo=ZoneInfo("Australia/Sydney"))
            data = B.settle_data(DAY)
        self.assertEqual(data["pending"], [])
        self.assertEqual(data["refunds"], [(1, "Alpha"), (1, "Bravo")])
        self.assertEqual((data["stake"], data["ret"]), (2.0, 2.5))

    def test_same_day_abandoned_is_not_yet_confirmed(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        folder = meeting(self.root, races=2)
        self.issue()
        self._timetable(folder, [1])
        import au_timetable_evidence  # 確保 mock 前已載入，避免污染 isinstance
        with mock.patch("datetime.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 27, 23, tzinfo=ZoneInfo("Australia/Sydney"))
            data = B.settle_data(DAY)
        self.assertEqual(data["refunds"], [])
        self.assertTrue(data["pending"])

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
        # unverified 只結歸檔核實嘅場號。
        marker.write_text(json.dumps({**doc, "settlement_state": "unverified", "races_with_results": [1]}))
        (folder / "Race_Results_Reflector.md").write_text(results(FULL), encoding="utf-8")
        self.assertEqual(B.settle_data(DAY)["pending"], [])


class LegacyTests(SealTestCase):
    def test_cutover_day_never_creates_a_seal(self):
        folder = meeting(self.root)
        with mock.patch.object(B, "SEALED_SINCE", "2026-12-28"):
            self.assertIsNotNone(self.issue())
            self.assertFalse((folder / B.SLIP_NAME).exists())
            (folder / "Race_Results_Reflector.md").write_text(results(FULL))
            self.assertNotIn("sealed", B.settle_data(DAY))

    def test_unsealed_day_settles_exactly_as_before(self):
        """冇封存 = 舊路：漏咗嘅注馬當退注、價表有而賽果冇嘅馬計扣減（同改之前逐數一樣）。"""
        folder = meeting(self.root)
        (folder / "Race_Results_Reflector.md").write_text(results([4, 1, 2, 3, 5, 6, 8, 9]), encoding="utf-8")
        with mock.patch.object(B, "SEALED_SINCE", "2026-12-28"):
            data = B.settle_data(DAY)
        self.assertEqual(set(data), {"rows", "stake", "ret", "refunds", "unsettled", "deducted",
                                     "stale_tags", "hits"})
        self.assertEqual(data["refunds"], [(1, "Bravo")])
        self.assertEqual((data["stake"], data["hits"]), (1.0, 1))
        self.assertAlmostEqual(data["ret"], 1 + 1.5 * (1 - (1 / 3.5) / 3))
        self.assertFalse((folder / B.SLIP_NAME).exists())


class RoiTests(SealTestCase):
    def test_first_read_failure_is_pending_and_never_writes_zero(self):
        folder = meeting(self.root)
        self.issue()
        (folder / "Race_Results_Reflector.md").write_text("")
        entry = B.record_roi(DAY, path=self.root / "roi.json")
        self.assertIn(DAY, entry["pending"])
        self.assertNotIn(DAY, entry["days"])
        self.assertFalse(entry["target_written"])

    def test_first_read_failure_keeps_successful_meeting_and_warns(self):
        good = meeting(self.root, "Flemington")
        bad = meeting(self.root, "Randwick")
        self.issue()
        (good / "Race_Results_Reflector.md").write_text(results(FULL))
        (bad / "Race_Results_Reflector.md").write_text("")
        entry = B.record_roi(DAY, path=self.root / "roi.json")
        self.assertEqual(entry["days"][DAY]["bets"], 2)
        self.assertIn(DAY, entry["pending"])
        text = B.settle(DAY)
        self.assertIn("已結算部分 ROI", text)
        self.assertNotIn("全日 ROI", text)
        self.assertIn("⏳", text)

    def test_cli_settle_never_shows_zero_roi_when_nothing_could_be_read(self):
        folder = meeting(self.root)
        self.issue()
        (folder / "Race_Results_Reflector.md").write_text("")
        text = B.settle(DAY)
        self.assertNotIn("ROI +0.0%", text)
        self.assertIn("⏳", text)

    def test_truncated_results_preserve_existing_row_then_retry(self):
        folder = meeting(self.root)
        self.issue()
        result = folder / "Race_Results_Reflector.md"
        complete = results(FULL)
        result.write_text(complete)
        ledger = self.root / "roi.json"
        before = B.record_roi(DAY, path=ledger)["days"][DAY]
        result.write_text(complete[:-8])
        entry = B.record_roi(DAY, path=ledger)
        self.assertEqual(entry["days"][DAY], before)
        self.assertIn(DAY, entry["pending"])
        result.write_text(complete)
        entry = B.record_roi(DAY, path=ledger)
        self.assertEqual(entry["days"][DAY], before)
        self.assertNotIn(DAY, entry["pending"])

    def test_empty_results_and_cancellation_read_error_keep_existing_row(self):
        folder = meeting(self.root)
        self.issue()
        result = folder / "Race_Results_Reflector.md"
        result.write_text(results(FULL))
        ledger = self.root / "roi.json"
        before = B.record_roi(DAY, path=ledger)["days"][DAY]
        result.write_text("")
        entry = B.record_roi(DAY, path=ledger)
        self.assertEqual(entry["days"][DAY], before)
        self.assertIn(DAY, entry["pending"])
        result.write_text(results(FULL))
        with mock.patch.object(B, "_meeting_state", side_effect=OSError("故障")):
            entry = B.record_roi(DAY, path=ledger)
        self.assertEqual(entry["days"][DAY], before)
        self.assertIn(DAY, entry["pending"])

    def test_timetable_os_error_preserves_old_row(self):
        import au_timetable_evidence as T
        from datetime import datetime
        folder = meeting(self.root)
        self.issue()
        (folder / "Race_Results_Reflector.md").write_text(results(FULL))
        ledger = self.root / "roi.json"
        before = B.record_roi(DAY, path=ledger)["days"][DAY]
        original = T.os.open
        def open_file(path, *args, **kwargs):
            if str(path) == "Race_Start_Times.json":
                raise OSError("故障")
            return original(path, *args, **kwargs)
        future = datetime(2027, 1, 2, tzinfo=T.SYD)
        real = T.confirmed_abandoned
        with mock.patch.object(T.os, "open", side_effect=open_file):
            with self.assertRaises(OSError):
                real(folder, future, strict=True)
            self.assertEqual(real(folder, future), set())
            with mock.patch.object(T, "confirmed_abandoned", side_effect=lambda f, n, **kw: real(f, future, **kw)):
                entry = B.record_roi(DAY, path=ledger)
        self.assertEqual(entry["days"][DAY], before)
        self.assertIn(DAY, entry["pending"])

    def test_duplicate_read_error_only_reported_once(self):
        folder = meeting(self.root)
        self.issue()
        (folder / "Race_Results_Reflector.md").write_text(results(FULL))
        ledger = self.root / "roi.json"
        B.record_roi(DAY, path=ledger)
        with mock.patch.object(B._seal_api(), "load", side_effect=OSError("故障")):
            entry = B.record_roi(DAY, path=ledger)
        self.assertEqual(len(entry["pending"][DAY]), 1)

    def test_archive_enumeration_failure_preserves_row(self):
        folder = meeting(self.root)
        self.issue()
        (folder / "Race_Results_Reflector.md").write_text(results(FULL))
        ledger = self.root / "roi.json"
        before = B.record_roi(DAY, path=ledger)["days"][DAY]
        original = os.scandir
        def scan(path):
            if Path(path) == self.root / "Archive":
                raise PermissionError("故障")
            return original(path)
        with mock.patch("os.scandir", side_effect=scan):
            entry = B.record_roi(DAY, path=ledger)
        self.assertEqual(entry["days"][DAY], before)
        self.assertIn(DAY, entry["pending"])

    def test_broken_seal_does_not_shrink_day_and_retries_after_week(self):
        ledger = self.root / "roi_board.json"
        folder = meeting(self.root)
        self.issue()
        (folder / "Race_Results_Reflector.md").write_text(results(FULL))
        self.assertEqual(B.record_roi(DAY, path=ledger)["days"][DAY]["bets"], 2)
        other = meeting(self.root, "Flemington")
        self.issue()
        (other / "Race_Results_Reflector.md").write_text(results(FULL))
        self.assertEqual(B.record_roi(DAY, path=ledger)["days"][DAY]["bets"], 4)
        os.chmod(other / B.SLIP_NAME, 0o644)
        (other / B.SLIP_NAME).write_text("broken")
        entry = B.record_roi("2027-01-05", path=ledger)
        self.assertIn(DAY, entry["pending"])
        self.assertEqual(entry["days"][DAY]["bets"], 4)

    def test_read_failure_preserves_old_row_even_if_other_bets_arrive(self):
        ledger = self.root / "roi.json"
        a = meeting(self.root, "Flemington")
        b = meeting(self.root, "Randwick")
        self.issue()
        (a / "Race_Results_Reflector.md").write_text(results(FULL))
        before = B.record_roi(DAY, path=ledger)["days"][DAY]
        (b / "Race_Results_Reflector.md").write_text(results(FULL))
        api = B._seal_api()
        original = api.load
        def read(path):
            if path == a / B.SLIP_NAME:
                raise OSError("故障")
            return original(path)
        with mock.patch.object(api, "load", side_effect=read):
            entry = B.record_roi(DAY, path=ledger)
        self.assertEqual(entry["days"][DAY], before)
        self.assertIn(DAY, entry["pending"])

    def test_unrelated_missing_odds_does_not_block_repeat(self):
        folder = meeting(self.root)
        self.issue()
        (folder / "Odds.json").write_text('{"snapshots": []}')
        (folder / "Race_Results_Reflector.md").write_text(results(FULL))
        unrelated = meeting(self.root, "Unrelated")
        (unrelated / "Odds.json").unlink()
        ledger = self.root / "roi.json"
        first = B.record_roi(DAY, path=ledger)
        second = B.record_roi(DAY, path=ledger)
        self.assertEqual(second["days"][DAY], first["days"][DAY])
        self.assertNotIn(DAY, second["pending"])

    def test_old_seal_stat_failure_is_isolated_by_day(self):
        folder = meeting(self.root)
        self.issue()
        (folder / "Race_Results_Reflector.md").write_text(results(FULL))
        original = Path.stat
        def stat(path, *args, **kwargs):
            if path == folder / B.SLIP_NAME:
                raise OSError("故障")
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, "stat", stat):
            entry = B.record_roi("2027-01-05", path=self.root / "roi.json")
        self.assertIn(DAY, entry["pending"])
        self.assertIn("2027-01-05", entry["days"])

    def test_missing_seal_cannot_shrink_ledger(self):
        ledger = self.root / "roi_board.json"
        a = meeting(self.root)
        b = meeting(self.root, "Flemington")
        self.issue()
        for folder in (a, b):
            (folder / "Race_Results_Reflector.md").write_text(results(FULL))
        self.assertEqual(B.record_roi(DAY, path=ledger)["days"][DAY]["bets"], 4)
        (b / B.SLIP_NAME).unlink()
        entry = B.record_roi(DAY, path=ledger)
        self.assertEqual(entry["days"][DAY]["bets"], 4)
        self.assertIn(DAY, entry["pending"])

    def test_old_sealed_read_failure_does_not_block_other_days(self):
        ledger = self.root / "roi_board.json"
        a = meeting(self.root)
        self.issue()
        (a / "Race_Results_Reflector.md").write_text(results(FULL))
        B.record_roi(DAY, path=ledger)
        original = Path.read_text
        def read(path, *args, **kwargs):
            if path == a / "Race_Results_Reflector.md":
                raise OSError("broken")
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, "read_text", read):
            entry = B.record_roi("2027-01-05", path=ledger)
        self.assertIn(DAY, entry["pending"])
        self.assertEqual(entry["days"][DAY]["bets"], 2)
        self.assertIn("2027-01-05", entry["days"])

    def test_legacy_read_failure_does_not_block_other_days(self):
        ledger = self.root / "roi_board.json"
        with mock.patch.object(B, "ROI_SINCE", "2026-12-25"):
            original = B.settle_data
            def settle(day, **kwargs):
                if day == "2026-12-26":
                    raise OSError("讀唔到舊賽果")
                return original(day, **kwargs)
            with mock.patch.object(B, "settle_data", side_effect=settle):
                entry = B.record_roi(DAY, path=ledger)
        self.assertIn("2026-12-26", entry["pending"])
        self.assertIn(DAY, entry["days"])

    def test_partial_day_retried_after_week_and_completes(self):
        ledger = self.root / "roi_board.json"
        folder = meeting(self.root)
        self.issue()
        result = folder / "Race_Results_Reflector.md"
        result.write_text(results([4, 1, 2, 3, 5, 6, 8, 9]))
        self.assertIn(DAY, B.record_roi(DAY, path=ledger)["pending"])
        result.write_text(results(FULL))
        entry = B.record_roi("2027-01-05", path=ledger)
        self.assertNotIn(DAY, entry["pending"])
        self.assertEqual(entry["days"][DAY]["bets"], 2)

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
        self.sent = fake_notify.push.call_args_list
        return calls, runlog

    def test_only_actual_sydney_day_without_override_can_seal(self):
        import au_daily_schedule as S
        from datetime import date
        args = mock.Mock(skip_deploy=False, today=None)
        with mock.patch.object(S, "local_today", return_value=date.fromisoformat(DAY)):
            self.assertTrue(S._seal_morning_day(DAY, args))
            self.assertFalse(S._seal_morning_day("2026-12-28", args))
            args.today = DAY
            self.assertFalse(S._seal_morning_day(DAY, args))
            args.today = None
            args.skip_deploy = True
            self.assertFalse(S._seal_morning_day(DAY, args))

    def test_only_the_official_morning_update_seals_and_problems_are_loud(self):
        calls, runlog = self._push("update", seal=True)
        self.assertEqual(calls, [("last", {"seal": True, "problems": ["X：封存失敗"], "included_meetings": []})])
        runlog.warn.assert_called_once()
        self.assertEqual(len(self.sent), 1)

    def test_unsealed_update_is_never_sent_as_a_slip(self):
        """I398：非當日正式早更（--today 重播、--skip-deploy）冇封存，唔准發未封存紙上單。"""
        calls, runlog = self._push("update")
        self.assertEqual(calls, [])
        self.assertEqual(self.sent, [])
        self.assertEqual(runlog.step.call_args[0][:2], ("betting-push", "skipped"))

    def test_pending_warning_counts_issues_not_bets(self):
        import au_daily_schedule as S
        runlog = mock.MagicMock()
        fake_bet, fake_roi = mock.MagicMock(), mock.MagicMock()
        fake_bet.record_roi.return_value = {"pending": {DAY: [(DAY, None, "全場", "封存遺失"), (DAY, None, "全日", "保留舊帳")]}, "day": DAY, "latest": {"bets": 0}}
        with mock.patch.dict(sys.modules, {"au_betting": fake_bet, "wongchoi_roi": fake_roi}):
            S.push_roi_board(runlog, DAY)
        self.assertIn("2 項未結算問題", runlog.warn.call_args[0][0])

    def test_pending_old_day_not_rewritten_does_not_publish(self):
        import au_daily_schedule as S
        runlog = mock.MagicMock()
        fake_bet, fake_roi = mock.MagicMock(), mock.MagicMock()
        fake_bet.record_roi.return_value = {"pending": {DAY: [(DAY, None, "全日", "讀唔到")]},
                                            "day": DAY, "latest": {"bets": 2}, "target_written": False}
        with mock.patch.dict(sys.modules, {"au_betting": fake_bet, "wongchoi_roi": fake_roi}):
            S.push_roi_board(runlog, DAY)
        fake_roi.publish.assert_not_called()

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

class RegressionExtraTests(SealTestCase):
    def test_missing_complete_race_preserves_ledger_and_retry(self):
        folder = meeting(self.root, races=2)
        self.issue()
        result = folder / 'Race_Results_Reflector.md'
        complete = results(FULL, race=1) + results(FULL, race=2)
        result.write_text(complete)
        ledger = self.root / 'roi.json'
        before = B.record_roi(DAY, path=ledger)['days'][DAY]
        result.write_text(results(FULL, race=1))
        entry = B.record_roi(DAY, path=ledger)
        self.assertFalse(entry['target_written'])
        self.assertEqual(entry['days'][DAY], before)
        self.assertTrue(entry['pending'])
        result.write_text(complete)
        self.assertEqual(B.record_roi(DAY, path=ledger)['days'][DAY], before)

    def test_nonfinish_variants_and_contradiction(self):
        folder = meeting(self.root)
        self.issue()
        path = folder / 'Race_Results_Reflector.md'
        for position in ('-4th', '0', 'FF', 'PU', 'LR'):
            with self.subTest(position=position):
                path.write_text(results([4, 1, 2, 3, 5, 6, 8, 9]) + f'{position}: #7 Bravo\n')
                self.assertEqual((B.settle_data(DAY)['stake'], B.settle_data(DAY)['pending']), (2, []))
        path.write_text(results(FULL) + 'FF: #7 Bravo\n')
        self.assertTrue(B.settle_data(DAY)['pending'])

    def test_duplicate_race_headers_are_unverified(self):
        folder = meeting(self.root)
        self.issue()
        (folder / 'Race_Results_Reflector.md').write_text(results(FULL) + results(FULL[::-1]))
        data = B.settle_data(DAY)
        self.assertEqual(data['stake'], 0)
        self.assertTrue(data['pending'])

    def test_nonfinisher_is_started_loser_not_missing(self):
        folder = meeting(self.root)
        self.issue()
        body = results([4, 1, 2, 3, 5, 6, 8, 9]) + '-7rd: #7 Bravo\n'
        (folder / 'Race_Results_Reflector.md').write_text(body)
        data = B.settle_data(DAY)
        self.assertEqual((data['stake'], data['hits'], data['pending']), (2, 1, []))


def test_deferred_meeting_is_excluded_from_official_issue():
    import au_daily_schedule as S
    runlog = mock.MagicMock()
    runlog.notify_enabled = True
    runlog.data = {'meetings_processed': [
        {'meeting': f'{DAY} Randwick Race 1-1', 'status': 'refresh_deferred'},
        {'meeting': f'{DAY} Flemington Race 1-1', 'status': 'rescored'}]}
    fake_bet, fake_notify = mock.MagicMock(), mock.MagicMock()
    fake_bet.bet_list.return_value = None
    with mock.patch.dict(sys.modules, {'au_betting': fake_bet, 'au_notify': fake_notify}):
        S.push_betting(runlog, DAY, 'update', seal=True)
    assert fake_bet.bet_list.call_args.kwargs['exclude_meetings'] == {f'{DAY} Randwick Race 1-1'}
    assert runlog.warn.called


def test_unverified_archive_race_never_settles():
    from au_research_evidence import SETTLEMENT_STATUS_NAME, SETTLEMENT_STATUS_SCHEMA
    with mock.patch.object(B, 'SEALED_SINCE', DAY), mock.patch.object(B, '_now', return_value=SEAL_CLOCK):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = meeting(root)
            with mock.patch.object(wongchoi_paths, 'AU_RACING', root):
                B.bet_list(DAY, 'last', seal=True)
                (folder / 'Race_Results_Reflector.md').write_text('## Race 1\n1st: #4 Alpha\n')
                (folder / SETTLEMENT_STATUS_NAME).write_text(json.dumps({
                    'schema_version': SETTLEMENT_STATUS_SCHEMA, 'event_id': folder.name,
                    'settlement_state': 'unverified', 'races_with_results': []}))
                data = B.settle_data(DAY)
                assert data['stake'] == 0
                assert data['pending']


def test_republish_only_reuses_existing_seals():
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(B, 'SEALED_SINCE', DAY), mock.patch.object(B, '_now', return_value=SEAL_CLOCK):
        root = Path(tmp)
        first = meeting(root, 'Flemington')
        with mock.patch.object(wongchoi_paths, 'AU_RACING', root):
            B.bet_list(DAY, 'last', seal=True)
            second = meeting(root, 'Randwick')
            text = B.bet_list(DAY, 'last', seal=True, reuse_only=True)
            assert 'Flemington' in text
            assert 'Randwick' not in text
            assert (first / B.SLIP_NAME).exists()
            assert not (second / B.SLIP_NAME).exists()


def test_scheduled_date_is_accepted_only_on_current_day():
    import au_daily_schedule as S
    from datetime import date
    from types import SimpleNamespace
    args = SimpleNamespace(today='2026-12-28', scheduled_date=True, skip_deploy=False)
    with mock.patch.object(S, 'local_today', return_value=date(2026, 12, 28)):
        assert S._seal_morning_day('2026-12-28', args)
        assert not S._seal_morning_day('2026-12-27', args)
        args.scheduled_date = False
        assert not S._seal_morning_day('2026-12-28', args)


def test_deferred_survives_skipped_analysis_until_real_retry():
    import au_daily_schedule as S
    runlog = mock.MagicMock()
    name = f"{DAY} Randwick Race 1-1"
    runlog.data = {"meetings_processed": [
        {"meeting": name, "status": status} for status in
        ("rescored", "refresh_deferred", "skipped_already_analysed")]}
    assert name in S._failed_meeting_names(runlog)
    runlog.data["meetings_processed"].append({"meeting": name, "status": "rescored"})
    assert name not in S._failed_meeting_names(runlog)


def test_roi_partial_results_progress_without_losing_previous_settlement():
    with mock.patch.object(B, "SEALED_SINCE", DAY), mock.patch.object(B, "_now", return_value=SEAL_CLOCK):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(wongchoi_paths, "AU_RACING", root):
                folder = meeting(root, races=3)
                B.bet_list(DAY, "last", seal=True)
                result = folder / "Race_Results_Reflector.md"
                ledger = root / "roi.json"
                result.write_text(results(FULL, race=1))
                first = B.record_roi(DAY, path=ledger)
                assert first["days"][DAY]["bets"] == 2
                result.write_text(results(FULL, race=1) + results(FULL, race=2))
                second = B.record_roi(DAY, path=ledger)
                assert second["target_written"]
                assert second["days"][DAY]["bets"] == 4
                result.write_text(results(FULL, race=2) + results(FULL, race=3))
                third = B.record_roi(DAY, path=ledger)
                assert not third["target_written"]
                assert third["days"][DAY] == second["days"][DAY]
                result.write_text(results(FULL, race=1) + results(FULL, race=2) + results(FULL, race=3))
                assert B.record_roi(DAY, path=ledger)["days"][DAY]["bets"] == 6


def test_unverified_race_allows_verified_new_results_without_losing_old():
    with mock.patch.object(B, "SEALED_SINCE", DAY), mock.patch.object(B, "_now", return_value=SEAL_CLOCK):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(wongchoi_paths, "AU_RACING", root):
                folder = meeting(root, races=3)
                B.bet_list(DAY, "last", seal=True)
                result = folder / "Race_Results_Reflector.md"
                ledger = root / "roi.json"
                r1, r2 = results(FULL, race=1), results(FULL, race=2)
                result.write_text(r1)
                first = B.record_roi(DAY, path=ledger)
                assert first["days"][DAY]["bets"] == 2
                result.write_text(r1 + r2 + '## Race 3\n1st: #1 Alpha\n')
                second = B.record_roi(DAY, path=ledger)
                assert second["target_written"]
                assert second["days"][DAY]["bets"] == 4
                assert DAY in second["pending"]
                result.write_text(r2 + '## Race 3\n1st: #1 Alpha\n')
                third = B.record_roi(DAY, path=ledger)
                assert not third["target_written"]
                assert third["days"][DAY] == second["days"][DAY]
                result.write_text(r1 + r2 + results(FULL, race=3))
                assert B.record_roi(DAY, path=ledger)["days"][DAY]["bets"] == 6


def test_deferred_only_cleared_by_complete_unchanged_refresh():
    import au_daily_schedule as S
    runlog = mock.MagicMock()
    name = f"{DAY} Randwick Race 1-1"
    entries = [{"meeting": name, "status": "refresh_deferred"}]
    runlog.data = {"meetings_processed": entries}
    for completeness in (None, False):
        entries.append({"meeting": name, "status": "unchanged", "refresh_complete": completeness})
        assert name in S._failed_meeting_names(runlog)
    entries.append({"meeting": name, "status": "unchanged", "refresh_complete": True})
    assert name not in S._failed_meeting_names(runlog)
    entries.append({"meeting": name, "status": "refresh_deferred"})
    assert name in S._failed_meeting_names(runlog)


def test_partial_analysis_retry_can_seal_completed_meeting():
    import au_daily_schedule as S
    import au_notify
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(B, 'SEALED_SINCE', DAY), \
            mock.patch.object(B, '_now', return_value=SEAL_CLOCK):
        root = Path(tmp)
        folder = meeting(root, 'Dalby')
        name = folder.name
        runlog = mock.MagicMock()
        runlog.notify_enabled = True
        runlog.data = {
            'meetings_processed': [{'meeting': name, 'status': 'analysed_partial'},
                                   {'meeting': name, 'status': 'analysed'}],
            'races_added': [{'meeting': name, 'complete': False},
                            {'meeting': name, 'complete': True}],
        }
        with mock.patch.object(wongchoi_paths, 'AU_RACING', root), \
                mock.patch.object(au_notify, 'push', return_value=[]):
            S.push_betting(runlog, DAY, 'update', seal=True)
        assert (folder / B.SLIP_NAME).exists()
        assert name not in S._failed_meeting_names(runlog)


def test_partial_retry_exclusion_tracks_latest_state_and_missing_status():
    import au_daily_schedule as S
    runlog = mock.MagicMock()
    name = f'{DAY} Dalby Race 1-8'
    alias = f'{DAY} Dalby'
    added = [{'meeting': name, 'complete': False}]
    entries = [{'meeting': alias, 'status': 'analysed_partial'}]
    runlog.data = {'meetings_processed': entries, 'races_added': added}
    assert name in S._failed_meeting_names(runlog)
    added.append({'meeting': name, 'complete': True})
    assert name in S._failed_meeting_names(runlog)  # contradictory: status still partial
    entries.append({'meeting': alias, 'status': 'analysed'})
    assert name not in S._failed_meeting_names(runlog)
    entries.append({'meeting': alias, 'status': 'refresh_deferred'})
    assert name in S._failed_meeting_names(runlog)
    entries.clear()
    added.pop()
    assert name in S._failed_meeting_names(runlog)
    entries.append({'meeting': alias, 'status': 'skipped_already_analysed'})
    assert name in S._failed_meeting_names(runlog)
    added.append({'meeting': name, 'complete': True})
    assert name not in S._failed_meeting_names(runlog)
