#!/usr/bin/env python3
"""HKJC 混合底重擬本機判決（官方 hkjc_replay_compare_v5.py v5.2 ＋ market_ruler m3 ＋ Holm m=2）。

用法：
  # 1. 預測盲測功效預估（唔准傳 --pred）：
  python3 docs/experiments/patches/racing_blend_refit_20261228/judge_hkjc.py --power \
      --sd <dev sd.jsonl> --tabicl-pred <tabicl_pred.csv> --out <dir>

  # 2. 正式判決：
  python3 docs/experiments/patches/racing_blend_refit_20261228/judge_hkjc.py \
      --pred <colab_pred.csv> --sd <dev sd.jsonl> --base <dev base.jsonl> \
      --tabicl-pred <tabicl_pred.csv> --out <dir> [--au-summary <au_summary.json>]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(os.environ.get("WC_JUDGE_SRC") or Path(__file__).resolve().parent)
REPO_ROOT = Path(os.environ.get("WC_REPO_ROOT") or HERE.parents[3])
HKJC_SCRIPTS = REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
HKJC_V5 = REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_replay_compare_v5.py"
SHARED_RACING = REPO_ROOT / ".agents/skills/shared_racing/scripts"
for _p in (HERE, HKJC_SCRIPTS, SHARED_RACING):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import hkjc_refit_remote as remote  # noqa: E402
from hkjc_racing_engine import model_blend  # noqa: E402
from pack_hkjc import _load_jsonl_races, _sig, build_strictly_causal_tabicl_map  # noqa: E402
from refit_core import blend_delta_vectorized, encode_races, holm_adjust  # noqa: E402


def _write_jsonl_arm(sd_races: list[dict], score_override: dict[tuple[str, int, int], float],
                     tab_map: dict[tuple[str, int, int], float], params: dict,
                     out_path: Path, *, apply_blend: bool = True) -> None:
    """寫出可供 hkjc_replay_compare_v5.py / market_ruler.py 直接讀嘅 jsonl；重算 picks。"""
    with open(out_path, "w", encoding="utf-8") as f:
        for r in sd_races:
            mt, rn, dt = r["meeting"], int(r["race"]), r["date"]
            raws = {}
            probs = {}
            all_tab = True
            for h in r["horses"]:
                n = int(h["n"])
                k = (mt, rn, n)
                raws[n] = float(score_override.get(k, h["raw"]))
                p = tab_map.get(k)
                if p is None or not np.isfinite(p):
                    all_tab = False
                else:
                    probs[n] = float(p)
            if apply_blend and all_tab and remote.season_of(dt) in remote.EVAL_SEASONS:
                nums = sorted(raws)
                arr_r = np.array([raws[n] for n in nums], dtype=float)
                arr_p = np.array([probs[n] for n in nums], dtype=float)
                deltas = blend_delta_vectorized(arr_r, arr_p, np.zeros(len(nums), dtype=int),
                                                params["a"], params["b"], params["beta0"], params["clip"])
                for n, d in zip(nums, deltas):
                    raws[n] = raws[n] + float(d)
            horses = []
            for h in r["horses"]:
                n = int(h["n"])
                horses.append({**h, "raw": round(raws[n], 4)})
            picks = [h["n"] for h in sorted(horses, key=lambda x: (-float(x["raw"]), int(x["n"])))]
            f.write(json.dumps({**r, "horses": horses, "picks": picks}, ensure_ascii=False) + "\n")


def _run_v52(base_jsonl: Path, cand_jsonl: Path, nnull: int = 200) -> str:
    cmd = [sys.executable, str(HKJC_V5), str(base_jsonl), str(cand_jsonl), "--window", "dev", "--null", str(nnull)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    if proc.returncode != 0:
        raise RuntimeError(f"hkjc_replay_compare_v5 failed (rc={proc.returncode}): {out[-1000:]}")
    return out


def _two_season_matched_calib_diag(base_jsonl: Path, cand_jsonl: Path) -> dict:
    """2021/22 已混合段校準 → 2022/23–2023/24 計分（避免 2020/21 純引擎尺度同混合尺度撈埋）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("hkjc_v5", HKJC_V5)
    v5 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v5)
    B, C = v5.load(base_jsonl), v5.load(cand_jsonl)
    keys = sorted(B, key=lambda k: (B[k]["date"], k))
    tr = [k for k in keys if v5.season(B[k]["date"]) == 2021 and sum(1 for h in B[k]["horses"] if h["pos"] and h["pos"] <= 3) >= 3]
    te = [k for k in keys if v5.season(B[k]["date"]) in (2022, 2023) and sum(1 for h in B[k]["horses"] if h["pos"] and h["pos"] <= 3) >= 3]
    if not tr or not te:
        return {"skipped": True, "reason": "insufficient_2021_2023_races"}
    pb, pc = v5.fit([B[k] for k in tr]), v5.fit([C[k] for k in tr])
    rows = []
    for k in te:
        lb, n = v5.ll(B[k], pb)
        lc, _ = v5.ll(C[k], pc)
        rows.append((B[k]["date"], lc - lb, n))
    dl = np.array([r[1] for r in rows], dtype=float)
    nn = np.array([r[2] for r in rows], dtype=float)
    days = sorted({r[0] for r in rows})
    by_day = {d: [i for i, r in enumerate(rows) if r[0] == d] for d in days}
    rng = np.random.default_rng(20261228)
    bs = np.array([
        dl[ii].sum() / nn[ii].sum()
        for ii in (np.concatenate([by_day[days[j]] for j in rng.integers(0, len(days), len(days))]) for _ in range(2000))
    ])
    p_ge0 = float((1 + int((bs >= 0.0).sum())) / (len(bs) + 1))
    return {
        "races": int(len(rows)),
        "days": int(len(days)),
        "dlogloss_per_runner": [round(float(dl.sum() / nn.sum()), 6), round(float(np.percentile(bs, 2.5)), 6), round(float(np.percentile(bs, 97.5)), 6)],
        "p_dlogloss_ge0_boot": round(p_ge0, 6),
        "note": "同口徑校準診斷：2021/22 混合段校準 → 2022/23–2023/24 計分（候選 − baseline，負＝較好）。",
    }


def _map_tabicl_to_meeting(base_races: list[dict], tabicl_pred: pd.DataFrame) -> dict[tuple[str, int, int], float]:
    sig_to_mr = {_sig(r["date"], ((h["n"], h["raw"]) for h in r["horses"])): (r["meeting"], int(r["race"])) for r in base_races}
    raw_df = tabicl_pred.copy()
    causal = build_strictly_causal_tabicl_map(raw_df)
    # raw_df 嘅 (race, n) → raw 用於對齊 base.jsonl
    src = raw_df[raw_df["group"] == "F2"].drop_duplicates(subset=["race", "n"])[["race", "date", "n", "raw"]]
    merged = causal.merge(src, on=["race", "date", "n"], how="inner")
    out: dict[tuple[str, int, int], float] = {}
    for _, g in merged.groupby("race", sort=False):
        mr = sig_to_mr.get(_sig(g["date"].iloc[0], zip(g["n"], g["raw"])))
        if mr is None:
            continue
        for _, row in g.iterrows():
            out[(mr[0], mr[1], int(row["n"]))] = float(row["tabicl_p"])
    return out


def judge(pred_path: Path, base_path: Path, sd_path: Path, tabicl_path: Path,
          out_dir: Path, *, nnull: int = 200, run_market: bool = True, au_summary_path: Path | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    params = model_blend.frozen()
    base_races = _load_jsonl_races(base_path)
    sd_races = _load_jsonl_races(sd_path)
    tab_map = _map_tabicl_to_meeting(base_races, pd.read_csv(tabicl_path))
    cand = pd.read_csv(pred_path)
    if cand["date"].astype(str).max() > remote.DEV_END:
        raise RuntimeError(f"holdout date detected: {cand['date'].max()}")

    # 零改動核對
    sd_lookup = {(r["meeting"], int(r["race"]), int(h["n"])): float(h["raw"]) for r in sd_races for h in r["horses"]}
    diffs = [abs(float(r["raw_base"]) - sd_lookup[(str(r["meeting"]), int(r["race"]), int(r["n"]))]) for _, r in cand.iterrows()]
    max_zero = float(max(diffs)) if diffs else 0.0
    if max_zero >= remote.ZERO_RECON_TOL:
        raise AssertionError(f"HKJC raw_base != sd.jsonl raw: max_abs={max_zero}")

    # 寫 baseline_blended.jsonl 與主要候選 jsonl
    base_bl_path = out_dir / "baseline_blended.jsonl"
    _write_jsonl_arm(sd_races, {}, tab_map, params, base_bl_path, apply_blend=True)

    arms = {
        "joint_on_blend": "raw_joint_on_blend",
        "joint_engine_then_blend": "raw_joint_engine",
        "dim_only_on_blend": "raw_dim_only",
    }
    arm_paths = {}
    for arm_name, col in arms.items():
        ov = {(str(r["meeting"]), int(r["race"]), int(r["n"])): float(r[col]) for _, r in cand.iterrows()}
        p = out_dir / f"{arm_name}_blended.jsonl"
        _write_jsonl_arm(sd_races, ov, tab_map, params, p, apply_blend=True)
        arm_paths[arm_name] = p

    # 官方 v5.2 主尺（H1 = joint_on_blend）
    v52_text = _run_v52(base_bl_path, arm_paths["joint_on_blend"], nnull=nnull)
    (out_dir / "hkjc_v52_joint_on_blend.txt").write_text(v52_text, encoding="utf-8")
    v52_pass = "v5.2 判決：PASS" in v52_text

    # 同口徑校準診斷（2021/22 校準 → 2022/23–2023/24 計分）
    matched_2s = {
        name: _two_season_matched_calib_diag(base_bl_path, p)
        for name, p in arm_paths.items()
    }

    # ② 逐維度分拆（只作解釋，唔另判；用兩季同口徑快速指標）
    decomp = {}
    for c in [x for x in cand.columns if x.startswith("raw_free_")]:
        grp = c.replace("raw_free_", "")
        ov = {(str(r["meeting"]), int(r["race"]), int(r["n"])): float(r[c]) for _, r in cand.iterrows()}
        p = out_dir / f"decomp_{grp}.jsonl"
        _write_jsonl_arm(sd_races, ov, tab_map, params, p, apply_blend=True)
        decomp[grp] = _two_season_matched_calib_diag(base_bl_path, p)
        p.unlink(missing_ok=True)

    # 市場尺 m3（如果本機有賽果賠率庫）
    mkt_info: dict = {"skipped": True}
    if run_market:
        mr = REPO_ROOT / ".agents/skills/shared_racing/scripts/market_ruler.py"
        mkt_out = out_dir / "hkjc_market_m3.json"
        proc = subprocess.run([sys.executable, str(mr), "--platform", "hkjc", str(base_bl_path),
                               str(arm_paths["joint_on_blend"]), "--window", "dev", "--out", str(mkt_out)],
                              capture_output=True, text=True, check=False)
        if proc.returncode == 0 and mkt_out.is_file():
            mkt_info = {"skipped": False, "data": json.loads(mkt_out.read_text(encoding="utf-8"))}
        else:
            mkt_info = {"skipped": True, "error": (proc.stderr or proc.stdout or "")[-500:]}

    # Holm m=2（如果同時提供 au_summary.json）
    holm_out = None
    if au_summary_path and au_summary_path.is_file():
        au_s = json.loads(au_summary_path.read_text(encoding="utf-8"))
        p_au = au_s.get("primary_au_logloss_v2", {}).get("p_dlogloss_ge0_boot")
        p_hk = matched_2s["joint_on_blend"].get("p_dlogloss_ge0_boot")
        if p_au is not None and p_hk is not None:
            holm_out = {
                "raw_p_one_sided_ge0": {"au_joint_engine_then_blend": float(p_au), "hkjc_joint_on_blend": float(p_hk)},
                "holm_adjusted_p": holm_adjust({"au_joint_engine_then_blend": float(p_au), "hkjc_joint_on_blend": float(p_hk)}),
                "note": "HKJC p 值來自兩季同口徑校準診斷（2021/22 校準 → 2022/23–2023/24）；官方 v5.2 主判決另列。",
            }

    summary = {
        "platform": "hkjc",
        "primary_arm": "joint_on_blend",
        "zero_recon_max_abs": max_zero,
        "v52_pass": v52_pass,
        "v52_stdout_path": str(out_dir / "hkjc_v52_joint_on_blend.txt"),
        "matched_two_season_calib_diag": matched_2s,
        "market_m3": mkt_info,
        "decomposition_explanation_only": decomp,
        "holm_m2": holm_out,
        "caveat": "2020/21 冇完整 TabICL 預測，官方 v5.2 校準段為 2020/21 純引擎；故同時列 2021/22 混合段校準 → 2022/23–2023/24 同口徑診斷。回放 form_line 同 live 有已知差異。",
    }
    (out_dir / "hkjc_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--power", action="store_true", help="預測盲測（唔准傳 --pred）")
    ap.add_argument("--pred", type=Path)
    ap.add_argument("--base", type=Path)
    ap.add_argument("--sd", required=True, type=Path)
    ap.add_argument("--tabicl-pred", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--null", type=int, default=200)
    ap.add_argument("--skip-market", action="store_true")
    ap.add_argument("--au-summary", type=Path)
    a = ap.parse_args(argv)
    if a.power:
        if a.pred is not None:
            raise ValueError("--power mode must NOT read candidate --pred")
        if a.base is None:
            raise ValueError("--base is required for TabICL race alignment")
        a.out.mkdir(parents=True, exist_ok=True)
        bl_path = a.out / "baseline_blended.jsonl"
        _write_jsonl_arm(_load_jsonl_races(a.sd), {}, _map_tabicl_to_meeting(_load_jsonl_races(a.base), pd.read_csv(a.tabicl_pred)),
                         model_blend.frozen(), bl_path, apply_blend=True)
        print(f"已寫出預測盲測底檔 {bl_path}；請接住跑 shared_racing/scripts/power_precheck.py --platform hkjc {bl_path} --window dev")
        return 0
    if a.pred is None or a.base is None:
        raise ValueError("--pred and --base are required")
    s = judge(a.pred, a.base, a.sd, a.tabicl_pred, a.out, nnull=a.null, run_market=not a.skip_market, au_summary_path=a.au_summary)
    print(f"HKJC 主判 v5.2 PASS={s['v52_pass']}｜兩季同口徑診斷：{s['matched_two_season_calib_diag']['joint_on_blend']}")
    if s["holm_m2"]:
        print("Holm m=2：", s["holm_m2"])
    mkt = s["market_m3"]
    if s["v52_pass"] and mkt.get("skipped"):
        raise SystemExit(f"排名尺過咗但市場尺跑唔到，唔判：{mkt.get('error')}")
    paired = {} if mkt.get("skipped") else mkt["data"].get("paired", {})
    gap = (paired.get("gap_change") or {}).get("dll_per_race")
    ok = s["v52_pass"] and ((gap is not None and gap <= 0.0) or paired.get("verdict") == "PASS")
    print(f"市場尺 m3 差距變化={paired.get('gap_change')}")
    print("判決：" + ("值得再驗（v5.2 PASS 且追市場唔變差；仍須 Holm m=2 及新賽日確認）" if ok else "REJECT（未過正式 v5.2 尺／市場條件）"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
