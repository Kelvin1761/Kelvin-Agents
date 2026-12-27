"""審計 #1／#5 重現：段速入口（past_runs.attach）身份核對、L400 換算用排位表實際負磅。

#1 10-19 沙田 R1 嘅賽績檔實際係 10-21 跑馬地；段速重讀只按馬號配對，R1 禾道威收到太子嘅 23.56 秒末段。
#5 11-22 R3 #11 銳行星：賽績檔頂部係黃智弘 122 磅，排位表／賽果係梁家俊 125 磅，換算用咗 122。
"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
for path in (SCRIPTS,
             ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi/scripts",
             ROOT / ".agents/skills/hkjc_racing/hkjc_reflector/scripts",
             ROOT / ".agents/scripts", ROOT):
    sys.path.insert(0, str(path))

from hkjc_racing_engine import past_runs, scoring  # noqa: E402
from hkjc_racing_engine.features import speed  # noqa: E402


def _formguide(day="19/10/2026", race=1, venue="沙田", name="禾道威", today_weight=122, l400="23.56"):
    return f"""#### 賽事概覽 (Race Overview)
- 賽事日期 / 場次 / 跑道及場地狀況: {day} / 第{race}場 / {venue} 草地 - A 賽道 第四班 060-040 1200米

#### 全場馬匹分析 (Full Field Analysis)
馬號: 1
馬名: {name}
檔位: 3
騎師: 黃智弘
負磅: {today_weight}
排位體重: 1100

往績紀錄:
  [1] 28/09/2026 | 日數: 21 | 沙田 "A" 1200 好
      檔位: 5 | 馬重: 1100 | 負磅: 122 | 騎師: 黃智弘 | 名次: 4 / 14
      能量: 80 | 分段時間: 23.90, 22.50, {l400}
"""


def _horses(name="禾道威", **data):
    return {"1": {"horse_name": name, "_data": {"raw_l400": "23.56", **data}}}


CTX = {"race_class": "第四班", "race_number": 1, "venue": "沙田"}
RACE_DAY = date(2026, 10, 19)


class FormguideIdentityTests(unittest.TestCase):
    def test_formguide_from_another_meeting_writes_nothing(self):
        # 審計 #1 原狀：10-21 跑馬地檔放喺 10-19 沙田 R1 位置 —— 舊程式照寫 l400_last_run（23.56）。
        horses = _horses()
        ctx = dict(CTX)
        n = past_runs.attach(_formguide(day="21/10/2026", venue="跑馬地"), horses, ctx, RACE_DAY)
        self.assertEqual(n, 0)
        for key in past_runs.PAST_RUN_KEYS:
            self.assertNotIn(key, horses["1"]["_data"])
        self.assertIn("日期", ctx["past_runs_rejected"])

    def test_wrong_race_number_or_venue_writes_nothing(self):
        for kw, fragment in (({"race": 2}, "第2場"), ({"venue": "跑馬地"}, "場地")):
            horses, ctx = _horses(), dict(CTX)
            self.assertEqual(past_runs.attach(_formguide(**kw), horses, ctx, RACE_DAY), 0)
            self.assertNotIn("l400_last_run", horses["1"]["_data"])
            self.assertIn(fragment, ctx["past_runs_rejected"])

    def test_missing_header_writes_nothing(self):
        text = _formguide().split("#### 全場馬匹分析 (Full Field Analysis)\n", 1)[1]
        horses, ctx = _horses(), dict(CTX)
        self.assertEqual(past_runs.attach(text, horses, ctx, RACE_DAY), 0)
        self.assertIn("表頭", ctx["past_runs_rejected"])

    def test_same_number_different_horse_is_not_attached_and_stale_values_cleared(self):
        # 日期啱，但 1 號係太子唔係禾道威；Logic 舊值（上次錯配寫入）亦要清走。
        stale = {"l400_last_run": {"date": "2026-09-28", "distance": 1200, "weight": 122, "l400": 23.56},
                 "formguide_today_weight": 122, "sectional_ft": {"points": 1.0}}
        horses, ctx = _horses(**stale), dict(CTX)
        n = past_runs.attach(_formguide(name="太子"), horses, ctx, RACE_DAY)
        self.assertEqual(n, 0)
        for key in past_runs.PAST_RUN_KEYS:
            self.assertNotIn(key, horses["1"]["_data"])
        self.assertEqual(ctx["past_runs_name_mismatch"],
                         [{"horse_number": "1", "horse_name": "禾道威", "formguide_name": "太子"}])

    def test_matching_formguide_still_attaches(self):
        horses, ctx = _horses(), dict(CTX)
        self.assertEqual(past_runs.attach(_formguide(), horses, ctx, RACE_DAY), 1)
        self.assertEqual(horses["1"]["_data"]["l400_last_run"]["l400"], 23.56)
        self.assertNotIn("past_runs_rejected", ctx)
        self.assertNotIn("past_runs_name_mismatch", ctx)

    def test_old_iso_header_and_english_venue_are_accepted(self):
        text = _formguide().replace("19/10/2026 / 第1場 / 沙田 草地", "2026-10-19 / 第1場 / 沙田 / 1200米")
        horses = _horses()
        self.assertEqual(past_runs.attach(text, horses, {**CTX, "venue": "Sha Tin"}, RACE_DAY), 1)


class RacecardWeightTests(unittest.TestCase):
    def test_racecard_carried_weight_overrides_stale_formguide_weight(self):
        # 審計 #5：賽績檔頂部 122（舊騎師），排位表實際 125 → 今仗負磅要 125。
        horses = _horses(racecard_carried_weight=125)
        past_runs.attach(_formguide(today_weight=122), horses, dict(CTX), RACE_DAY)
        data = horses["1"]["_data"]
        self.assertEqual(data["formguide_today_weight"], 125)
        adj = speed.l400_weight_adjustment(data)
        if scoring.L400_WEIGHT_ADJUST:
            coef = scoring.l400_weight_seconds_per_lb(1200)
            self.assertEqual(adj["weight_diff"], 3)
            self.assertEqual(adj["adjusted"], float(f"{23.56 + coef * 3:.2f}"))

    def test_without_racecard_weight_formguide_weight_is_used(self):
        horses = _horses()
        past_runs.attach(_formguide(today_weight=122), horses, dict(CTX), RACE_DAY)
        self.assertEqual(horses["1"]["_data"]["formguide_today_weight"], 122)


class OrchestratorPathTests(unittest.TestCase):
    """經 `_align_runner_headers` → `_attach_past_runs`（評分前同一條路）。"""

    @classmethod
    def setUpClass(cls):
        import hkjc_auto_orchestrator as auto
        cls.auto = auto

    def _run(self, card, formguide):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            logic_path = folder / "Race_1_Logic.json"
            (folder / "10-19 Race 1 排位表.md").write_text(card, encoding="utf-8")
            (folder / "10-19 Race 1 賽績.md").write_text(formguide, encoding="utf-8")
            horses = {"1": {"horse_name": "禾道威", "jockey": "黃智弘", "trainer": "T", "weight": "122",
                            "barrier": "3", "_data": {"raw_l400": "23.56"}}}
            ctx = dict(CTX)
            self.auto._align_runner_headers(logic_path, ctx, horses)
            self.auto._attach_past_runs(logic_path, ctx, horses, RACE_DAY)
            return horses["1"], ctx

    def test_jockey_change_uses_racecard_weight(self):
        card = "班次: 第四班\n馬號: 1\n馬名: 禾道威\n負磅: 125\n騎師: 梁家俊\n檔位: 3\n練馬師: T\n評分: 60\n"
        horse, _ = self._run(card, _formguide(today_weight=122))
        self.assertEqual(horse["_data"]["racecard_carried_weight"], 125)
        self.assertEqual(horse["_data"]["formguide_today_weight"], 125)

    def test_apprentice_claim_is_deducted(self):
        card = "班次: 第四班\n馬號: 1\n馬名: 禾道威\n負磅: 125\n騎師: 黃智弘 (-3)\n檔位: 3\n練馬師: T\n評分: 60\n"
        horse, _ = self._run(card, _formguide(today_weight=122))
        self.assertEqual(horse["_data"]["formguide_today_weight"], 122)

    def test_formguide_for_other_horse_is_rejected_after_racecard_alignment(self):
        card = "班次: 第四班\n馬號: 1\n馬名: 禾道威\n負磅: 125\n騎師: 梁家俊\n檔位: 3\n練馬師: T\n評分: 60\n"
        horse, ctx = self._run(card, _formguide(day="21/10/2026", venue="跑馬地", name="太子"))
        self.assertNotIn("l400_last_run", horse["_data"])
        self.assertIn("past_runs_rejected", ctx)


class RerunRegressionTests(unittest.TestCase):
    def test_stale_fields_and_diagnostics_are_reset_on_every_attach(self):
        for text, day in ((_formguide().replace('馬號: 1', '馬號: 2'), RACE_DAY),
                          (_formguide().split('往績紀錄:')[0], RACE_DAY),
                          (_formguide(), None)):
            with self.subTest(day=day, text=text):
                horses = _horses(sectional_ft={'points': 4}, l400_last_run={'l400': 23})
                ctx = {**CTX, 'past_runs_name_mismatch': [{'old': True}], 'past_runs_rejected': 'old'}
                past_runs.attach(text, horses, ctx, day)
                self.assertNotIn('sectional_ft', horses['1']['_data'])
                self.assertNotIn('l400_last_run', horses['1']['_data'])
                self.assertNotIn('past_runs_name_mismatch', ctx)
                self.assertNotEqual(ctx.get('past_runs_rejected'), 'old')

    def test_missing_formguide_keeps_stored_sectionals_but_resets_racecard_weight(self):
        import hkjc_auto_orchestrator as auto
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'Race_1_Logic.json'
            horses = _horses(racecard_carried_weight=125, sectional_ft={'points': 4})
            auto._align_runner_headers(path, dict(CTX), horses)
            auto._attach_past_runs(path, dict(CTX), horses, RACE_DAY)
            self.assertNotIn('racecard_carried_weight', horses['1']['_data'])
            self.assertEqual(horses['1']['_data']['sectional_ft'], {'points': 4})    # 冇賽績檔 = 照舊；錯日／錯馬先清走


class RunnerBlockBoundaryTests(unittest.TestCase):
    def test_suffixed_number_is_not_horse_one(self):
        from hkjc_racing_engine.runner_blocks import runner_blocks
        blocks, duplicates = runner_blocks("馬號: 1\n馬名: 甲\n馬號: 1A\n馬名: 乙\n馬號: 2\n馬名: 丙")
        self.assertEqual(sorted(blocks), [1, 2])
        self.assertEqual(duplicates, set())


if __name__ == "__main__":
    unittest.main()


def test_duplicate_runner_is_unverified_and_warned():
    text = _formguide() + '\n馬號: 1\n馬名: 禾道威\n無往績紀錄\n'
    horses, ctx = _horses(), dict(CTX)
    assert past_runs.attach(text, horses, ctx, RACE_DAY) == 0
    assert 'l400_last_run' not in horses['1']['_data']
    assert ctx.get('past_runs_duplicate_numbers') == [1]
