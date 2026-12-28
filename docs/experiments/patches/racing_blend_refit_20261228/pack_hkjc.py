#!/usr/bin/env python3
"""打包 HKJC 混合底重擬 Colab 輸入（只讀；dev 2020-09-01..2024-07-31；冇賠率／SP；每檔 <8MB）。

用法（總指揮喺本機跑，唔會入隊亦唔會上傳）：
    python3 docs/experiments/patches/racing_blend_refit_20261228/pack_hkjc.py \
        --base <dev base.jsonl> \
        --sd <dev sd.jsonl> \
        --features <features_0.csv> <features_1.csv> <features_2.csv> \
        --tabicl-pred <HKJC TabICL F2 pred.csv> \
        --out "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/racing-blend-refit-20261228/hkjc-pack"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO_ROOT = Path(os.environ.get("WC_REPO_ROOT") or HERE.parents[3])
SCRIPTS_DIR = REPO_ROOT / ".agents/scripts"
HKJC_SCRIPTS = REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
HKJC_BLEND = HKJC_SCRIPTS.parent / "resources/hkjc_model_blend.json"
for _p in (HERE, SCRIPTS_DIR, HKJC_SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import colab_queue  # noqa: E402
import hkjc_refit_remote as remote  # noqa: E402
from hkjc_racing_engine import dimensions as hkjc_dims  # noqa: E402
from pack_au import MAX_PART_BYTES, _sha256, bundle_remote_script, split_csv_under_limit  # noqa: E402

OUT_COLS = [
    "meeting", "race", "date", "n", "pos", "debut", "raw", "tabicl_p",
    *remote.HKJC_DIM_COLS,
    *[c for c in remote.HKJC_LEAF_COLS if not c.startswith("m_")],
]


def assert_registry_parity() -> None:
    """確保 hkjc_refit_remote.py 快照同現行 hkjc_racing_engine/dimensions.py ＋ hkjc_model_blend.json 零偏差。"""
    live_w = {**hkjc_dims.weights(), **hkjc_dims.centred_weights()}
    for dim, coef in remote.HKJC_DIM_WEIGHTS.items():
        if abs(float(coef) - float(live_w[dim])) > 1e-12:
            raise AssertionError(f"HKJC dim weight drift on {dim}: remote={coef} live={live_w[dim]}")
    live_f = hkjc_dims.formulas()
    for dim, rem in remote.HKJC_DIM_FORMULAS.items():
        if list(rem) != [(k, float(w)) for k, w in live_f[dim]]:
            raise AssertionError(f"HKJC dim formula drift on {dim}: remote={rem} live={live_f[dim]}")
    blend = json.loads(HKJC_BLEND.read_text(encoding="utf-8"))
    for k in ("a", "b", "beta0", "clip"):
        if abs(float(remote.HKJC_BLEND[k]) - float(blend[k])) > 1e-12:
            raise AssertionError(f"HKJC blend param drift on {k}: remote={remote.HKJC_BLEND[k]} live={blend[k]}")


def _sig(date_str: str, pairs) -> tuple[str, frozenset[tuple[int, float]]]:
    return (str(date_str), frozenset((int(n), round(float(w), 3)) for n, w in pairs))


def _load_jsonl_races(path: Path) -> list[dict]:
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            if "horses" in row:
                out.append(row)
    return out


def build_strictly_causal_tabicl_map(tabicl_pred: pd.DataFrame) -> pd.DataFrame:
    """每條 (race, n) 只攞嚴格折外 TabICL F2 機率：
    - 2020/21 季：只用 season==2021 & part=='oof'（即係 2020/21 最後 30% 賽日；頭 70% 留 NaN，唔作假）
    - 2021/22–2023/24 季：只用該季嘅 part=='test'
    """
    p = tabicl_pred[tabicl_pred["group"] == "F2"].copy()
    if p.empty:
        raise ValueError("TabICL pred.csv has no F2 rows")
    p["date"] = p["date"].astype(str)
    if p["date"].min() < remote.DEV_START or p["date"].max() > remote.DEV_END:
        raise ValueError("TabICL pred.csv dates outside dev window")
    p["s_actual"] = p["date"].map(remote.season_of)
    keep = (
        ((p["s_actual"] == 2020) & (p["season"] == 2021) & (p["part"] == "oof"))
        | ((p["s_actual"].isin(remote.EVAL_SEASONS)) & (p["season"] == p["s_actual"]) & (p["part"] == "test"))
    )
    sub = p.loc[keep, ["race", "date", "n", "p"]].rename(columns={"p": "tabicl_p"}).copy()
    if sub.duplicated(subset=["race", "n"]).any():
        raise ValueError("duplicate causal tabicl_p rows for (race, n)")
    return sub


def build_pack(base_path: Path, sd_path: Path, feature_paths: list[Path],
               tabicl_pred_path: Path, out_dir: Path, *,
               check_parity: bool = True, max_part_bytes: int = MAX_PART_BYTES) -> dict:
    if check_parity:
        assert_registry_parity()
    out_dir.mkdir(parents=True, exist_ok=True)
    base_races = _load_jsonl_races(base_path)
    sd_races = _load_jsonl_races(sd_path)
    if len(base_races) != len(sd_races):
        raise ValueError(f"base/sd race count mismatch: {len(base_races)} vs {len(sd_races)}")

    # 以 (date, 馬號+base raw 指紋) 對齊 sequential race id ↔ (meeting, race)（同 hkjc_tabicl_20261222/exotics.py 一致）
    sig_to_idx: dict[tuple, int] = {}
    for i, (br, sr) in enumerate(zip(base_races, sd_races)):
        if br["date"] != sr["date"] or br["meeting"] != sr["meeting"] or br["race"] != sr["race"]:
            raise ValueError(f"base/sd race order mismatch at index {i}")
        if not (remote.DEV_START <= br["date"] <= remote.DEV_END):
            raise ValueError(f"base.jsonl date outside dev: {br['date']}")
        sg = _sig(br["date"], ((h["n"], h["raw"]) for h in br["horses"]))
        if sg in sig_to_idx:
            raise ValueError(f"ambiguous duplicate signature for {br['meeting']} R{br['race']}")
        sig_to_idx[sg] = i

    feat = pd.concat([pd.read_csv(p) for p in feature_paths], ignore_index=True)
    feat["date"] = feat["date"].astype(str)
    if feat["date"].min() < remote.DEV_START or feat["date"].max() > remote.DEV_END:
        raise ValueError("HKJC features outside dev window")
    # 核實無任何賠率／價格欄（x_l*_odds 係「上仗官方獨贏賠率」，但為免混淆，打包去 Colab 前明確剔走全部 x_* 欄！）
    # 重擬只需要 raw, debut, m_*, f_* —— 完全唔需要任何 x_* 欄（包括上仗賠率）。
    needed_feat_cols = ["race", "date", "n", "pos", "debut", "raw", *remote.HKJC_DIM_COLS,
                        *[c for c in remote.HKJC_LEAF_COLS if not c.startswith("m_")]]
    miss = sorted(set(needed_feat_cols) - set(feat.columns))
    if miss:
        raise ValueError(f"HKJC features missing columns: {miss}")
    feat = feat[needed_feat_cols].copy()
    if feat.duplicated(subset=["race", "n"]).any():
        raise ValueError("duplicate (race, n) in HKJC features")

    tab = build_strictly_causal_tabicl_map(pd.read_csv(tabicl_pred_path))
    feat = feat.merge(tab[["race", "n", "tabicl_p"]], on=["race", "n"], how="left", validate="one_to_one")

    # 對齊 (meeting, race)，並用 sd.jsonl 嘅 raw 作為現行引擎底（保留 draw_style_delta 喺 offset）
    # 用逐場 concat（唔好用 flat list .assign），避免 merge 後行次序打亂而張冠李戴。
    matched_parts: list[pd.DataFrame] = []
    matched = 0
    for rid, g in feat.groupby("race", sort=False):
        sg = _sig(g["date"].iloc[0], zip(g["n"], g["raw"]))
        idx = sig_to_idx.get(sg)
        if idx is None:
            raise ValueError(f"cannot match sequential race={rid} ({g['date'].iloc[0]}) to base.jsonl")
        sr = sd_races[idx]
        sd_map = {int(h["n"]): float(h["raw"]) for h in sr["horses"]}
        if not set(int(x) for x in g["n"]).issubset(sd_map):
            raise ValueError(f"runner mismatch on {sr['meeting']} R{sr['race']}")
        matched_parts.append(
            g.assign(
                meeting=sr["meeting"],
                race_no=int(sr["race"]),
                sd_raw=[sd_map[int(x)] for x in g["n"]],
            )
        )
        matched += 1
    feat = pd.concat(matched_parts, ignore_index=True)
    clean = feat.drop(columns=["race", "raw"]).rename(columns={"race_no": "race", "sd_raw": "raw"})[OUT_COLS].copy()
    remote.check_frame(clean)

    # 最後再用 colab_queue 嘅禁詞表掃一次欄名（雙保險）
    for c in clean.columns:
        if colab_queue.PRICE_PARTS.search(c) or colab_queue.PRICE_TOKENS.intersection(c.split("_")):
            raise ValueError(f"price-like column blocked: {c}")

    parts = split_csv_under_limit(clean, out_dir, "hkjc_refit", max_bytes=max_part_bytes)
    bundled = out_dir / "run_hkjc_refit.py"
    script_sha = bundle_remote_script(HERE / "hkjc_refit_remote.py", HERE / "refit_core.py", bundled)

    job_dir = out_dir / "job"
    job_dir.mkdir(exist_ok=True)
    job = {
        "title": "HKJC 混合底引擎全權重 walk-forward 重擬（dev 2020-2024，固定 TabICL offset）",
        "script": str(bundled.resolve()),
        "input": [str(p.resolve()) for p in parts],
        "output": ["/content/pred.csv", "/content/fit_meta.json"],
        "gpu": "none",
        "timeout": 3600,
        "domain": "",
        "holdout_after": remote.DEV_END,
    }
    job_path = job_dir / "hkjc_refit_job.json"
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    tab_cov = float(clean["tabicl_p"].notna().mean())
    manifest = {
        "platform": "hkjc",
        "matched_races": matched,
        "rows": int(len(clean)),
        "debut_rows": int((clean["debut"] > 0.5).sum()),
        "tabicl_p_coverage": round(tab_cov, 4),
        "date_range": [str(clean["date"].min()), str(clean["date"].max())],
        "parts": [{"name": p.name, "bytes": int(p.stat().st_size), "sha256": _sha256(p)} for p in parts],
        "script": {"name": bundled.name, "sha256": script_sha},
        "job_json": str(job_path),
        "note": "已刻意剔走全部 x_* 欄（連上仗賠率都唔上載）；只上載 raw/debut/m_*/f_*/tabicl_p。",
    }
    (out_dir / "pack_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", required=True, type=Path)
    ap.add_argument("--sd", required=True, type=Path)
    ap.add_argument("--features", required=True, nargs="+", type=Path)
    ap.add_argument("--tabicl-pred", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--skip-parity", action="store_true", help="只供離線合成測試用")
    a = ap.parse_args(argv)
    m = build_pack(a.base, a.sd, a.features, a.tabicl_pred, a.out, check_parity=not a.skip_parity)
    print(f"HKJC 打包完成：{m['matched_races']} 場／{m['rows']} 匹／{len(m['parts'])} 檔（最大 {max(x['bytes'] for x in m['parts'])} bytes）；tabicl 覆蓋 {m['tabicl_p_coverage']:.1%}；job={m['job_json']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
