#!/usr/bin/env python3
"""夜班中途取消記錄（方向 A）：Race_Abandoned_Evening.json 寫入同 confirmed_abandoned 讀取。

全部喺暫存資料夾砌場次，唔讀寫 ~/WongChoiData，唔出網。
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock as mock
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import au_daily_schedule as S  # noqa: E402
import au_timetable_evidence as T  # noqa: E402

SYD = ZoneInfo("Australia/Sydney")
DAY = "2026-12-27"
NAME = f"{DAY} Randwick Race 1-3"
NEXT_DAY = datetime(2026, 12, 28, 9, tzinfo=SYD)
IDS = {1: 501, 2: 502, 3: 503}


def epoch(hour):
    return int(datetime(2026, 12, 27, hour, tzinfo=SYD).timestamp())


def original(abandoned=(), venue="Randwick"):
    """早更寫嘅 Race_Start_Times.json：R3 當時仲有開跑時間。"""
    return {"source": "sportsbet-allracing", "venue": venue, "fetched_at": f"{DAY}T09:00:00.000000+11:00",
            "races": {str(n): epoch(12 + n) for n in IDS if n not in abandoned},
            "abandoned": list(abandoned),
            "events": {str(n): {"id": i, "sky": "1"} for n, i in IDS.items()}}


def evening(abandoned=(3,), fetched=f"{DAY}T19:30:00.000000+11:00", ids=IDS):
    return {"source": "sportsbet-allracing", "venue": "Randwick", "fetched_at": fetched,
            "events": {str(n): {"id": i} for n, i in ids.items()}, "abandoned": list(abandoned)}


def payload(status3="B", ids=IDS, extra=(), before=()):
    """extra／before：額外 event（排喺正常 event 後面／前面），用嚟砌同場號重複。"""
    events = [{"raceNumber": n, "id": i, "startTime": epoch(12 + n),
               "statusCode": status3 if n == 3 else "R"} for n, i in ids.items()]
    events = [*before, *events, *extra]
    return {"dates": [{"meetingDate": epoch(0), "sections": [{"raceType": "horse", "meetings": [
        {"name": "Randwick", "regionName": "Australia", "isInternational": False,
         "className": "Horses - Aus/NZ", "events": events}]}]}]}


def results(*races):
    return "".join(f"## Race {n}\n1st: #1 Horse\n" for n in races)


class Log:
    def __init__(self):
        self.warnings, self.steps, self.data = [], [], {}

    def warn(self, message):
        self.warnings.append(str(message))

    def step(self, *args, **kwargs):
        self.steps.append((args, kwargs))

    def error(self, *args, **kwargs):
        self.warnings.append(str(args))


class Clock(datetime):
    fixed = datetime(2026, 12, 27, 19, 30, tzinfo=SYD)

    @classmethod
    def now(cls, tz=None):
        return cls.fixed.astimezone(tz) if tz else cls.fixed.replace(tzinfo=None)


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.folder = self.root / NAME
        self.folder.mkdir()
        self.board = self.folder / S.RACE_START_TIMES_FILE
        self.board.write_text(json.dumps(original(), ensure_ascii=False, indent=1), encoding="utf-8")
        self.late = self.folder / T.EVENING_ABANDONED_FILE

    def tearDown(self):
        self._tmp.cleanup()

    def put_evening(self, doc):
        self.late.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")


class WriterTests(Base):
    def run_step(self, fetch, *, today=date(2026, 12, 27), deadline=5.0, clock=Clock):
        log = Log()
        with mock.patch.object(S, "AU_RACING", self.root), \
                mock.patch.object(S, "local_today", return_value=today), \
                mock.patch.object(S, "api_day_meetings", side_effect=fetch) as api, \
                mock.patch.object(S, "datetime", clock):
            S.step_evening_abandoned(log, date(2026, 12, 27), deadline=deadline)
        return log, api

    @staticmethod
    def serve(doc):
        def fetch(runlog, day, observation=None):
            observation.update(doc)
            return ["Randwick"]
        return fetch

    def test_afternoon_abandonment_is_recorded_then_confirmed(self):
        before = self.board.read_bytes()
        (self.folder / "Race_Results_Reflector.md").write_text(results(1, 2), encoding="utf-8")
        log, _ = self.run_step(self.serve(payload()))
        written = json.loads(self.late.read_text(encoding="utf-8"))
        self.assertEqual(written["abandoned"], [3])
        self.assertEqual(written["events"], {str(n): {"id": i} for n, i in IDS.items()})
        self.assertEqual(written["fetched_at"][:10], DAY)
        self.assertEqual(self.board.read_bytes(), before)          # 原檔位元組完全冇變
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), {3})
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY, strict=True), {3})
        self.assertEqual(log.warnings, [])

    def test_event_ids_mismatch_is_not_written(self):
        before = self.board.read_bytes()
        log, _ = self.run_step(self.serve(payload(ids={1: 501, 2: 502, 3: 999})))
        self.assertFalse(self.late.exists())
        self.assertTrue(any("對唔上" in w for w in log.warnings))
        self.assertEqual(self.board.read_bytes(), before)

    def test_missing_race_in_fetch_is_not_written(self):
        log, _ = self.run_step(self.serve(payload(ids={1: 501, 3: 503})))
        self.assertFalse(self.late.exists())
        self.assertTrue(log.warnings)

    def test_fetch_after_midnight_is_not_written(self):
        class Late(Clock):
            fixed = datetime(2026, 12, 28, 0, 5, tzinfo=SYD)
        self.run_step(self.serve(payload()), clock=Late)
        self.assertFalse(self.late.exists())

    def test_fetch_error_only_warns(self):
        def boom(runlog, day, observation=None):
            raise RuntimeError("network")
        with mock.patch.object(threading, "excepthook"):
            log, _ = self.run_step(boom)
        self.assertFalse(self.late.exists())
        self.assertTrue(any("攞唔到" in w for w in log.warnings))

    def test_fetch_timeout_only_warns_and_late_reply_is_ignored(self):
        release = threading.Event()

        def slow(runlog, day, observation=None):
            release.wait(5)
            observation.update(payload())
        log, _ = self.run_step(slow, deadline=0.05)
        release.set()
        self.assertFalse(self.late.exists())
        self.assertTrue(any("逾時" in w for w in log.warnings))

    def test_rerun_after_reinstatement_clears_old_evidence(self):
        (self.folder / "Race_Results_Reflector.md").write_text(results(1, 2), encoding="utf-8")
        self.run_step(self.serve(payload()))
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), {3})
        self.run_step(self.serve(payload(status3="R")))
        self.assertEqual(json.loads(self.late.read_text(encoding="utf-8"))["abandoned"], [])
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), set())

    def test_late_thread_completion_never_writes(self):
        """逾時之後 thread 真係行完（payload 已填好），之後都唔可以有檔出現。"""
        release, finished = threading.Event(), threading.Event()
        before = self.board.read_bytes()

        def slow(runlog, day, observation=None):
            release.wait(5)
            observation.update(payload())
            runlog.warn("遲到")          # 只會入 detached log
            finished.set()
        log, _ = self.run_step(slow, deadline=0.05)
        warnings_at_return = list(log.warnings)
        self.assertTrue(any("逾時" in w for w in warnings_at_return))
        release.set()
        self.assertTrue(finished.wait(5))
        time.sleep(0.1)
        self.assertFalse(self.late.exists())
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()),
                         sorted([S.RACE_START_TIMES_FILE]))
        self.assertEqual(self.board.read_bytes(), before)
        self.assertEqual(log.warnings, warnings_at_return)          # 真 runlog 冇被遲到嘅 thread 掂

    def test_duplicate_race_number_is_not_written_in_either_order(self):
        """同場號有兩個 event：B 喺前定喺後，合併都會令取消狀態同保留 ID 唔係同一筆。"""
        cancelled = {"raceNumber": 3, "id": 503, "startTime": epoch(15), "statusCode": "B"}
        other = {"raceNumber": 3, "id": 999, "startTime": epoch(15), "statusCode": "R"}
        cases = {
            "B-first": payload(status3="R", ids={1: 501, 2: 502}, before=[cancelled], extra=[other]),
            "B-last": payload(status3="R", ids={1: 501, 2: 502}, before=[other], extra=[cancelled]),
            "same-id-B-last": payload(status3="R", ids={1: 501, 2: 502, 3: 503}, extra=[cancelled]),
            "same-id-B-first": payload(status3="R", ids={1: 501, 2: 502, 3: 503}, before=[cancelled]),
        }
        before = self.board.read_bytes()
        for label, doc in cases.items():
            with self.subTest(label):
                log, _ = self.run_step(self.serve(doc))
                self.assertFalse(self.late.exists())
                self.assertTrue(any("核對唔過" in w for w in log.warnings), log.warnings)
                self.assertEqual(self.board.read_bytes(), before)

    def test_duplicate_event_id_across_races_is_not_written(self):
        log, _ = self.run_step(self.serve(payload(ids={1: 501, 2: 502, 3: 502})))
        self.assertFalse(self.late.exists())
        self.assertTrue(log.warnings)

    def test_one_unreadable_meeting_does_not_stop_the_others(self):
        other = self.root / f"{DAY} Rosehill Race 1-3"
        other.mkdir()
        real = T.meeting_id

        def flaky(name):
            if "Rosehill" in name:
                raise OSError("unreadable")
            return real(name)
        with mock.patch.object(T, "meeting_id", side_effect=flaky):
            log, _ = self.run_step(self.serve(payload()))
        self.assertEqual(json.loads(self.late.read_text(encoding="utf-8"))["abandoned"], [3])
        self.assertFalse((other / T.EVENING_ABANDONED_FILE).exists())
        self.assertTrue(any("Rosehill" in w and "略過" in w for w in log.warnings))

    def test_unreadable_results_sheet_does_not_stop_the_others(self):
        other = self.root / f"{DAY} Rosehill Race 1-3"
        other.mkdir()
        (other / "Race_Results_Reflector.md").write_text(results(1), encoding="utf-8")
        real = Path.read_text

        def flaky(path, *args, **kwargs):
            if path.parent == other and path.name == "Race_Results_Reflector.md":
                raise PermissionError("denied")
            return real(path, *args, **kwargs)
        with mock.patch.object(Path, "read_text", flaky):
            log, _ = self.run_step(self.serve(payload()))
        self.assertTrue(self.late.exists())
        self.assertTrue(any("Rosehill" in w for w in log.warnings))

    def test_past_day_is_not_processed(self):
        log, api = self.run_step(self.serve(payload()), today=date(2026, 12, 28))
        api.assert_not_called()
        self.assertFalse(self.late.exists())

    def test_meeting_with_full_results_is_not_fetched(self):
        (self.folder / "Race_Results_Reflector.md").write_text(results(1, 2, 3), encoding="utf-8")
        _, api = self.run_step(self.serve(payload()))
        api.assert_not_called()
        self.assertFalse(self.late.exists())

    def test_evening_card_survives_a_failing_step(self):
        class Reached(Exception):
            pass
        args = mock.Mock(skip_review=False, no_archive=False)
        with mock.patch.object(S, "step_au_tabicl_paper_health"), \
                mock.patch.object(S, "step_evening_abandoned", side_effect=RuntimeError("x")), \
                mock.patch.object(S, "step_review_archive", side_effect=Reached), \
                mock.patch.object(S, "_seal_evening_paper"):
            with self.assertRaises(Reached):
                S._evening_card(Log(), args, date(2026, 12, 27))


class ReaderTests(Base):
    def test_result_for_that_race_rejects(self):
        self.put_evening(evening())
        (self.folder / "Race_Results_Reflector.md").write_text(results(1, 2, 3), encoding="utf-8")
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), set())

    def test_next_day_fetch_rejects(self):
        self.put_evening(evening(fetched="2026-12-28T00:10:00.000000+11:00"))
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), set())

    def test_event_mismatch_rejects(self):
        self.put_evening(evening(ids={1: 501, 2: 502, 3: 999}))
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), set())

    def test_illegal_race_number_rejects(self):
        for bad in ([4], [3, 3], [True], ["3"], []):
            self.put_evening(evening(abandoned=bad))
            self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), set(), bad)

    def test_broken_or_missing_file_is_no_evidence_even_strict(self):
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY, strict=True), set())
        for broken in ("{", "[]", json.dumps({**evening(), "extra": 1}), json.dumps(evening())[:-5]):
            self.put_evening(broken)
            self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), set())
            self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY, strict=True), set())

    def test_invalid_original_is_not_rescued(self):
        self.board.write_text(json.dumps(original(venue="Rosehill")), encoding="utf-8")
        self.put_evening(evening())
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), set())
        doc = original()
        doc["fetched_at"] = "2026-12-26T09:00:00.000000+11:00"      # 原檔唔係當日抓
        self.board.write_text(json.dumps(doc), encoding="utf-8")
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), set())

    def test_original_evidence_unchanged_and_merged(self):
        self.board.write_text(json.dumps(original(abandoned=(1,))), encoding="utf-8")
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), {1})
        self.put_evening(evening(abandoned=(3,)))
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), {1, 3})
        # 新檔嗰場有賽果：只係新檔作廢，原檔證據照舊
        (self.folder / "Race_Results_Reflector.md").write_text(results(2, 3), encoding="utf-8")
        self.assertEqual(T.confirmed_abandoned(self.folder, NEXT_DAY), {1})

    def test_same_day_still_not_confirmed(self):
        self.put_evening(evening())
        self.assertEqual(T.confirmed_abandoned(self.folder, datetime(2026, 12, 27, 23, tzinfo=SYD)), set())

    def test_refresh_seal_never_reads_evening_file(self):
        for race in range(1, 21):
            patterns = (*S._au_race_evidence_patterns(race), S.RACE_START_TIMES_FILE)
            self.assertFalse(any(Path(T.EVENING_ABANDONED_FILE).match(p) for p in patterns))

    def test_seal_validation_path_never_opens_evening_file(self):
        """封存驗證實際行一次（時間表讀取、狀態判斷、封存時間表轉換），記錄所有開檔路徑。"""
        import builtins
        self.put_evening(evening())
        opened = []
        real_open, real_text, real_bytes, real_popen = (
            builtins.open, Path.read_text, Path.read_bytes, Path.open)

        def spy(real):
            def inner(target, *args, **kwargs):
                opened.append(Path(target).name)
                return real(target, *args, **kwargs)
            return inner
        raw = self.board.read_bytes()
        captured = datetime(2026, 12, 27, 9, tzinfo=SYD)
        with mock.patch.object(builtins, "open", spy(real_open)), \
                mock.patch.object(Path, "read_text", spy(real_text)), \
                mock.patch.object(Path, "read_bytes", spy(real_bytes)), \
                mock.patch.object(Path, "open", spy(real_popen)):
            for race in (1, 2, 3):
                S._race_start_status(self.folder, race, now=captured)
                list(p for pattern in S._au_race_evidence_patterns(race)
                     for p in self.folder.glob(pattern))
            S._sealed_race_start_times(self.folder, captured, raw)
            S.bounded_regular_read(self.folder / S.RACE_START_TIMES_FILE)
        self.assertIn(S.RACE_START_TIMES_FILE, opened)          # 驗證路徑確實有行
        self.assertNotIn(T.EVENING_ABANDONED_FILE, opened)


if __name__ == "__main__":
    unittest.main()
