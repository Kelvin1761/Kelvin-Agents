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
    D.load_document.cache_clear()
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


def _receipt_race(tmp_path, **override):
    """收據式（K187）：純引擎評分 CSV＋有效收據（收據將 4 號推上首選）。→ (M, csv, official)。"""
    import datetime as dt
    sys.path.insert(0, str(BACKEND.parents[1] / ".agents/skills/shared_racing/tests"))
    import blend_fixture as BF
    M, _, _ = _setup(tmp_path, **override)
    folder = tmp_path / "2026-11-26 Randwick Race 1-1"
    now = dt.datetime(2026, 11, 25, 22, tzinfo=dt.timezone.utc)
    BF.blended_meeting(folder, now=now, start=now + dt.timedelta(hours=3))
    return M, folder / "Race_1_Auto_Scoring.csv", BF.R.official(folder, 1)


KW = dict(platform="au", race_date="2026-11-26")


def test_receipt_race_without_blend_calibration_uses_frozen_win_only(tmp_path):
    """混合未夠數擬合：獨贏用凍結公式（食收據分），頭三／入位留空；「原有」仍然係純引擎嗰套校準。"""
    M, csv, official = _receipt_race(tmp_path)
    scores = [official.score[str(n)] for n in (1, 2, 3, 4)]
    got = D.race_probabilities(csv, data_root=str(tmp_path), **KW)
    assert [got[n]["win"] for n in (1, 2, 3, 4)] == pytest.approx(M.blend_win_probs(scores), abs=1e-4)
    assert all(p["top3"] is None and p["place"] is None and p["basis"] == "frozen_weights" for p in got.values())
    (csv.parent / "Race_1_Blend_Receipt.json").unlink()
    plain = D.race_probabilities(csv, data_root=str(tmp_path), **KW)
    assert not any(k.startswith("engine_") or k == "basis" for p in plain.values() for k in p)
    assert {n: (p["engine_win"], p["engine_place"]) for n, p in got.items()} == {n: (p["win"], p["place"]) for n, p in plain.items()}
    assert {p["engine_status"] for p in got.values()} == {"ok"}
    json.dumps(got, allow_nan=False)


@pytest.mark.parametrize("ready", [True, False])
def test_blend_calibration_is_used_only_with_its_own_id(tmp_path, ready):
    M = D._mp()
    blend = {"status": "ok", "model_id": M.blend_model_id() if ready else M.model_id("au"), "a": .1, "alpha": .05, "gamma": 1.0,
             "beta_win": .05, "fit_until": "2026-11-20", "n_days": 20, "n_races": 400}
    M, csv, official = _receipt_race(tmp_path, blend=blend)
    scores = [official.score[str(n)] for n in (1, 2, 3, 4)]
    got = D.race_probabilities(csv, data_root=str(tmp_path), **KW)
    want = M.win_probs(scores, .05) if ready else M.blend_win_probs(scores)
    assert [got[n]["win"] for n in (1, 2, 3, 4)] == pytest.approx(want, abs=1e-4)
    assert (got[1]["top3"] is not None) == ready and got[1]["model_id"] == M.blend_model_id()


def test_receipt_race_still_shown_when_pure_params_are_missing(tmp_path):
    """純引擎參數唔可用：混合嗰路照出（凍結獨贏），「原有」寫明 unavailable，唔會攞混合頂上。"""
    _M, csv, _official = _receipt_race(tmp_path, status="insufficient")
    got = D.race_probabilities(csv, data_root=str(tmp_path), **KW)
    assert len(got) == 4
    assert all(p["engine_status"] == "unavailable" and p["engine_win"] is None and p["engine_place"] is None for p in got.values())


@pytest.mark.parametrize("tamper", ["seal", "csv"])
def test_broken_receipt_falls_back_to_pure_engine(tmp_path, tamper):
    _M, csv, _official = _receipt_race(tmp_path)
    receipt = csv.parent / "Race_1_Blend_Receipt.json"
    if tamper == "seal":
        doc = json.loads(receipt.read_text(encoding="utf-8"))
        doc["horses"]["4"]["score"] += 1
        receipt.write_text(json.dumps(doc), encoding="utf-8")
    else:                                   # CSV 同收據唔夾（overlay 拒絕）
        csv.write_text(csv.read_text(encoding="utf-8").replace("62.5", "62.9"), encoding="utf-8")
    got = D.race_probabilities(csv, data_root=str(tmp_path), **KW)
    receipt.unlink()
    assert got and got == D.race_probabilities(csv, data_root=str(tmp_path), **KW)
    assert not any(k.startswith("engine_") or k == "basis" for p in got.values() for k in p)


def test_empty_legacy_blend_columns_add_nothing(tmp_path):
    _, _, csv = _setup(tmp_path)
    kw = dict(platform="au", data_root=str(tmp_path), race_date="2026-11-26")
    plain = json.dumps(D.race_probabilities(csv, **kw))
    lines = csv.read_text(encoding="utf-8").splitlines()
    csv.write_text("\n".join([lines[0] + ",model_blend_delta", *(x + "," for x in lines[1:])]) + "\n", encoding="utf-8")
    assert json.dumps(D.race_probabilities(csv, **kw)) == plain


def test_blended_probabilities_read_one_csv_version(tmp_path, monkeypatch):
    _M, csv, _official = _receipt_race(tmp_path)
    original = Path.open
    reads = []
    def once(path, *args, **kwargs):
        if path == csv:
            reads.append(path)
            if len(reads) > 1:
                raise FileNotFoundError('file replaced')
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', once)
    assert D.race_probabilities(csv, 'au', str(tmp_path), '2026-11-26')[1]['basis'] == 'frozen_weights'
    assert len(reads) == 1


def _clear():
    D.load_params.cache_clear()
    D.load_document.cache_clear()


def test_hkjc_engine_and_blended_params_never_cross(tmp_path):
    M = D._mp()
    base, blended = M.model_id("hkjc"), M.blended_model_id()
    fit = {"status": "ok", "a": 0.0, "alpha": 0.08, "gamma": 1.0, "beta_win": 0.08, "fit_until": "2026-12-20", "n_days": 21, "calibration": M.SPLIT_CALIBRATION}
    path = tmp_path / "HKJC_Prob_Calibration.json"

    def write(payload):
        path.write_text(json.dumps(payload), encoding="utf-8")
        _clear()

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
    _clear()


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
        _clear()
        return D.load_params('hkjc', str(tmp_path), blended)
    assert load(M.SPLIT_CALIBRATION) is not None
    assert load(None) is None
    assert load('wrong') is None
    assert load(M.SPLIT_CALIBRATION) is not None
    _clear()


# ---------------------------------------------------------------- HKJC 混合未夠數：凍結權重
RAWS = [71.2, 68.4, 66.9, 64.0, 63.5, 60.1, 58.8, 55.0, 52.3, 50.0, 47.7, 45.2]   # 12 匹（沙田常見場面）


def test_shared_frozen_win_is_softmax_beta0_over_ten():
    import numpy as np
    M = D._mp()
    beta0 = float(M._model_blend().frozen()["beta0"])
    z = beta0 * np.asarray(RAWS) / 10
    want = np.exp(z - z.max()) / np.exp(z - z.max()).sum()
    got = M.hkjc_blend_win_probs(RAWS)
    assert got == pytest.approx(want, abs=1e-12) and float(got.sum()) == pytest.approx(1, abs=1e-12)
    # AU 同一條共用公式
    assert M.blend_win_probs(RAWS) == pytest.approx(M.frozen_weight_win_probs(
        RAWS, json.loads(M.AU_BLEND_FROZEN.read_text(encoding="utf-8"))["engine_weight"]), abs=1e-15)
    with pytest.raises(ValueError):
        M.frozen_weight_win_probs(RAWS, 0)


@pytest.mark.parametrize("n", [12, 6, 4])
def test_frozen_hk_probabilities_sum_and_shape(n):
    M = D._mp()
    nums = list(range(1, n + 1))
    probs, fit, win, top3 = D.frozen_hk_probabilities(nums, RAWS[:n], "2026-12-27", days=2)
    assert sum(p["win"] for p in probs.values()) == pytest.approx(1, abs=n * 5e-5)
    assert float(win.sum()) == pytest.approx(1, abs=1e-12)
    assert sum(top3) == pytest.approx(3, abs=1e-9)
    assert all(p["basis"] == "frozen_weights" and p["basis_note"] == D.FROZEN_NOTE and p["n_days"] == 2
               and p["model_id"] == M.blended_model_id() and p["calibration"] == M.SPLIT_CALIBRATION
               for p in probs.values())
    assert fit["lambda2"] == fit["lambda3"] == 1.0 and fit["fit_until"] == "2026-12-26"
    paid = probs[1]["places_paid"]
    assert all((p["place"] is not None) == (paid in (2, 3)) for p in probs.values())
    if paid == 2:
        assert sum(p["place"] for p in probs.values()) == pytest.approx(2, abs=n * 5e-5)
    # 同一個 distribution 函數：Q 加總 = 1，QP 加總 = 3
    from ticket_preview import distribution
    dist = distribution(nums, win, top3, fit, "2026-12-27")
    assert sum(dist["Q"].values()) == pytest.approx(1, abs=1e-8)
    assert sum(dist["QP"].values()) == pytest.approx(3, abs=1e-8)
    assert sum(dist["Trifecta"].values()) == pytest.approx(1, abs=1e-8)


def test_frozen_order_discount_prefers_own_then_engine_fit_but_never_a_foreign_or_late_one():
    M = D._mp()
    nums = list(range(1, 9))
    engine_fit = {"model_id": M.model_id("hkjc"), "fit_until": "2026-12-20", "lambda2": .7, "lambda3": .6}
    own_fit = {**engine_fit, "model_id": M.blended_model_id()}
    probs, fit, win, _ = D.frozen_hk_probabilities(nums, RAWS[:8], "2026-12-27", days=2, fit=engine_fit)
    assert (fit["lambda2"], fit["lambda3"], fit["model_id"]) == (.7, .6, M.blended_model_id())
    assert probs[1]["joint_lambda"] == "engine"                        # 只借名次折扣
    assert list(win) == list(D.frozen_hk_probabilities(nums, RAWS[:8], "2026-12-27", days=2)[2])   # 獨贏唔受影響
    for bad in ({**engine_fit, "model_id": "x"}, {**engine_fit, "fit_until": "2026-12-27"}):
        assert D.frozen_hk_probabilities(nums, RAWS[:8], "2026-12-27", days=2, fit=bad)[1]["lambda2"] == 1.0
    probs, fit, _, _ = D.frozen_hk_probabilities(nums, RAWS[:8], "2026-12-27", days=2, fit=own_fit)
    assert (fit["lambda2"], fit["lambda3"]) == (.7, .6) and probs[1]["joint_lambda"] == "fit"


def test_frozen_hk_probabilities_raise_when_frozen_file_unreadable(monkeypatch):
    M = D._mp()
    blended = M.blended_model_id()
    monkeypatch.setattr(M, "blended_model_id", lambda: blended)
    monkeypatch.setattr(M._model_blend(), "FROZEN_PATH", Path("/nonexistent/hkjc_model_blend.json"))
    with pytest.raises(OSError):
        D.frozen_hk_probabilities(list(range(1, 9)), RAWS[:8], "2026-12-27", days=2)
