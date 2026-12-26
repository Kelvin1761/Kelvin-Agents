"""Dashboard 校準機率（shadow）：同 model_probability 同一條公式、條件唔符合唔顯示、唔郁排名。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from services import model_prob_display as D  # noqa: E402
from services.calibration_board_export import export_calibration_board  # noqa: E402


def _setup(tmp_path, **override):
    M = D._mp()
    params = {"status": "ok", "model_id": M.model_id("au"), "a": -0.005, "alpha": 0.08, "gamma": 1.14,
              "beta_win": 0.08, "fit_until": "2026-11-25", "n_days": 20, "n_races": 886}
    params.update(override)
    (tmp_path / "AU_Prob_Calibration.json").write_text(json.dumps(params), encoding="utf-8")
    csv = tmp_path / "Race_1_Auto_Scoring.csv"
    csv.write_text("race_number,horse_number,horse_name,ability_score,rank\n"
                   "1,1,A,62.0,1\n1,2,B,58.5,3\n1,3,C,60.0,2\n1,4,D,50.0,4\n", encoding="utf-8")
    D.load_params.cache_clear()
    return M, params, csv


def test_same_formula_as_model_probability(tmp_path):
    M, params, csv = _setup(tmp_path)
    got = D.race_probabilities(csv, "au", str(tmp_path), race_date="2026-11-26")
    raws = [62.0, 58.5, 60.0, 50.0]
    t3, w = M.top3_probs(raws, params, "au"), M.win_probs(raws, params["beta_win"])
    for i, n in enumerate((1, 2, 3, 4)):
        assert got[n]["top3"] == pytest.approx(float(t3[i]), abs=1e-4)
        assert got[n]["win"] == pytest.approx(float(w[i]), abs=1e-4)
    assert sum(v["win"] for v in got.values()) == pytest.approx(1.0, abs=1e-3)
    assert got[1]["field_n"] == 4 and got[1]["fit_until"] == "2026-11-25"


@pytest.mark.parametrize("override", [{"status": "insufficient"}, {"model_id": "au_golden:old"}, {"alpha": None}])
def test_not_shown_unless_current_and_ok(tmp_path, override):
    _, _, csv = _setup(tmp_path, **override)
    assert D.race_probabilities(csv, "au", str(tmp_path), race_date="2026-11-26") == {}


def test_missing_files_mean_no_probability(tmp_path):
    D.load_params.cache_clear()
    assert D.race_probabilities(tmp_path / "nope.csv", "au", str(tmp_path)) == {}


def test_attach_is_display_only(tmp_path):
    _, _, csv = _setup(tmp_path)

    class H:
        def __init__(self, n, score):
            self.horse_number, self.ability_score, self.final_grade, self.model_probability = n, score, "A", None
    horses = [H(1, 70.0), H(2, 65.0), H(9, 50.0)]       # 9 號唔喺 CSV → 唔掛
    before = [(h.horse_number, h.ability_score, h.final_grade) for h in horses]
    assert D.attach(horses, csv, "au", str(tmp_path), race_date="2026-11-26") == 0
    assert [(h.horse_number, h.ability_score, h.final_grade) for h in horses] == before
    assert all(h.model_probability is None for h in horses)
    complete = [H(n, a) for n, a in enumerate([62, 58.5, 60, 50], 1)]
    assert D.attach(complete, csv, "au", str(tmp_path), race_date="2026-11-26") == 0
    for h, name, rank in zip(complete, "ABCD", [1, 3, 2, 4]):
        h.horse_name, h.rank = name, rank
    assert D.attach(complete, csv, "au", str(tmp_path), race_date="2026-11-26") == 4
    assert complete[0].model_probability["top3"] > 0
    assert complete[0].model_probability["places_paid"] == 0
    assert complete[0].model_probability["place"] is None


def test_calibration_board_export(tmp_path):
    raw = {"experiment": "EXP-20261125-07", "built_at": "x", "low_n": 50, "domains": {
        "au": {"first_day": "2026-08-25", "last_day": "2026-11-25",
               "top3": {"n": 10, "mean_p": 0.3, "hit_rate": 0.31, "ci": [0.2, 0.4], "logloss": 0.55,
                        "market": {"logloss_market": 0.5, "logloss_model": 0.55, "method": "m"},
                        "buckets": [{"bucket": "0.2-0.3", "n": 10, "mean_p": 0.25, "hit_rate": 0.3, "ci": [0.1, 0.5],
                                     "low_n": True}, {"bucket": "0.9-1.0", "n": 0}]},
               "win": {}},
        "nba": {"since": "2026-10-23", "until": "2026-11-16", "overall": {"n": 5, "mean_p": 0.3, "hit_rate": 0.3},
                "market_raw_close": {"gap": 0.04}, "buckets": []}}}
    p = tmp_path / "calibration_board.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    out = export_calibration_board(p)
    secs = {s["key"]: s for s in out["sections"]}
    assert secs["au_top3"]["available"] and secs["au_top3"]["market_logloss"] == 0.5
    assert [b["bucket"] for b in secs["au_top3"]["buckets"]] == ["0.2-0.3"]        # n=0 唔畫
    assert not secs["au_win"]["available"] and not secs["hkjc_top3"]["available"]  # 冇數唔扮有
    assert secs["nba"]["available"] and secs["nba"]["market_gap"] == 0.04
    with pytest.raises(Exception):
        export_calibration_board(tmp_path / "missing.json")


def test_calibration_must_precede_meeting_date(tmp_path):
    _, _, csv = _setup(tmp_path)
    assert D.race_probabilities(csv, "au", str(tmp_path), race_date="2026-11-25") == {}
    assert D.race_probabilities(csv, "au", str(tmp_path), race_date="2026-11-24") == {}
    assert D.race_probabilities(csv, "au", str(tmp_path), race_date="2026-11-26")
    assert D.race_probabilities(csv, "au", str(tmp_path), race_date=None) == {}


def test_tiny_legitimate_win_probability_is_not_a_structural_zero(tmp_path):
    _, params, _ = _setup(tmp_path, alpha=.20, beta_win=.14)
    x = D.calibrated([1, 2, 3, 4], [96., 93., 91., 2.], params, 'au', '2026-11-26')
    assert 0 < x[4]['win'] < .00005
    assert 0 < x[4]['top3'] < .00005
    assert all(isinstance(i['win'], float) for i in x.values())


def test_hkjc_engine_and_blended_params_never_cross(tmp_path):
    M = D._mp()
    base, blended = M.model_id("hkjc"), M.blended_model_id()
    fit = {"status": "ok", "a": 0.0, "alpha": 0.08, "gamma": 1.0, "beta_win": 0.08, "fit_until": "2026-12-20", "n_days": 21, "calibration": M.SPLIT_CALIBRATION}
    path = tmp_path / "HKJC_Prob_Calibration.json"

    def write(payload):
        path.write_text(json.dumps(payload), encoding="utf-8")
        D.load_params.cache_clear()

    short = {"model_id": blended, "status": "insufficient", "n_days": 1, "beta_win": None}
    write({"model_id": base, **fit, "blended": short, "reference_all_models": fit})
    assert D.load_params("hkjc", str(tmp_path))["model_id"] == base
    assert D.load_params("hkjc", str(tmp_path), blended) is None
    assert D.calibration_days(blended, str(tmp_path)) == 1 and D.calibration_days("other", str(tmp_path)) is None
    write({"model_id": base, **fit, "blended": {**fit, "model_id": blended, "beta_win": 0.2}})
    assert D.load_params("hkjc", str(tmp_path), blended)["beta_win"] == 0.2
    assert D.load_params("hkjc", str(tmp_path), base + "+older") is None
    fit.pop("calibration")
    write({"model_id": base, **fit})                      # 分開之前嘅舊檔：兩個模型混埋 fit
    assert D.load_params("hkjc", str(tmp_path)) is None and D.calibration_days(base, str(tmp_path)) is None
    D.load_params.cache_clear()


def test_blended_fit_requires_its_own_split_marker(tmp_path):
    M = D._mp()
    base, blended = M.model_id('hkjc'), M.blended_model_id()
    fit = {'status': 'ok', 'a': 0., 'alpha': .08, 'gamma': 1., 'beta_win': .08,
           'fit_until': '2026-12-20', 'n_days': 21}
    path = tmp_path / 'HKJC_Prob_Calibration.json'
    def load(marker):
        child = {**fit, 'model_id': blended}
        if marker is not None:
            child['calibration'] = marker
        path.write_text(json.dumps({**fit, 'model_id': base, 'calibration': M.SPLIT_CALIBRATION, 'blended': child}))
        D.load_params.cache_clear()
        return D.load_params('hkjc', str(tmp_path), blended)
    assert load(M.SPLIT_CALIBRATION) is not None
    assert load(None) is None
    assert load('wrong') is None
    assert load(M.SPLIT_CALIBRATION) is not None
