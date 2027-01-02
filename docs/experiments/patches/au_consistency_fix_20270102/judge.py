#!/usr/bin/env python3
"""EXP-20270102-21 第二步判決（睇結果前寫死，只跑一次）。喺 repo 根目錄行：

    python3 docs/experiments/patches/au_consistency_fix_20270102/judge.py --pred <Colab pred.csv>
        --summary <Colab summary.json> --local <build 輸出>/local --out <結果資料夾>
    python3 docs/experiments/patches/au_consistency_fix_20270102/judge.py --fake    # 本機假資料煙霧測試

判法（照預先登記）：
- 主指標：每場頭馬 Δll = ll(base 混合) − ll(臂混合)（正數＝臂好），賽日聚類 bootstrap 10,000 次（seed 20261222），
  點估計＋95% CI；雙尾 bootstrap p，兩臂 Holm（α = 0.05）。
- 混合 = 場內 softmax([ability/10, logit(p)])；權重每折只用之前折、用 **base** 擬合，臂直接套用（唔重擬）。
  臂嘅 ability 同 p 一齊換成臂嘅值。第 0 折只做校準唔計分。both_refit 用自己嘅數重擬，只報 Δll 同 CI（唔入 Holm、唔判）。
- 護欄（同 D11）：Gold、Good 點估計 > −1.0pp；場內 AUC Δ 95% CI 下界 > −0.0015（2,000 次、seed 7）。
- 開跑前自檢：base 對 base（凍結同重擬兩條路）Δll 必須 = 0；base_dup（同一模型重覆預測）|Δll| ≤ 1e-5，
  否則判決無效：唔計兩臂、寫低 judge_summary.json 之後以非零結束（自動跟進當「判唔到」）。
- 開跑前核對：pred.csv 指紋 = summary.pred_sha256；summary.script_sha256、inputs = manifest；四份本機特徵同標籤檔
  指紋 = manifest；標籤（race_id, horse_no）集合 = 特徵集合（唔齊就停；合法空白名次照留）。
- 兩臂詳情印喺前面，最後一行係單一標準判決（配合 colab_next_steps.verdict 分類）：
  單臂：先睇 Holm（唔顯著＝分唔到；顯著而 Δll < 0＝反而差），顯著而 Δll > 0 先睇護欄（過＝過關、唔過＝護欄唔過）。
  任何一臂過關 →「判決：過關（列明邊臂）」；否則按預先登記次序揀第一個有臂符合嘅：
  分唔到 →「判決：分唔到（…未有證據改善）」；反而差 →「判決：唔過——改咗反而差（…）」；護欄 →「判決：護欄唔過（…）」。
- 標籤只讀 race_id、horse_no、finish_pos（唔讀 SP）。

自動判決會將呢個檔抄去封存位置，所以共用程式由 WC_REPO_ROOT 搵；登記時用 --dep 記低 JUDGE_DEPS（見 build.py 印出嘅命令）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("WC_REPO_ROOT") or HERE.parents[3])
JUDGE_DEPS = ("docs/experiments/patches/au_tabicl_20261222/evaluate.py",
              ".agents/skills/shared_racing/eval_metrics.py",
              ".agents/skills/shared_racing/model_evaluation_decision.py",
              ".agents/skills/shared_racing/scripts/market_ruler.py")
if not (REPO / JUDGE_DEPS[0]).is_file():
    raise SystemExit(f"搵唔到 {REPO / JUDGE_DEPS[0]}：喺封存位置執行要設 WC_REPO_ROOT")
sys.path.insert(0, str((REPO / JUDGE_DEPS[0]).parent))
import evaluate as ev  # noqa: E402  （順手將 shared_racing 放入 sys.path）

JUDGED_ARMS = ("arm1", "arm2")
DUP_ARM = "base_dup"
REFIT_ARM = "both_refit"
PRED_ARMS = ("base", "arm1", "arm2", DUP_ARM, REFIT_ARM)
FEATURE_SOURCE = {"base": "base", "arm1": "arm1", "arm2": "arm2", DUP_ARM: "base", REFIT_ARM: "both"}
FEATURE_FILES = ("base", "arm1", "arm2", "both")
ARM_NAME = {"arm1": "臂① 直接對位", "arm2": "臂② 輸距趨勢", REFIT_ARM: "兩個一齊修（重訓，描述）", DUP_ARM: "base 重覆預測"}
PRED_COLUMNS = ["arm", "race_id", "horse_no", "p", "fold"]
RUNNER_ID = ["race_id", "horse_no"]
MIX = ["z", "lt"]
ALPHA = 0.05
DUP_TOL = 1e-5
DEV_END = "2026-11-23"
SEED = ev.DEFAULT_SEED            # 20261222
N_BOOT = ev.DEFAULT_BOOTSTRAP     # 10,000
DEFAULT_LABELS = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-tabicl-20261222/full_v3/labels.csv.gz")
# 預先登記判讀次序（EXP 文件「判讀（寫死）」）：過關 → 分唔到 → 反而差 → 護欄唔過
VERDICT_ORDER = ("pass", "nodiff", "worse", "guard")
VERDICT_TEXT = {"pass": "過關（值得開決定卡問 Kelvin；唔會自己上線）", "nodiff": "分唔到分開（未有證據改善）",
                "worse": "改咗反而差", "guard": "護欄唔過（無論主指標點都唔建議）"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- 讀入、對齊

def check_fingerprints(pred_path: Path, summary: dict, local: Path, labels_path: Path, manifest: dict) -> dict:
    """預測、腳本、分片、四份本機特徵、標籤檔全部要同 build.py manifest／Colab summary 對得上，任何一項唔啱即停。"""
    pred_sha = sha256_file(pred_path)
    if not summary.get("pred_sha256") or pred_sha != summary["pred_sha256"]:
        raise SystemExit("pred.csv 指紋同 summary.json pred_sha256 唔同（揀錯預測檔？）")
    if not manifest.get("script_sha256") or summary.get("script_sha256") != manifest["script_sha256"]:
        raise SystemExit("summary.json script_sha256 同 build.py manifest 唔同（唔係今次打包嘅腳本）")
    if summary.get("inputs") != manifest.get("upload_sha256"):
        raise SystemExit("Colab 讀到嘅分片指紋同 build.py manifest 唔同")
    want_feat = manifest.get("local_features_sha256") or {}
    if sorted(want_feat) != sorted(FEATURE_FILES):
        raise SystemExit("manifest 冇齊四份本機特徵指紋")
    for src in FEATURE_FILES:
        if sha256_file(local / f"features_{src}.csv.gz") != want_feat[src]:
            raise SystemExit(f"features_{src}.csv.gz 指紋同 manifest 唔同")
    want_lab = (manifest.get("labels") or {}).get("sha256")
    if not want_lab or sha256_file(labels_path) != want_lab:
        raise SystemExit("標籤檔指紋同 manifest 唔同（揀錯標籤檔？）")
    return {"pred_sha256": pred_sha, "script_sha256": summary["script_sha256"], "labels_sha256": want_lab}


def load_inputs(pred_path: Path, local: Path, labels_path: Path):
    pred = pd.read_csv(pred_path, dtype={"race_id": str, "arm": str})
    if list(pred.columns) != PRED_COLUMNS:
        raise SystemExit(f"pred.csv 欄位要係 {PRED_COLUMNS}")
    feats = {}
    for src in FEATURE_FILES:
        f = pd.read_csv(local / f"features_{src}.csv.gz", usecols=["race_id", "date", "horse_no", "ability"],
                        dtype={"race_id": str, "date": str})
        ev._check_dev_dates(f["date"], f"features_{src}")
        if f.duplicated(RUNNER_ID).any():
            raise SystemExit(f"features_{src} 有重覆馬匹")
        feats[src] = f
    ref = feats["base"].sort_values(RUNNER_ID)[RUNNER_ID + ["date"]].reset_index(drop=True)
    for src in FEATURE_FILES[1:]:
        if not feats[src].sort_values(RUNNER_ID)[RUNNER_ID + ["date"]].reset_index(drop=True).equals(ref):
            raise SystemExit(f"features_{src} 同場同馬集合同 base 唔一致")
    labels = pd.read_csv(labels_path, usecols=["race_id", "horse_no", "finish_pos"], dtype={"race_id": str})
    if (labels["race_id"].str[:10] > DEV_END).any():
        raise SystemExit("標籤檔有 2026-11-24 起嘅場，拒絕")
    labels["finish_pos"] = ev._parse_finish_pos(labels["finish_pos"])
    if labels.duplicated(RUNNER_ID).any():
        raise SystemExit("標籤有重覆馬匹")
    # 身份集合要完全一樣（唔齊就停）；finish_pos 空白係合法（例如退出／未完成），照留
    lab_ids = set(zip(labels["race_id"], labels["horse_no"].astype(int)))
    feat_ids = set(zip(ref["race_id"], ref["horse_no"].astype(int)))
    if lab_ids != feat_ids:
        raise SystemExit(f"標籤馬匹集合同特徵唔同：標籤缺 {len(feat_ids - lab_ids)} 匹、多 {len(lab_ids - feat_ids)} 匹")
    return pred, feats, labels


def build_panels(pred: pd.DataFrame, feats: dict, labels: pd.DataFrame):
    arms = set(pred["arm"].unique())
    if arms != set(PRED_ARMS):
        raise SystemExit(f"pred.csv 臂唔啱：{sorted(arms)}")
    if pred.duplicated(["arm"] + RUNNER_ID).any():
        raise SystemExit("pred.csv 有重覆行")
    p = pd.to_numeric(pred["p"], errors="raise")
    if not (np.isfinite(p) & (p > 0) & (p < 1)).all():
        raise SystemExit("pred.csv 有唔合法嘅 p")
    ref = pred.loc[pred["arm"] == "base", RUNNER_ID + ["fold"]].sort_values(RUNNER_ID).reset_index(drop=True)
    panels = {}
    for arm in PRED_ARMS:
        part = pred[pred["arm"] == arm].drop(columns="arm")
        if not part[RUNNER_ID + ["fold"]].sort_values(RUNNER_ID).reset_index(drop=True).equals(ref):
            raise SystemExit(f"{arm} 嘅馬匹／折同 base 唔一致")
        m = part.merge(feats[FEATURE_SOURCE[arm]], on=RUNNER_ID, how="left", validate="one_to_one", indicator=True)
        if not (m.pop("_merge") == "both").all():
            raise SystemExit(f"{arm} 有預測行喺特徵檔搵唔到")
        m = m.merge(labels, on=RUNNER_ID, how="left", validate="one_to_one")
        m["ability"] = pd.to_numeric(m["ability"], errors="coerce")
        panels[arm] = m
    ev._check_dev_dates(panels["base"]["date"], "pred")

    # 同 evaluate_predictions 一樣剔走：缺 ability 嘅場（任何一臂缺都剔，保持配對）、搵唔到頭馬嘅場
    no_ability = set()
    for m in panels.values():
        no_ability |= set(m.loc[m["ability"].isna(), "race_id"])
    has_win = panels["base"].groupby("race_id")["finish_pos"].apply(lambda s: bool((s == 1).any()))
    no_winner = set(has_win[~has_win].index)
    drop = no_ability | no_winner
    for arm, m in panels.items():
        m = m[~m["race_id"].isin(drop)].copy()
        m["z"] = m["ability"] / 10.0
        m["lt"] = ev._logit(m["p"])
        panels[arm] = m.sort_values(["fold", "race_id", "horse_no"]).reset_index(drop=True)
    base = panels["base"]
    for arm in PRED_ARMS[1:]:
        if not panels[arm][RUNNER_ID + ["fold", "date"]].equals(base[RUNNER_ID + ["fold", "date"]]):
            raise SystemExit(f"{arm} 對齊失敗")
        if not panels[arm]["finish_pos"].equals(base["finish_pos"]):
            raise SystemExit(f"{arm} 標籤對唔上")
    return panels, {"dropped_missing_ability_races": len(no_ability), "dropped_no_winner_races": len(no_winner)}


def check_summary(summary: dict, pred: pd.DataFrame, fake: bool) -> dict:
    if summary.get("seed") != SEED or summary.get("n_estimators") != 2:
        raise SystemExit("summary.json seed／n_estimators 同登記唔同")
    rt = summary.get("runtime") or {}
    if not fake and (summary.get("kind") != "tabicl" or rt.get("tabicl") != "2.2.1" or rt.get("device") in (None, "cpu")):
        raise SystemExit("summary.json 唔係 tabicl==2.2.1 GPU 正式跑")
    if str(summary.get("dev_end", DEV_END)) > DEV_END:
        raise SystemExit("summary.json dev_end 超過 2026-11-23")
    if sorted(summary.get("arms") or []) != sorted(PRED_ARMS):
        raise SystemExit("summary.json 臂唔齊")
    counts = pred.groupby(["arm", "fold"]).size()
    for f in summary["folds"]:
        for arm in PRED_ARMS:
            if int(counts.get((arm, f["fold"]), 0)) != f["test_rows"]:
                raise SystemExit(f"第 {f['fold']} 折 {arm} 行數同 summary.json 唔同")
    if len(summary["folds"]) != pred["fold"].nunique():
        raise SystemExit("summary.json 折數同 pred.csv 唔同")
    return {"device": rt.get("device"), "tabicl": rt.get("tabicl"), "kind": summary.get("kind"),
            "base_dup_max_abs_diff_p": summary.get("base_dup_max_abs_diff")}


# ---------------------------------------------------------------- 計分

def fold_weights(panel: pd.DataFrame, fold_ids: list[int]) -> dict[int, np.ndarray]:
    out = {}
    for k in fold_ids[1:]:
        hist, test = panel[panel["fold"] < k], panel[panel["fold"] == k]
        if str(hist["date"].max()) >= str(test["date"].min()):
            raise RuntimeError(f"第 {k} 折校準洩漏")
        out[k] = ev.fit_weights(hist, MIX)
    return out


def race_records(panel: pd.DataFrame, weights: dict[int, np.ndarray]) -> pd.DataFrame:
    rows = []
    for k, w in weights.items():
        test = panel[panel["fold"] == k]
        nll = ev.race_nll(test, MIX, w)
        test = test.assign(score=test[MIX].to_numpy(dtype=float) @ w)
        for rid, g in test.groupby("race_id", sort=True):
            pos_map = {int(n): int(q) for n, q in zip(g["horse_no"], g["finish_pos"]) if pd.notna(q)}
            ranked = g.sort_values(["score", "horse_no"], ascending=[False, True])
            em = ev.race_metrics(list(ranked["horse_no"].astype(int)), [n for n, q in pos_map.items() if q <= 3],
                                 actual_pos=pos_map, field_size=int(len(g)))
            scored_pos = [(float(s), int(q)) for s, q in zip(ranked["score"], ranked["finish_pos"]) if pd.notna(q)]
            ca, na = ev.top3_pairwise_counts(scored_pos, top_k=None)
            rows.append({"race_id": rid, "date": str(g["date"].iloc[0]), "fold": k, "nll": float(nll[rid]),
                         "gold": float(em["gold"]), "good": float(em["good_positional"]),
                         "auc": (ca / na) if na else np.nan})
    return pd.DataFrame(rows).set_index("race_id").sort_index()


def race_nll_records(panel: pd.DataFrame, weights: dict[int, np.ndarray]) -> pd.DataFrame:
    """both_refit 用：只計每場頭馬 log-loss（唔計 Gold、Good、AUC）。"""
    rows = []
    for k, w in weights.items():
        test = panel[panel["fold"] == k]
        nll = ev.race_nll(test, MIX, w)
        for rid, g in test.groupby("race_id", sort=True):
            rows.append({"race_id": rid, "date": str(g["date"].iloc[0]), "fold": k, "nll": float(nll[rid])})
    return pd.DataFrame(rows).set_index("race_id").sort_index()


def _dll_ci(rec_base: pd.DataFrame, rec_arm: pd.DataFrame, n_boot: int, seed: int):
    if not rec_base.index.equals(rec_arm.index) or not rec_base["date"].equals(rec_arm["date"]):
        raise RuntimeError("場次對唔上")
    dll = rec_base["nll"] - rec_arm["nll"]
    if not np.isfinite(dll.to_numpy()).all():
        raise RuntimeError("Δll 有 NaN")
    dates = rec_base["date"]
    days = sorted(dates.unique())
    idx = np.random.default_rng(seed).integers(0, len(days), size=(n_boot, len(days)))
    ci = ev.paired_day_bootstrap_ci(dll, dates, n_boot=n_boot, seed=seed, boot_indices=idx)
    return dll, dates, days, idx, ci


def describe(rec_base: pd.DataFrame, rec_arm: pd.DataFrame, n_boot: int, seed: int) -> dict:
    """both_refit：預先登記只報 Δll 同 CI（唔計 p、護欄、Gold、Good、AUC）。"""
    dll, _, days, _, ci = _dll_ci(rec_base, rec_arm, n_boot, seed)
    return {"delta_ll": ci, "delta_ll_exact_mean": float(dll.mean()), "races": int(len(dll)), "days": len(days)}


def compare(rec_base: pd.DataFrame, rec_arm: pd.DataFrame, n_boot: int, seed: int) -> dict:
    dll, dates, days, idx, ci = _dll_ci(rec_base, rec_arm, n_boot, seed)
    tmp = pd.DataFrame({"v": dll.to_numpy(), "d": dates.to_numpy()}).groupby("d", sort=True)["v"].agg(["sum", "count"]).to_numpy()
    bs = tmp[idx, 0].sum(axis=1) / np.maximum(tmp[idx, 1].sum(axis=1), 1.0)
    p_two = min(1.0, 2.0 * min((1 + int((bs <= 0).sum())) / (n_boot + 1), (1 + int((bs >= 0).sum())) / (n_boot + 1)))
    auc = ev.paired_day_bootstrap_ci(rec_arm["auc"] - rec_base["auc"], dates, n_boot=2000, seed=7)
    gold_pp = float((rec_arm["gold"] - rec_base["gold"]).mean() * 100.0)
    good_pp = float((rec_arm["good"] - rec_base["good"]).mean() * 100.0)
    guard = bool(gold_pp > ev.AU_V2_GUARDRAIL_PP and good_pp > ev.AU_V2_GUARDRAIL_PP
                 and auc["ci_low"] is not None and auc["ci_low"] > ev.AU_V2_AUC_GUARD)
    by_fold = {int(k): round(float(v), 6) for k, v in dll.groupby(rec_base["fold"]).mean().items()}
    return {"delta_ll": ci, "delta_ll_exact_mean": float(dll.mean()), "p_two_sided": round(p_two, 6),
            "gold_pp": round(gold_pp, 4), "good_pp": round(good_pp, 4), "auc_delta": auc, "guard_pass": guard,
            "races_changed_nll": int((dll.abs() > 0).sum()), "races": int(len(dll)), "days": len(days),
            "delta_ll_by_fold": by_fold}


def score_arm(arm_panel, fold_ids, w_base, rec_base, *, refit: bool, n_boot: int, seed: int, describe_only: bool = False):
    w = fold_weights(arm_panel, fold_ids) if refit else w_base
    if describe_only:
        res = describe(rec_base, race_nll_records(arm_panel, w), n_boot, seed)
    else:
        res = compare(rec_base, race_records(arm_panel, w), n_boot, seed)
    res["weights"] = {int(k): [round(float(x), 6) for x in v] for k, v in w.items()}
    res["weights_source"] = "own refit" if refit else "base（每折向前擬合）"
    return res


def holm(pvals: dict[str, float], alpha: float = ALPHA) -> dict:
    order = [a for _, a in sorted((pvals[a], a) for a in pvals)]
    out, still, running = {}, True, 0.0
    m = len(order)
    for i, a in enumerate(order):
        thr = alpha / (m - i)
        still = still and pvals[a] <= thr
        running = max(running, min(1.0, (m - i) * pvals[a]))
        out[a] = {"p": pvals[a], "threshold": thr, "p_holm": round(running, 6), "reject": bool(still)}
    return out


def verdict(res: dict, reject: bool) -> str:
    """單臂判讀（睇結果前寫死）：先睇 Holm，後睇護欄；回 VERDICT_ORDER 其中一個。
    Holm 唔顯著 → nodiff（護欄過唔過都係；護欄照喺詳情列出）；顯著而 Δll < 0 → worse；
    顯著而 Δll > 0 → 護欄過 = pass、護欄唔過 = guard（即係護欄只會攔住過關，唔會蓋過 nodiff／worse）。"""
    mean = res["delta_ll_exact_mean"]
    if not reject or mean == 0:
        return "nodiff"
    if mean < 0:
        return "worse"
    return "pass" if res["guard_pass"] else "guard"


def final_line(verdicts: dict[str, str], prefix: str = "") -> str:
    """單一標準判決行（colab_next_steps.verdict：過關（…）→ confirm；分唔到 → more；唔過 → drop）。
    任何一臂過關就出過關並列明邊臂；否則按 VERDICT_ORDER 揀第一個有臂符合嘅類別。括號入面唔寫否定字。"""
    for key in VERDICT_ORDER:
        arms = "、".join(ARM_NAME[a] for a in JUDGED_ARMS if verdicts[a] == key)
        if not arms:
            continue
        if key == "pass":
            return f"判決：{prefix}過關（{arms}）"
        if key == "nodiff":
            return f"判決：{prefix}分唔到（{arms}未有證據改善）"
        if key == "worse":
            return f"判決：{prefix}唔過——改咗反而差（{arms}）"
        return f"判決：{prefix}護欄唔過（{arms}）"
    raise RuntimeError(f"判讀類別唔啱：{verdicts}")


def fmt(ci: dict, scale: float = 1.0) -> str:
    return f"{ci['mean'] * scale:+.4f} [{ci['ci_low'] * scale:+.4f}, {ci['ci_high'] * scale:+.4f}]"


# ---------------------------------------------------------------- 主流程

def judge(pred_path: Path, summary_path: Path, local: Path, labels_path: Path, out: Path | None,
          *, fake: bool = False, n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    manifest_path = local / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit("搵唔到 build.py 嘅 local/manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    fingerprints = check_fingerprints(pred_path, summary, local, labels_path, manifest)
    pred, feats, labels = load_inputs(pred_path, local, labels_path)
    run_info = {**check_summary(summary, pred, fake), **fingerprints}
    panels, dropped = build_panels(pred, feats, labels)
    fold_ids = sorted(int(f) for f in panels["base"]["fold"].unique())
    if len(fold_ids) < 2:
        raise SystemExit("折數唔夠（第 0 折只做校準）")

    w_base = fold_weights(panels["base"], fold_ids)
    rec_base = race_records(panels["base"], w_base)

    # 自檢：base 對 base，凍結同重擬兩條路都必須完全 0
    self_check = {}
    for refit in (False, True):
        r = score_arm(panels["base"], fold_ids, w_base, rec_base, refit=refit, n_boot=n_boot, seed=seed)
        ok = (r["delta_ll_exact_mean"] == 0.0 and r["races_changed_nll"] == 0 and r["gold_pp"] == 0.0
              and r["good_pp"] == 0.0 and r["p_two_sided"] == 1.0)
        self_check["refit" if refit else "frozen"] = {"delta_ll": r["delta_ll_exact_mean"], "ok": ok}
        if not ok:
            raise SystemExit(f"自檢失敗：base 對 base Δll = {r['delta_ll_exact_mean']!r}（{'重擬' if refit else '凍結'}）")
    print(f"自檢 base 對 base：Δll = 0（凍結、重擬都係）；計分 {len(rec_base)} 場／{rec_base['date'].nunique()} 賽日", flush=True)

    payload = {"experiment": "EXP-20270102-21", "fake": fake, "bootstrap": n_boot, "seed": seed, "alpha": ALPHA,
               "run": run_info, "dropped": dropped, "scored_races": int(len(rec_base)),
               "scored_days": int(rec_base["date"].nunique()),
               "scored_dates": [rec_base["date"].min(), rec_base["date"].max()], "calibration_fold": fold_ids[0],
               "self_check": self_check}
    prefix = "（假資料，唔係結果）" if fake else ""

    def write_payload() -> None:
        if out is not None:
            out.mkdir(parents=True, exist_ok=True)
            (out / "judge_summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str),
                                                    encoding="utf-8")

    print(f"機器 {run_info['device']}｜tabicl {run_info['tabicl']}｜剔走 {dropped}")
    results = {DUP_ARM: score_arm(panels[DUP_ARM], fold_ids, w_base, rec_base, refit=False, n_boot=n_boot, seed=seed)}
    d = results[DUP_ARM]
    dup_ok = abs(d["delta_ll_exact_mean"]) <= DUP_TOL
    print(f"base 重覆預測：Δll {d['delta_ll_exact_mean']:+.2e}（上限 {DUP_TOL:g}）｜max|Δp| {run_info['base_dup_max_abs_diff_p']}")
    if not dup_ok:
        # 無效：唔計兩臂、唔寫兩臂判決；JSON 同終端一致，之後非零結束（自動跟進當「判唔到」）
        line = f"判決：{prefix}無效——base 重覆預測唔一致（|Δll| > {DUP_TOL:g}），唔判兩臂"
        payload.update(base_dup_ok=False, results=results, verdict_line=line)
        write_payload()
        print(line, flush=True)
        print("判決無效：base 重覆預測唔一致，要查原因再補跑", file=sys.stderr)
        raise SystemExit(2)

    for arm in JUDGED_ARMS:
        results[arm] = score_arm(panels[arm], fold_ids, w_base, rec_base, refit=False, n_boot=n_boot, seed=seed)
    results[REFIT_ARM] = score_arm(panels[REFIT_ARM], fold_ids, w_base, rec_base, refit=True, n_boot=n_boot, seed=seed,
                                   describe_only=True)
    h = holm({arm: results[arm]["p_two_sided"] for arm in JUDGED_ARMS})
    verdicts = {arm: verdict(results[arm], h[arm]["reject"]) for arm in JUDGED_ARMS}
    line = final_line(verdicts, prefix)
    payload.update(base_dup_ok=True, results=results, holm=h,
                   verdicts={arm: {"key": k, "text": VERDICT_TEXT[k]} for arm, k in verdicts.items()},
                   verdict_order=list(VERDICT_ORDER), verdict_line=line)
    write_payload()

    # 兩臂詳情喺前面；重訓只報 Δll 同 CI；最後一行先係判決
    for arm in JUDGED_ARMS:
        r = results[arm]
        print(f"{ARM_NAME[arm]}：Δll {fmt(r['delta_ll'])}｜p {r['p_two_sided']:.4f}／Holm {h[arm]['p_holm']:.4f}"
              f"｜Gold {r['gold_pp']:+.2f}pp｜Good {r['good_pp']:+.2f}pp｜AUC {fmt(r['auc_delta'])}"
              f"｜護欄 {'過' if r['guard_pass'] else '唔過'}｜Δll 有變 {r['races_changed_nll']} 場｜逐折 {r['delta_ll_by_fold']}"
              f"｜單臂判讀：{VERDICT_TEXT[verdicts[arm]]}")
    print(f"{ARM_NAME[REFIT_ARM]}：Δll {fmt(results[REFIT_ARM]['delta_ll'])}（只作描述，唔入 Holm、唔判）")
    print(line)
    return payload


# ---------------------------------------------------------------- 假資料

def make_fake(root: Path, seed: int = 7) -> dict[str, Path]:
    """合成 95 個連續賽日、每日 6 場、每場 8 匹；臂①／臂② 各郁一成馬嘅 ability 同 p。"""
    rng = np.random.default_rng(seed)
    days = [(date(2026, 8, 5) + timedelta(days=i)).isoformat() for i in range(95)]
    rows = []
    for d in days:
        for r in range(1, 7):
            s = rng.normal(size=8)
            order = np.argsort(-(s + rng.gumbel(size=8)))
            pos = np.empty(8, dtype=int)
            pos[order] = np.arange(1, 9)
            for j in range(8):
                rows.append({"race_id": f"{d}|{d} Fakevale|{r}", "date": d, "horse_no": j + 1, "s": s[j],
                             "finish_pos": int(pos[j])})
    df = pd.DataFrame(rows)
    n = len(df)
    ability = 60 + 6 * df["s"].to_numpy() + rng.normal(0, 3, n)
    shift1 = np.where(rng.random(n) < 0.1, rng.normal(0, 1.5, n), 0.0)
    shift2 = np.where(rng.random(n) < 0.1, rng.normal(0, 1.5, n), 0.0)
    lt_base = -2.0 + 0.9 * df["s"].to_numpy() + rng.normal(0, 0.5, n)
    local = root / "local"
    local.mkdir(parents=True, exist_ok=True)
    for name, ab in (("base", ability), ("arm1", ability + shift1), ("arm2", ability + shift2),
                     ("both", ability + shift1 + shift2)):
        df[["race_id", "date", "horse_no"]].assign(ability=np.round(ab, 6)).to_csv(local / f"features_{name}.csv.gz", index=False)
    df[["race_id", "horse_no", "finish_pos"]].to_csv(root / "labels.csv.gz", index=False)
    fold_of = {}
    for k, (_, te) in enumerate(ev._folds(days)):
        fold_of.update({d: k for d in te})
    sig = lambda x: 1.0 / (1.0 + np.exp(-x))  # noqa: E731
    p_arm = {"base": sig(lt_base), "arm1": sig(lt_base + 0.3 * shift1), "arm2": sig(lt_base + 0.3 * shift2),
             DUP_ARM: sig(lt_base), REFIT_ARM: sig(-2.0 + 0.9 * df["s"].to_numpy() + rng.normal(0, 0.5, n))}
    test = df["date"].map(fold_of).notna().to_numpy()
    parts = []
    for arm in PRED_ARMS:
        part = df.loc[test, ["race_id", "horse_no"]].copy()
        part.insert(0, "arm", arm)
        part["p"] = p_arm[arm][test]
        part["fold"] = df.loc[test, "date"].map(fold_of).astype(int)
        parts.append(part[PRED_COLUMNS])
    pred = pd.concat(parts, ignore_index=True)
    pred.to_csv(root / "pred.csv", index=False)
    folds_log = [{"fold": int(k), "test_rows": int((pred[pred["arm"] == "base"]["fold"] == k).sum()),
                  "base_dup_max_abs_diff": 0.0} for k in sorted(pred["fold"].unique())]
    summary = {"seed": SEED, "n_estimators": 2, "kind": "fake", "runtime": {"device": "cpu", "tabicl": None},
               "arms": list(PRED_ARMS), "folds": folds_log, "inputs": {}, "base_dup_max_abs_diff": 0.0,
               "dev_end": DEV_END, "script_sha256": "fake-script", "pred_sha256": sha256_file(root / "pred.csv")}
    (root / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    manifest = {"upload_sha256": {}, "script_sha256": "fake-script",
                "labels": {"path": str(root / "labels.csv.gz"), "sha256": sha256_file(root / "labels.csv.gz")},
                "local_features_sha256": {name: sha256_file(local / f"features_{name}.csv.gz") for name in FEATURE_FILES}}
    (local / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return {"pred": root / "pred.csv", "summary": root / "summary.json", "local": local, "labels": root / "labels.csv.gz"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pred", type=Path)
    ap.add_argument("--summary", type=Path)
    ap.add_argument("--local", type=Path, help="build.py 輸出嘅 local/（features_*.csv.gz、manifest.json）")
    ap.add_argument("--labels", type=Path, default=DEFAULT_LABELS)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--fake", action="store_true", help="本機假資料煙霧測試")
    a = ap.parse_args(argv)
    if a.fake:
        with tempfile.TemporaryDirectory() as tmp:
            paths = make_fake(Path(tmp))
            judge(paths["pred"], paths["summary"], paths["local"], paths["labels"], a.out, fake=True)
        return 0
    if not (a.pred and a.summary and a.local and a.out):
        ap.error("要 --pred --summary --local --out（或者 --fake）")
    judge(a.pred, a.summary, a.local, a.labels, a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
