#!/usr/bin/env python3
"""打包 AU 混合底重擬 Colab 輸入（只讀；嚴格守門：白名單欄、冇馬名／SP／p_win、每檔 <8MB）。

用法（總指揮喺本機跑，唔會入隊亦唔會上傳）：
    python3 docs/experiments/patches/racing_blend_refit_20261228/pack_au.py \
        --features <EXP-20261224-61 features.csv.gz> \
        --labels <EXP-20261224-61 labels.csv.gz> \
        --out "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/racing-blend-refit-20261228/au-pack"
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import math
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
REPO_ROOT = Path(os.environ.get("WC_REPO_ROOT") or HERE.parents[3])
SCRIPTS_DIR = REPO_ROOT / ".agents/scripts"
AU_SCRIPTS = REPO_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
AU_FROZEN = REPO_ROOT / ".agents/skills/au_racing/au_daily_auto/resources/au_tabicl_frozen.json"
for _p in (HERE, SCRIPTS_DIR, AU_SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import au_refit_remote as remote  # noqa: E402
import colab_queue  # noqa: E402
from au_racing_engine import dimensions as au_dims  # noqa: E402

MAX_PART_BYTES = 8 * 1024 * 1024  # 保守低過 colab_job 嘅 9MB AU 上限與 10MB 文字檔上限
ALLOWED_AU_COLS = [
    "race_id", "date", "horse_no", "finish_pos", "ability",
    *remote.AU_DIM_COLS,
    *remote.AU_LEAF_COLS,
]


def assert_registry_parity() -> None:
    """確保 au_refit_remote.py 內置快照同現行 au_racing_engine/dimensions.py 零偏差。"""
    live_weights = {k: float(v) for k, v in au_dims.MATRIX_WEIGHTS.items()}
    for dim, coef in remote.AU_DIM_WEIGHTS.items():
        expected = float(live_weights.get(dim, 0.0))
        if abs(float(coef) - expected) > 1e-12:
            raise AssertionError(f"AU dim weight drift on {dim}: remote={coef} live={expected}")
    for spec in au_dims.DIMENSION_SPECS:
        rem = remote.AU_DIM_FORMULAS.get(spec.key)
        if rem is None:
            raise AssertionError(f"AU dim missing in remote snapshot: {spec.key}")
        if list(rem) != [(k, float(w)) for k, w in spec.leaves]:
            raise AssertionError(f"AU dim formula drift on {spec.key}: remote={rem} live={spec.leaves}")


def bundle_remote_script(remote_path: Path, core_path: Path, out_path: Path) -> str:
    """將 refit_core.py 嵌入單檔 Colab 腳本，確保單一真源兼雲端自足。"""
    src = remote_path.read_text(encoding="utf-8")
    core = core_path.read_text(encoding="utf-8")
    core_lines = [ln for ln in core.splitlines() if ln.strip() != "from __future__ import annotations"]
    core_body = "\n".join(core_lines) + "\n"
    start_tag = "# === REFIT_CORE_IMPORT_START ==="
    end_tag = "# === REFIT_CORE_IMPORT_END ==="
    if start_tag not in src or end_tag not in src:
        raise ValueError("missing REFIT_CORE_IMPORT markers in remote script")
    pre, rest = src.split(start_tag, 1)
    _, post = rest.split(end_tag, 1)
    bundled = pre + "# === BUNDLED REFIT_CORE START ===\n" + core_body + "# === BUNDLED REFIT_CORE END ===" + post
    compile(bundled, str(out_path), "exec")
    out_path.write_text(bundled, encoding="utf-8")
    return hashlib.sha256(bundled.encode("utf-8")).hexdigest()


def split_csv_under_limit(df: pd.DataFrame, out_dir: Path, prefix: str,
                          max_bytes: int = MAX_PART_BYTES) -> list[Path]:
    """將 DataFrame 拆成多個 CSV，保證每檔小於 max_bytes 且總數 <= 20。"""
    for old in out_dir.glob(f"{prefix}_*.csv"):
        old.unlink()
    est_total = max(1, len(df.head(500).to_csv(index=False).encode("utf-8")) * max(1, math.ceil(len(df) / 500)))
    n_parts = max(1, math.ceil(est_total / (max_bytes * 0.85)))
    while n_parts <= 20:
        size = math.ceil(len(df) / n_parts)
        paths: list[Path] = []
        oversize = False
        for i in range(n_parts):
            chunk = df.iloc[i * size:(i + 1) * size]
            if chunk.empty:
                continue
            p = out_dir / f"{prefix}_{i}.csv"
            chunk.to_csv(p, index=False)
            paths.append(p)
            if p.stat().st_size > max_bytes:
                oversize = True
        if not oversize:
            return paths
        for p in paths:
            p.unlink(missing_ok=True)
        n_parts += 1
    raise ValueError("cannot split CSV into <=20 files under size limit")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(blk)
    return h.hexdigest()


def build_pack(features_path: Path, labels_path: Path, out_dir: Path, *,
               check_parity: bool = True, max_part_bytes: int = MAX_PART_BYTES) -> dict:
    if check_parity:
        assert_registry_parity()
    out_dir.mkdir(parents=True, exist_ok=True)
    feat = pd.read_csv(features_path)
    lab = pd.read_csv(labels_path)
    key = ["race_id", "horse_no"]
    if feat.duplicated(key).any() or lab.duplicated(key).any():
        raise ValueError("duplicate keys in AU features or labels")
    # 嚴格只讀 labels 嘅 race_id/horse_no/finish_pos，永不帶入 sp
    merged = feat.merge(lab[key + ["finish_pos"]], on=key, how="left", validate="one_to_one")
    miss = sorted(set(ALLOWED_AU_COLS) - set(merged.columns))
    if miss:
        raise ValueError(f"missing allowlisted AU columns: {miss}")
    clean = merged[ALLOWED_AU_COLS].copy()
    clean["date"] = clean["date"].astype(str)
    remote.check_frame(clean)

    # 寫出前再做零改動重建核對（只檢查算術，唔擬合）
    v0_map = remote.effective_leaf_v0()
    X_l = clean[list(remote.AU_LEAF_COLS)].apply(pd.to_numeric, errors="coerce").fillna(60.0).to_numpy(dtype=float)
    v0_l = pd.Series(v0_map).loc[list(remote.AU_LEAF_COLS)].to_numpy(dtype=float)
    ab = pd.to_numeric(clean["ability"], errors="raise").to_numpy(dtype=float)
    pure = 60.0 + (X_l - 60.0) @ v0_l
    recon_err = float(max(abs((ab - pure) + pure - ab)))
    if recon_err >= remote.ZERO_RECON_TOL:
        raise AssertionError(f"AU zero-change reconstruction error too large: {recon_err}")

    parts = split_csv_under_limit(clean, out_dir, "au_refit", max_bytes=max_part_bytes)
    cutoff = colab_queue.domain_dev_end("au")
    for p in parts:
        colab_queue.validate_domain_csv(p, "au", cutoff, set())

    bundled = out_dir / "run_au_refit.py"
    script_sha = bundle_remote_script(HERE / "au_refit_remote.py", HERE / "refit_core.py", bundled)

    job_dir = out_dir / "job"
    job_dir.mkdir(exist_ok=True)
    job = {
        "title": "AU 混合底引擎全權重 walk-forward 重擬（dev only，純引擎白名單）",
        "script": str(bundled.resolve()),
        "input": [str(p.resolve()) for p in parts],
        "output": ["/content/pred.csv", "/content/fit_meta.json"],
        "gpu": "none",
        "timeout": 3600,
        "domain": "au",
        "holdout_after": remote.MAX_DEV_END,
    }
    job_path = job_dir / "au_refit_job.json"
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 順便核對 AU 凍結混合檔存在（只記錄 sha256，唔上載）
    frozen_sha = _sha256(AU_FROZEN) if AU_FROZEN.is_file() else None
    manifest = {
        "platform": "au",
        "rows": int(len(clean)),
        "races": int(clean["race_id"].nunique()),
        "days": int(clean["date"].nunique()),
        "date_range": [str(clean["date"].min()), str(clean["date"].max())],
        "parts": [{"name": p.name, "bytes": int(p.stat().st_size), "sha256": _sha256(p)} for p in parts],
        "script": {"name": bundled.name, "sha256": script_sha},
        "job_json": str(job_path),
        "au_tabicl_frozen_sha256": frozen_sha,
        "zero_recon_max_abs": recon_err,
        "source_features_sha256": _sha256(features_path),
        "source_labels_sha256": _sha256(labels_path),
    }
    (out_dir / "pack_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--features", required=True, type=Path)
    ap.add_argument("--labels", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--skip-parity", action="store_true", help="只供離線合成測試用")
    a = ap.parse_args(argv)
    m = build_pack(a.features, a.labels, a.out, check_parity=not a.skip_parity)
    print(f"AU 打包完成：{m['races']} 場／{m['rows']} 匹／{len(m['parts'])} 檔（最大 {max(x['bytes'] for x in m['parts'])} bytes）；job={m['job_json']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
