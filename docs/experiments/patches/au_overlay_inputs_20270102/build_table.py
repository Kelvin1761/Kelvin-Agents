#!/usr/bin/env python3
"""EXP-20270102-23 砌表：-61 正式重播 → 上雲 CSV＋本機判決檔＋每階段 run 檔。唔重播引擎、唔重寫定義。

五樣數值直接攞 `score_logic_data()` 寫出嘅 python_auto 欄（-61 `replay_official.py` 嘅 components.csv.gz），
即係同 ability 入面加落去嗰個數逐位一樣；時點性同正式引擎一樣（各表只用賽日之前嘅行）。
BASE 欄 = `resources/au_tabicl_frozen.json` 嘅 input_columns（冇 horse），同現行正式版一致。

用法（repo 根目錄；--out 放外置碟）：
  python3 docs/experiments/patches/au_overlay_inputs_20270102/build_table.py \
      --replay <-61 replay_official.py 輸出資料夾> --labels <v3 labels.csv.gz> --out <資料夾>
輸出：au_rows_{0..n-1}.csv（上雲；冇馬名、冇 SP）、features_local.csv.gz（本機判決用）、
      run_stage{1,2,3}.py（Colab 自足）、manifest.json（雜湊＋覆蓋率）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / ".agents/skills/au_racing/au_daily_auto"))
import au_tabicl_features as TF  # noqa: E402
import common as C  # noqa: E402

FROZEN = REPO / ".agents/skills/au_racing/au_daily_auto/resources/au_tabicl_frozen.json"
RUN_TABICL = HERE.parent / "au_tabicl_20261222/run_tabicl.py"
MAX_SHARD_BYTES = 9_500_000          # colab 每檔 ≤10 MB
MIN_NONZERO_SHARE = 0.01             # 少過 1% 馬匹有值 = 死欄，拒絕

FOOTER = '''
if __name__ == "__main__":
    import glob as _glob
    from importlib.metadata import version as _version
    import pandas as _pd
    if _version("tabicl") != __TABICL__:
        raise SystemExit("tabicl version must be " + __TABICL__ + ", got " + _version("tabicl"))
    _files = sorted(_glob.glob("/content/au_rows_*.csv"))
    if len(_files) != __NSHARDS__:
        raise SystemExit("expected __NSHARDS__ shards, got " + str(len(_files)))
    _d = _pd.concat([_pd.read_csv(_f) for _f in _files], ignore_index=True)
    _d[["race_id", "horse_no", "finish_pos"]].to_csv("/content/labels.csv", index=False)
    _parts = []
    for _arm, _extra in __ARMS__.items():
        _path = "/content/features_" + _arm + ".csv.gz"
        _d[__BASE__ + _extra].to_csv(_path, index=False)
        _df, _cols = load_real_data(_path, "/content/labels.csv", MAX_DEV_END)
        _p = run_walk_forward(_df, _cols, kind="tabicl", warmup=__WARMUP__, step=__STEP__,
                              seed=__SEED__, n_estimators=__NEST__)
        _p.insert(0, "arm", _arm)
        _parts.append(_p)
        _pd.concat(_parts, ignore_index=True).to_csv("/content/pred.csv", index=False)
        print("arm=" + _arm + " rows=" + str(len(_p)) + " feature_cols=" + str(len(_cols)), flush=True)
    raise SystemExit(0)
'''


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def allowlist_report(cols: list[str]) -> dict:
    """用 colab_queue 本身嘅 DOMAIN_COLUMNS 核（唔抄第二份規則）；只報，唔改名單。"""
    try:
        sys.path.insert(0, str(REPO / ".agents/scripts"))
        import colab_queue
        pattern = colab_queue.DOMAIN_COLUMNS["au"][1]
    except Exception as exc:  # 報出嚟，唔靜靜當過
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}
    return {"not_in_allowlist": [c for c in cols if not re.fullmatch(pattern, c)]}


def write_run(out: Path, stage: int, base_cloud: list[str], n_shards: int) -> Path:
    src = RUN_TABICL.read_text(encoding="utf-8")
    body, _tail = src.split('\nif __name__ == "__main__":\n')
    arms = {a: C.ARMS[a] for a in C.STAGES[stage]}
    footer = (FOOTER.replace("__TABICL__", repr(C.TABICL_VERSION))
              .replace("__NSHARDS__", str(n_shards))
              .replace("__ARMS__", repr(arms))
              .replace("__BASE__", repr(base_cloud))
              .replace("__WARMUP__", str(C.WARMUP))
              .replace("__STEP__", str(C.STEP))
              .replace("__SEED__", str(C.SEED))
              .replace("__NEST__", str(C.N_ESTIMATORS)))
    path = out / f"run_stage{stage}.py"
    path.write_text(body + "\n" + footer, encoding="utf-8")
    compile(path.read_text(encoding="utf-8"), str(path), "exec")   # 語法核對
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--replay", required=True, help="-61 replay_official.py 輸出（features.csv.gz、components.csv.gz）")
    ap.add_argument("--labels", required=True, help="v3 labels.csv.gz（本機；SP 唔上雲）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--shards", type=int, default=4)
    a = ap.parse_args(argv)
    rep, out = Path(a.replay), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    frozen = json.loads(FROZEN.read_text(encoding="utf-8"))
    base_cols = list(frozen["input_columns"])
    feat = pd.read_csv(rep / "features.csv.gz")
    comp = pd.read_csv(rep / "components.csv.gz")
    lab = pd.read_csv(a.labels, usecols=["race_id", "horse_no", "finish_pos", "sp"])
    if list(feat.columns) != base_cols:
        raise SystemExit("重播欄位同凍結 input_columns 唔一樣：BASE 唔係現行正式版")
    for name, d in (("features", feat), ("components", comp), ("labels", lab)):
        if d.duplicated(C.K).any():
            raise SystemExit(f"{name} 有重複 (race_id, horse_no)")
    feat["date"] = feat["date"].astype(str)
    if feat["date"].min() < C.DEV_START or feat["date"].max() > C.DEV_END:
        raise SystemExit(f"日期出界：{feat['date'].min()}..{feat['date'].max()}（只准 {C.DEV_START}..{C.DEV_END}）")

    need = ["race_id", "horse_no", "ability_score", "people_prize_feature", *C.OVERLAYS.values()]
    missing = [c for c in need if c not in comp.columns]
    if missing:
        raise SystemExit(f"components 冇呢啲欄：{missing}")
    m = feat.merge(comp[need], on=C.K, how="left", validate="one_to_one", indicator=True)
    if (m["_merge"] != "both").any():
        raise SystemExit(f"{int((m['_merge'] != 'both').sum())} 匹冇 components")
    m = m.drop(columns="_merge")

    ab = pd.to_numeric(m["ability"], errors="coerce")
    ab2 = pd.to_numeric(m["ability_score"], errors="coerce")
    bad = ~((ab.isna() & ab2.isna()) | ((ab - ab2).abs() <= 1e-4))
    if bad.any():
        raise SystemExit(f"features ability 同 components ability_score 對唔上：{int(bad.sum())} 匹")
    t3 = pd.to_numeric(m["people_prize_feature"], errors="coerce").fillna(0.0)
    if (t3.abs() > 1e-9).any():
        raise SystemExit("people_prize_feature（T3）唔係全 0：重播開咗 T3，同正式唔一致")

    coverage = {}
    month = m["date"].str[:7]
    for col, src in C.OVERLAYS.items():
        m[col] = pd.to_numeric(m[src], errors="coerce").fillna(0.0).round(6)   # 引擎冇值 = 0（同加入 ability 一樣）
        nz = m[col].abs() > 1e-9
        coverage[col] = {"source": src, "nonzero_share": round(float(nz.mean()), 4),
                         "by_month": {k: round(float(v), 4) for k, v in nz.groupby(month).mean().items()},
                         "sd": round(float(m[col].std()), 4)}
    dead = [c for c, v in coverage.items() if v["nonzero_share"] < MIN_NONZERO_SHARE]
    if dead:
        print(json.dumps(coverage, ensure_ascii=False, indent=1))
        raise SystemExit(f"死欄（少過 {MIN_NONZERO_SHARE:.0%} 有值）：{dead} → 照登記停")

    # SHUF5：五欄一齊場內洗牌（保留聯合分佈、拆開同馬匹嘅關係）；只做 null 對照
    m = m.sort_values(["date", "race_id", "horse_no"]).reset_index(drop=True)
    cols5 = list(C.OVERLAYS)
    shuf = m[cols5].to_numpy(copy=True)
    rng = np.random.default_rng(C.SEED)
    for idx in m.groupby("race_id", sort=True).indices.values():
        shuf[idx] = shuf[rng.permutation(idx)]
    for j, c in enumerate(cols5):
        m[c + C.SHUF_SUFFIX] = shuf[:, j]
    moved = float((np.abs(shuf - m[cols5].to_numpy()) > 1e-9).any(axis=1).mean())

    extra = [*cols5, *(c + C.SHUF_SUFFIX for c in cols5)]
    local = m[base_cols + extra]
    local.to_csv(out / "features_local.csv.gz", index=False)

    base_cloud = [c for c in base_cols if c != "horse"]
    cloud = local.drop(columns="horse").merge(lab[["race_id", "horse_no", "finish_pos"]], on=C.K,
                                              how="left", validate="one_to_one")
    feat_cols = [c for c in cloud.columns if c not in ("race_id", "date", "horse_no", "finish_pos")]
    TF.check_forbidden_feature_columns(feat_cols)
    if cloud["date"].max() >= C.HOLDOUT_START:
        raise SystemExit("holdout 日期入咗上雲檔")
    size = -(-len(cloud) // a.shards)
    shards = []
    for i in range(a.shards):
        p = out / f"au_rows_{i}.csv"
        cloud.iloc[i * size:(i + 1) * size].to_csv(p, index=False)
        if p.stat().st_size > MAX_SHARD_BYTES:
            raise SystemExit(f"{p.name} 超過 10 MB，加 --shards")
        shards.append(p)

    runs = [write_run(out, s, base_cloud, a.shards) for s in C.STAGES]
    manifest = {
        "experiment": C.EXPERIMENT_ID,
        "rows": int(len(cloud)), "races": int(cloud["race_id"].nunique()), "days": int(cloud["date"].nunique()),
        "date_range": [str(cloud["date"].min()), str(cloud["date"].max())],
        "coverage": coverage, "shuffle_rows_changed_share": round(moved, 4),
        "cloud_columns": list(cloud.columns), "allowlist": allowlist_report(list(cloud.columns)),
        "sha256": {p.name: sha256(p) for p in [*shards, *runs, out / "features_local.csv.gz"]},
        "sources": {"features": sha256(rep / "features.csv.gz"), "components": sha256(rep / "components.csv.gz"),
                    "labels": sha256(Path(a.labels)), "frozen": sha256(FROZEN), "run_tabicl": sha256(RUN_TABICL)},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ("rows", "races", "days", "date_range", "allowlist",
                                               "shuffle_rows_changed_share")}, ensure_ascii=False))
    for c, v in coverage.items():
        print(f"{c}: 有值 {v['nonzero_share']:.1%}，SD {v['sd']}，逐月 {v['by_month']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
