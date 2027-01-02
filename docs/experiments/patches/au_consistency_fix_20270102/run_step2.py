#!/usr/bin/env python3
"""EXP-20270102-21 第二步：凍結 context、逐臂只換測試行（Colab 跑；build.py 會將 run_tabicl.py 嵌入成自足單檔）。

- 切折、模型、seed 同 -61／-05 一樣：`run_tabicl.folds`（頭 60 賽日打底、每 14 曆日一折）、`tabicl==2.2.1`、
  `n_estimators=2`、頭馬模型 `random_state = 20261222 + 2×fold`。只跑頭馬模型（主指標只用頭馬 logit）。
- 每折：用 **base** 特徵同標籤 fit 一次，然後逐臂分開 predict：base、arm1、arm2，最後再 predict 一次 base（base_dup，
  核對同一個模型重覆預測係咪逐位一樣）。
- both_refit：同一折、同一 seed，訓練同測試都用 both（兩個開關一齊開）特徵。只作描述。
- 輸入：`au_{base,arm1,arm2,both}_<i>.csv`（base 分片有 finish_pos，臂分片冇）。冇馬名、冇 SP。
- 輸出：`pred.csv`（arm,race_id,horse_no,p,fold）、`summary.json`（版本、seed、GPU、每折行數、輸入指紋）。

本機假跑：python3 run_step2.py --input-dir <build 輸出>/upload --out-dir <暫存> --fake
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
import tempfile
import time
from pathlib import Path

# === RUN_TABICL_IMPORT_START ===
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "au_tabicl_20261222"))
from run_tabicl import (  # noqa: E402,F401
    HOLDOUT_START,
    MAX_DEV_END,
    START,
    _make_model,
    _predict_proba_chunked,
    build_feature_matrix,
    folds,
    load_real_data,
)
# === RUN_TABICL_IMPORT_END ===

EXPECTED_INPUT_SHA256: dict[str, str] = {}

EXPERIMENT = "EXP-20270102-21"
INPUT_ARMS = ("base", "arm1", "arm2", "both")
FROZEN_ARMS = ("base", "arm1", "arm2", "base_dup")   # context 一律 base；base_dup 用 base 測試行再 predict 一次
REFIT_ARM = "both_refit"
PRED_ARMS = FROZEN_ARMS + (REFIT_ARM,)
PRED_COLUMNS = ["arm", "race_id", "horse_no", "p", "fold"]
RUNNER_ID = ["race_id", "horse_no"]
SEED = 20261222
N_ESTIMATORS = 2
WARMUP = 60
STEP = 14
TABICL_VERSION = "2.2.1"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def shard_paths(input_dir: Path, arm: str) -> list[Path]:
    numbered = []
    for p in input_dir.glob(f"au_{arm}_*.csv"):
        tail = p.stem[len(f"au_{arm}_"):]
        if not tail.isdigit():
            raise ValueError(f"分片名唔啱：{p.name}")
        numbered.append((int(tail), p))
    if not numbered:
        raise FileNotFoundError(f"搵唔到 {arm} 分片（au_{arm}_<i>.csv）")
    return [p for _, p in sorted(numbered)]


def check_inputs(input_dir: Path) -> dict[str, str]:
    found = {p.name: sha256_file(p) for arm in INPUT_ARMS for p in shard_paths(input_dir, arm)}
    if EXPECTED_INPUT_SHA256 and found != EXPECTED_INPUT_SHA256:
        raise ValueError("輸入分片指紋同 build.py 記低嘅唔一致")
    return found


def load_arms(input_dir: Path, work: Path, dev_end: str):
    """逐臂讀分片，經 run_tabicl.load_real_data（日期、重覆、禁欄檢查）；四份名單、折日、標籤要逐行一致。"""
    import pandas as pd

    raw = {a: pd.concat([pd.read_csv(p, dtype={"race_id": str, "date": str}) for p in shard_paths(input_dir, a)],
                        ignore_index=True) for a in INPUT_ARMS}
    if "finish_pos" not in raw["base"].columns:
        raise ValueError("base 分片冇 finish_pos")
    for a in INPUT_ARMS[1:]:
        if "finish_pos" in raw[a].columns:
            raise ValueError(f"{a} 分片唔應該有 finish_pos（標籤只可以嚟自 base）")
    labels_path = work / "labels.csv"
    raw["base"][RUNNER_ID + ["finish_pos"]].to_csv(labels_path, index=False)
    frames, cols = {}, None
    for a in INPUT_ARMS:
        feat_path = work / f"features_{a}.csv"
        raw[a].drop(columns=["finish_pos"], errors="ignore").to_csv(feat_path, index=False)
        df, feat_cols = load_real_data(feat_path, labels_path, dev_end)
        if cols is None:
            cols = feat_cols
        elif feat_cols != cols:
            raise ValueError(f"{a} 欄位同 base 唔同")
        frames[a] = df
    ref = frames["base"]
    for a in INPUT_ARMS[1:]:
        df = frames[a]
        if len(df) != len(ref) or not df[RUNNER_ID + ["date"]].equals(ref[RUNNER_ID + ["date"]]):
            raise ValueError(f"{a} 同場同馬名單／日期同 base 唔一致")
        if not df["finish_pos"].equals(ref["finish_pos"]):
            raise ValueError(f"{a} 標籤同 base 唔一致")
    return frames, cols


def run_step2(frames, feat_cols, *, kind: str, out_path: Path | None, warmup: int = WARMUP, step: int = STEP,
              seed: int = SEED, n_estimators: int = N_ESTIMATORS):
    import numpy as np
    import pandas as pd

    X = {a: build_feature_matrix(frames[a], feat_cols) for a in INPUT_ARMS}
    base = frames["base"]
    pos = base["finish_pos"].to_numpy(dtype=float)
    y_win = (pos == 1).astype(int)
    dates_arr = base["date"].to_numpy()
    parts, fold_log = [], []

    for fold_idx, (tr_days, te_days) in enumerate(folds(base["date"], warmup=warmup, step=step)):
        if max(tr_days) >= min(te_days):
            raise RuntimeError(f"第 {fold_idx} 折洩漏")
        tr_idx = np.flatnonzero(np.isin(dates_arr, tr_days) & np.isfinite(pos))
        te_mask = np.isin(dates_arr, te_days)
        if len(set(y_win[tr_idx])) != 2:
            raise ValueError(f"第 {fold_idx} 折頭馬標籤唔夠兩類")
        fold_seed = seed + 2 * fold_idx
        t0 = time.time()

        model = _make_model(kind, fold_seed, n_estimators)
        model.fit(X["base"][tr_idx], y_win[tr_idx])
        preds = {}
        for arm in FROZEN_ARMS:
            src = "base" if arm == "base_dup" else arm
            preds[arm] = _predict_proba_chunked(model, X[src][te_mask])
        del model

        refit = _make_model(kind, fold_seed, n_estimators)
        refit.fit(X["both"][tr_idx], y_win[tr_idx])
        preds[REFIT_ARM] = _predict_proba_chunked(refit, X["both"][te_mask])
        del refit

        ids = base.loc[te_mask, RUNNER_ID].reset_index(drop=True)
        for arm in PRED_ARMS:
            if len(preds[arm]) != len(ids):
                raise RuntimeError(f"{arm} 第 {fold_idx} 折預測行數唔啱")
            part = ids.copy()
            part.insert(0, "arm", arm)
            part["p"] = preds[arm]
            part["fold"] = fold_idx
            parts.append(part[PRED_COLUMNS])
        dup = float(np.max(np.abs(preds["base"] - preds["base_dup"]))) if len(ids) else 0.0
        fold_log.append({
            "fold": fold_idx, "seed": fold_seed, "train_rows": int(len(tr_idx)), "test_rows": int(te_mask.sum()),
            "test_dates": [min(te_days), max(te_days)], "test_days": len(te_days),
            "rows_per_arm": {arm: int(len(preds[arm])) for arm in PRED_ARMS},
            "base_dup_max_abs_diff": dup, "elapsed_s": round(time.time() - t0, 1),
        })
        if out_path is not None:
            tmp = out_path.with_suffix(out_path.suffix + ".tmp")
            pd.concat(parts, ignore_index=True).to_csv(tmp, index=False)
            tmp.replace(out_path)
        print(f"fold={fold_idx} train={len(tr_idx)} test={int(te_mask.sum())} "
              f"dates={min(te_days)}..{max(te_days)} base_dup_max={dup:.3g} {time.time() - t0:.0f}s", flush=True)

    if not parts:
        raise ValueError("賽日唔夠切折")
    return pd.concat(parts, ignore_index=True), fold_log


def runtime_info() -> dict:
    from importlib.metadata import PackageNotFoundError, version

    def ver(name):
        try:
            return version(name)
        except PackageNotFoundError:
            return None

    info = {"python": platform.python_version(), "numpy": ver("numpy"), "pandas": ver("pandas"),
            "scikit-learn": ver("scikit-learn"), "tabicl": ver("tabicl"), "torch": ver("torch"),
            "host": platform.node(), "device": "cpu"}
    try:
        import torch
        if torch.cuda.is_available():
            info["device"] = torch.cuda.get_device_name(0)
    except ImportError:
        pass
    return info


def step2_main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="EXP-20270102-21 第二步（凍結 context，只換測試行）")
    ap.add_argument("--input-dir", default="/content")
    ap.add_argument("--out-dir", default="/content")
    ap.add_argument("--dev-end", default=MAX_DEV_END)
    ap.add_argument("--fake", action="store_true", help="本機用 HistGBT 代替 TabICL（只試接線，唔係結果）")
    ap.add_argument("--allow-cpu", action="store_true", help="TabICL 冇 GPU 都照跑（好慢）")
    args = ap.parse_args(argv)

    t_start = time.time()
    if args.dev_end >= HOLDOUT_START:
        raise RuntimeError("唔准用 2026-11-24 起資料")
    kind = "fake" if args.fake else "tabicl"
    runtime = runtime_info()
    if kind == "tabicl":
        if runtime["tabicl"] != TABICL_VERSION:
            raise RuntimeError(f"要 tabicl=={TABICL_VERSION}，而家係 {runtime['tabicl']}")
        if runtime["device"] == "cpu" and not args.allow_cpu:
            raise RuntimeError("冇 GPU；四臂要同一部 GPU 機跑")
    input_dir, out_dir = Path(args.input_dir), Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    inputs = check_inputs(input_dir)
    with tempfile.TemporaryDirectory() as tmp:
        frames, feat_cols = load_arms(input_dir, Path(tmp), args.dev_end)
    pred_path = out_dir / "pred.csv"
    pred, fold_log = run_step2(frames, feat_cols, kind=kind, out_path=pred_path)
    tmp_pred = pred_path.with_suffix(".csv.tmp")
    pred.to_csv(tmp_pred, index=False)
    tmp_pred.replace(pred_path)
    summary = {
        "experiment": EXPERIMENT, "kind": kind, "seed": SEED, "n_estimators": N_ESTIMATORS,
        "warmup_days": WARMUP, "step_days": STEP, "dev_end": args.dev_end,
        "fold_seed_rule": "seed + 2*fold（頭馬模型；frozen 同 both_refit 同一個 seed）",
        "arms": list(PRED_ARMS), "input_arms": list(INPUT_ARMS), "feature_columns": feat_cols,
        "runtime": runtime, "inputs": inputs,
        "script_sha256": sha256_file(Path(__file__)), "pred_sha256": sha256_file(pred_path),
        "rows": {arm: int((pred["arm"] == arm).sum()) for arm in PRED_ARMS},
        "folds": fold_log,
        "base_dup_max_abs_diff": max(f["base_dup_max_abs_diff"] for f in fold_log),
        "elapsed_s": round(time.time() - t_start, 1),
    }
    tmp_sum = out_dir / "summary.json.tmp"
    tmp_sum.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp_sum.replace(out_dir / "summary.json")
    print(f"folds={len(fold_log)} rows={len(pred)} kind={kind} device={runtime['device']} "
          f"base_dup_max={summary['base_dup_max_abs_diff']:.3g}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(step2_main())
