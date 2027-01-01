"""AU 每日排程 runner 嘅純函數測試。

呢度只測**判斷**，唔測抽取／評分／發佈（嗰啲已經有自己嘅 suite）。judgement
出錯嘅代價唔對稱：
  - 場地狀況 parse 錯 → 用錯 going 評分，靜靜咁錯。
  - 馬場配錯 → 拉一個馬場嘅場地狀況入另一個馬場。
  - snapshot 場次數數錯 → 「10 場」同「空馬場」睇落一樣，驗證形同虛設。
  - 「有冇實質變動」判斷錯 → 每晚無謂重評分，或者退出馬冇人理。
"""
from __future__ import annotations

import contextlib
import json
import os
from datetime import date
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import au_daily_schedule as S  # noqa: E402
from wongchoi_paths import au_historical_results_csv  # noqa: E402


def test_push_status_disabled_and_other_outlets(monkeypatch):
    monkeypatch.setenv("WC_TELEGRAM_DISABLE", " YES ")
    assert S._push_status(["telegram: skipped (disabled)"]) == "skipped"
    assert S._push_status(["telegram: skipped (disabled)", "ntfy: ok"]) == "ok"
    monkeypatch.delenv("WC_TELEGRAM_DISABLE")
    assert S._push_status(["telegram: skipped (disabled)"]) == "ok"
    assert S._push_status([]) == "no-outlet"
    assert S._push_status(["telegram(…1234): ok", "telegram(…4321): timed out"]) == "failed"


def setUpModule():
    """把測試嘅 log 引去 tmp。冇呢個嘅話 `log()` 會寫入生產
    `logs/au_daily_schedule.log` —— 實測污染過一個正在跑嘅晚更 run。"""
    global _LOG_TMP
    _LOG_TMP = tempfile.TemporaryDirectory()
    os.environ["WC_AU_SCHED_LOG_DIR"] = _LOG_TMP.name


def tearDownModule():
    os.environ.pop("WC_AU_SCHED_LOG_DIR", None)
    _LOG_TMP.cleanup()


class TestCorpusArchiveGuard(unittest.TestCase):
    def test_other_venue_on_same_day_is_not_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AU_Historical_Raw_Race_Results.csv").write_text(
                "Date,Track,Race\n2026-10-20,Kyneton,1\n", encoding="utf-8")
            with unittest.mock.patch.object(S, "AU_RACING", root):
                keys = S.corpus_meeting_keys()
        self.assertFalse(S.corpus_contains_meeting(keys, "2026-10-20", "Grafton"))
        self.assertTrue(S.corpus_contains_meeting(keys, "2026-10-20", "Kyneton"))
        self.assertFalse(S.corpus_contains_meeting(keys, "2026-10-21", "Kyneton"))

    def test_aliases_and_course_qualifiers_stay_protected(self):
        keys = {("2026-10-20", S._venue_key("Mount Isa")),
                ("2026-10-20", S._venue_key("bet365 Park Geelong"))}
        self.assertTrue(S.corpus_contains_meeting(keys, "2026-10-20", "Mt Isa"))
        self.assertTrue(S.corpus_contains_meeting(keys, "2026-10-20", "Geelong"))

    def test_missing_or_unknown_track_keeps_date_wide_protection(self):
        for column in ("", "Unknown", "N/A"):
            with self.subTest(track=column), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "AU_Historical_Raw_Race_Results.csv").write_text(
                    f"Date,Track,Race\n2026-10-20,{column},1\n", encoding="utf-8")
                with unittest.mock.patch.object(S, "AU_RACING", root):
                    keys = S.corpus_meeting_keys()
                self.assertTrue(S.corpus_contains_meeting(keys, "2026-10-20", "Grafton"))

    def test_review_only_protects_the_meeting_with_corpus_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runlog = S.RunLog("evening", S.date(2026, 10, 20),
                              root / "run.json", notify=False)
            folders = {venue: root / f"2026-10-20 {venue} Race 1-8"
                       for venue in ("Grafton", "Kyneton")}
            board = [{"key": f"2026-10-20|{venue}", "date": "2026-10-20",
                      "venue": venue} for venue in folders]
            with unittest.mock.patch.object(S, "dashboard_au_meetings", return_value=board), \
                 unittest.mock.patch.object(S, "unreviewed_local_meetings", return_value=[]), \
                 unittest.mock.patch.object(S, "corpus_meeting_keys",
                                            return_value={("2026-10-20", "kyneton")}), \
                 unittest.mock.patch.object(S, "find_meeting_dir",
                                            side_effect=lambda day, venue: folders[venue]), \
                 unittest.mock.patch.object(S, "review_one_meeting",
                                            return_value={"archived": True, "races": [1]}) as review:
                archived = S.step_review_archive(runlog, S.date(2026, 10, 20))
            review.assert_called_once_with(runlog, folders["Grafton"], no_archive=False,
                                           today=S.date(2026, 10, 20))
            self.assertEqual(archived, [folders["Grafton"].name])
            self.assertTrue(any(m["meeting"] == folders["Kyneton"].name
                                and m["status"] == "archive_blocked_corpus"
                                for m in runlog.data["meetings_processed"]))


class TestGoing(unittest.TestCase):
    def test_api_and_page_formats(self):
        self.assertEqual(S.normalise_going("Soft (5)"), "Soft 5")
        self.assertEqual(S.normalise_going("Good 4"), "Good 4")
        self.assertEqual(S.normalise_going("heavy10"), "Heavy 10")
        self.assertEqual(S.normalise_going("Synthetic"), "Synthetic")
        self.assertEqual(S.normalise_going("Good 25"), "Good")
        self.assertEqual(S.normalise_going("Good 29°C"), "Good")

    def test_rubbish_is_empty_not_guessed(self):
        # 認唔到就要回空，唔可以亂猜 —— 落一個錯 going 落去評分，比冇 going 差。
        self.assertEqual(S.normalise_going(""), "")
        self.assertEqual(S.normalise_going(None), "")
        self.assertEqual(S.normalise_going("Unknown"), "")
        self.assertEqual(S.normalise_going("W"), "")


class TestVenueMatch(unittest.TestCase):
    AU = ["Belmont", "Canterbury", "Cranbourne", "Doomben", "Hobart",
          "Murray Bridge"]

    def test_sponsored_gold_coast_poly_matches_exact_surface(self):
        self.assertEqual(S.match_venue("aquis_park_gold_coast_poly",
                                      ["Gold Coast", "Gold Coast Poly"]),
                         "Gold Coast Poly")

    def test_poly_never_falls_back_to_turf(self):
        for slug in ("aquis_park_gold_coast_poly", "gold_coast_poly"):
            self.assertIsNone(S.match_venue(slug, ["Gold Coast"]))

    def _plan(self, slug, venue, n):
        return {"slug": slug, "venue": venue, "meetingId": slug,
                "races": [str(i) for i in range(n)], "going": ""}

    def test_two_slugs_on_one_venue_keep_the_exact_name(self):
        """2026-11-03：sunshine_coast（7）同 sunshine_coast_poly（5）都配到 Sunshine Coast。"""
        turf = self._plan("sunshine_coast", "Sunshine Coast", 7)
        poly = self._plan("sunshine_coast_poly", "Sunshine Coast", 5)
        other = self._plan("doomben", "Doomben", 10)
        kept, dropped = S.drop_venue_collisions([poly, other, turf])
        self.assertEqual(kept, [other, turf])
        self.assertEqual(dropped, ["sunshine_coast_poly"])

    def test_collision_without_exact_name_uses_api_race_count(self):
        a = self._plan("kensington", "Randwick-Kensington", 8)
        b = self._plan("kensington_x", "Randwick-Kensington", 6)
        starts = {"Randwick-Kensington": {"races": {str(i): 0 for i in range(1, 9)}}}
        kept, dropped = S.drop_venue_collisions([a, b], starts)
        self.assertEqual(kept, [a])
        self.assertEqual(dropped, ["kensington_x"])

    def test_unresolvable_collision_drops_both(self):
        """分唔開就唔揀 —— 之後 unclaimed 檢查會報呢個馬場冇分析。"""
        a = self._plan("kensington", "Randwick-Kensington", 8)
        b = self._plan("kensington_x", "Randwick-Kensington", 8)
        kept, dropped = S.drop_venue_collisions([a, b])
        self.assertEqual(kept, [])
        self.assertEqual(dropped, ["kensington", "kensington_x"])

    def test_exact_and_abbreviated(self):
        self.assertEqual(S.match_venue("belmont", self.AU), "Belmont")
        # 索引頁用縮寫，API 出全名。
        self.assertEqual(S.match_venue("murray_bdge", self.AU), "Murray Bridge")

    def test_abbreviations_on_either_side_still_match(self):
        # 2026-08-06 實測：索引頁出 `mount_isa`，API 出 `Mt Isa` —— 三步配對全部
        # 唔中，一個真澳洲場次被當海外剔走，靜靜咁冇分析。
        self.assertEqual(S.match_venue("mount_isa", ["Mt Isa", "Gosford"]), "Mt Isa")
        self.assertEqual(S.match_venue("mt_isa", ["Mount Isa"]), "Mount Isa")
        self.assertEqual(S.match_venue("saint_arnaud", ["St Arnaud"]), "St Arnaud")

    def test_beaumont_slug_is_newcastle(self):
        # 2026-10-26、2026-12-08：sportsbetform 用 `beaumont`，API 叫 Newcastle，成日冇分析。
        self.assertEqual(S.match_venue("beaumont", ["Newcastle", "Ballina"]), "Newcastle")
        self.assertIsNone(S.match_venue("beaumont", ["Ballina"]))

    def test_overseas_meetings_are_rejected(self):
        # 2026-08-05 索引頁 12 個場次，一半係英國／愛爾蘭／南非／加拿大。
        # 2026-08-06 索引頁嗰批：kempton / newmarket / sligo / vaal / yarmouth
        for slug in ("lingfield", "pontefract", "roscommon", "kenilworth",
                     "brighton", "assiniboia_downs", "kempton", "newmarket",
                     "sligo", "vaal", "yarmouth"):
            self.assertIsNone(S.match_venue(slug, self.AU), slug)

    def test_a_compound_api_name_matches_on_one_component(self):
        # 2026-09-09 實測：索引頁出 `kensington`，API 出 `Randwick-Kensington`。
        # 相等／前綴／第一個 token 三步全部唔中（`"Randwick-Kensington".split()[0]`
        # 係成串連號嘅名，唔係 `Randwick`），於是**悉尼市區一個賽日**俾當海外
        # 場次剔走，而個 run 照樣報 `ok` / `pending: 0`。
        api = ["Belmont", "Devonport", "Ipswich", "Murray Bridge",
               "Randwick-Kensington", "Sandown"]
        self.assertEqual(S.match_venue("kensington", api), "Randwick-Kensington")
        self.assertEqual(S.match_venue("randwick", api), "Randwick-Kensington")
        # 之前配得中嘅唔可以退步。
        self.assertEqual(S.match_venue("belmont", api), "Belmont")
        self.assertEqual(S.match_venue("murray_bdge", api), "Murray Bridge")

    def test_a_compound_slug_matches_a_shorter_api_name(self):
        # 2026-10-11 實測：Sportsbet 係 `mindarie_halidon`，API 只係
        # `Halidon`。單向 component match 會將真澳洲場次當海外剔走。
        self.assertEqual(
            S.match_venue("mindarie_halidon", ["Cairns", "Halidon", "Seymour"]),
            "Halidon",
        )

    def test_a_compound_slug_component_still_refuses_to_guess(self):
        self.assertIsNone(S.match_venue(
            "mindarie_halidon", ["Mindarie", "Halidon", "Seymour"]))

    def test_a_component_match_still_refuses_to_guess(self):
        """配錯馬場比冇數據差 —— 會拉錯一個馬場嘅場地狀況入去評分。"""
        # 兩個 API 場次都有 `kensington` 呢個部件 → 唔准揀。
        # ⚠️ 兩個都唔可以用「第一個 token」配到，唔係嘅話會喺上一步就中咗，
        # 呢個 test 就唔係測緊部件步。
        self.assertIsNone(S.match_venue(
            "kensington", ["Randwick-Kensington", "Moonee-Kensington"]))
        # 部件太短唔算數，唔好靠 `pk` / `st` 之類撞岩。
        self.assertIsNone(S.match_venue("pk", ["Kensington Park"]))
        # 海外場次照樣要剔走。
        for slug in ("lingfield", "kempton", "sligo", "vaal"):
            self.assertIsNone(S.match_venue(slug, self.AU), slug)

    def test_ambiguous_prefix_is_not_guessed(self):
        self.assertIsNone(S.match_venue("rand", ["Randwick", "Randwick Kensington"]))


class TestSnapshotShape(unittest.TestCase):
    def test_counts_races_not_dict_keys(self):
        # `races[key]` 係 {"meeting":…, "races_by_analyst":…}。當佢係 list 去
        # len() 嘅話,每個場次都會數到 2。
        entry = {"meeting": {}, "races_by_analyst": {
            "Kelvin": [{"race_number": 1}, {"race_number": 2}, {"race_number": 3}]}}
        self.assertEqual(S.race_numbers_in_snapshot(entry), ["1", "2", "3"])

    def test_empty_and_malformed(self):
        self.assertEqual(S.race_numbers_in_snapshot(None), [])
        self.assertEqual(S.race_numbers_in_snapshot([]), [])
        self.assertEqual(S.race_numbers_in_snapshot({"races_by_analyst": {}}), [])

    def test_signature_ignores_generated_at(self):
        base = {"meetings": [{"date": "2026-08-05", "venue": "Hobart"}],
                "races": {"2026-08-05|Hobart": {
                    "races_by_analyst": {"Kelvin": [{"race_number": 1}]}}}}
        a = dict(base, meta={"generated_at": "2026-08-05T01:00:00"})
        b = dict(base, meta={"generated_at": "2026-08-05T09:00:00"})
        self.assertEqual(S.snapshot_signature(a), S.snapshot_signature(b))

    def test_signature_notices_a_rescore_that_reorders_picks(self):
        # 2026-08-05 早更：場地 Soft 6→Soft 5、兩隻退出、排名改咗，但場次同場號
        # 一個都冇變。舊指紋話「冇變」，於是重評分嘅成果發佈唔上去。
        def snap(picks, going):
            return {"meetings": [], "races": {"k": {"races_by_analyst": {"Kelvin": [
                {"race_number": 1, "going": going, "top_picks": picks}]}}}}
        a = snap([{"rank": 1, "horse_number": 6, "grade": "B"}], "Soft 6")
        b = snap([{"rank": 1, "horse_number": 3, "grade": "A"}], "Soft 5")
        self.assertNotEqual(S.snapshot_signature(a), S.snapshot_signature(b))
        self.assertEqual(S.snapshot_signature(a), S.snapshot_signature(snap(
            [{"rank": 1, "horse_number": 6, "grade": "B"}], "Soft 6")))

    def test_signature_notices_odds_coverage_but_not_price_moves(self):
        # 2026-11-17：冇位置價嘅 dashboard 之後修好咗都冇發佈，因為指紋淨係睇排名。
        def snap(*horses):
            return {"meetings": [], "races": {"k": {"races_by_analyst": {"Kelvin": [
                {"race_number": 1, "horses": list(horses)}]}}}}
        none = snap({"market_win_odds": 3.0, "market_place_odds": None})
        priced = snap({"market_win_odds": 3.0, "market_place_odds": 1.4})
        moved = snap({"market_win_odds": 3.5, "market_place_odds": 1.5})
        with_bf = snap({"market_win_odds": 3.5, "market_place_odds": 1.5, "betfair_win_odds": 3.6})
        self.assertNotEqual(S.snapshot_signature(none), S.snapshot_signature(priced))
        self.assertEqual(S.snapshot_signature(priced), S.snapshot_signature(moved))
        self.assertNotEqual(S.snapshot_signature(moved), S.snapshot_signature(with_bf))
        # ≤4 匹冇位置盤：由冇價變有獨贏都要重新發佈
        blank = snap({"market_win_odds": None, "market_place_odds": None})
        self.assertNotEqual(S.snapshot_signature(blank), S.snapshot_signature(none))

    def test_signature_notices_a_new_race(self):
        a = {"meetings": [], "races": {"k": {"races_by_analyst": {"K": [{"race_number": 1}]}}}}
        b = {"meetings": [], "races": {"k": {"races_by_analyst": {
            "K": [{"race_number": 1}, {"race_number": 2}]}}}}
        self.assertNotEqual(S.snapshot_signature(a), S.snapshot_signature(b))


class TestArchiveKey(unittest.TestCase):
    def test_folder_name_to_dashboard_key(self):
        self.assertEqual(
            S.archive_dashboard_key("2026-08-01 Rosehill Gardens Race 1-10"),
            "2026-08-01|Rosehill Gardens")
        self.assertEqual(S.archive_dashboard_key("2026-03-28 Flemington"),
                         "2026-03-28|Flemington")


def _state(going="Good 4", jockeys=None, barriers=None, field=None):
    jockeys = jockeys if jockeys is not None else {"1": "A Smith", "2": "B Jones"}
    barriers = barriers if barriers is not None else {"1": "3", "2": "7"}
    field = field if field is not None else sorted(jockeys)
    return {"going": going, "jockeys": jockeys, "barriers": barriers,
            "field": field, "scratched": []}


class TestMaterialChange(unittest.TestCase):
    def test_no_change_means_no_rescore(self):
        stored = {1: _state()}
        self.assertEqual(S.diff_race_state(stored, {1: _state()}), {})

    def test_scratching(self):
        live = {1: _state(jockeys={"1": "A Smith"}, barriers={"1": "3"})}
        delta = S.diff_race_state({1: _state()}, live)[1]
        self.assertEqual(delta["scratchings"], ["2"])
        self.assertEqual(delta["field_size"], [2, 1])

    def test_emergency_gaining_a_start(self):
        live = {1: _state(jockeys={"1": "A Smith", "2": "B Jones", "3": "C Lee"},
                          barriers={"1": "3", "2": "7", "3": "9"})}
        self.assertEqual(S.diff_race_state({1: _state()}, live)[1]["emergencies_in"],
                         ["3"])

    def test_jockey_and_barrier_swap(self):
        live = {1: _state(jockeys={"1": "A Smith", "2": "Z Brown"},
                          barriers={"1": "3", "2": "1"})}
        delta = S.diff_race_state({1: _state()}, live)[1]
        self.assertEqual(delta["jockeys"], {"2": ["B Jones", "Z Brown"]})
        self.assertEqual(delta["barriers"], {"2": ["7", "1"]})

    def test_going_upgrade(self):
        live = {1: _state(going="Soft 6")}
        self.assertEqual(S.diff_race_state({1: _state()}, live)[1]["going"],
                         ["Good 4", "Soft 6"])

    def test_blank_live_going_is_not_a_change(self):
        # 攞唔到場地狀況 ≠ 場地狀況變咗。空值唔應該觸發重評分。
        self.assertEqual(S.diff_race_state({1: _state()}, {1: _state(going="")}), {})

    def test_race_missing_from_stored_is_skipped(self):
        self.assertEqual(S.diff_race_state({}, {9: _state()}), {})


class _FakeAcquire:
    """認得頭 N 版，之後一律拒絕（模擬 sportsbetform 穩定 403）。

    模仿真 `fetch_page` 嘅合約：拒絕嗰下會 trip circuit breaker。
    """

    def __init__(self, allow: int, cached: set[str] | None = None):
        self.allow = allow
        self.cached = cached or set()
        self.requests: list[str] = []

    def cache_path(self, url):
        hit = any(url.endswith(f"/{r}/") for r in self.cached)

        class _P:
            def exists(self_inner):
                return hit
        return _P()

    def fetch_page(self, runlog, url, force=False, where=""):
        if runlog.site_refusing:
            return None
        self.requests.append(url)
        if len(self.requests) <= self.allow:
            return "<html>"
        runlog.trip_site_gate(where or url)
        return None


class TestSiteCircuitBreaker(unittest.TestCase):
    """個站明確拒絕之後就唔應該再敲門 —— 逐場敲落去會延長封鎖。"""

    def _runlog(self):
        import tempfile
        from datetime import date as _date
        tmp = Path(tempfile.mkdtemp()) / "run.json"
        return S.RunLog("test", _date(2026, 8, 5), tmp)

    @contextlib.contextmanager
    def _patched(self, fake):
        import sb_browser_fetch
        real_fetch, real_cache = S.fetch_page, sb_browser_fetch.cache_path
        S.fetch_page = fake.fetch_page
        sb_browser_fetch.cache_path = fake.cache_path
        try:
            yield
        finally:
            S.fetch_page = real_fetch
            sb_browser_fetch.cache_path = real_cache

    def test_stops_at_first_stable_refusal(self):
        runlog = self._runlog()
        fake = _FakeAcquire(allow=2)
        with self._patched(fake):
            ready = S.warm_race_pages(runlog, "446502",
                                      ["1", "2", "3", "4", "5", "6", "7"], "test")
        self.assertEqual(ready, ["1", "2"])
        # 拒絕之後**唔可以**再打 4 個請求。
        self.assertEqual(len(fake.requests), 3)
        self.assertTrue(runlog.site_refusing)

    def test_cached_pages_cost_nothing(self):
        runlog = self._runlog()
        fake = _FakeAcquire(allow=0, cached={"1", "2", "3"})
        with self._patched(fake):
            ready = S.warm_race_pages(runlog, "446502", ["1", "2", "3"], "test")
        self.assertEqual(ready, ["1", "2", "3"])
        self.assertEqual(fake.requests, [])
        self.assertFalse(runlog.site_refusing)

    def test_gate_short_circuits_later_meetings(self):
        runlog = self._runlog()
        runlog.trip_site_gate("earlier meeting")
        fake = _FakeAcquire(allow=99)
        with self._patched(fake):
            ready = S.warm_race_pages(runlog, "446511", ["1", "2"], "test")
        self.assertEqual(ready, [])
        self.assertEqual(fake.requests, [])


class TestBrowserOnlyInvariants(unittest.TestCase):
    """「只行真瀏覽器」要靠兩個不變式撐住，唔係靠記得。

    2026-08-05 實測 sportsbetform：curl_cffi 403、headless Chrome（連真 Chrome
    嘅 headless）都 403、只有 headed 真 Chrome 200。所以任何一段 Python 出網都係
    敲一道明講唔得嘅門 —— 攞唔到嘢，仲會延長封鎖。
    """

    def test_cache_only_env_blocks_every_python_fetch(self):
        import tempfile
        sys.path.insert(0, str(HERE.parents[1]))
        import claw_sportsbet_form as claw
        with tempfile.TemporaryDirectory() as tmp:
            f = claw.SportsbetFormFetcher(delay=0, cache_dir=tmp, verbose=False,
                                          cache_only=True)
            # cache miss + cache_only → 直接 None，一個請求都唔會出。
            self.assertIsNone(f.get("https://www.sportsbetform.com.au/1/2/"))
            # cache hit 仍然要讀得返。
            path = f._cache_path("https://www.sportsbetform.com.au/3/4/")
            path.write_text("<html>cached</html>", encoding="utf-8")
            self.assertEqual(f.get("https://www.sportsbetform.com.au/3/4/"),
                             "<html>cached</html>")

    def test_run_cmd_forces_cache_only_on_every_subprocess(self):
        # 唔可以靠逐個 call site 記得傳 —— 一個漏咗就靜靜咁出網。
        captured = {}
        import subprocess as sp
        real = sp.run

        def fake_run(cmd, **kwargs):
            captured.update(kwargs.get("env") or {})

            class _R:
                returncode = 0
                stdout = ""
            return _R()

        sp.run = fake_run
        try:
            S.run_cmd(["/usr/bin/true"])
        finally:
            sp.run = real
        self.assertEqual(captured.get("WC_SB_CACHE_ONLY"), "1")


class TestScratchingsMustRebuildTheField(unittest.TestCase):
    """退出馬唔可以只靠重評分 —— 一定要重寫 Racecard 再落 Facts/Logic。

    2026-08-05 實測：早更偵測到 Canterbury 7 場共 24 隻退出馬，但只跑
    `au_auto_orchestrator`（由現有 Logic 重算），於是 R2 #6 Blenheim Girl 退出咗
    仍然排第二。退出馬係喺 `write_meeting` 寫 `status:Scratched` 嗰層剔走嘅。
    """

    def test_field_level_fields_are_classified(self):
        for field in ("scratchings", "emergencies_in", "barriers", "jockeys",
                      "field_size"):
            self.assertIn(field, S.FIELD_LEVEL_CHANGES, field)
        # 只係場地變就唔應該觸發成套重建（貴好多）。
        self.assertNotIn("going", S.FIELD_LEVEL_CHANGES)

    def test_refresh_rebuilds_on_field_change_and_rescores_on_going_only(self):
        import inspect
        src = inspect.getsource(S.refresh_one_meeting)
        self.assertIn("FIELD_LEVEL_CHANGES", src)
        self.assertIn("rebuild_meeting_from_cache", src)
        # 只有 going 變嗰條路仍然行純重評分。
        self.assertIn("AU_AUTO_ORCH", src)

    def test_rebuild_rewrites_racecard_before_rebuilding_logic(self):
        import inspect
        src = inspect.getsource(S.rebuild_meeting_from_cache)
        claw_at = src.index("CLAW")
        orch_at = src.index("AU_ORCH")
        self.assertLess(claw_at, orch_at,
                        "一定要先重寫 Racecard，再重建 Facts/Logic")

    def test_venue_from_folder(self):
        self.assertEqual(S.venue_from_folder("2026-08-05 Murray Bridge Race 1-8"),
                         "Murray Bridge")
        self.assertEqual(S.venue_from_folder("2026-03-28 Flemington"), "Flemington")


class TestExactVenueMatch(unittest.TestCase):
    """2026-10-24：同日 Gold Coast 同 Gold Coast Poly，子字串配對令 Poly 攞錯 turf 地況。"""

    DAY = "2026-10-24"

    def going(self, api_venues: dict, folder_venue: str) -> str:
        return S.official_going_for({self.DAY: api_venues},
                                    f"{self.DAY} {folder_venue} Race 1-8")

    def test_gold_coast_and_poly_either_order(self):
        turf, poly = S.normalise_going("Good 4"), S.normalise_going("Synthetic")
        for order in (("Gold Coast", "Gold Coast Poly"), ("Gold Coast Poly", "Gold Coast")):
            api = {v: {"going": "Good 4" if v == "Gold Coast" else "Synthetic"} for v in order}
            self.assertEqual(self.going(api, "Gold Coast Poly"), poly, order)
            self.assertEqual(self.going(api, "Gold Coast"), turf, order)

    def test_normal_and_alias_venues_still_match(self):
        good = S.normalise_going("Good 4")
        self.assertEqual(self.going({"Flemington": {"going": "Good 4"}}, "Flemington"), good)
        self.assertEqual(self.going({"Mount Isa": {"going": "Good 4"}}, "Mt Isa"), good)
        self.assertEqual(self.going({"Sunshine Coast Polytrack": {"going": "Good 4"}},
                                    "Sunshine Coast Poly"), good)
        self.assertEqual(self.going({"Aquis Park Gold Coast Poly": {"going": "Good 4"}},
                                    "Gold Coast Poly"), good)
        self.assertEqual(self.going({"Flemington": {"going": "Good 4"}}, "Caulfield"), "")

    def test_find_meeting_dir_is_exact(self):
        with tempfile.TemporaryDirectory() as live, tempfile.TemporaryDirectory() as arch:
            for name in ("Gold Coast Race 1-8", "Gold Coast Poly Race 1-6", "Mt Isa Race 1-5"):
                (Path(live) / f"{self.DAY} {name}").mkdir()
            with unittest.mock.patch.object(S, "AU_RACING", Path(live)), \
                    unittest.mock.patch.object(S, "ARCHIVE_ROOT", Path(arch)):
                for venue, want in (("Gold Coast", "Gold Coast Race 1-8"),
                                    ("Gold Coast Poly", "Gold Coast Poly Race 1-6"),
                                    ("Mount Isa", "Mt Isa Race 1-5")):
                    self.assertEqual(S.find_meeting_dir(self.DAY, venue).name,
                                     f"{self.DAY} {want}", venue)
                self.assertIsNone(S.find_meeting_dir(self.DAY, "Coast"))


class TestResultsRefreshDecision(unittest.TestCase):
    """「要唔要重抓賽果頁」一定要睇覆蓋率，唔可以睇「賽果檔存唔存在」。

    半份賽果檔（晚更跑嗰陣最後一場仲未跑完）會令舊寫法之後每次都跳過重抓、
    由同一份舊 cache 重建同一份半份賽果 —— 場次永遠 partial_results、永遠唔會
    歸檔、永遠留喺 dashboard。
    """

    def _review_source(self):
        import inspect
        return inspect.getsource(S.review_one_meeting)

    def test_does_not_gate_refresh_on_file_existence(self):
        src = self._review_source()
        self.assertNotIn("if not results.exists():\n            refresh", src)

    def test_refresh_is_gated_on_coverage(self):
        src = self._review_source()
        self.assertIn("len(covered) < len(expected)", src)
        # 重抓之後一定要再 build 一次，否則覆蓋率永遠唔會更新。
        after = src.split("len(covered) < len(expected)", 1)[1]
        self.assertIn("refresh_result_pages", after)
        self.assertIn("build_results_file", after)


class TestBrowserFetchesRenderedDom(unittest.TestCase):
    """一定要 cache render 後嘅 DOM，唔可以係 raw body。

    賠率由 `OddsAgent.min.js` 填，raw body 永遠冇 —— 所以 2026-08-05 之前每個
    Formguide 都寫 `Flucs:$- $-`。實測 raw vs rendered 對所有其他 parser 輸出
    完全一致，所以呢個切換零代價。
    """

    def test_get_uses_goto_and_waits_for_render(self):
        import inspect
        sys.path.insert(0, str(HERE.parents[1]))
        from sb_browser_fetch import BrowserFetcher
        src = inspect.getsource(BrowserFetcher.get)
        self.assertIn("page.goto", src)
        self.assertIn("render_wait_ms", src)
        self.assertIn("page.content()", src)
        # in-page fetch 已經退役 —— 佢攞 raw body，冇賠率。
        self.assertNotIn("_FETCH_JS", src)

    def test_origin_page_no_longer_required(self):
        # `goto` 唔受同源限制，所以舊嗰個「同源起始頁」機制冇用咗，
        # 亦順手省咗每個 run 一個請求。舊 caller 傳 origin_* 唔應該炸。
        from sb_browser_fetch import BrowserFetcher
        bf = BrowserFetcher(origin_url="https://example.invalid/",
                            origin_candidates=["https://example.invalid/x/"])
        self.assertFalse(hasattr(bf, "origin_candidates"))


class TestPartialMeetingResumes(unittest.TestCase):
    """半份抽取一定要當「未做完」，否則餘下嘅場次永遠冇人補。"""

    def test_full_meeting_is_complete(self):
        self.assertTrue(S.meeting_is_complete(list(range(1, 10)),
                                              list(range(1, 10)), 9))

    def test_one_of_nine_is_not_complete(self):
        # 2026-08-05 Hobart：抽到 1 場就俾個站拒絕。
        self.assertFalse(S.meeting_is_complete([1], [1], 9))

    def test_pages_without_scores_is_not_complete(self):
        self.assertFalse(S.meeting_is_complete(list(range(1, 10)), [], 9))

    def test_more_than_expected_still_complete(self):
        # 索引偶爾少報一場，多過預期唔應該當未做完。
        self.assertTrue(S.meeting_is_complete([1, 2, 3], [1, 2, 3], 2))

    def test_zero_expected_is_never_complete(self):
        self.assertFalse(S.meeting_is_complete([], [], 0))


class TestFetchPacing(unittest.TestCase):
    def test_floor_is_enforced(self):
        import os
        previous = os.environ.get("WC_AU_FETCH_DELAY")
        try:
            os.environ["WC_AU_FETCH_DELAY"] = "1"
            # 12 秒下限係實測出嚟嘅，唔可以由 env 調到更快。
            self.assertGreaterEqual(S.fetch_delay(), S.MIN_FETCH_DELAY)
            os.environ["WC_AU_FETCH_DELAY"] = "40"
            self.assertEqual(S.fetch_delay(), 40.0)
            os.environ["WC_AU_FETCH_DELAY"] = "rubbish"
            self.assertEqual(S.fetch_delay(), S.DEFAULT_FETCH_DELAY)
        finally:
            if previous is None:
                os.environ.pop("WC_AU_FETCH_DELAY", None)
            else:
                os.environ["WC_AU_FETCH_DELAY"] = previous


if __name__ == "__main__":
    unittest.main()


class TestStaleArchivedPrune(unittest.TestCase):
    """已歸檔嘅場次一定要離開發佈用嘅 snapshot，唔理係邊個 mode 發佈。

    2026-08-05／08-06：晚更歸檔咗 5 個場次，但合併路徑只會加場次，所以發佈前驗證
    見到已歸檔場次仲喺 snapshot，正確咁拒絕發佈 —— Cloudflare 停咗兩晚。而早更傳
    嘅 archived_names 係空，所以早更唔單止修復唔到，仲會把已歸檔場次原封不動再發
    佈，而佢自己嘅驗證唔會投訴。所以剪走名單要由**本機 folder 喺唔喺 Archive/**
    推導，唔可以只信「今次 run 歸檔咗乜」。
    """

    def _run(self, tmp, meetings, archived_venues, passed_drops=()):
        tmp = Path(tmp)
        base = tmp / "live-dashboard-data.json"
        base.write_text(json.dumps({"meetings": meetings}), encoding="utf-8")
        archive_root = tmp / "Archive"
        live_root = tmp / "AU_Racing"
        archive_root.mkdir()
        live_root.mkdir()

        def fake_find(day, venue):
            if venue == "HappyValley":
                return None  # HKJC 場次冇 AU folder
            root = archive_root if venue in archived_venues else live_root
            folder = root / f"{day} {venue}"
            folder.mkdir(exist_ok=True)
            return folder

        calls = []

        def fake_run_cmd(cmd, **kw):
            calls.append(cmd)
            out = Path(cmd[cmd.index("--output-json") + 1])
            out.write_text(json.dumps({"meetings": []}), encoding="utf-8")
            return 0, ""

        runlog = S.RunLog("evening", S.date(2026, 8, 5), tmp / "run.json")
        with contextlib.ExitStack() as stack:
            for name, value in (("WORK_DIR", tmp), ("ARCHIVE_ROOT", archive_root),
                                ("find_meeting_dir", fake_find),
                                ("run_cmd", fake_run_cmd),
                                # 剪走同補發喺同一步，呢批 case 只驗剪走。
                                ("live_meeting_dirs", lambda: []),
                                ("download_live_snapshot", lambda *a, **k: base)):
                stack.enter_context(unittest.mock.patch.object(S, name, value))
            _, drops, _ = S.build_snapshot(runlog, [], list(passed_drops))
        return drops, calls

    def test_archived_meeting_is_dropped_even_when_the_run_archived_nothing(self):
        meetings = [{"date": "2026-08-05", "venue": "Belmont", "region": "AU"},
                    {"date": "2026-08-05", "venue": "Cranbourne", "region": "AU"}]
        with tempfile.TemporaryDirectory() as tmp:
            drops, calls = self._run(tmp, meetings, {"Belmont"})
        self.assertEqual(drops, ["2026-08-05|Belmont"])
        self.assertIn("--drop-meeting", calls[0])
        self.assertIn("2026-08-05|Belmont", calls[0])
        self.assertNotIn("2026-08-05|Cranbourne", calls[0])

    def test_hkjc_meeting_is_never_dropped_for_having_no_au_folder(self):
        meetings = [{"date": "2026-07-15", "venue": "HappyValley", "region": "HK"}]
        with tempfile.TemporaryDirectory() as tmp:
            drops, calls = self._run(tmp, meetings, set())
        self.assertEqual(drops, [])
        self.assertEqual(calls, [])

    def test_no_duplicate_when_the_run_already_reported_it(self):
        meetings = [{"date": "2026-08-05", "venue": "Belmont", "region": "AU"}]
        with tempfile.TemporaryDirectory() as tmp:
            drops, _ = self._run(tmp, meetings, {"Belmont"},
                                 passed_drops=["2026-08-05|Belmont"])
        self.assertEqual(drops, ["2026-08-05|Belmont"])

    def test_active_meeting_is_left_alone(self):
        meetings = [{"date": "2026-08-06", "venue": "Gosford", "region": "AU"}]
        with tempfile.TemporaryDirectory() as tmp:
            drops, calls = self._run(tmp, meetings, set())
        self.assertEqual(drops, [])
        self.assertEqual(calls, [])


class TestResultsGiveUp(unittest.TestCase):
    """一個永遠等唔到賽果嘅場次要有終點。

    2026-08-05 Cranbourne 腰斷（同一版索引頁上其他五個場次各有 8 個開跑時間，
    佢係 8 個橫線）。冇年齡上限嘅話佢會每晚重抽 8 版賽果頁、永遠 pending_results、
    永遠留喺 dashboard。上限用日數而唔用「索引頁冇開跑時間」——後者實測會假陽性。
    """

    def _folder(self, day):
        return Path(f"/tmp/{day} Cranbourne Race 1-8")

    def test_same_day_and_next_day_still_wait(self):
        # 實測 Sportsbet 當晚就寫入賽果，所以呢兩日一定唔可以放棄。
        self.assertIsNone(S.results_overdue(self._folder("2026-08-05"),
                                            S.date(2026, 8, 5)))
        self.assertIsNone(S.results_overdue(self._folder("2026-08-05"),
                                            S.date(2026, 8, 6)))
        self.assertIsNone(S.results_overdue(self._folder("2026-08-05"),
                                            S.date(2026, 8, 7)))

    def test_gives_up_once_past_the_bound(self):
        self.assertEqual(S.results_overdue(self._folder("2026-08-05"),
                                           S.date(2026, 8, 8)), 3)
        self.assertEqual(S.results_overdue(self._folder("2026-08-05"),
                                           S.date(2026, 8, 20)), 15)

    def test_future_meeting_is_never_overdue(self):
        self.assertIsNone(S.results_overdue(self._folder("2026-08-09"),
                                            S.date(2026, 8, 6)))

    def test_unparseable_folder_name_never_triggers_archiving(self):
        self.assertIsNone(S.results_overdue(Path("/tmp/not-a-date Cranbourne"),
                                            S.date(2026, 8, 20)))


class TestUnpublishedRecovery(unittest.TestCase):
    """發佈失敗之後，下一個 run 一定要救得返。

    2026-08-07 晚更把九個 08-08 場次分析齊、剪走、合併、驗證通過，之後 deploy 撞到
    Cloudflare 25 MiB 上限失敗三次。因為兩個 mode 嘅合併名單都由「dashboard 上有乜」
    推導，之後每個 run 都見唔到嗰九個場次 —— 08-08 早更直接報 nothing-to-do，
    賽馬日就咁消失咗兩日。所以要問本機，唔可以問 dashboard。
    """

    def _tree(self, tmp, names, scored=True):
        root = Path(tmp) / "AU_Racing"
        root.mkdir(parents=True)
        for n in names:
            d = root / n
            d.mkdir()
            if scored:
                (d / "Race_1_Auto_Analysis.md").write_text("x", encoding="utf-8")
        return root

    def _run(self, tmp, names, published, today, already=(), scored=True):
        root = self._tree(tmp, names, scored)
        payload = {"meetings": [{"date": k.split("|")[0], "venue": k.split("|")[1]}
                                for k in published]}
        with unittest.mock.patch.object(
                S, "live_meeting_dirs", lambda: sorted(root.iterdir())):
            return S.unpublished_local_meetings(
                payload, [root / n for n in already], today)

    def test_analysed_but_never_published_is_picked_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, ["2026-08-08 Randwick Race 1-10"], [],
                            S.date(2026, 8, 8))
        self.assertEqual([f.name for f in got], ["2026-08-08 Randwick Race 1-10"])

    def test_already_published_is_left_to_the_refresh_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, ["2026-08-08 Randwick Race 1-10"],
                            ["2026-08-08|Randwick"], S.date(2026, 8, 8))
        self.assertEqual(got, [])

    def test_already_in_this_runs_merge_list_is_not_duplicated(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, ["2026-08-08 Randwick Race 1-10"], [],
                            S.date(2026, 8, 8),
                            already=["2026-08-08 Randwick Race 1-10"])
        self.assertEqual(got, [])

    def test_past_meetings_are_left_to_review_and_archive(self):
        # 過去嘅場次唔可以由呢度硬塞返上 dashboard —— 佢哋應該被覆盤同歸檔。
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, ["2026-08-05 Cranbourne Race 1-8"], [],
                            S.date(2026, 8, 8))
        self.assertEqual(got, [])

    def test_extracted_but_unscored_is_not_treated_as_analysed(self):
        # 得賽事頁、未評分嘅場次發佈上去會係一個空殼。
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, ["2026-08-09 Gosford Race 1-8"], [],
                            S.date(2026, 8, 8), scored=False)
        self.assertEqual(got, [])

    def test_a_folder_whose_name_is_not_a_date_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, ["Archive_scratch"], [], S.date(2026, 8, 8))
        self.assertEqual(got, [])


class TestReviewBackfill(unittest.TestCase):
    """發佈失敗嘅場次亦要收得到賽果。

    覆盤名單本來淨係問 dashboard，理由係「錯過一晚，場次仍然掛喺 dashboard」。
    2026-08-07 deploy 撞到 Cloudflare 上限失敗，九個 08-08 場次從來冇上過
    dashboard —— 於是佢哋冇發佈、冇賽果、冇歸檔，三樣一次過靜咗。

    ⚠️ 呢個補漏最大嘅風險係反方向：`AU_Racing` 根目錄同時係 backtest 語料庫，
    一個掃得太闊嘅規則會把 93 個歷史場次搬入 Archive/，即係由每個 backtest
    消失。所以下面每一道收窄都要有測試釘住。
    """

    def _root(self, tmp, spec):
        root = Path(tmp)
        for name, (scored, reviewed) in spec.items():
            d = root / name
            d.mkdir()
            if scored:
                (d / "Race_1_Auto_Analysis.md").write_text("x", encoding="utf-8")
            if reviewed:
                (d / f"{name}_Reflector_Report.md").write_text("x", encoding="utf-8")
        return root

    def _run(self, tmp, spec, review_day):
        root = self._root(tmp, spec)
        with unittest.mock.patch.object(
                S, "live_meeting_dirs", lambda: sorted(root.iterdir())):
            return [m["key"] for m in S.unreviewed_local_meetings(review_day)]

    def test_picks_up_a_run_meeting_that_never_reached_the_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, {"2026-08-08 Randwick Race 1-10": (True, False)},
                            S.date(2026, 8, 8))
        self.assertEqual(got, ["2026-08-08|Randwick"])

    def test_old_corpus_meetings_are_never_swept_in(self):
        # 呢個就係個 docstring 警告嘅災難：搬走語料庫。
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, {"2026-03-28 Flemington Race 1-9": (True, False),
                                  "2026-06-01 Randwick Race 1-8": (True, False)},
                            S.date(2026, 8, 8))
        self.assertEqual(got, [])

    def test_future_meeting_is_not_due_for_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, {"2026-08-09 Wagga Race 1-8": (True, False)},
                            S.date(2026, 8, 8))
        self.assertEqual(got, [])

    def test_already_reviewed_meeting_is_not_repeated(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, {"2026-08-08 Randwick Race 1-10": (True, True)},
                            S.date(2026, 8, 8))
        self.assertEqual(got, [])

    def test_unscored_folder_is_not_a_meeting_we_analysed(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, {"2026-08-08 Randwick Race 1-10": (False, False)},
                            S.date(2026, 8, 8))
        self.assertEqual(got, [])

    def test_backfill_window_edges(self):
        spec = {f"2026-08-0{d} X Race 1-8": (True, False) for d in (4, 5, 8)}
        with tempfile.TemporaryDirectory() as tmp:
            got = self._run(tmp, spec, S.date(2026, 8, 8))
        # 08-05 啱啱喺 3 日窗內，08-04 出界。
        self.assertEqual(got, ["2026-08-05|X", "2026-08-08|X"])


class TestFillTodayTarget(unittest.TestCase):
    """一晚俾個站拒絕，唔可以等於嗰個賽日永久流失。

    2026-08-08 晚更：08-09 六個場次抽到一個，其餘五個 pending_extraction。晚更聽日
    嘅目標係 08-10，早更淨係覆核已發佈嘅場次 —— 所以嗰五個場次冇任何後續步驟會
    再碰。log 寫住「下一次排程再試」，但實際上冇人再試。
    """

    def _target(self, review_day, by_day, target_day=None):
        seen = {}

        def fake_index(runlog, day, *, force=False):
            seen["target"] = day
            raise S.TemporaryFailure("停喺呢度就夠 —— 我哋只驗揀咗邊日")

        runlog = unittest.mock.MagicMock()
        with contextlib.ExitStack() as stack:
            stack.enter_context(unittest.mock.patch.object(
                S, "api_next_events", lambda *a, **k: object()))
            stack.enter_context(unittest.mock.patch.object(
                S, "events_by_day", lambda *a, **k: by_day))
            # 保持離線：唔好真係打 Sportsbet AllRacing。
            stack.enter_context(unittest.mock.patch.object(
                S, "api_day_meetings", lambda *a, **k: []))
            stack.enter_context(unittest.mock.patch.object(
                S, "fetch_date_index", fake_index))
            with self.assertRaises(S.TemporaryFailure):
                S.step_analyse_next_day(runlog, review_day, target_day=target_day)
        return seen["target"]

    def test_evening_still_picks_the_next_race_day(self):
        got = self._target(S.date(2026, 8, 8),
                           {"2026-08-09": {"Wagga": {}}, "2026-08-10": {"X": {}}})
        self.assertEqual(got, "2026-08-09")

    def test_explicit_target_wins_even_though_it_is_not_in_the_future(self):
        # 早更補完當日 —— 呢個賽日永遠唔會喺 `> review_day` 嗰個篩選裡面。
        got = self._target(S.date(2026, 8, 9),
                           {"2026-08-09": {"Wagga": {}}, "2026-08-10": {"X": {}}},
                           target_day="2026-08-09")
        self.assertEqual(got, "2026-08-09")

    def test_explicit_target_is_used_even_if_the_api_lists_nothing_for_it(self):
        # API 冇當日資料唔應該令佢靜靜咁跳去第二日。
        got = self._target(S.date(2026, 8, 9), {"2026-08-10": {"X": {}}},
                           target_day="2026-08-09")
        self.assertEqual(got, "2026-08-09")


class TestLiveSnapshotCacheBusting(unittest.TestCase):
    """讀 live snapshot 一定要繞開 CDN cache。

    2026-08-09 實測：deploy 成功之後即刻讀，連續兩次都攞到上一版
    （`verify_live` 報 stale=True，第三次先追上）。`verify_live` 有 poll 頂得住，
    但同一個下載 function 亦係**下一份發佈嘅底** —— 攞到舊底就會砌一份少咗場次
    嘅新 snapshot 出去，而且冇任何嘢會投訴。
    """

    def _capture(self, tmp):
        seen = []

        class _Resp:
            def __enter__(self_inner): return self_inner
            def __exit__(self_inner, *a): return False
            def read(self_inner): return b'{"meetings": [], "races": {}}'

        def fake_urlopen(request, timeout=None):
            seen.append(request)
            return _Resp()

        runlog = unittest.mock.MagicMock()
        with unittest.mock.patch.object(S.urllib.request, "urlopen", fake_urlopen):
            S.download_live_snapshot(runlog, Path(tmp) / "live.json")
        return seen

    def test_url_carries_a_cache_buster(self):
        with tempfile.TemporaryDirectory() as tmp:
            seen = self._capture(tmp)
        self.assertEqual(len(seen), 1)
        self.assertIn("?cb=", seen[0].full_url)

    def test_no_cache_headers_are_sent(self):
        with tempfile.TemporaryDirectory() as tmp:
            seen = self._capture(tmp)
        headers = {k.lower(): v for k, v in seen[0].headers.items()}
        self.assertIn("no-cache", headers.get("cache-control", ""))
        self.assertEqual(headers.get("Pragma".lower()), "no-cache")

    def test_successive_calls_use_different_cache_busters(self):
        # verify_live 嘅 poll 靠每次一條新 URL 先真係問到新嘢；重用同一條
        # 等於再攞返同一個 edge cache entry，poll 幾多次都冇用。
        with tempfile.TemporaryDirectory() as tmp:
            first = self._capture(tmp)[0].full_url
            for _ in range(200000):
                pass
            second = self._capture(tmp)[0].full_url
        self.assertNotEqual(first, second)


class TestShrinkToFit(unittest.TestCase):
    """體積超標係唯一一個補救路徑救唔到嘅失敗 —— 佢每晚都會重複。

    2026-08-07：九個星期六場次令 snapshot 去到 32.5 MiB，Cloudflare 連拒三次。
    瘦身之後 19.1 MiB，即係大約 11–12 個場次會再撞。剪走已跑完場次讓路，
    當日賽事一匹都唔剪 —— 人真係要睇嘅係當日。
    """

    def _run(self, tmp, meetings, size_mib, today=None):
        snap = Path(tmp) / "snap.json"
        body = json.dumps({"meetings": meetings})
        snap.write_text(body + " " * max(0, int(size_mib * 1048576) - len(body)),
                        encoding="utf-8")
        calls = []

        def fake_run_cmd(cmd, **kw):
            calls.append(cmd)
            Path(cmd[cmd.index("--output-json") + 1]).write_text("{}", encoding="utf-8")
            return 0, ""

        runlog = unittest.mock.MagicMock()
        with contextlib.ExitStack() as stack:
            stack.enter_context(unittest.mock.patch.object(S, "WORK_DIR", Path(tmp)))
            stack.enter_context(unittest.mock.patch.object(S, "run_cmd", fake_run_cmd))
            stack.enter_context(unittest.mock.patch.object(S, "repack_snapshot", lambda p: p))
            S.shrink_to_fit(runlog, snap, today or S.date(2026, 8, 9))
        return calls, runlog

    def test_a_snapshot_under_the_limit_is_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls, _ = self._run(tmp, [{"date": "2026-08-08", "venue": "X",
                                        "region": "AU"}], size_mib=1)
        self.assertEqual(calls, [])

    def test_past_meetings_give_way_when_over_the_limit(self):
        meetings = [{"date": "2026-08-07", "venue": "Old", "region": "AU"},
                    {"date": "2026-08-09", "venue": "Today", "region": "AU"}]
        with tempfile.TemporaryDirectory() as tmp:
            calls, _ = self._run(tmp, meetings, size_mib=26)
        self.assertEqual(len(calls), 1)
        self.assertIn("2026-08-07|Old", calls[0])
        # 當日賽事係人真係要睇嗰啲 —— 幾大都唔剪。
        self.assertNotIn("2026-08-09|Today", calls[0])

    def test_hkjc_meetings_are_never_dropped_by_the_au_flow(self):
        meetings = [{"date": "2026-07-15", "venue": "HappyValley", "region": "hkjc"},
                    {"date": "2026-08-09", "venue": "Today", "region": "AU"}]
        with tempfile.TemporaryDirectory() as tmp:
            calls, runlog = self._run(tmp, meetings, size_mib=26)
        self.assertEqual(calls, [])
        self.assertTrue(runlog.error.called)

    def test_nothing_to_drop_is_a_loud_error_not_a_silent_truncation(self):
        meetings = [{"date": "2026-08-09", "venue": "Today", "region": "AU"}]
        with tempfile.TemporaryDirectory() as tmp:
            calls, runlog = self._run(tmp, meetings, size_mib=26)
        self.assertEqual(calls, [])
        self.assertTrue(runlog.error.called)

    def test_warning_margin_below_upload_ceiling_is_not_a_failed_run(self):
        meetings = [{"date": "2026-08-09", "venue": "Today", "region": "AU"}]
        with tempfile.TemporaryDirectory() as tmp:
            calls, runlog = self._run(tmp, meetings, size_mib=24.9)
        self.assertEqual(calls, [])
        self.assertFalse(runlog.error.called)
        self.assertTrue(runlog.warn.called)


class TestCodeVersion(unittest.TestCase):
    """要答得到「呢份分析係邊個版本嘅模型出嘅」。

    2026-08-09 實測：我 commit 完幾分鐘，同一個工作區已經俾另一個 session 換咗去
    `fix/tennis-…` 分支。排程執行嘅係工作區當時嘅狀態 —— 分支同未 commit 嘅改動
    全部照跑，冇任何釘死嘅 ref。嗰次啱啱好仍然含住所有 AU 修正，但係彩數。
    模型一路喺度改，所以版本一定要留低喺 run log。
    """

    def test_modified_engine_file_is_reported(self):
        got = S.engine_dirty_from_status(
            " M .agents/skills/au_racing/au_wong_choi_auto/scripts/racing_engine/scoring.py")
        self.assertEqual(len(got), 1)

    def test_untracked_files_are_not_engine_drift(self):
        # 未追蹤、冇人 import 嘅新 script 唔會改變評分。當佢係 drift 嘅話，
        # 每晚都會有警告，跟住就冇人再信。
        self.assertEqual(S.engine_dirty_from_status(
            "?? .agents/skills/au_racing/au_wong_choi_auto/scripts/new_probe.py"), [])

    def test_cache_dirs_are_not_engine_drift(self):
        self.assertEqual(S.engine_dirty_from_status(
            "?? .agents/skills/au_racing/.sportsbet_cache/"), [])

    def test_changes_outside_the_engine_are_ignored(self):
        self.assertEqual(S.engine_dirty_from_status(" M tennis-wong-choi/foo.py"), [])

    def test_live_meeting_id_state_is_not_engine_drift(self):
        # 呢個 tracked JSON 每個 run 都會更新；佢 dirty 唔代表評分 code 改咗。
        self.assertEqual(S.engine_dirty_from_status(
            " M .agents/skills/au_racing/data/sb_archive_meeting_ids.json"), [])

    def test_deleted_and_added_engine_files_both_count(self):
        got = S.engine_dirty_from_status(
            "D  .agents/skills/au_racing/sb_browser_fetch.py\n"
            "A  Horse_Racing_Dashboard/generate_static.py")
        self.assertEqual(len(got), 2)

    def test_empty_status_is_a_clean_tree(self):
        self.assertEqual(S.engine_dirty_from_status(""), [])


class TestReflectionPush(unittest.TestCase):
    """覆盤推送只可以喺真係覆盤過嘢嗰陣出。

    每晚重推同一份舊摘要，最快令人開始無視通知 —— 而下一次真出事就係嗰個習慣
    害死你。賽日亦要由歸檔到嘅 folder 名推導：補漏覆盤可以一次過執返幾日前嘅
    場次，嗰陣 review_day 唔等於嗰批場次嘅賽日。
    """

    def _push(self, archived, build=lambda day: f"摘要 {day}"):
        # `push_reflection` 讀 `runlog.data["races_archived"]` —— 即係今次 run
        # **真係歸檔咗**嘅場次，唔係 `step_review_archive` 個回傳值（嗰個仲包住
        # `already_archived`，係服務 dashboard 剪走用嘅）。
        runlog = unittest.mock.MagicMock()
        runlog.data = {"races_archived": [{"meeting": name, "races": []}
                                          for name in archived]}
        pushed = []
        fake_notify = unittest.mock.MagicMock()
        fake_notify.push = lambda text, **kw: (
            pushed.append((text, kw.get("audience"))), ["telegram: ok"])[1]
        fake_reflect = unittest.mock.MagicMock()
        fake_reflect.build = build
        # ⚠️ 覆盤推送而家會連帶出落注結算 —— 唔 mock 就會跑真數據，令呢個測試
        # 變成測結算而唔係測推送次序。
        fake_bet = unittest.mock.MagicMock()
        fake_bet.settle = lambda day: None
        fake_bet.record_roi = lambda day: {"latest": {"bets": 0}}
        fake_bet.bet_list = lambda day, which="first": None
        fake_roi = unittest.mock.MagicMock()
        with unittest.mock.patch.dict(sys.modules, {"au_notify": fake_notify,
                                                    "au_reflect_notify": fake_reflect,
                                                    "au_betting": fake_bet,
                                                    "wongchoi_roi": fake_roi}):
            S.push_reflection(runlog)
        fake_roi.publish.assert_not_called()
        return pushed, runlog

    def test_settle_records_ledger_and_publishes_unified_board(self):
        """2026-11-05：結算唔再推「📊 落注結算」，改為寫 ledger + 發統一 ROI 板。"""
        runlog = unittest.mock.MagicMock()
        runlog.notify_enabled = True
        recorded = []
        fake_bet = unittest.mock.MagicMock()
        fake_bet.record_roi = lambda day: (recorded.append(day),
                                           {"latest": {"bets": 3}})[1]
        fake_notify = unittest.mock.MagicMock()
        fake_roi = unittest.mock.MagicMock()
        fake_roi.publish.return_value = {"ok": True, "status": "sent"}
        with unittest.mock.patch.dict(sys.modules, {"au_notify": fake_notify,
                                                    "au_betting": fake_bet,
                                                    "wongchoi_roi": fake_roi}):
            S.push_betting(runlog, "2026-11-04", "settle")
        self.assertEqual(recorded, ["2026-11-04"])
        fake_roi.publish.assert_called_once_with("au")
        fake_notify.push.assert_not_called()

    def test_pushes_once_per_race_day_that_was_archived(self):
        pushed, _ = self._push(["2026-08-09 Wagga Race 1-7",
                                "2026-08-09 Casterton Race 1-7"])
        self.assertEqual([p[0] for p in pushed], ["摘要 2026-08-09"])
        # 覆盤係內容 —— 額外收件人收得到。
        self.assertEqual([p[1] for p in pushed], ["content"])

    def test_a_backfill_covering_two_days_pushes_both(self):
        pushed, _ = self._push(["2026-08-08 Randwick Race 1-10",
                                "2026-08-09 Wagga Race 1-7"])
        self.assertEqual([p[0] for p in pushed],
                         ["摘要 2026-08-08", "摘要 2026-08-09"])

    def test_already_archived_feeds_the_dashboard_but_not_the_notification(self):
        """守住兩個 list 嘅分工 —— 呢個就係 bug 本身。

        `step_review_archive` 個回傳值一定要包住 `already_archived`（早就喺
        `Archive/` 但仲掛喺板上嘅場次），`step_dashboard` 靠佢先計得出
        `expect_absent` 去剪走。但 `runlog.data["races_archived"]` 只可以有今次
        run **真係新歸檔**嘅場次，因為覆盤通知讀嗰個。

        兩個變成同一個 list 嘅時候：dashboard 一凍結，已歸檔嘅場次就會日日重新
        classify 做 `already_archived`，然後日日重推同一份覆盤。
        """
        with tempfile.TemporaryDirectory() as tmp:
            runlog = S.RunLog("evening", S.date(2026, 9, 8),
                              Path(tmp) / "r.json", notify=False)
            on_board = [{"key": "2026-09-07|Dubbo", "date": "2026-09-07",
                         "venue": "Dubbo"},
                        {"key": "2026-09-07|Grafton", "date": "2026-09-07",
                         "venue": "Grafton"}]
            folders = {"Dubbo": S.ARCHIVE_ROOT / "2026-09-07 Dubbo Race 1-7",
                       "Grafton": S.ARCHIVE_ROOT / "2026-09-07 Grafton Race 1-7"}
            with unittest.mock.patch.object(S, "dashboard_au_meetings",
                                            lambda rl: on_board), \
                 unittest.mock.patch.object(S, "unreviewed_local_meetings",
                                            lambda day: []), \
                 unittest.mock.patch.object(S, "corpus_meeting_keys",
                                            lambda: set()), \
                 unittest.mock.patch.object(
                     S, "find_meeting_dir",
                     lambda d, venue: folders[venue]), \
                 unittest.mock.patch.object(S, "log", lambda message: None):
                returned = S.step_review_archive(runlog, S.date(2026, 9, 8))

        # dashboard 要見到佢哋（先剪得走）
        self.assertEqual(sorted(returned),
                         ["2026-09-07 Dubbo Race 1-7",
                          "2026-09-07 Grafton Race 1-7"])
        # 但今次 run 一個都冇新歸檔 —— 所以通知一定要靜
        self.assertEqual(runlog.data["races_archived"], [])

    def test_meetings_already_in_archive_do_not_get_re_pushed(self):
        """凍結咗嘅 dashboard 唔可以令同一份覆盤日日重推。

        2026-09-07 22:07 起發佈斷咗兩日，dashboard 凍結喺 09-07。嗰三個場次早就
        歸檔咗，但因為仲掛喺板上，之後每個 run（22:00、02:30、09:15、10:00）都
        再撞到佢哋、classify 做 `already_archived`，然後推多一次同一份 09-07
        覆盤。run log 裏面 `races_archived: []` 而 `step_review_archive` 回傳三個
        —— 兩個 list 唔同意思，而通知揀錯咗嗰個。
        """
        pushed, _ = self._push([])
        self.assertEqual(pushed, [])

    def test_nothing_archived_sends_nothing(self):
        pushed, _ = self._push([])
        self.assertEqual(pushed, [])

    def test_a_day_with_no_report_yet_is_skipped_quietly(self):
        pushed, _ = self._push(["2026-08-09 Wagga Race 1-7"], build=lambda d: None)
        self.assertEqual(pushed, [])

    def test_a_push_failure_never_fails_the_run(self):
        def boom(day):
            raise RuntimeError("telegram down")

        pushed, runlog = self._push(["2026-08-09 Wagga Race 1-7"], build=boom)
        self.assertEqual(pushed, [])
        runlog.step.assert_called()
        self.assertEqual(runlog.step.call_args[0][1], "failed")

    def test_folder_names_without_a_date_are_ignored(self):
        pushed, _ = self._push(["Archive_scratch"])
        self.assertEqual(pushed, [])


class TestPartialAbandonment(unittest.TestCase):
    """一次新鮮抽取入面有啲場次出到賽果、有啲冇 —— 冇嗰啲係冇跑，唔係未出。

    2026-08-09 Ballarat Synthetic：八版喺同一分鐘內重抽，R1–R4 嘅馬最近一戰係
    08-09，R5–R8 係七月。即係跑咗四場之後腰斷。冇呢個判斷，佢會掛喺 dashboard
    直到兩日上限（08-12）先清走，而我哋其實第一朝就已經知道答案。

    ⚠️ 三道收窄缺一不可，否則「賽果遲咗少少」會被誤判成腰斷而少報幾場。
    """

    def test_the_three_conditions_are_all_required(self):
        src = Path(S.__file__).read_text(encoding="utf-8")
        i = src.index("partial_meeting_abandoned")
        head = src[max(0, i - 1400):i]
        # 今次真係重抽過（唔係讀舊 cache）
        self.assertIn("refreshed_this_run", head)
        # 同場至少有一場出到賽果（證明傳播正常）
        self.assertIn("and found", head)
        # 而且係場次數唔齊嗰陣先講
        self.assertIn("len(found) < len(expected)", head)

    def test_reading_stale_cache_never_declares_abandonment(self):
        # 冇重抽就淨係代表 cache 舊，唔代表冇跑過。
        src = Path(S.__file__).read_text(encoding="utf-8")
        self.assertIn("refreshed_this_run = False", src)
        self.assertIn("refreshed_this_run = True", src)

    def test_a_meeting_with_zero_results_is_not_called_abandoned(self):
        # 一場都冇 = 傳播未到，同「跑咗一半」係兩件事 —— 前者要繼續等。
        src = Path(S.__file__).read_text(encoding="utf-8")
        i = src.index("partial_meeting_abandoned")
        self.assertIn("and found", src[max(0, i - 1400):i])


class TestWholeMeetingAbandoned(unittest.TestCase):
    """零賽果有兩個解釋，要靠同日其他場次先分得開。

    2026-08-09 Wagga：七場新鮮重抽、零匹馬有當日出賽紀錄，而同日 Muswellbrook、
    Casterton、Kalgoorlie、Sunshine Coast 全部收齊賽果並歸檔咗。傳播正常，
    所以 Wagga 係冇跑過。淨睇 Wagga 自己就分唔到「腰斷」定「賽果未到」。
    """

    def _tree(self, tmp, others_with_results):
        root = Path(tmp) / "AU_Racing"
        (root / "Archive").mkdir(parents=True)
        target = root / "2026-08-09 Wagga Race 1-7"
        target.mkdir()
        for name, has in others_with_results.items():
            d = root / "Archive" / name
            d.mkdir()
            if has:
                (d / "Race_Results_Reflector.md").write_text(
                    "x" * 500, encoding="utf-8")
        return root, target

    def _ask(self, tmp, others):
        root, target = self._tree(tmp, others)
        with contextlib.ExitStack() as st:
            st.enter_context(unittest.mock.patch.object(S, "AU_RACING", root))
            st.enter_context(unittest.mock.patch.object(
                S, "ARCHIVE_ROOT", root / "Archive"))
            return S.date_has_results_elsewhere("2026-08-09", target)

    def test_another_meeting_with_results_proves_propagation_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(self._ask(tmp, {"2026-08-09 Casterton Race 1-7": True}))

    def test_no_other_meeting_has_results_means_we_keep_waiting(self):
        # 全日冇一個場次收到賽果 —— 咁就真係可能係傳播未到，唔可以當腰斷。
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(self._ask(tmp, {"2026-08-09 Casterton Race 1-7": False}))

    def test_the_meeting_itself_does_not_count_as_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, target = self._tree(tmp, {})
            (target / "Race_Results_Reflector.md").write_text("x"*500, encoding="utf-8")
            with contextlib.ExitStack() as st:
                st.enter_context(unittest.mock.patch.object(S, "AU_RACING", root))
                st.enter_context(unittest.mock.patch.object(
                    S, "ARCHIVE_ROOT", root / "Archive"))
                self.assertFalse(S.date_has_results_elsewhere("2026-08-09", target))

    def test_a_different_day_is_not_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(self._ask(tmp, {"2026-08-08 Randwick Race 1-10": True}))

    def test_an_empty_results_file_is_not_evidence(self):
        # 生成咗但入面乜都冇嘅賽果檔唔算收到賽果。
        with tempfile.TemporaryDirectory() as tmp:
            root, target = self._tree(tmp, {})
            d = root / "Archive" / "2026-08-09 Casterton Race 1-7"
            d.mkdir()
            (d / "Race_Results_Reflector.md").write_text("# x", encoding="utf-8")
            with contextlib.ExitStack() as st:
                st.enter_context(unittest.mock.patch.object(S, "AU_RACING", root))
                st.enter_context(unittest.mock.patch.object(
                    S, "ARCHIVE_ROOT", root / "Archive"))
                self.assertFalse(S.date_has_results_elsewhere("2026-08-09", target))


class TestSettlementEvidenceRecovery(unittest.TestCase):
    def test_non_result_archive_writes_durable_void_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "2026-10-03 Gunbower Race 1-8"
            folder.mkdir()
            marker = S.write_non_result_settlement(
                folder,
                settlement_state=S.SettlementState.VOID,
                reason="meeting_abandoned",
                expected_races=list(range(1, 9)),
                races_with_results=[],
            )
            payload = json.loads(marker.read_text(encoding="utf-8"))

        self.assertEqual(payload["settlement_state"], "void")
        self.assertEqual(payload["reason"], "meeting_abandoned")
        self.assertEqual(payload["expected_races"], list(range(1, 9)))

    def test_retry_backfills_recent_archived_void_meeting(self):
        with tempfile.TemporaryDirectory() as tmp:
            # macOS may return /var, an alias; capture requires real paths.
            temporary = Path(tmp).resolve()
            root = temporary / "Archive"
            folder = root / "2026-10-03 Gunbower Race 1-8"
            folder.mkdir(parents=True)
            S.write_non_result_settlement(
                folder,
                settlement_state=S.SettlementState.VOID,
                reason="meeting_abandoned",
                expected_races=list(range(1, 9)),
                races_with_results=[],
            )
            runlog = unittest.mock.MagicMock()
            runlog.data = {"review_day": "2026-10-04"}
            recorded = []

            def record(**kwargs):
                recorded.append(kwargs)
                return {"status": "created"}

            with contextlib.ExitStack() as stack:
                stack.enter_context(unittest.mock.patch.object(S, "ARCHIVE_ROOT", root))
                stack.enter_context(unittest.mock.patch.object(
                    S, "record_settlement_for_event", record))
                warm = temporary / "warm"
                warm.mkdir()
                stack.enter_context(unittest.mock.patch.dict(
                    os.environ, {"WC_WARM_ARCHIVE_ROOT": str(warm)}))
                stack.enter_context(unittest.mock.patch(
                    "os.path.ismount", side_effect=lambda path: Path(path) == warm))
                self.assertTrue(S.step_settlement_evidence(runlog, []))

        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["settlement_state"], S.SettlementState.VOID)
        self.assertEqual(recorded[0]["event_id"], folder.name)

    def test_retry_does_not_hide_recent_archive_without_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Archive"
            (root / "2026-10-03 Broken Race 1-8").mkdir(parents=True)
            runlog = unittest.mock.MagicMock()
            runlog.data = {"review_day": "2026-10-04"}
            with unittest.mock.patch.object(S, "ARCHIVE_ROOT", root):
                self.assertFalse(S.step_settlement_evidence(runlog, []))
        runlog.error.assert_called_once()

class TestMergeSkipsArchivedFolders(unittest.TestCase):
    """合併一個已經歸檔嘅場次無論點都係錯。

    2026-08-10 實測：早更喺覆盤之前影低合併名單，覆盤跟住把兩個腰斷場次歸檔，
    於是名單指向已經搬走嘅路徑。`generate_static` 照食，出咗兩個「零場次」嘅空殼
    加返落 snapshot —— 啱啱剪走完又加返，而且係空嘅。驗證攔住咗發佈，但源頭係
    次序：覆盤要行喺計名單之前，而合併本身亦要擋。
    """

    def _run(self, tmp, folders):
        base = Path(tmp) / "live.json"
        base.write_text(json.dumps({"meetings": []}), encoding="utf-8")
        archive = Path(tmp) / "Archive"
        archive.mkdir(exist_ok=True)
        calls = []

        def fake_run_cmd(cmd, **kw):
            calls.append(cmd)
            Path(cmd[cmd.index("--output-json") + 1]).write_text(
                json.dumps({"meetings": []}), encoding="utf-8")
            return 0, ""

        runlog = S.RunLog("morning", S.date(2026, 8, 10), Path(tmp) / "run.json")
        with contextlib.ExitStack() as st:
            for name, value in (("WORK_DIR", Path(tmp)), ("ARCHIVE_ROOT", archive),
                                ("run_cmd", fake_run_cmd),
                                ("live_meeting_dirs", lambda: []),
                                ("download_live_snapshot", lambda *a, **k: base)):
                st.enter_context(unittest.mock.patch.object(S, name, value))
            S.build_snapshot(runlog, folders, [])
        merged = [c[c.index("--au-meeting-dir") + 1] for c in calls
                  if "--au-meeting-dir" in c]
        return merged

    def test_a_folder_that_moved_to_archive_is_not_merged(self):
        with tempfile.TemporaryDirectory() as tmp:
            arch = Path(tmp) / "Archive" / "2026-08-09 Wagga Race 1-7"
            live = Path(tmp) / "2026-08-10 Dubbo Race 1-7"
            for d in (arch, live):
                d.mkdir(parents=True, exist_ok=True)
            merged = self._run(tmp, [arch, live])
        self.assertEqual([Path(m).name for m in merged], ["2026-08-10 Dubbo Race 1-7"])

    def test_a_folder_that_no_longer_exists_is_not_merged(self):
        with tempfile.TemporaryDirectory() as tmp:
            gone = Path(tmp) / "2026-08-09 Gone Race 1-7"
            live = Path(tmp) / "2026-08-10 Dubbo Race 1-7"
            live.mkdir(parents=True)
            merged = self._run(tmp, [gone, live])
        self.assertEqual([Path(m).name for m in merged], ["2026-08-10 Dubbo Race 1-7"])

    def test_review_runs_before_the_merge_list_is_taken(self):
        # 次序係源頭 —— 倒轉就會再犯同一個錯。
        src = Path(S.__file__).read_text(encoding="utf-8")
        body = src[src.index("def run_morning"):src.index("def run_morning") + 2000]
        self.assertLess(body.index("step_review_archive"), body.index("skip_refresh"))


class TestMarketDrift(unittest.TestCase):
    """開跑前嘅飛起警號 —— 整套嘢對落注最直接有用嗰樣。

    實測 430 匹頭兩選：基準入位率 54%，飛起 >25% 嗰 91 匹只有 32%（-23pp），
    而且控制賽前賠率之後四個賠率段全部一致。2026-08-10 Nowra 實跑一次捉到 3 匹
    （+38% / +50% / +56%），三匹全部走空。

    ⚠️ 賠率永遠唔入評分。呢個純粹係警號。
    ⚠️ 一定要喺重建覆寫 Formguide 之前計 —— 分析時嘅賠率只存喺嗰度。
    """

    def test_the_threshold_matches_what_was_measured(self):
        # 25% 係量出嚟嘅平衡點（91 匹 / 32%），唔係執個數。
        self.assertEqual(S.DRIFT_WARN, 0.25)

    def test_formguide_odds_are_read_per_horse_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "08-10 Race 1 Formguide.md").write_text(
                "RACE 1\n"
                "[1] First Horse (3)\n"
                "SpeedPos:  -               WinOdds:   3.2             PlcOdds:   1.4\n"
                "[7] Second Horse (5)\n"
                "SpeedPos:  -               WinOdds:   12.0            PlcOdds:   3.3\n"
                "[9] No Price (1)\n"
                "SpeedPos:  -               WinOdds:   -               PlcOdds:   -\n",
                encoding="utf-8")
            got = S.market_odds_from_formguide(d, 1)
        self.assertEqual(got, {1: "3.2", 7: "12.0"})   # 冇價嘅唔收

    def test_drift_is_computed_before_any_rebuild(self):
        """次序係整個功能嘅前提。

        重建會由新頁面重寫 Formguide，分析時嘅賠率即刻消失，之後比就永遠零差異。
        """
        src = Path(S.__file__).read_text(encoding="utf-8")
        body = src[src.index("def refresh_one_meeting"):]
        body = body[:body.index("\ndef ")]
        self.assertLess(body.index("market_drift("), body.index("diff_race_state("))


class TestFillTodayOddsRefresh(unittest.TestCase):
    def _history(self, folder: Path, stamp: str, races: int = 2) -> None:
        folder.mkdir(parents=True)
        for race in range(1, races + 1):
            (folder / f"Race_{race}_Logic.json").write_text("{}", encoding="utf-8")
        payload = {str(race): {f"{stamp}|analysis": {"1": ["3.2", "1.4"]}}
                   for race in range(1, races + 1)}
        (folder / S.ODDS_HISTORY).write_text(json.dumps(payload), encoding="utf-8")

    def test_previous_evening_analysis_needs_race_day_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "2026-09-09 Belmont Race 1-2"
            self._history(folder, "2026-09-08T22:30:00")
            self.assertEqual(S.missing_race_day_odds(folder, "2026-09-09"), [1, 2])

    def test_same_day_initial_analysis_is_already_current(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "2026-09-09 Belmont Race 1-2"
            self._history(folder, "2026-09-09T10:30:00")
            self.assertEqual(S.missing_race_day_odds(folder, "2026-09-09"), [])

    def test_only_stale_fill_today_meetings_are_refreshed(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "2026-09-09 Belmont Race 1-2"
            fresh = Path(tmp) / "2026-09-09 Ipswich Race 1-2"
            self._history(old, "2026-09-08T22:30:00")
            self._history(fresh, "2026-09-09T10:30:00")
            refreshed = []
            def refresh(_log, folder, _api):
                refreshed.append(folder)
                (folder / S.ODDS_HISTORY).write_text((fresh / S.ODDS_HISTORY).read_text())
            runlog = unittest.mock.MagicMock()
            with unittest.mock.patch.object(S, "api_next_events", return_value=[]), \
                 unittest.mock.patch.object(
                     S, "events_by_day", return_value={"2026-09-09": {"Belmont": {}}}
                 ), \
                 unittest.mock.patch.object(
                     S, "refresh_one_meeting",
                     side_effect=refresh,
                 ):
                self.assertTrue(S.refresh_fill_today_odds(
                    runlog, [old, fresh], S.date(2026, 9, 9)))
        self.assertEqual(refreshed, [old])

    def test_morning_orchestrator_runs_refresh_after_fill_today(self):
        src = Path(S.__file__).read_text(encoding="utf-8")
        body = src[src.index("def run_morning"):src.index("# ── 入口", src.index("def run_morning"))]
        self.assertLess(body.index("step_analyse_next_day"),
                        body.index("refresh_fill_today_odds"))


class TestAnalysisOddsSnapshotIsChecked(unittest.TestCase):
    """「今晚一個賠率都影唔到」唔可以係無聲嘅。

    2026-08-30：七個場次入面 Casterton（23:50）同 Strathalbyn（01:10）嘅
    Sportsbet 頁返嚟冇賠率，`record_odds_snapshot` 回 0，但回傳值被丟棄。
    odds_history 連一個 `analysis` 快照都冇，run 照報 status=ok / errors=[]。
    兩個場次要到第二朝 09:46 先有第一個價 —— 當朝價實測貴 8.7pp。
    """

    def _meeting(self, tmp, *, with_odds: bool, races: int = 2) -> Path:
        d = Path(tmp)
        for rno in range(1, races + 1):
            price = ("SpeedPos:  -   WinOdds:   3.2   PlcOdds:   1.4\n"
                     if with_odds else
                     "SpeedPos:  -   WinOdds:   -     PlcOdds:   -\n")
            (d / f"08-30 Race {rno} Formguide.md").write_text(
                f"RACE {rno}\n[1] First Horse (3)\n{price}"
                f"[7] Second Horse (5)\n{price}",
                encoding="utf-8")
        return d

    def test_returns_zero_when_no_formguide_carries_a_price(self):
        """呢個就係 Casterton / Strathalbyn 嗰晚嘅形狀。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._meeting(tmp, with_odds=False)
            self.assertEqual(S.record_odds_snapshot(folder, "analysis"), 0)
            self.assertFalse((folder / S.ODDS_HISTORY).exists())

    def test_returns_race_count_when_prices_are_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._meeting(tmp, with_odds=True, races=3)
            self.assertEqual(S.record_odds_snapshot(folder, "analysis"), 3)
            hist = json.loads((folder / S.ODDS_HISTORY).read_text(encoding="utf-8"))
            self.assertEqual(sorted(hist), ["1", "2", "3"])
            self.assertTrue(all(k.endswith("|analysis") for r in hist.values() for k in r))

    def test_the_analysis_call_site_uses_the_return_value(self):
        """回傳值一定要接住 —— 光呼叫就係之前個 bug。"""
        src = Path(S.__file__).read_text(encoding="utf-8")
        body = src[src.index("def analyse_one_meeting"):]
        body = body[:body.index("\n# ── 步驟 3")]
        self.assertIn('= record_odds_snapshot(folder, "analysis")', body)
        self.assertNotIn('\n    record_odds_snapshot(folder, "analysis")\n', body)

    def test_the_analysis_call_site_warns_when_nothing_was_captured(self):
        src = Path(S.__file__).read_text(encoding="utf-8")
        body = src[src.index("def analyse_one_meeting"):]
        body = body[:body.index("\n# ── 步驟 3")]
        self.assertIn('runlog.step("odds-snapshot", "missing"', body)
        self.assertIn('runlog.step("odds-snapshot", "partial"', body)
        self.assertIn("runlog.warn(", body[body.index("odds_races ="):])


class TestIndexSlugMatching(unittest.TestCase):
    """索引頁 slug 同場次夾名對唔上係常態，唔係例外。

    2026-08-12：索引頁寫 `devonport_synthetic`，我哋個場次夾叫 `Devonport`。
    原本嘅檢查係「slug 係唔係場次夾名嘅子串」——`devonportsynthetic` 永遠唔會喺
    `devonportrace18` 裏面，於是重新推導報「索引頁亦搵唔到對應馬場」，五個場次
    覆核唔到。`match_venue` 幾日前就係為呢一族寫嘅（Mt Isa、Murray Bdge），
    只係呢兩處冇用佢。
    """

    IDX = {"devonport_synthetic": {}, "murray_bdge": {}, "pinjarra_scarpside": {},
           "eagle_farm": {}, "bendigo": {}, "wagga": {}}

    def test_a_slug_with_an_extra_word_still_matches(self):
        self.assertEqual(
            S.index_slug_for(self.IDX, "2026-08-12 Devonport Race 1-8"),
            "devonport_synthetic")

    def test_an_abbreviated_slug_still_matches(self):
        self.assertEqual(
            S.index_slug_for(self.IDX, "2026-08-12 Murray Bridge Race 1-8"),
            "murray_bdge")

    def test_multi_word_venues_match(self):
        for folder, slug in (("2026-08-12 Pinjarra Scarpside Race 1-8",
                              "pinjarra_scarpside"),
                             ("2026-08-12 Eagle Farm Race 1-8", "eagle_farm")):
            self.assertEqual(S.index_slug_for(self.IDX, folder), slug)

    def test_an_unrelated_venue_is_not_matched(self):
        # 亂配比配唔到差好多 —— 會攞錯一個馬場嘅 meeting ID 去抽頁。
        self.assertIsNone(
            S.index_slug_for(self.IDX, "2026-08-12 Nowhere Race 1-8"))

    def test_the_race_range_suffix_is_stripped_before_matching(self):
        self.assertEqual(S.index_slug_for({"bendigo": {}},
                                          "2026-08-12 Bendigo Race 1-10"),
                         "bendigo")


class TestNoNotify(unittest.TestCase):
    """驗證 run 唔應該推通知。

    2026-08-12：我為咗驗證修正手動開咗幾個 run，每個都推一條「partial」去 Kelvin
    電話。我一路提醒雜訊會令人無視通知，然後自己製造雜訊 —— 而下一次真出事嗰條
    就會俾人一齊略過。
    """

    def _log(self, tmp, notify):
        return S.RunLog("morning", S.date(2026, 8, 12), Path(tmp) / "r.json",
                        notify=notify)

    def test_notify_disabled_sends_nothing(self):
        sent = []
        fake = unittest.mock.MagicMock()
        fake.send = lambda d: sent.append(d) or ["ok"]
        with tempfile.TemporaryDirectory() as tmp:
            rl = self._log(tmp, notify=False)
            with unittest.mock.patch.dict(sys.modules, {"au_notify": fake}):
                rl.notify()
        self.assertEqual(sent, [])

    def test_notify_is_on_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(self._log(tmp, notify=True).notify_enabled)

    def test_the_summary_and_reflection_respect_it_too(self):
        # 三條出口全部要守 —— 唔係嘅話 run 狀態靜咗但覆盤照推。
        pushed = []
        fake_n = unittest.mock.MagicMock()
        fake_n.push = lambda *a, **k: pushed.append(a) or ["ok"]
        fake_r = unittest.mock.MagicMock()
        fake_r.build = lambda day: "摘要"
        with tempfile.TemporaryDirectory() as tmp:
            rl = self._log(tmp, notify=False)
            with unittest.mock.patch.dict(sys.modules,
                                          {"au_notify": fake_n,
                                           "au_reflect_notify": fake_r,
                                           "au_run_summary": fake_r}):
                rl.data["races_archived"] = [
                    {"meeting": "2026-08-12 X Race 1-7", "races": []}]
                S.push_reflection(rl)
                S.push_run_summary(rl, "morning")
        self.assertEqual(pushed, [])


class TestSharedRunLock(unittest.TestCase):
    def test_busy_heal_run_emits_dormant_json_without_starting_pipeline(self):
        import io
        from shared_wong_choi.command_adapter import last_json_object
        from shared_wong_choi.contracts import normalize_run_state, RunState

        with tempfile.TemporaryDirectory() as tmp, \
             unittest.mock.patch.object(S, "AU_RACING", Path(tmp)), \
             unittest.mock.patch.object(S, "LOG_DIR", Path(tmp)), \
             unittest.mock.patch.object(S, "run_morning") as pipeline:
            output = io.StringIO()
            with S.single_run_lock() as held:
                self.assertTrue(held)
                with contextlib.redirect_stdout(output):
                    code = S.main(["--mode", "morning", "--today", "2026-10-16",
                                   "--skip-refresh", "--json", "--no-notify"])
            self.assertEqual(code, S.EXIT_OK)
            payload = last_json_object(output.getvalue())
            self.assertIsNotNone(payload)
            self.assertEqual(payload["reason"], "another_run_active")
            self.assertEqual(payload["mode"], "morning")
            self.assertEqual(normalize_run_state(payload["status"]), RunState.DORMANT)
            pipeline.assert_not_called()

    def test_lock_failure_emits_failed_json(self):
        import io
        from shared_wong_choi.command_adapter import last_json_object

        with tempfile.TemporaryDirectory() as tmp, \
             unittest.mock.patch.object(S, "LOG_DIR", Path(tmp)), \
             unittest.mock.patch.object(S, "single_run_lock",
                                        lambda **_kw: contextlib.nullcontext(None)):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = S.main(["--mode", "morning", "--json", "--no-notify"])
            self.assertEqual(code, S.EXIT_FAILED)
            payload = last_json_object(output.getvalue())
            self.assertEqual(payload["status"], "failed")
            self.assertEqual(payload["reason"], "shared_lock_unavailable")

    def test_busy_scheduled_run_waits_then_defers_as_temporary(self):
        """2026-11-27：正式早更撞到補發佈揸住把鎖，以前即刻當成功退出 → 成日冇早更。而家等，等唔到就 75。"""
        import io
        from shared_wong_choi.command_adapter import last_json_object
        from shared_wong_choi.contracts import normalize_run_state, RunState

        with tempfile.TemporaryDirectory() as tmp, \
             unittest.mock.patch.object(S, "AU_RACING", Path(tmp)), \
             unittest.mock.patch.object(S, "LOG_DIR", Path(tmp)), \
             unittest.mock.patch.dict(S.os.environ, {"WC_AU_LOCK_WAIT_SECONDS": "0.05"}), \
             unittest.mock.patch.object(S, "run_morning") as pipeline:
            output = io.StringIO()
            with S.single_run_lock() as held:
                self.assertTrue(held)
                with contextlib.redirect_stdout(output):
                    code = S.main(["--mode", "morning", "--today", "2026-10-16", "--json", "--no-notify"])
            self.assertEqual(code, S.EXIT_TEMPORARY)
            payload = last_json_object(output.getvalue())
            self.assertEqual(payload["reason"], "another_run_active_timeout")
            self.assertEqual(normalize_run_state(payload["status"]), RunState.PARTIAL)
            pipeline.assert_not_called()

    def test_lock_wait_acquires_once_holder_releases(self):
        calls = {"n": 0}
        real = S.fcntl.flock

        def flaky(handle, op):
            if op & S.fcntl.LOCK_NB and calls["n"] < 2:
                calls["n"] += 1
                raise BlockingIOError
            return real(handle, op)

        with tempfile.TemporaryDirectory() as tmp, \
             unittest.mock.patch.object(S, "AU_RACING", Path(tmp)), \
             unittest.mock.patch.object(S.fcntl, "flock", flaky):
            with S.single_run_lock(wait_seconds=60, poll_seconds=0, sleep=lambda _s: None) as acquired:
                self.assertTrue(acquired)
        self.assertEqual(calls["n"], 2)

    def test_unopenable_shared_lock_fails_closed(self):
        # 退去 checkout 私有鎖會令 production worktree 同主 repo 同時開工。
        with unittest.mock.patch.object(S.Path, "open", side_effect=PermissionError("no")), \
             unittest.mock.patch.object(S, "log", lambda message: None):
            with S.single_run_lock() as acquired:
                self.assertIsNone(acquired)


class TestPeopleWarmup(unittest.TestCase):
    def _paths(self, root):
        paths = {}

        def cache_path(url):
            if url not in paths:
                paths[url] = root / f"cache-{len(paths)}.html"
            return paths[url]
        return paths, cache_path

    def test_missing_people_beat_cached_freshness_even_over_the_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths, cache_path = self._paths(root)
            base = "https://example.test"
            race_url = f"{base}/meeting/race/"
            cache_path(race_url).write_text(
                'href="/Jockey/1/" href="/Trainer/2/" href="/Jockey/3/"')
            cache_path(f"{base}/Jockey/1/").write_text("already cached")
            fetched = []

            def fetch(_runlog, url, **_kwargs):
                fetched.append(url)
                cache_path(url).write_text("fresh")
                return True

            runlog = S.RunLog("test", date(2026, 8, 21), root / "run.json")
            modules = {
                "claw_sportsbet_form": types.SimpleNamespace(BASE=base),
                "sb_browser_fetch": types.SimpleNamespace(cache_path=cache_path),
            }
            with unittest.mock.patch.dict(sys.modules, modules), \
                    unittest.mock.patch.object(S, "fetch_page", fetch):
                result = S.warm_people_pages(
                    runlog, ["race"], "meeting", "test", limit=1, force=True)

        self.assertEqual(result["missing_cache"], 2)
        self.assertEqual(fetched, [f"{base}/Trainer/2/", f"{base}/Jockey/3/"])
        self.assertNotIn(f"{base}/Jockey/1/", fetched)

    def test_people_pages_are_not_refetched_across_meetings_in_one_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _paths, cache_path = self._paths(root)
            base = "https://example.test"
            for meeting in ("m1", "m2"):
                cache_path(f"{base}/{meeting}/race/").write_text('href="/Jockey/1/"')
            cache_path(f"{base}/Jockey/1/").write_text("cached")
            day_old = time.time() - 24 * 3600
            os.utime(cache_path(f"{base}/Jockey/1/"), (day_old, day_old))
            fetched = []

            def fetch(_runlog, url, **_kwargs):
                fetched.append(url)
                return True

            runlog = S.RunLog("test", date(2026, 8, 21), root / "run.json")
            modules = {
                "claw_sportsbet_form": types.SimpleNamespace(BASE=base),
                "sb_browser_fetch": types.SimpleNamespace(cache_path=cache_path),
            }
            with unittest.mock.patch.dict(sys.modules, modules), \
                    unittest.mock.patch.object(S, "fetch_page", fetch):
                S.warm_people_pages(runlog, ["race"], "m1", "m1", force=True)
                S.warm_people_pages(runlog, ["race"], "m2", "m2", force=True)

        self.assertEqual(fetched, [f"{base}/Jockey/1/"])

    def _warm(self, mode, hours_by_id, limit=40, missing=()):
        """hours_by_id：騎師編號 → 個人頁幾多個鐘前抓；回傳今次抓咗邊啲編號。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _paths, cache_path = self._paths(root)
            base = "https://example.test"
            ids = list(hours_by_id) + list(missing)
            cache_path(f"{base}/m/race/").write_text(" ".join(f'href="/Jockey/{i}/"' for i in ids))
            for i, hours in hours_by_id.items():
                page = cache_path(f"{base}/Jockey/{i}/")
                page.write_text("cached")
                at = time.time() - hours * 3600
                os.utime(page, (at, at))
            fetched = []

            def fetch(_runlog, url, **_kwargs):
                fetched.append(int(url.rstrip("/").rsplit("/", 1)[-1]))
                return True

            runlog = S.RunLog(mode, date(2026, 12, 22), root / "run.json")
            modules = {
                "claw_sportsbet_form": types.SimpleNamespace(BASE=base),
                "sb_browser_fetch": types.SimpleNamespace(cache_path=cache_path),
            }
            with unittest.mock.patch.dict(sys.modules, modules), \
                    unittest.mock.patch.object(S, "fetch_page", fetch):
                S.warm_people_pages(runlog, ["race"], "m", "m", limit=limit, force=True)
            return fetched

    def test_issue_run_reuses_the_prewarm_and_only_fills_gaps(self):
        # 2026-12-22：19:00 抓咗 142 分鐘，22:30 又由頭抓多 142 分鐘，發佈趕唔切。
        self.assertEqual(self._warm("evening", {1: 3, 2: 3, 3: 30, 4: 30}, limit=4, missing=(5,)), [5])

    def test_one_shared_jockey_does_not_count_as_a_prewarmed_meeting(self):
        self.assertEqual(self._warm("evening", {1: 3, 2: 30, 3: 30, 4: 30}, limit=4), [2, 3, 4])

    def test_prewarm_spends_its_slots_on_the_stalest_people(self):
        self.assertEqual(self._warm("evening-analyse", {1: 20, 2: 90, 3: 50, 4: 2}, limit=2), [2, 3])

    def test_1900_skips_people_fresh_within_12h_and_fetches_never_seen(self):
        # 19:00 同 22:30 同一條 12 小時規則：3 個鐘前抓過唔再抓，未抓過照抓，過期照補。
        self.assertEqual(self._warm("evening-analyse", {1: 3, 2: 30}, missing=(5,)), [5, 2])


class TestAtomicMirrorCopy(unittest.TestCase):
    def test_existing_destination_is_atomically_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dst = root / "source.csv", root / "mirror.csv"
            src.write_text("new-full-field")
            dst.write_text("old-placeholder")
            actual = S.atomic_copy2(src, dst)
            self.assertEqual(actual, dst)
            self.assertEqual(dst.read_text(), "new-full-field")
            self.assertEqual(list(root.glob(".*.wongchoi-tmp-*")), [])

    def test_unreplaceable_placeholder_uses_deterministic_latest_sibling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dst = root / "source.csv", root / "mirror.csv"
            src.write_text("current")
            dst.write_text("stale-placeholder")
            real_replace = os.replace

            def replace(source, target):
                if Path(target) == dst:
                    raise PermissionError("FileProvider placeholder")
                return real_replace(source, target)

            with unittest.mock.patch.object(S.os, "replace", side_effect=replace):
                actual = S.atomic_copy2(src, dst)

            self.assertEqual(actual, S.mirror_fallback_path(dst))
            self.assertEqual(dst.read_text(), "stale-placeholder")
            self.assertEqual(actual.read_text(), "current")

    def test_unreplaceable_latest_fails_instead_of_nesting_fallback_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dst = root / "source.csv", root / "mirror.latest.csv"
            src.write_text("current")
            dst.write_text("locked-latest")

            with unittest.mock.patch.object(
                    S.os, "replace", side_effect=PermissionError("locked")):
                with self.assertRaises(PermissionError):
                    S.atomic_copy2(src, dst)

            self.assertFalse((root / "mirror.latest.latest.csv").exists())
            self.assertEqual(list(root.glob(".*.wongchoi-tmp-*")), [])


class TestMirrorSurvivesDeniedStat(unittest.TestCase):
    """launchd 底下 CloudStorage 拒絕嘅係 `stat()`，唔係寫入。

    舊寫法用 `Path.exists()` 去比較新舊。pathlib 只吞 ENOENT/ENOTDIR/EBADF/ELOOP，
    EPERM 會照拋 —— 所以成個 copy 喺「比較」嗰步就爆，連寫都未試過，`.latest`
    fallback 亦永遠行唔到（34 個 run log 冇一個有 `fallbacks`）。
    """

    def _run(self, tmp, *, deny_write=False):
        root, mirror = Path(tmp) / "local", Path(tmp) / "drive"
        (root / "2026-08-21 Sale Race 1-9").mkdir(parents=True)
        mirror.mkdir()
        src = root / "AU_Historical_Raw_Race_Results.csv"
        src.write_text("fresh,rows\n", encoding="utf-8")
        dst = mirror / "AU_Historical_Raw_Race_Results.csv"
        dst.write_text("stale\n", encoding="utf-8")

        real_stat = Path.stat
        real_replace = os.replace

        def stat(self, *a, **k):
            if str(self).startswith(str(mirror)) and self.name != ".au_mirror_write_probe":
                raise PermissionError(1, "Operation not permitted", str(self))
            return real_stat(self, *a, **k)

        def replace(source, target):
            if deny_write and Path(target) == dst:
                raise PermissionError("FileProvider placeholder")
            return real_replace(source, target)

        runlog = unittest.mock.MagicMock()
        with contextlib.ExitStack() as st:
            st.enter_context(unittest.mock.patch.object(S, "AU_RACING", root))
            st.enter_context(unittest.mock.patch.object(S, "AU_RACING_MIRROR", mirror))
            st.enter_context(unittest.mock.patch.object(
                S, "MIRRORED_ROOT_FILES", ("AU_Historical_Raw_Race_Results.csv",)))
            st.enter_context(unittest.mock.patch.object(Path, "stat", stat))
            st.enter_context(unittest.mock.patch.object(
                S.os, "replace", side_effect=replace))
            S.step_mirror_reports(runlog, [])

        step = next(c for c in runlog.step.call_args_list if c.args[0] == "mirror")
        return step, mirror, dst

    def test_denied_stat_still_writes_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            step, _mirror, dst = self._run(tmp)
            self.assertEqual(step.args[1], "ok")
            self.assertEqual(step.kwargs["copied"], 1)
            self.assertEqual(step.kwargs["failed"], 0)
            self.assertEqual(dst.read_text(), "fresh,rows\n")

    def test_denied_stat_then_denied_write_reaches_the_latest_fallback(self):
        # 真係寫唔入嗰時，fallback 一定要行得到 —— 之前佢係死 code。
        with tempfile.TemporaryDirectory() as tmp:
            step, mirror, dst = self._run(tmp, deny_write=True)
            fallback = mirror / "AU_Historical_Raw_Race_Results.latest.csv"
            self.assertEqual(step.kwargs["copied"], 1)
            self.assertEqual(step.kwargs["failed"], 0)
            self.assertEqual(step.kwargs["fallbacks"],
                             ["AU_Historical_Raw_Race_Results.latest.csv"])
            self.assertEqual(fallback.read_text(), "fresh,rows\n")
            self.assertEqual(dst.read_text(), "stale\n")


class TestHistoricalResultsResolver(unittest.TestCase):
    def test_newer_nonempty_latest_fallback_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            canonical = root / "AU_Historical_Raw_Race_Results.csv"
            latest = root / "AU_Historical_Raw_Race_Results.latest.csv"
            canonical.write_text("old")
            latest.write_text("new-full-field")
            os.utime(canonical, (1, 1))
            os.utime(latest, (2, 2))
            self.assertEqual(au_historical_results_csv(root), latest)

    def test_zero_byte_latest_never_hides_the_canonical_corpus(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            canonical = root / "AU_Historical_Raw_Race_Results.csv"
            latest = root / "AU_Historical_Raw_Race_Results.latest.csv"
            canonical.write_text("full-field")
            latest.touch()
            os.utime(latest, (2, 2))
            self.assertEqual(au_historical_results_csv(root), canonical)


class TestResultsIngestStep(unittest.TestCase):
    """賽果摺返步驟 —— 呢步斷咗過一次，靜咗五個星期冇人知。

    所以測嘅唔係「摺得啱唔啱」（`test_results_ingest.py` 負責），而係排程呢邊
    嘅контракт：失敗要出得聲、Sportsbet 全場賽果攞唔到要照跑 reflector 補、
    以及唔可以靜靜咁 pass。
    """

    def _run(self, results, *, cache_file_written=True):
        calls = []
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)

        def fake_run_cmd(cmd, timeout=None):
            calls.append([str(c) for c in cmd])
            # first call is the Sportsbet cache build; it only counts as usable
            # if it actually produced the file
            if len(calls) == 1 and cache_file_written and results[0][0] == 0:
                (Path(work.name) / "results-ingest-sportsbet.csv").write_text("x")
            return results[len(calls) - 1] if len(calls) <= len(results) else (0, "times filled: 0")

        runlog = S.RunLog("test", date(2026, 8, 16),
                          Path(_LOG_TMP.name) / "run.json")
        with unittest.mock.patch.object(S, "run_cmd", fake_run_cmd), \
                unittest.mock.patch.object(S, "WORK_DIR", Path(work.name)):
            ok = S.step_ingest_results(runlog, from_date="2026-08-01")
        steps = [s for s in runlog.data.get("steps", [])
                 if s.get("step") == "ingest-results"]
        return ok, calls, steps

    def test_uses_the_full_field_source_when_it_builds(self):
        ok, calls, steps = self._run([(0, "ok"), (0, "new rows to add : 42\n")])
        self.assertTrue(ok)
        self.assertTrue(any("sb_results_csv.py" in c for c in calls[0]))
        # the ingest must be told to prefer the cache-built full fields
        self.assertIn("--sb-csv", calls[1])
        self.assertIn("--apply", calls[1])
        self.assertEqual(steps[-1].get("rows_added"), 42)

    def test_time_fill_failure_does_not_change_ingest_success(self):
        ok, calls, steps = self._run([(0, "ok"), (0, "new rows to add : 3"), (1, "fill failed")])
        self.assertTrue(ok)
        self.assertEqual(steps[-1]["status"], "ok")
        self.assertIn("au_result_times.py", calls[2][-2])

    def test_falls_back_to_reflectors_when_the_cache_build_fails(self):
        ok, calls, steps = self._run([(1, "boom"), (0, "new rows to add : 3\n")])
        self.assertFalse(ok, "fallback writes rows but must mark the run degraded")
        self.assertNotIn("--sb-csv", calls[1])
        self.assertIn("--apply", calls[1])
        self.assertEqual(steps[-1].get("status"), "partial")
        self.assertFalse(steps[-1].get("full_field"))

    def test_scheduler_and_full_field_cli_share_the_from_date_contract(self):
        ok, calls, _ = self._run([(0, "ok"), (0, "new rows to add : 0\n")])
        self.assertTrue(ok)
        self.assertIn("--from-date", calls[0])
        value = calls[0][calls[0].index("--from-date") + 1]
        self.assertEqual(value, "2026-08-01")
        self.assertIn("--mapping", calls[0])

        import importlib.util
        spec = importlib.util.spec_from_file_location("sb_results_csv_contract", S.SB_RESULTS_CSV)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        parsed = module.build_parser().parse_args(
            ["--out", str(Path(_LOG_TMP.name) / "results.csv"),
             "--from-date", value])
        self.assertEqual(parsed.from_date, value)

    def test_a_failed_fold_is_reported_not_swallowed(self):
        ok, _calls, steps = self._run([(0, "ok"), (2, "traceback\n")])
        self.assertFalse(ok)
        self.assertEqual(steps[-1].get("status"), "failed")


class _FakeHang:
    """認得除咗 `hang` 之外嘅所有版；`hang` 嗰啲 timeout（個站冇拒絕）。

    模仿修好之後嘅 `fetch_page` 合約：單版 timeout 回 None 但**唔**
    trip circuit breaker。
    """

    def __init__(self, hang: set[str]):
        self.hang = hang
        self.requests: list[str] = []

    def cache_path(self, url):
        class _P:
            def exists(self_inner):
                return False
        return _P()

    def fetch_page(self, runlog, url, force=False, where=""):
        if runlog.site_refusing:
            return None
        self.requests.append(url)
        if any(url.endswith(f"/{r}/") for r in self.hang):
            return None          # timeout：攞唔到，但個站冇拒絕
        return "<html>"


class TestOneHungPageDoesNotKillTheMeeting(unittest.TestCase):
    """2026-09-01 晚更：Murray Bridge 第 7 場 hang 90 秒 → 成個 run 收工，
    Sandown 同 Warwick Farm 一個請求都冇出過。一版 hang 唔可以有咁大殺傷力。"""

    def _runlog(self):
        import tempfile
        from datetime import date as _date
        tmp = Path(tempfile.mkdtemp()) / "run.json"
        return S.RunLog("test", _date(2026, 9, 1), tmp)

    @contextlib.contextmanager
    def _patched(self, fake):
        import sb_browser_fetch
        real_fetch, real_cache = S.fetch_page, sb_browser_fetch.cache_path
        S.fetch_page = fake.fetch_page
        sb_browser_fetch.cache_path = fake.cache_path
        try:
            yield
        finally:
            S.fetch_page = real_fetch
            sb_browser_fetch.cache_path = real_cache

    def test_hung_race_is_skipped_and_later_races_still_fetched(self):
        runlog = self._runlog()
        fake = _FakeHang(hang={"7"})
        with self._patched(fake):
            ready = S.warm_race_pages(
                runlog, "449031",
                ["1", "2", "3", "4", "5", "6", "7", "8", "9"], "test")
        # 第 7 場跳過，8 同 9 照攞 —— 舊 code 喺 7 度 break，只得 6 場。
        self.assertEqual(ready, ["1", "2", "3", "4", "5", "6", "8", "9"])
        self.assertEqual(len(fake.requests), 9)
        self.assertFalse(runlog.site_refusing)

    def test_a_real_refusal_still_stops_the_run(self):
        """修 timeout 唔可以順手拆咗「真拒絕就收手」呢個閘。"""
        runlog = self._runlog()
        fake = _FakeAcquire(allow=2)
        with self._patched(fake):
            ready = S.warm_race_pages(runlog, "449031",
                                      ["1", "2", "3", "4", "5"], "test")
        self.assertEqual(ready, ["1", "2"])
        self.assertEqual(len(fake.requests), 3)
        self.assertTrue(runlog.site_refusing)


class TestRoundRotation(unittest.TestCase):
    """次序唔變嘅重試 = 卡住嗰個永遠食第一個請求，後面嗰啲餓死。"""

    def test_head_moves_to_the_back(self):
        self.assertEqual(
            S.rotate_for_fairness(["MurrayBridge", "Sandown", "WarwickFarm"]),
            ["Sandown", "WarwickFarm", "MurrayBridge"])

    def test_short_lists_are_unchanged(self):
        self.assertEqual(S.rotate_for_fairness([]), [])
        self.assertEqual(S.rotate_for_fairness(["only"]), ["only"])

    def test_every_meeting_leads_within_one_cycle(self):
        """四輪之後每個場次都做過一次頭位 —— 冇人會整晚排唔到隊。"""
        pending = ["a", "b", "c", "d"]
        leaders = []
        for _ in range(4):
            leaders.append(pending[0])
            pending = S.rotate_for_fairness(pending)
        self.assertEqual(sorted(leaders), ["a", "b", "c", "d"])


class TestTimeoutIsNotARefusal(unittest.TestCase):
    """`page.goto` timeout ≠ 個站封鎖。個站根本冇回過一個 status。"""

    def _fetcher(self):
        import sb_browser_fetch
        return sb_browser_fetch.BrowserFetcher(delay=0, origin_candidates=[],
                                               log=lambda _m: None)

    def test_plain_timeout_is_classified_as_a_page_problem(self):
        import sb_browser_fetch
        BF = sb_browser_fetch.BrowserFetcher
        exc = TimeoutError("Page.goto: Timeout 90000ms exceeded.")
        self.assertTrue(BF._is_plain_timeout(exc))
        self.assertFalse(BF._is_network_blip(exc))
        self.assertFalse(BF._is_browser_death(exc))

    def test_network_and_browser_death_are_not_reclassified(self):
        import sb_browser_fetch
        BF = sb_browser_fetch.BrowserFetcher
        # ⚠️ `ERR_CONNECTION_TIMED_OUT` 個字含住 "timed out" —— 佢係網絡層失敗，
        # 唔可以俾新規則搶走，兩者嘅退避同跳掣門檻唔同。
        self.assertFalse(BF._is_plain_timeout(
            Exception("net::ERR_CONNECTION_TIMED_OUT")))
        self.assertFalse(BF._is_plain_timeout(
            Exception("TargetClosedError: Target crashed")))

    def test_gate_only_trips_after_a_streak(self):
        bf = self._fetcher()
        self.assertEqual(bf.timeout_streak, 0)
        self.assertIsNone(bf.stop_reason)
        # 門檻要大過 1，唔然一版 hang 又會收咗成個 run 嘅工。
        self.assertGreaterEqual(BF_STREAK := bf._TIMEOUT_GATE_STREAK, 2)
        self.assertGreaterEqual(bf._TIMEOUT_RETRIES, 1)


class TestGetSurvivesAHungPage(unittest.TestCase):
    """直接測 `BrowserFetcher.get()`：呢度先係 2026-09-01 個 bug 住嘅地方。"""

    def _fetcher(self, tmp):
        import sb_browser_fetch
        # ⚠️ cache 係 module-level（`CACHE_DIR`），唔係 instance 屬性。唔隔離
        # 就會攞到生產 cache 入面已經有嘅版，個 test 靜靜咁測唔到嘢。
        self._cache = unittest.mock.patch.object(
            sb_browser_fetch, "cache_path",
            lambda url: Path(tmp) / (__import__("hashlib")
                                     .sha1(url.encode()).hexdigest() + ".html"))
        self._cache.start()
        self.addCleanup(self._cache.stop)
        return sb_browser_fetch.BrowserFetcher(delay=0, origin_candidates=[],
                                               log=lambda _m: None)

    @contextlib.contextmanager
    def _hanging_page(self, bf, fail_times: int):
        """頭 `fail_times` 次 goto timeout，之後回一版正常 200。"""
        calls = {"n": 0}

        class _Resp:
            status = 200

        class _Page:
            def goto(self_inner, url, **kw):
                calls["n"] += 1
                if calls["n"] <= fail_times:
                    raise TimeoutError(
                        "Page.goto: Timeout 90000ms exceeded.\n"
                        f'  - navigating to "{url}"')
                return _Resp()

            def wait_for_timeout(self_inner, _ms):
                return None

            def content(self_inner):
                return "<html>" + "x" * 200_000 + "</html>"

        with unittest.mock.patch.object(type(bf), "_ensure_page",
                                        lambda _s: _Page()), \
                unittest.mock.patch.object(type(bf), "_pace", lambda _s: None), \
                unittest.mock.patch.object(type(bf), "_TIMEOUT_BACKOFF", 0):
            yield calls

    def test_a_transient_hang_is_retried_and_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            bf = self._fetcher(tmp)
            with self._hanging_page(bf, fail_times=1) as calls:
                html = bf.get("https://www.sportsbetform.com.au/449031/3416233/")
            self.assertIsNotNone(html)
            self.assertEqual(calls["n"], 2)      # 試多次先係修正嘅重點
            self.assertIsNone(bf.stop_reason)
            self.assertEqual(bf.timeout_streak, 0)

    def test_one_dead_page_does_not_trip_the_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            bf = self._fetcher(tmp)
            with self._hanging_page(bf, fail_times=99):
                html = bf.get("https://www.sportsbetform.com.au/449031/3416233/")
            self.assertIsNone(html)
            # ⚠️ 呢個 assert 就係成個修正：一版攞唔到 ≠ 個站拒絕。
            self.assertIsNone(bf.stop_reason)
            self.assertEqual(bf.timeout_streak, 1)

    def test_a_streak_of_dead_pages_does_trip_the_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            bf = self._fetcher(tmp)
            with self._hanging_page(bf, fail_times=99):
                for i in range(bf._TIMEOUT_GATE_STREAK):
                    bf.get(f"https://www.sportsbetform.com.au/449031/34162{i}/")
            self.assertIsNotNone(bf.stop_reason)
            self.assertIn("timeout", bf.stop_reason.lower())

    def test_a_success_clears_the_streak(self):
        """整晚零散嘅單版 hang 唔應該慢慢累積到收工。"""
        with tempfile.TemporaryDirectory() as tmp:
            bf = self._fetcher(tmp)
            with self._hanging_page(bf, fail_times=99):
                bf.get("https://www.sportsbetform.com.au/449031/3416233/")
            self.assertEqual(bf.timeout_streak, 1)
            with self._hanging_page(bf, fail_times=0):
                bf.get("https://www.sportsbetform.com.au/449031/3416234/")
            self.assertEqual(bf.timeout_streak, 0)
            self.assertIsNone(bf.stop_reason)


class TestLocalNetworkGate(unittest.TestCase):
    """DNS／Wi-Fi 故障要同遠端拒絕分開，冷卻後亦要真係重新出網。"""

    def _fetcher(self, tmp):
        import sb_browser_fetch
        cache_patch = unittest.mock.patch.object(
            sb_browser_fetch, "cache_path",
            lambda url: Path(tmp) / (__import__("hashlib")
                                     .sha1(url.encode()).hexdigest() + ".html"))
        cache_patch.start()
        self.addCleanup(cache_patch.stop)
        return sb_browser_fetch.BrowserFetcher(
            delay=0, origin_candidates=[], log=lambda _m: None
        )

    def test_dns_exhaustion_is_network_not_site_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            bf = self._fetcher(tmp)

            class _Page:
                def goto(self, _url, **_kwargs):
                    raise RuntimeError("Page.goto: net::ERR_NAME_NOT_RESOLVED")

            with unittest.mock.patch.object(type(bf), "_ensure_page",
                                            lambda _s: _Page()), \
                    unittest.mock.patch.object(type(bf), "_pace", lambda _s: None), \
                    unittest.mock.patch.object(type(bf), "_NETWORK_BACKOFF", 0):
                self.assertIsNone(bf.get(
                    "https://www.sportsbetform.com.au/449031/3416233/"))
            self.assertIsNone(bf.stop_reason)
            self.assertIn("本機問題", bf.network_reason)

    def test_fetch_page_records_a_network_gate(self):
        runlog = S.RunLog("test", date(2026, 9, 24),
                          Path(tempfile.mkdtemp()) / "run.json")
        runlog.browser_session = types.SimpleNamespace(
            get=lambda *_a, **_k: None,
            stop_reason=None,
            network_reason="DNS 未恢復（本機問題）",
        )
        self.assertIsNone(S.fetch_page(runlog, "https://example.invalid/x",
                                       where="Darwin R4"))
        self.assertEqual(runlog.outbound_gate_kind, "network")
        self.assertEqual(runlog.data["steps"][-1]["step"], "network-gate")

    def test_chrome_launch_failure_is_local_not_site_refusal(self):
        """2026-11-03：主動重開時 Chrome 180 秒開唔到，Telegram 話 12 個馬場被拒。"""
        with tempfile.TemporaryDirectory() as tmp:
            bf = self._fetcher(tmp)

            def _fail(_s):
                raise TimeoutError("BrowserType.launch_persistent_context: "
                                   "Timeout 180000ms exceeded.")

            with unittest.mock.patch.object(type(bf), "_ensure_page", _fail):
                self.assertIsNone(bf.get(
                    "https://www.sportsbetform.com.au/454885/3464023/"))
            self.assertIsNone(bf.stop_reason)
            self.assertIn("開唔到真 Chrome", bf.launch_reason)
            bf.reset_gate()
            self.assertIsNone(bf.launch_reason)

    def test_fetch_page_records_a_local_gate_with_honest_message(self):
        runlog = S.RunLog("test", date(2026, 11, 3),
                          Path(tempfile.mkdtemp()) / "run.json")
        runlog.browser_session = types.SimpleNamespace(
            get=lambda *_a, **_k: None,
            stop_reason=None,
            network_reason=None,
            launch_reason="開唔到真 Chrome（TimeoutError）",
        )
        self.assertIsNone(S.fetch_page(runlog, "https://example.invalid/x",
                                       where="Randwick R4"))
        self.assertTrue(runlog.site_refusing)
        self.assertEqual(runlog.outbound_gate_kind, "local")
        self.assertEqual(runlog.data["steps"][-1]["step"], "local-gate")
        message = S.outbound_gate_message(runlog, "個站今次 run 已經明確拒絕",
                                          "本機網絡今輪未恢復")
        self.assertIn("唔係個站拒絕", message)
        self.assertNotIn("明確拒絕", message)

    def test_round_reset_clears_fetcher_gate_before_retry(self):
        session = types.SimpleNamespace(reset_gate=unittest.mock.Mock())
        runlog = types.SimpleNamespace(
            site_refusing=True,
            outbound_gate_kind="network",
            network_unavailable_reason="DNS 未恢復",
            browser_session=session,
        )
        S.reset_outbound_gate(runlog)
        self.assertFalse(runlog.site_refusing)
        self.assertIsNone(runlog.outbound_gate_kind)
        self.assertIsNone(runlog.network_unavailable_reason)
        session.reset_gate.assert_called_once_with()


class SpeedmapWarmingTests(unittest.TestCase):
    """官方 Speedmap 要落 cache，但唔可以影響抽取主線。

    2026-09-02：`write_meeting()` 由來冇收過 `speedmaps=`，而 claw 跑
    `WC_SB_CACHE_ONLY=1` 只讀 cache —— 所以語料庫 11,356 行 `SpeedPos:` 全部
    係 `-`。而家日常抽取會順手暖 Speedmap 版嘅 cache。

    守住三樣：已 cache 唔會重抽、個站拒絕即刻收手、單版失敗唔會炸咗成個 run。
    """

    def _runlog(self):
        log = types.SimpleNamespace()
        log.site_refusing = False
        log.steps = []
        log.step = lambda name, status, **d: log.steps.append((name, status, d))
        log.warn = lambda message: None
        return log

    def test_已經有_cache_就唔會再攞(self):
        import au_daily_schedule as sched
        runlog = self._runlog()
        calls = []
        with unittest.mock.patch.object(sched, "fetch_page", lambda *a, **k: calls.append(a) or "html"), \
             unittest.mock.patch("sb_browser_fetch.cache_path", lambda url: Path(__file__)):
            got = sched.warm_speedmap_pages(runlog, "m1", ["r1", "r2"], "測試")
        self.assertEqual(got, 2)
        self.assertEqual(calls, [], "已 cache 嘅唔應該出網")

    def test_個站拒絕就收手(self):
        import au_daily_schedule as sched
        runlog = self._runlog()
        missing = Path("/nonexistent/never-here.html")

        def refuse(rl, url, **kwargs):
            rl.site_refusing = True
            return None

        with unittest.mock.patch.object(sched, "fetch_page", refuse), \
             unittest.mock.patch("sb_browser_fetch.cache_path", lambda url: missing):
            got = sched.warm_speedmap_pages(runlog, "m1", ["r1", "r2", "r3"], "測試")
        self.assertEqual(got, 0)

    def test_可以熄咗(self):
        import au_daily_schedule as sched
        runlog = self._runlog()
        with unittest.mock.patch.dict(os.environ, {"WC_AU_SPEEDMAP": "0"}):
            self.assertEqual(sched.warm_speedmap_pages(runlog, "m1", ["r1"], "測試"), 0)


class TestMirrorStripsMaclOnDenial(unittest.TestCase):
    """Drive 鏡像撞到 EPERM 時，除咗 `com.apple.macl` 再試一次。

    2026-09-05：AU 鏡像每次 run 都有一個檔 replace 失敗（`PermissionError`），
    而同一次 run 其餘 765 個檔全部 copy 得。實測 AU_Racing 鏡像目錄 54 個檔
    **得 1 個**有 `com.apple.macl`（macOS 逐檔 TCC 綁定），而佢就係唯一失敗嗰個。

    ⚠️ 機制未完全證實：喺有 Full Disk Access 嘅互動 shell 度，即使加返個 macl
    都 replace 得，所以出事嘅似係 macl + Drive FileProvider + launchd 冇對應
    授權三者夾埋，而嗰個 context 喺測試度複製唔到。所以呢個補救只喺 EPERM
    **之後**先行，唔會無端端剝人哋個 xattr。
    """

    def test_a_denied_replace_retries_after_stripping_macl(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dst = root / "source.csv", root / "mirror.csv"
            src.write_text("current")
            dst.write_text("stale")
            real_replace = os.replace
            calls = {"replace": 0, "strip": 0}

            def replace(source, target):
                if Path(target) == dst:
                    calls["replace"] += 1
                    if calls["strip"] == 0:        # 未除 macl 之前一律拒絕
                        raise PermissionError("FileProvider placeholder")
                return real_replace(source, target)

            def strip(path):
                calls["strip"] += 1
                return True

            with (
                unittest.mock.patch.object(S.os, "replace", side_effect=replace),
                unittest.mock.patch.object(S, "_strip_macl", side_effect=strip),
            ):
                actual = S.atomic_copy2(src, dst)

            self.assertEqual(actual, dst, "除完 macl 應該直接寫到本尊，唔使 fallback")
            self.assertEqual(dst.read_text(), "current")
            self.assertEqual(calls["strip"], 1)
            self.assertEqual(calls["replace"], 2, "應該係「試一次、除、再試一次」")

    def test_it_never_unlinks_the_destination(self):
        """換新 inode 睇落吸引，但 unlink 成功而 replace 仍然失敗 =
        舊鏡像冇咗、新嘅又寫唔入，比留住過期 copy 更差。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dst = root / "source.csv", root / "mirror.csv"
            src.write_text("current")
            dst.write_text("stale")
            real_replace = os.replace
            unlinked = []

            def replace(source, target):
                if Path(target) == dst:
                    raise PermissionError("always denied")
                return real_replace(source, target)

            original_unlink = Path.unlink

            def unlink(self, *a, **kw):
                if self == dst:
                    unlinked.append(self)
                return original_unlink(self, *a, **kw)

            with (
                unittest.mock.patch.object(S.os, "replace", side_effect=replace),
                unittest.mock.patch.object(S, "_strip_macl", return_value=True),
                unittest.mock.patch.object(Path, "unlink", unlink),
            ):
                S.atomic_copy2(src, dst)

            self.assertEqual(unlinked, [], "唔准 unlink 目標檔")
            self.assertEqual(dst.read_text(), "stale", "原本嗰份要原封不動")

    def test_a_latest_file_that_stays_denied_fails_loudly(self):
        """`.latest` 冇 fallback 可以砌 —— 寫唔到就要嗌，唔好靜靜當成功。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dst = root / "source.csv", root / "mirror.latest.csv"
            src.write_text("current")
            dst.write_text("stale")

            def replace(source, target):
                raise PermissionError("always denied")

            with (
                unittest.mock.patch.object(S.os, "replace", side_effect=replace),
                unittest.mock.patch.object(S, "_strip_macl", return_value=True),
                self.assertRaises(PermissionError) as raised,
            ):
                S.atomic_copy2(src, dst)
            self.assertIn("com.apple.macl", str(raised.exception),
                          "錯誤訊息要講埋已經試過咩補救")

    def test_strip_macl_treats_a_missing_xattr_as_success(self):
        """本來就冇 macl ≠ 失敗 —— 我哋要嘅係「而家冇」。"""
        completed = subprocess.CompletedProcess(
            ["xattr"], 1, stdout="", stderr="xattr: No such xattr: com.apple.macl")
        with unittest.mock.patch.object(S.subprocess, "run", return_value=completed):
            self.assertTrue(S._strip_macl(Path("/tmp/whatever")))

    def test_strip_macl_survives_a_missing_xattr_binary(self):
        with unittest.mock.patch.object(S.subprocess, "run", side_effect=OSError):
            self.assertFalse(S._strip_macl(Path("/tmp/whatever")))


class TestErrorExcerpt(unittest.TestCase):
    """失敗通知要報**真錯**，唔係 stdout 尾。

    2026-09-06 AU 晚更死喺
    `generate_static.py: error: --au-meeting-dir requires --base-snapshot`，
    但通知報咗 `Scanning for meetings...`，於是診斷判成「對唔上任何已知模式 ——
    呢個係新嘅，要人睇」。成因：stderr 無緩衝、stdout 唔係 tty 時整塊緩衝，
    所以一個即刻死嘅 argparse 錯會排喺 stdout 尾**之前**。
    成個排程有 12 處用緊 `out.splitlines()[-1]`，即係每一個失敗都報緊噪音。
    """

    ARGPARSE_TAIL = (
        "usage: generate_static.py [-h] [--base-snapshot BASE_SNAPSHOT]\n"
        "generate_static.py: error: --au-meeting-dir requires --base-snapshot\n"
        "🏇 Generating static dashboard...\n"
        "   Scanning for meetings...\n"
    )

    def test_it_picks_the_error_not_the_stdout_tail(self):
        got = S.error_excerpt(self.ARGPARSE_TAIL, 2)
        self.assertIn("requires --base-snapshot", got)
        self.assertNotIn("Scanning for meetings", got)

    def test_a_traceback_wins_over_later_chatter(self):
        out = "Traceback (most recent call last):\nValueError: boom\ndone\n"
        self.assertIn("ValueError", S.error_excerpt(out, 1))

    def test_it_takes_the_last_error_when_there_are_several(self):
        out = "error: first\nnoise\nerror: second\ntrailing\n"
        self.assertEqual(S.error_excerpt(out, 1), "error: second")

    def test_no_error_marker_falls_back_to_the_last_line(self):
        self.assertEqual(S.error_excerpt("one\ntwo\nthree\n", 1), "three")

    def test_empty_output_reports_the_return_code(self):
        self.assertEqual(S.error_excerpt("", 7), "rc=7")
        self.assertEqual(S.error_excerpt("   \n\n", 7), "rc=7")

    def test_it_is_length_capped(self):
        self.assertLessEqual(len(S.error_excerpt("error: " + "x" * 999, 1)), 220)

    def test_the_scheduler_no_longer_uses_the_raw_tail(self):
        """結構閘。用 AST，唔用字串比對 —— 註釋同 docstring 提到佢係啱嘅，
        真正唔准嘅係仲有 code 咁樣攞尾行。"""
        import ast
        tree = ast.parse(Path(S.__file__).read_text(encoding="utf-8"))
        bad = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Subscript):
                continue
            value = node.value
            if not (isinstance(value, ast.Call)
                    and isinstance(value.func, ast.Attribute)
                    and value.func.attr == "splitlines"):
                continue
            # 只禁 `[-1]`。`[-40:]`（記 log 尾幾行）係正當嘅，唔好一竹篙打一船。
            index = node.slice
            if isinstance(index, ast.Index):          # py<3.9 相容
                index = index.value
            if (isinstance(index, ast.UnaryOp) and isinstance(index.op, ast.USub)
                    and isinstance(index.operand, ast.Constant)
                    and index.operand.value == 1):
                bad.append(node.lineno)
        self.assertEqual(bad, [], f"呢啲行仲攞緊 splitlines()[-1]：{bad}")


class TestSnapshotNeedsABase(unittest.TestCase):
    """冇 live snapshot 就唔准由零 build —— 嗰份只有今晚嘅場次，一發佈就
    掃走板上其餘所有嘢（包括 HKJC）。

    2026-09-06：三次 live-snapshot timeout 之後 `current` 係 None，而合併
    路徑照砌 `--au-meeting-dir` 而唔加 `--base-snapshot`。argparse 拒絕咗，
    **意外咁擋住咗一次破壞性發佈**。而嗰句 warning 仲寫住「build 會由
    deploy.sh 自己下載」—— 假嘅，條 code 根本行唔到嗰步。
    """

    def test_no_base_snapshot_fails_fast_with_the_real_reason(self):
        runlog = unittest.mock.MagicMock()
        with tempfile.TemporaryDirectory() as tmp:
            # 要真係存在 —— 合併前個 live_dirs 過濾器會剔走唔喺度嘅 folder，
            # 咁就會行咗另一條 error path，測唔到呢個閘。
            folder = Path(tmp) / "2026-09-06 Bendigo Race 1-10"
            folder.mkdir()
            with (
                unittest.mock.patch.object(S, "download_live_snapshot",
                                           return_value=None),
                unittest.mock.patch.object(S, "run_cmd") as run_cmd,
            ):
                with self.assertRaises(S.TemporaryFailure) as raised:
                    S.build_snapshot(runlog, [folder])
        message = str(raised.exception)
        self.assertIn("live snapshot", message)
        self.assertIn("掃走", message, "要講明後果，唔係淨係話失敗")
        run_cmd.assert_not_called(), "唔准砌一個實會失敗嘅命令出嚟"

    def test_the_warning_no_longer_claims_deploy_will_handle_it(self):
        src = Path(S.__file__).read_text(encoding="utf-8")
        code = [ln for ln in src.splitlines()
                if "deploy.sh 自己下載" in ln and not ln.strip().startswith("#")]
        self.assertEqual(code, [], "嗰句係假嘅，唔可以留返做 runlog 訊息")


class TestBetfairDisplayPrices(unittest.TestCase):
    """Betfair 價只係落注格底細灰字：攞到就追加寫檔；任何失敗只記一步，唔 warn、唔拋。"""

    def _run(self, fake):
        import json as _json
        import tempfile as _tf
        import types as _types
        old = sys.modules.get("au_betfair_prices")
        sys.modules["au_betfair_prices"] = _types.SimpleNamespace(
            load_env_file=lambda: True, venue_prices=fake)
        try:
            with _tf.TemporaryDirectory() as tmp:
                folder = Path(tmp) / "2026-11-18 Sandown Lakeside Race 1-8"
                folder.mkdir()
                runlog = S.RunLog("morning", S.date(2026, 11, 18), Path(tmp) / "run.json")
                n = S.record_betfair_prices(runlog, folder, "morning-refresh")
                path = folder / S.BETFAIR_ODDS_HISTORY
                hist = _json.loads(path.read_text()) if path.exists() else None
                return n, hist, runlog
        finally:
            if old is None:
                sys.modules.pop("au_betfair_prices", None)
            else:
                sys.modules["au_betfair_prices"] = old

    def test_prices_appended_by_name(self):
        seen = {}

        def fake(day, venue):
            seen.update(day=day, venue=venue)
            return {"dontbackdown": {"win": 4.2, "place": 1.8}}
        n, hist, runlog = self._run(fake)
        self.assertEqual((n, seen["venue"], str(seen["day"])), (1, "Sandown Lakeside", "2026-11-18"))
        (stamp, prices), = hist.items()
        self.assertTrue(stamp.endswith("|morning-refresh"))
        self.assertEqual(prices, {"dontbackdown": [4.2, 1.8]})

    def test_betfair_error_never_breaks_the_run(self):
        def boom(day, venue):
            raise RuntimeError("listMarketCatalogue: UNEXPECTED_ERROR")
        n, hist, runlog = self._run(boom)
        self.assertEqual((n, hist), (0, None))
        self.assertEqual(runlog.data.get("warnings") or [], [])
        self.assertTrue(any(s.get("step") == "betfair-prices" and s.get("status") == "skipped"
                            for s in runlog.data.get("steps", [])))


def test_sunshine_coast_poly_never_matches_turf():
    venues = ['Sunshine Coast', 'Sunshine Coast Poly Track']
    assert S.match_venue('sunshine_coast', venues) == 'Sunshine Coast'
    assert S.match_venue('sunshine_coast_poly', venues) == 'Sunshine Coast Poly Track'
    assert S.match_venue('sunshine_coast_poly', ['Sunshine Coast']) is None


def test_index_slug_for_prefers_exact_poly_over_turf():
    """Sol 2026-12-03：Poly 資料夾反查唔可以揀中排先嘅草地 slug。"""
    index = {"sunshine-coast": {}, "sunshine-coast-polytrack": {}}
    assert S.index_slug_for(index, "2026-12-03 Sunshine Coast Poly") == "sunshine-coast-polytrack"
    assert S.index_slug_for(index, "2026-12-03 Sunshine Coast") == "sunshine-coast"

class TestBatchMergeFallback(unittest.TestCase):
    def test_stuck_batch_times_out_without_expensive_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / 'live.json'
            base.write_text('{"meetings": []}')
            folders = [root / 'A', root / 'B']
            for folder in folders:
                folder.mkdir()
            marker = root / 'done'
            marker.touch()
            deadline = time.time() + 2.0
            calls = []
            real_run = S.run_cmd
            def run(cmd, **kwargs):
                calls.append(cmd)
                if len(calls) == 1:
                    return real_run([sys.executable, '-c', 'import time; time.sleep(10)'], **kwargs)
                Path(cmd[cmd.index('--output-json') + 1]).write_text('{}')
                return 0, ''
            runlog = S.RunLog('morning', date(2026, 12, 12), root / 'run.json')
            with unittest.mock.patch.object(S, 'WORK_DIR', root), \
                 unittest.mock.patch.object(S, 'ARCHIVE_ROOT', root / 'Archive'), \
                 unittest.mock.patch.object(S, '_progressive_drain_marker', marker, create=True), \
                 unittest.mock.patch.dict(os.environ, {'WC_AU_PUBLICATION_DRAIN_SECONDS': '2'}), \
                 unittest.mock.patch.object(S, 'download_live_snapshot', return_value=base), \
                 unittest.mock.patch.object(S, 'run_cmd', side_effect=run):
                with self.assertRaises(S.TemporaryFailure):
                    S.build_snapshot(runlog, folders, recover_unpublished=False)
            self.assertLess(time.time(), deadline)
            self.assertEqual(len(calls), 1)

    def test_failed_batch_retries_each_meeting_from_original_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / 'live.json'
            base.write_text('{"meetings": []}')
            folders = [root / 'A', root / 'B']
            for folder in folders:
                folder.mkdir()
            calls = []
            def run(cmd, **kwargs):
                calls.append(cmd)
                if len(calls) == 1:
                    return 1, 'batch failed'
                Path(cmd[cmd.index('--output-json') + 1]).write_text('{}')
                return 0, ''
            runlog = S.RunLog('morning', date(2026, 12, 12), root / 'run.json')
            with unittest.mock.patch.object(S, 'WORK_DIR', root), \
                 unittest.mock.patch.object(S, 'ARCHIVE_ROOT', root / 'Archive'), \
                 unittest.mock.patch.object(S, 'download_live_snapshot', return_value=base), \
                 unittest.mock.patch.object(S, 'run_cmd', side_effect=run):
                result, _, merged = S.build_snapshot(runlog, folders, recover_unpublished=False)
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[1][calls[1].index('--base-snapshot') + 1], str(base))
            self.assertEqual(calls[2][calls[2].index('--base-snapshot') + 1], str(root / 'merge-01.json'))
            self.assertEqual(merged, folders)
            self.assertEqual(result, root / 'merge-02.json')


def test_benter_retry_exception_does_not_skip_today(monkeypatch):
    import sys
    from datetime import date
    from types import SimpleNamespace
    calls = []
    caches = []
    def run_day(day, history_cache=None):
        calls.append(day)
        caches.append(history_cache)
        if day.day == 15:
            raise ValueError('retry failed')
        return {'day': str(day), 'status': 'ok'}
    fake = SimpleNamespace(retry_days=lambda *a: [date(2026, 12, 15), date(2026, 12, 16)], run_day=run_day)
    monkeypatch.setitem(sys.modules, 'au_benter_stage2', fake)
    log = SimpleNamespace(warn=lambda *a: None, step=lambda *a, **k: None)
    S.step_benter_stage2(log, date(2026, 12, 16))
    assert calls == [date(2026, 12, 15), date(2026, 12, 16)]
    assert caches[0] is not None and caches[0] is caches[1]   # 幾日共用同一份歷史（K303）

def test_midday_waits_for_morning(monkeypatch, tmp_path):
    monkeypatch.setattr(S, "LOG_DIR", tmp_path)
    monkeypatch.delenv("WC_AU_LOCK_WAIT_SECONDS", raising=False)
    lock = unittest.mock.Mock(side_effect=lambda **kw: contextlib.nullcontext(False))
    monkeypatch.setattr(S, "single_run_lock", lock)
    args = ["--mode", "morning", "--skip-review", "--skip-analysis", "--no-notify"]
    assert S.main(args) == S.EXIT_TEMPORARY
    lock.assert_called_with(wait_seconds=5400, poll_seconds=1)
    assert S.main(["--mode", "morning"]) == S.EXIT_TEMPORARY
    lock.assert_called_with(wait_seconds=2700, poll_seconds=30)
    monkeypatch.setenv("WC_AU_LOCK_WAIT_SECONDS", "7")
    assert S.main(args) == S.EXIT_TEMPORARY
    lock.assert_called_with(wait_seconds=7, poll_seconds=1)
    assert S.main(args + ["--skip-refresh"]) == S.EXIT_OK
    assert lock.call_args.kwargs["wait_seconds"] == 0


def test_reflector_partial_positions(monkeypatch, tmp_path):
    (tmp_path / "Race_Results_Reflector.md").write_text(
        "## Race 1\n1st: #1\n1st: #2\n3rd: #4\n"
        "## Race 2\n2nd: #9\n5th: #1\n"
        "## Race 3\n1st: #1\n3rd: #2\n4th: #4\n"
        "## Race 4\n1st: #1\n2nd: #1\n3rd: #4\n"
        "## Race 5\n1st: #1\n2nd: #2\n")
    (tmp_path / "X Race 5 Racecard.md").write_text("1. One\n2. Two\n3. X status:Scratched\n")
    monkeypatch.setattr(S, "run_cmd", lambda *a, **k: (0, ""))
    built = S.build_results_file(None, tmp_path, "x")
    assert built["races_with_results"] == [1, 5]
    assert built["incomplete_races"] == [2, 3, 4]


def test_partial_results_are_retried_before_archive(monkeypatch, tmp_path):
    folder = tmp_path / "2026-12-18 Canterbury Race 1-2"
    folder.mkdir()
    monkeypatch.setattr(S, "mapping_key_for", lambda f: f.name)
    monkeypatch.setattr(S, "race_numbers", lambda f: [1, 2])
    monkeypatch.setattr(S, "date_has_results_elsewhere", lambda *a: True)
    monkeypatch.setattr(S, "run_cmd", lambda *a, **k: (1, "mock reflector"))
    for day, failed, built, expected in [
        (18, 0, dict(ok=True, races_with_results=[1]), "partial_results"),
        (19, 1, dict(ok=True, races_with_results=[1]), "partial_results"),
        (19, 0, dict(ok=True, races_with_results=[1], incomplete_races=[2]), "partial_results"),
        (18, 0, dict(ok=False, empty_cache=True), "pending_results"),
        (19, 1, dict(ok=False, empty_cache=True), "pending_results"),
        (19, 0, dict(ok=False), "pending_results"),
        (19, 0, dict(ok=False, empty_cache=True), "meeting_abandoned"),
        (19, 0, dict(ok=True, races_with_results=[1]), "partial_meeting_abandoned"),
    ]:
        log = unittest.mock.Mock()
        refresh = unittest.mock.Mock(return_value=dict(refreshed=2-failed, failed=failed))
        monkeypatch.setattr(S, "refresh_result_pages", refresh)
        monkeypatch.setattr(S, "build_results_file", lambda *a: built)
        S.review_one_meeting(log, folder, today=date(2026, 12, day), no_archive=True)
        refresh.assert_called_once()
        assert log.meeting.call_args_list[0].args[1] == expected


def test_snapshot_signature_tracks_ticket_calibration():
    import copy
    a = {'races': {'k': {'races_by_analyst': {'Kelvin': [{'race_number': 1, 'ticket_preview': {'borrowed_fit_day': '2026-12-19', 'legs': [1]}}]}}}}
    b = copy.deepcopy(a)
    b['races']['k']['races_by_analyst']['Kelvin'][0]['ticket_preview'] = {'legs': [2]}
    assert S.snapshot_signature(a) != S.snapshot_signature(b)
    assert S.snapshot_signature(a) == S.snapshot_signature(copy.deepcopy(a))


def test_midday_main_preserves_failure_kind(tmp_path, monkeypatch, capsys):
    from shared_wong_choi.command_adapter import last_json_object
    from unittest.mock import Mock
    monkeypatch.setattr(S, "AU_RACING", tmp_path)
    monkeypatch.setattr(S, "LOG_DIR", tmp_path)
    monkeypatch.setattr(S, "check_data_root", lambda log: True)
    monkeypatch.setattr(S, "log", lambda line: None)
    close = Mock()
    monkeypatch.setattr(S, "close_browser", close)
    for exc, expected, status in [(RuntimeError("bad data"), 1, "failed"),
                                  (S.TemporaryFailure("no base"), 75, "partial")]:
        monkeypatch.setattr(S, "run_morning", Mock(side_effect=exc))
        code = S.main(["--mode", "morning", "--today", "2026-12-29", "--skip-review",
                       "--skip-analysis", "--rounds", "2", "--round-gap", "300", "--json", "--no-notify"])
        assert code == expected
        run = last_json_object(capsys.readouterr().out)
        assert run["status"] == status and str(exc) in run["errors"][-1]["message"]
    assert close.call_count == 2
