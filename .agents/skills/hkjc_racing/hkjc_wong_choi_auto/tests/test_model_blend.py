import copy
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from hkjc_racing_engine import model_blend as mb  # noqa: E402
from hkjc_racing_engine import tags  # noqa: E402

CTX = {"race_date": "2026-12-23", "race_number": 1}


def logic():
    horses = {}
    for i, raw in enumerate((66.0, 60.0, 55.0), 1):
        horses[str(i)] = {"hkjc_horse_id": f"H{i}", "jockey": f"J{i}", "barrier": i, "weight": 120 + i,
                          "python_auto": {"ability_score_raw": raw, "ability_score": raw, "grade": "B",
                                          "shadow_profiles": {"s": {"ability_score_raw": raw + 1, "ability_score": raw + 1}}}}
    return {"horses": horses}


def seal(data, ps=(0.2, 0.5, 0.3)):
    return {"schema": 1, "date": "2026-12-23", "generated_at": "2026-12-23T01:00:00+00:00", "races": {"1": {
        "start_utc": "2026-12-23T10:40:00+00:00",
        "horses": {k: {"p": p, "fingerprint": mb.fingerprint(h)} for (k, h), p in zip(data["horses"].items(), ps)}}}}


class ModelBlendTest(unittest.TestCase):
    def run_apply(self, data, sealed, env="1", reseal=True):
        if reseal and isinstance(sealed, dict):
            try:
                sealed["seal"] = mb.seal(sealed["races"])
            except ValueError:
                sealed["seal"] = "x"
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {mb.ENV: env}):
            if sealed is not None:
                (Path(d) / mb.FILE_NAME).write_text(sealed if isinstance(sealed, str) else json.dumps(sealed))
            return mb.apply(data, CTX, d)

    def test_formula_and_zero_sum(self):
        data = logic(); base = {k: h["python_auto"]["ability_score_raw"] for k, h in data["horses"].items()}
        self.assertTrue(self.run_apply(data, seal(data))["applied"])
        c = mb.frozen()
        want = {k: 10 * (c["a"] * base[k] / 10 + c["b"] * math.log(p / (1 - p))) / c["beta0"] - base[k]
                for k, p in zip(base, (0.2, 0.5, 0.3))}
        mean = sum(want.values()) / 3
        for k, h in data["horses"].items():
            a = h["python_auto"]
            self.assertAlmostEqual(a["model_blend_delta"], want[k] - mean, places=4)
            self.assertAlmostEqual(a["ability_score_raw"], base[k] + a["model_blend_delta"], places=3)
            self.assertAlmostEqual(a["shadow_profiles"]["s"]["ability_score_raw"], base[k] + 1 + a["model_blend_delta"], places=3)
        self.assertAlmostEqual(sum(h["python_auto"]["model_blend_delta"] for h in data["horses"].values()), 0, places=3)

    def test_trial_delta_survives_blend_in_full(self):
        base = logic(); trial = copy.deepcopy(base)
        for h, delta in zip(trial["horses"].values(), (2.1, -1.2, .3)):
            h["python_auto"]["ability_score_raw"] += delta
            h["python_auto"]["trial_score_delta"] = delta
        self.assertTrue(self.run_apply(base, seal(base))["applied"])
        self.assertTrue(self.run_apply(trial, seal(trial))["applied"])
        for key in base["horses"]:
            a = trial["horses"][key]["python_auto"]
            self.assertAlmostEqual(a["ability_score_raw"] - a["trial_score_delta"], base["horses"][key]["python_auto"]["ability_score_raw"], delta=.0002)

    def test_off_by_default_changes_nothing(self):
        data = logic(); before = copy.deepcopy(data)
        self.assertIsNone(self.run_apply(data, seal(data), env="0")); self.assertEqual(data, before)
        with patch.object(mb, "ENABLED", False):
            self.assertIsNone(self.run_apply(data, seal(data))); self.assertEqual(data, before)

    def test_any_problem_disables_whole_race(self):
        def change(field, value):
            def f(d, s): d["horses"]["2"][field] = value
            return f
        cases = [change("jockey", "X"), change("barrier", 9), change("weight", 100), change("jockey", ""),
                 lambda d, s: s["races"]["1"]["horses"].pop("3"),
                 lambda d, s: s.update(date="2026-12-20"), lambda d, s: s["races"].clear(),
                 lambda d, s: s.update(generated_at="2026-12-23T11:00:00+00:00"),
                 lambda d, s: s["races"]["1"]["horses"]["1"].update(p=float("nan")),
                 lambda d, s: s["races"]["1"]["horses"]["1"].update(p=None), lambda d, s: s.update(races=[])]
        for case in cases:
            data = logic(); s = seal(data); case(data, s); before = copy.deepcopy(data["horses"])
            status = self.run_apply(data, s)
            self.assertFalse(status["applied"]); self.assertTrue(status["reason"]); self.assertEqual(data["horses"], before)
        for broken in (None, "{", "[]"):
            data = logic(); before = copy.deepcopy(data["horses"])
            self.assertFalse(self.run_apply(data, broken)["applied"]); self.assertEqual(data["horses"], before)

    def test_changed_probability_breaks_seal(self):
        data = logic(); s = seal(data); s["seal"] = mb.seal(s["races"]); s["races"]["1"]["horses"]["1"]["p"] = 0.9
        status = self.run_apply(data, s, reseal=False)
        self.assertEqual((status["applied"], status["reason"]), (False, "新模型預測檔內容唔完整"))

    def test_withdrawn_horse_disables_race(self):
        data = logic(); s = seal(data); del data["horses"]["3"]
        self.assertFalse(self.run_apply(data, s)["applied"])

    def test_tag(self):
        self.assertEqual(tags._model_blend_tag({"model_blend_delta": 0.04}), [])
        self.assertEqual(tags._model_blend_tag({"model_blend_delta": 0.4})[0]["tone"], "note")
        tag = tags._model_blend_tag({"model_blend_delta": -1.26})[0]
        self.assertEqual((tag["label"], tag["tone"], tag["scored"]), ("新模型 -1.3", "bad", True)); self.assertIn("試上線", tag["why"])
        with patch.object(mb, "ENABLED", False):
            self.assertEqual(tags._model_blend_tag({"model_blend_delta": 3}), [])


class EffectiveModelIdTest(unittest.TestCase):
    """邊個模型出分：純引擎同混合要分得開，矛盾記錄成場唔用。"""

    def scored(self, blended=True, **status):
        data = logic()
        for h in data["horses"].values():
            h["python_auto"]["scoring_contract_id"] = "BASE"
            if blended:
                h["python_auto"].update(model_blend_delta=0.0, model_blend_p=.3)
        if blended:
            data["python_auto_model_blend"] = {"applied": True, "reason": "", **status}
        return data

    def test_real_apply_records_version_and_fallback_is_engine(self):
        data = self.scored(blended=False)
        self.assertEqual(mb.effective_model_id(data), "BASE")
        self.assertTrue(ModelBlendTest.run_apply(self, data, seal(data))["applied"])
        self.assertEqual(data["python_auto_model_blend"]["version"], mb.version())
        self.assertEqual(mb.effective_model_id(data), mb.blended_model_id("BASE"))
        failed = self.scored(blended=False)
        self.assertFalse(ModelBlendTest.run_apply(self, failed, None)["applied"])
        self.assertEqual(mb.effective_model_id(failed), "BASE")

    def test_old_archive_without_version_and_zero_delta_is_still_blended(self):
        self.assertEqual(mb.effective_model_id(self.scored()), "BASE+" + mb.FIRST_VERSION)

    def test_first_version_is_the_formula_that_went_live(self):
        params = {"a": 0.18444966, "b": 0.76332454, "beta0": 1.2664890248583673, "clip": 0.0001}
        with patch.object(mb, "frozen", return_value={**params, "fit": "文字唔影響版本"}):
            self.assertEqual(mb.version(), mb.FIRST_VERSION)
        with patch.object(mb, "frozen", return_value={**params, "a": 0.2}):
            self.assertNotEqual(mb.version(), mb.FIRST_VERSION)
            # 參數改咗之後，舊封存檔嘅版本唔可以跟住變
            self.assertEqual(mb.effective_model_id(self.scored()), "BASE+" + mb.FIRST_VERSION)

    def test_contradictions_are_rejected(self):
        def broken(change, blended=True):
            data = self.scored(blended)
            change(data, data["horses"]["2"]["python_auto"])
            return data
        cases = [broken(lambda d, a: d.pop("python_auto_model_blend")),
                 broken(lambda d, a: d["python_auto_model_blend"].update(applied=False)),
                 broken(lambda d, a: d["python_auto_model_blend"].update(applied="yes")),
                 broken(lambda d, a: d["python_auto_model_blend"].update(version=None)),
                 broken(lambda d, a: a.pop("model_blend_delta")),
                 broken(lambda d, a: a.pop("model_blend_p")),
                 broken(lambda d, a: a.update(model_blend_p=1.5)),
                 broken(lambda d, a: a.update(model_blend_delta=float("nan"))),
                 broken(lambda d, a: a.update(scoring_contract_id="OTHER")),
                 broken(lambda d, a: a.pop("scoring_contract_id")),
                 broken(lambda d, a: d.update(python_auto_model_blend={"applied": True}), blended=False),
                 {"horses": {}}]
        for data in cases:
            with self.assertRaises(ValueError):
                mb.effective_model_id(data)


if __name__ == "__main__":
    unittest.main()


def test_apply_reads_parameters_once():
    data = logic()
    params = mb.frozen()
    with patch.object(mb, 'frozen', side_effect=[params, OSError('temporary')]) as load:
        status = ModelBlendTest.run_apply(None, data, seal(data))
    assert status['applied']
    assert load.call_count == 1
