"""AU／HKJC 混合底重擬單元與整合測試（純合成數據；唔讀真語料、唔掂 holdout、唔上雲）。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[3]
SCRIPTS_DIR = REPO_ROOT / ".agents/scripts"
AU_SCRIPTS = REPO_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
HKJC_SCRIPTS = REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
SHARED_RACING = REPO_ROOT / ".agents/skills/shared_racing/scripts"
for _p in (HERE, SCRIPTS_DIR, AU_SCRIPTS, HKJC_SCRIPTS, SHARED_RACING):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import au_logloss_ruler  # noqa: E402
import au_refit_remote  # noqa: E402
import blend_receipt  # noqa: E402
import colab_queue  # noqa: E402
import hkjc_refit_remote  # noqa: E402
import judge_au  # noqa: E402
import pack_au  # noqa: E402
import pack_hkjc  # noqa: E402
from hkjc_racing_engine import model_blend  # noqa: E402
from refit_core import (  # noqa: E402
    blend_delta_vectorized,
    build_dead_heat_target,
    center_within_race,
    encode_races,
    fit_shrunk_conditional_logit,
    holm_adjust,
)


def _synth_au_df(n_days: int = 80, races_per_day: int = 3, runners: int = 6, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2026-08-05", periods=n_days, freq="D").strftime("%Y-%m-%d").tolist()
    v0 = au_refit_remote.effective_leaf_v0()
    rows = []
    for d in dates:
        for r in range(1, races_per_day + 1):
            rid = f"{d}|AAA|{r}"
            scores = []
            for h in range(1, runners + 1):
                rec = {"race_id": rid, "date": d, "horse_no": h}
                for c in au_refit_remote.AU_LEAF_COLS:
                    rec[c] = 60.0 + float(rng.normal(0.0, 5.0))
                for m_col in au_refit_remote.AU_DIM_COLS:
                    dim = m_col[2:]
                    rec[m_col] = 60.0 + sum((rec[f"f_{lk}"] - 60.0) * sh for lk, sh in au_refit_remote.AU_DIM_FORMULAS[dim])
                pure = 60.0 + sum((rec[c] - 60.0) * v0[c] for c in au_refit_remote.AU_LEAF_COLS)
                rec["ability"] = round(pure + float(rng.normal(0.0, 0.3)), 4)
                scores.append(rec)
            # 由分數產生名次
            order = np.argsort([-(x["ability"] + float(rng.normal(0.0, 3.0))) for x in scores])
            for pos, idx in enumerate(order, start=1):
                scores[idx]["finish_pos"] = pos
            rows.extend(scores)
    return pd.DataFrame(rows)


def _synth_hkjc_df(seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = (
        pd.date_range("2020-09-05", periods=60, freq="D").strftime("%Y-%m-%d").tolist()
        + pd.date_range("2021-09-05", periods=45, freq="D").strftime("%Y-%m-%d").tolist()
    )
    v0 = hkjc_refit_remote.effective_basis_v0()
    rows = []
    for d in days:
        mt = f"ST_{d}"
        for rn in (1, 2):
            recs = []
            for h in range(1, 7):
                rec = {"meeting": mt, "race": rn, "date": d, "n": h, "debut": int(h == 6)}
                for c in hkjc_refit_remote.HKJC_LEAF_COLS:
                    rec[c] = 60.0 + float(rng.normal(0.0, 5.0))
                for m_col in hkjc_refit_remote.HKJC_DIM_COLS:
                    if m_col == "m_distance_fit":
                        continue
                    dim = m_col[2:]
                    rec[m_col] = 60.0 + sum((rec[f"f_{lk}"] - 60.0) * sh for lk, sh in hkjc_refit_remote.HKJC_DIM_FORMULAS[dim])
                pure = 60.0 + sum((rec[c] - 60.0) * v0[c] for c in hkjc_refit_remote.HKJC_LEAF_COLS)
                rec["raw"] = round(pure + (0.25 if h % 2 == 0 else -0.1), 4)
                rec["tabicl_p"] = float(np.clip(0.25 + rng.normal(0.0, 0.08), 0.05, 0.9)) if d >= "2021-07-01" else np.nan
                recs.append(rec)
            order = np.argsort([-(x["raw"] + float(rng.normal(0.0, 3.0))) for x in recs])
            for pos, idx in enumerate(order, start=1):
                recs[idx]["pos"] = pos
            rows.extend(recs)
    return pd.DataFrame(rows)


def test_registry_and_frozen_blend_parity():
    pack_au.assert_registry_parity()
    pack_hkjc.assert_registry_parity()


def test_blend_delta_vectorized_matches_live_helpers():
    raw_d = {1: 62.5, 2: 58.1, 3: 60.0, 4: 55.4}
    prob_d = {1: 0.35, 2: 0.12, 3: 0.28, 4: 0.04}
    keys = sorted(raw_d)
    r_arr = np.array([raw_d[k] for k in keys], dtype=float)
    p_arr = np.array([prob_d[k] for k in keys], dtype=float)
    rc = np.zeros(len(keys), dtype=int)

    au_p = blend_receipt.frozen()
    au_live = blend_receipt.deltas(raw_d, prob_d, au_p)
    au_vec = blend_delta_vectorized(r_arr, p_arr, rc, au_p["a"], au_p["b"], au_p["engine_weight"], blend_receipt.CLIP)
    np.testing.assert_allclose(au_vec, [au_live[k] for k in keys], atol=1e-12)

    hk_p = model_blend.frozen()
    hk_live = model_blend.deltas(raw_d, prob_d, hk_p)
    hk_vec = blend_delta_vectorized(r_arr, p_arr, rc, hk_p["a"], hk_p["b"], hk_p["beta0"], hk_p["clip"])
    np.testing.assert_allclose(hk_vec, [hk_live[k] for k in keys], atol=1e-12)


def test_dead_heat_target_and_high_lambda_recovers_w0():
    rc = np.array([0, 0, 0, 1, 1, 1])
    pos = np.array([1.0, 1.0, 3.0, 2.0, 3.0, np.nan])
    y, has_win = build_dead_heat_target(rc, pos)
    np.testing.assert_allclose(y, [0.5, 0.5, 0.0, 0.0, 0.0, 0.0])
    assert has_win.tolist() == [True, False]

    rng = np.random.default_rng(0)
    Z = center_within_race(rng.normal(size=(6, 3)), rc)
    w0 = np.array([0.2, 0.5, 0.0])
    w_big, _ = fit_shrunk_conditional_logit(Z, rc, y, has_win, np.zeros(6), w0, lam=1e12)
    np.testing.assert_allclose(w_big, w0, atol=1e-8)


def test_au_refit_leakage_guard_and_forbidden_dates():
    df = _synth_au_df()
    p1, _ = au_refit_remote.run_refit(df, warmup=60, step=14)
    # 將最後一折（2026-10-18 之後）嘅名次完全反轉，第一折結果必須逐位不變
    last_cut = p1[p1["fold"] == 0]["date"].max()
    df_flip = df.copy()
    mask = df_flip["date"] > last_cut
    df_flip.loc[mask, "finish_pos"] = 7 - df_flip.loc[mask, "finish_pos"]
    p2, _ = au_refit_remote.run_refit(df_flip, warmup=60, step=14)
    f0_a = p1[p1["fold"] == 0].reset_index(drop=True)
    f0_b = p2[p2["fold"] == 0].reset_index(drop=True)
    pd.testing.assert_frame_equal(f0_a, f0_b)

    # Holdout 日期必須即刻拒絕
    bad = df.head(6).copy()
    bad["date"] = "2026-11-24"
    bad["race_id"] = "2026-11-24|AAA|1"
    with pytest.raises(ValueError, match="outside dev"):
        au_refit_remote.run_refit(bad, warmup=1, step=1)


def test_hkjc_refit_debut_untouched_leakage_and_holdout():
    df = _synth_hkjc_df()
    p1, _ = hkjc_refit_remote.run_refit(df, eval_seasons=(2021,), step_days=20)
    # 初出馬（debut==1）喺全部 arm 都必須逐位等於 raw_base
    deb = p1[p1["debut"] == 1]
    assert not deb.empty
    for c in [x for x in p1.columns if x.startswith("raw_") and x != "raw_base"]:
        np.testing.assert_allclose(deb[c].to_numpy(), deb["raw_base"].to_numpy(), atol=1e-12)

    # 反轉窗口 1 之後嘅名次，窗口 0 結果必須逐位不變
    cut0 = p1[p1["window"] == 0]["date"].max()
    df_flip = df.copy()
    mask = df_flip["date"] > cut0
    df_flip.loc[mask, "pos"] = 7 - df_flip.loc[mask, "pos"]
    p2, _ = hkjc_refit_remote.run_refit(df_flip, eval_seasons=(2021,), step_days=20)
    pd.testing.assert_frame_equal(p1[p1["window"] == 0].reset_index(drop=True),
                                  p2[p2["window"] == 0].reset_index(drop=True))

    bad = df.head(6).copy()
    bad["date"] = "2024-08-01"
    with pytest.raises(ValueError, match="outside dev"):
        hkjc_refit_remote.run_refit(bad, eval_seasons=(2024,), step_days=20)


def test_bundled_au_script_and_domain_csv_gate(tmp_path: Path):
    df = _synth_au_df(n_days=70, races_per_day=2, runners=5)
    feat = df.drop(columns=["finish_pos"]).copy()
    feat["horse"] = "TEST"
    feat["barrier"] = 1
    feat["weight_kg"] = 56.0
    feat["distance_m"] = 1200
    feat["field_size"] = 5
    lab = df[["race_id", "horse_no", "finish_pos"]].copy()
    lab["sp"] = 4.0
    f_path, l_path = tmp_path / "features.csv.gz", tmp_path / "labels.csv.gz"
    feat.to_csv(f_path, index=False)
    lab.to_csv(l_path, index=False)

    out = tmp_path / "au_pack"
    m = pack_au.build_pack(f_path, l_path, out, check_parity=True)
    # 驗證 job.json 過到 colab_queue 嘅 validate_job
    job = colab_queue.with_defaults(json.loads(Path(m["job_json"]).read_text(encoding="utf-8")))
    colab_queue.validate_job(job, job["title"], 0, 0.33, 2)

    # 隔離執行打包後嘅單檔 run_au_refit.py（唔帶 repo path）
    pred_out = tmp_path / "pred.csv"
    meta_out = tmp_path / "meta.json"
    proc = subprocess.run(
        [sys.executable, str(out / "run_au_refit.py"), "--input", *[str(out / x["name"]) for x in m["parts"]],
         "--out", str(pred_out), "--meta", str(meta_out)],
        cwd=str(tmp_path), capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert pred_out.is_file() and meta_out.is_file()


def test_judge_au_power_refuses_pred_and_aa_reject(tmp_path: Path):
    with pytest.raises(ValueError, match="must NOT read candidate"):
        judge_au.main(["--power", "--pred", "x.csv", "--features", "f.csv", "--labels", "l.csv",
                       "--tabicl-pred", "t.csv", "--out", str(tmp_path)])
    # A/A 測試：au_logloss_ruler v2 對完全相同嘅分數必判 REJECT
    races, rng = [], np.random.default_rng(0)
    for i in range(30):
        d = pd.Timestamp("2026-08-05") + pd.Timedelta(days=i)
        races.append({"date": d.strftime("%Y-%m-%d"), "meeting": "AAA", "race": 1,
                      "rows": [{"n": h, "name": str(h), "ability": 70.0 - h, "pos": int(q)}
                               for h, q in zip(range(1, 9), rng.permutation(8) + 1)]})
    assert au_logloss_ruler.evaluate(races, races, nnull=20, version="v2")["verdict"] == "REJECT"


def test_holm_adjust():
    res = holm_adjust({"a": 0.02, "b": 0.04})
    assert abs(res["a"] - 0.04) < 1e-12
    assert abs(res["b"] - 0.04) < 1e-12
    res2 = holm_adjust({"a": 0.01, "b": 0.06})
    assert abs(res2["a"] - 0.02) < 1e-12
    assert abs(res2["b"] - 0.06) < 1e-12
