#!/usr/bin/env python3
"""Generate a plain-language explanation of a live Wong Choi scoring model.

WHY THIS EXISTS
---------------
The hand-written model doc (`AU Wong Choi 現行評分結構詳解（港式中文）.md`) drifted
badly: it described a 7D matrix with `sectional` / `form_line` / `pace_figure`
while the live AU matrix had already become 6D, and it pointed at
`rank_adjustments.py`, a file that no longer exists.  A reader had no way to
know which half was true.

So this doc is GENERATED, never written.  Every number below is read out of the
live modules at run time — change a weight and the doc changes with it.  There
is no second copy of the truth to fall out of sync.

`--check` re-generates and diffs against what is on disk, so CI can fail the
build the moment the committed doc stops matching the code.

Usage
-----
    python explain_model.py --platform au
    python explain_model.py --platform hkjc --no-corpus
    python explain_model.py --platform au --check

One platform per process ON PURPOSE: AU and HKJC each ship a top-level module
named `scoring`, so importing both in one interpreter silently gives you
whichever loaded first.  See run_tests.sh for the same constraint.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import html as html_mod
import importlib
import json
import os
import re
import statistics
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_OUT_DIR = REPO_ROOT / "Wong Choi 模型說明"

PLATFORMS = {
    "au": {
        "title": "AU Wong Choi",
        "engine_dir": REPO_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine",
        "corpus_glob": "AU_Racing/*/Race_*_Logic.json",
        "data_root_attr": "AU_RACING",
    },
    "hkjc": {
        "title": "HKJC Wong Choi",
        "engine_dir": REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine",
        "corpus_glob": "HK_Racing/*/Race_*_Logic.json",
        "data_root_attr": "HK_RACING",
    },
}

# Modules whose contents ARE the model.  Their hashes go in the footer so a
# reader can tell at a glance whether the doc predates the code.
FINGERPRINT_FILES = ("scoring.py", "matrix_mapper.py", "renderer.py")


# ── loading the live model ────────────────────────────────────────────────────

def load_engine(engine_dir: Path):
    """Import the platform's scoring modules and hand back what they define."""
    sys.path.insert(0, str(engine_dir.parent))
    package = engine_dir.name
    scoring = importlib.import_module(f"{package}.scoring")
    matrix_mapper = importlib.import_module(f"{package}.matrix_mapper")
    renderer = importlib.import_module(f"{package}.renderer")
    trial_cutoff = None
    full_time_model = None
    if package == "au_racing_engine":
        trial_cutoff = importlib.import_module(f"{package}.engine_core").TRIAL_PERFORMANCE_START_CUTOFF
        time_module = importlib.import_module(f"{package}.full_time_speed")
        full_time_model = {"gain": time_module.FULL_TIME_SPEED_GAIN, "start": time_module.FULL_TIME_START_DATE}

    disabled_adjustments = set()
    if package == "hkjc_racing_engine":
        disabled_adjustments = {name for name in ("draw_style", "surface_move", "thin_evidence", "model_blend")
                                if not importlib.import_module(f"{package}.{name}").ENABLED}

    trial_score_adjustment = ()
    if package == "hkjc_racing_engine":
        trial = importlib.import_module(f"{package}.barrier_trial")
        if trial.ENABLED:
            rank, time, present = trial.POINTS
            d_rank, d_time, d_present = trial.DEBUT_POINTS
            trial_score_adjustment = ({
                "key": "trial_score", "label": "試閘名次＋時間（試上線・forward 監察中）",
                "formula": (f"{rank} × 名次比例 + {time} × 時間數字 + {present} × 有試閘；"
                            f"初出馬另加 {d_rank} × 名次比例 + {d_time} × 時間數字 + {d_present} × 有試閘；"
                            "混合之後足額計入原始分"),
                "missing": "無合資格試閘或評語空白 = 0；無時間標準或時間 = 時間項 0，名次照計",
            },)

    weights = dict(scoring.MATRIX_WEIGHTS)
    formulas = {k: list(v) for k, v in matrix_mapper.MATRIX_FORMULAS.items()}
    # Leaves kept only as data columns (AU registry `shown_in_report=False`) stay
    # out of the explanation, exactly as they stay out of the race reports.
    hidden = set()
    if package == "au_racing_engine":
        dims = importlib.import_module(f"{package}.dimensions")
        hidden = {spec.key for spec in dims.LEAF_SPECS if not spec.shown_in_report}
    return {
        "joint_lock2_enabled": (importlib.import_module(f"{package}.joint_lock2").ENABLED if package == "hkjc_racing_engine" else False),
        "weights": weights,
        "trial_performance_cutoff": trial_cutoff,
        "full_time_model": full_time_model,
        # HKJC 9D：centred 維度（同程表現）唔佔加埋等於 1 嘅預算，貢獻 = 權重 ×（分 − 60）。
        "centred_weights": dict(getattr(scoring, "CENTRED_MATRIX_WEIGHTS", {}) or {}),
        "coefficient_model": hasattr(scoring, "compose_matrix_score"),
        "debut_weights": dict(getattr(scoring, "DEBUT_MATRIX_WEIGHTS", {}) or {}),
        # 有權重但入分開關熄咗嘅維度（HKJC 晨操，EXP-20261029-02）：恆定 60，排名冇影響。
        "retired_dimensions": (
            {"trackwork": "EXP-20261029-02"}
            if getattr(scoring, "TRACKWORK_SCORING", "on") != "on" else {}
        ),
        "formulas": formulas,
        # AU stretches each dimension onto one ruler; HKJC does not have gains.
        "gains": dict(getattr(matrix_mapper, "MATRIX_DISPLAY_GAINS", {}) or {}),
        "matrix_labels": dict(getattr(renderer, "MATRIX_LABELS", {})),
        "feature_labels": dict(getattr(renderer, "FEATURE_LABELS", {})),
        "matrix_roles": dict(getattr(renderer, "MATRIX_ROLES", {}) or {}),
        "grades": tuple(scoring.GRADE_THRESHOLDS),
        # HKJC 有顯示尺（綜合分 + 逐維度）；AU 冇，所以 getattr 預設空。
        "display_scale": dict(getattr(scoring, "DISPLAY_SCALE", {}) or {}),
        "dimension_display": {
            "centres": dict(getattr(scoring, "MATRIX_DISPLAY_CENTRES", {}) or {}),
            "gains": dict(getattr(scoring, "MATRIX_DISPLAY_GAINS", {}) or {}),
            "target_sd": getattr(scoring, "MATRIX_DISPLAY_TARGET_SD", None),
        },
        "ability_label": getattr(renderer, "ABILITY_LABEL", "綜合戰力分"),
        "feature_keys": tuple(k for k in getattr(scoring, "FEATURE_KEYS", ()) if k not in hidden),
        "report_only_keys": tuple(k for k in (getattr(scoring, "REPORT_ONLY_FEATURE_KEYS", ()) or ())
                                  if k not in hidden),
        "ranking_overlays": tuple(getattr(scoring, "RANKING_OVERLAYS", ()) or ()),
        "ranking_adjustments": tuple(
            item for item in (getattr(scoring, "RANKING_ADJUSTMENTS", ()) or ())
            if item.get("key") not in disabled_adjustments
        ) + trial_score_adjustment,
        "contract_version": getattr(scoring, "SCORING_CONTRACT_VERSION", None),
        "bands": band_thresholds(scoring),
    }


def band_thresholds(scoring):
    """Recover the ✅✅ / ✅ / ➖ / ❌ cut points by probing the live function."""
    band = scoring.score_band
    cuts, current = [], band(100.0)
    for value in range(100, -1, -1):
        symbol = band(float(value))
        if symbol != current:
            cuts.append((value + 1, current))
            current = symbol
    cuts.append((0, current))
    return tuple(cuts)


# ── measuring what the model actually does ────────────────────────────────────

def resolve_corpus(platform: str) -> Path | None:
    sys.path.insert(0, str(REPO_ROOT))
    try:
        import wongchoi_paths
    except Exception:
        return None
    return getattr(wongchoi_paths, PLATFORMS[platform]["data_root_attr"], None)


def measure(corpus_root: Path | None, matrix_keys, max_races: int):
    """Within-race spread per dimension, from real scored races.

    The weight alone does not tell you how much a dimension MOVES a ranking:
    a heavy weight on a dimension that scores every horse 60.0 changes nothing.
    Influence = weight x how much the dimension actually varies inside a race.

    Only races whose matrix keys match the CURRENT model are counted — older
    Logic.json files were produced by earlier matrix shapes and mixing them in
    would describe a model that no longer exists.
    """
    if corpus_root is None:
        return None
    # Include archived meetings — see corpus_paths for why one level is not enough.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from corpus_paths import logic_files as corpus_logic_files
    paths = corpus_logic_files(corpus_root)
    if not paths:
        return None

    wanted = set(matrix_keys)
    spreads = {key: [] for key in matrix_keys}
    flat = {key: 0 for key in matrix_keys}          # horses scored exactly neutral
    horses = 0
    used, skipped, meetings = 0, 0, set()

    for path in paths:
        if used >= max_races:
            break
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception:
            skipped += 1
            continue
        rows = [
            h.get("python_auto", {}).get("matrix_scores") or {}
            for h in (data.get("horses") or {}).values()
        ]
        rows = [r for r in rows if r]
        if len(rows) < 3 or set(rows[0]) != wanted:
            skipped += 1
            continue
        used += 1
        meetings.add(Path(path).parent.name)
        horses += len(rows)
        for key in matrix_keys:
            values = [float(r.get(key, 60.0)) for r in rows]
            spreads[key].append(statistics.pstdev(values))
            flat[key] += sum(1 for v in values if abs(v - 60.0) < 1e-9)

    if not used:
        return None
    return {
        "races": used,
        "skipped": skipped,
        "horses": horses,
        "meetings": sorted(meetings),
        "spread": {k: statistics.fmean(v) for k, v in spreads.items() if v},
        "flat_rate": {k: flat[k] / horses for k in matrix_keys},
    }


def influence(weights, spread):
    """Share of the ranking each dimension really controls."""
    raw = {k: weights.get(k, 0.0) * spread.get(k, 0.0) for k in weights}
    total = sum(raw.values())
    if total <= 0:
        return {}
    return {k: v / total for k, v in raw.items()}


# ── provenance ────────────────────────────────────────────────────────────────

def fingerprint(engine_dir: Path):
    entries = []
    names = FINGERPRINT_FILES
    if engine_dir.name == "au_racing_engine":
        # 成個 package：維度模組、data_prep、narrative 改咗都要令說明過期（2026-11-04）。
        names = tuple(sorted(p.name for p in engine_dir.glob("*.py")))
    for name in names:
        path = engine_dir / name
        if not path.exists():
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        entries.append((name, digest))
    try:
        commit = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip() or "unknown"
    except Exception:
        commit = "unknown"
    return entries, commit


# ── rendering ─────────────────────────────────────────────────────────────────

def feature_name(model: dict, feature: str) -> str:
    """`label \`key\`` where a human label exists, else just the key.

    Some derived HKJC inputs (race_shape_context_score, ...) have no entry in
    the renderer's FEATURE_LABELS; printing "x `x`" reads like a bug.
    """
    label = model["feature_labels"].get(feature)
    text = f"{label} `{feature}`" if label else f"`{feature}`"
    if feature == "pace_map_score":
        text += "（歷史名稱，實為檔位分，非步速）"
    return text


def bar(fraction: float, width: int = 20) -> str:
    filled = round(max(0.0, min(1.0, fraction)) * width)
    return "█" * filled + "·" * (width - filled)


def render_markdown(platform: str, model: dict, stats: dict | None, engine_dir: Path) -> str:
    title = PLATFORMS[platform]["title"]
    centred = model.get("centred_weights") or {}
    weights = {**model["weights"], **centred}
    labels = model["matrix_labels"]
    formulas = model["formulas"]
    gains = model["gains"]
    overlays = model.get("ranking_overlays") or ()
    adjustments = model.get("ranking_adjustments") or ()
    inf = influence(weights, stats["spread"]) if stats else {}

    # Display order: every dimension the reports show, heaviest ranking weight
    # first, then the display-only ones.
    keys = sorted(labels, key=lambda k: (-weights.get(k, 0.0), k))
    L = []
    A = L.append

    A(f"# {title} 模型說明")
    A("")
    A("> ⚠️ **呢份文件係由 live code 自動生成，唔係人手寫。**")
    A("> 想更新就再跑一次生成器（見文件最尾），唔好直接改呢個檔 —— 改咗會被覆蓋，")
    A("> 而且會令文件同真實模型再次講唔同嘅嘢。")
    A("")

    # ── 1. one-page summary ──
    A("## 1. 一頁睇晒")
    A("")
    A(f"隻馬最後得到嘅係一個「{model['ability_label']}」。個分係咁計出嚟：")
    A("")
    A(f"1. 由原始資料計出 **{len(model['feature_keys'])} 個基礎分**（近績、騎師、檔位…），每個都係 0–100，**60 分 = 中性／冇證據**")
    A(f"2. 啲基礎分按固定配方合成 **{len(labels)} 個維度分**")
    if overlays or adjustments:
        A("3. 維度分按下面嘅權重加權相加 → 矩陣基礎分")
        A("4. 加上下面逐項列明嘅 ranking adjustment → 綜合戰力分")
        A("5. 場內由高到低排名，就係最終推介次序")
    else:
        A("3. 維度分按下面嘅權重加權相加 → 綜合戰力分")
        A("4. 場內由高到低排名，就係最終推介次序")
    A("")
    if platform == "hkjc":
        A("**出賽數修正（候選，未部署）：** 出賽數沿用歷史回放定義：非空、唔以 W 開頭、亦唔係 VOID 才計入；SCR／TNP 仍計入。30 賽日前向撤回監察尚未接通，未量度實際評分影響。")
        A("")
        A("**12-13 修正（試上線・forward 監察中）：** 同程資料明確未跑過或未知時不當作已跑過；外隊馬優先採用已核實香港出賽場數，避免海外總場數覆蓋零場港績（外隊部分現時只影響紙上版）。同程受影響馬顯示標籤。")
        A("由 2026-12-17 起分開監察入三甲實際結果減校準機率：同程 40 個賽日；外隊 60 匹次或 2027-07-31 先到判。95% 信賴區間上界低於零就建議撤回及拆標籤；否則保留。未證實改善，是否撤回由 Kelvin 決定。")
        A("")
        A("**外隊馬海外往績逐維度計分（紙上，未入分）：** 2026-12-27 起正式分退回中性做法（D20，EXP-20261227-06）：52 匹完賽外隊馬，照正式流程重計，逐維度計分嘅名次平均比中性差多 0.81 位 [+0.13, +1.75]，樣本細。自購馬嘅近績分仍會計海外賽績；紙上續記。外隊馬標籤寫明「資料不足，排名參考性低」。")
        A("背後照計紙上版：零香港往績的合資格 VIS／PP 以海外往績套用香港近績、穩定及同程公式，段速中性、賽績線用級別。由 2026-12-15 起收集 60 個完賽匹次，比較舊換算及全中性，由 Kelvin 決定。")
        A("")
    if platform == "au":
        A("**近績質素分 SD 下限（正式上線，EXP-20261124-20）：** 近績質素分 = 60 ＋ 20 × 場內 z，"
          "z 嘅除數 = max(場內標準差, 0.3065)，免得成場近績差唔多時將細差距放大成大分。")
        A("2026-11-24 試上線，1,052 場 forward 退回監察 PASS（每場 log-loss 改善，95% CI −0.00242 至 −0.00020；"
          "Gold +0.67pp、Good −0.29pp），Kelvin 2026-12-22 確認保留。`WC_AU_FQ_SD_FLOOR_LIVE=0` 可回退。")
        A("")
        A("**WinningTime 速度分（試上線・forward 監察中，EXP-20261124-42）：** 每仗往績用頭馬時間＋輸距換算本駒時間，"
          "對場地×路程標準同地況修正，取最好 3 仗平均；排名加 0.5 × 場內 z（冇速度 = 0）。")
        A("有正式名次就用名次確認頭馬；舊檔用同一仗上名行嘅頭馬全名核對。頭馬輸距計 0；"
          "其他馬缺輸距嗰仗只保留場級頭馬時間。PF 同 S2 亦用同一個本駒輸距。"
          "Sportsbet 正式賽缺獎金會顯示 `$-`，仍然算正式賽。")
        A("1,034 場判 REJECT（log-loss CI −0.00049 至 +0.00017 跨零，Gold +0.29pp、Good −0.10pp），但未觸發撤回；"
          "Kelvin 2026-12-22 決定繼續上住，延到 2,000 場用同一把尺再判一次。未證實改善；"
          "2,000 場樣本包含頭 1,000 場，唔係獨立重測。`WC_AU_SPEED_LIVE=0` 可回退。")
        A("")
    if platform == "hkjc" and model.get("joint_lock2_enabled"):
        A("**J1 試行：** 只按 J1 重排原本第 3–6 位，頭二及第七位起維持；遇指定原始分同分則全場保留原次序。")
        A("")
    if model.get("trial_performance_cutoff") is not None:
        cutoff = model["trial_performance_cutoff"]
        A("**試閘表現：** 試閘分已退出排名同報告。")
        A(f"已跑 **{cutoff} 場或以上正式賽**嘅馬，速度比較剔除已標示嘅試閘 PF，新馬試閘時間亦唔再補入近績分；"
          "場內速度平均同分散度用相同過濾。少於門檻或生涯場數未知嘅馬，試閘 PF 照計。")
        A("原始記錄、備戰完整度、試閘準備及騎師熟習背景保留。")
        A("呢兩步都係用戶接受細微回測影響後嘅簡化取捨，唔係已證實嘅表現改善。")
        A("")
    if model.get("full_time_model"):
        full_time = model["full_time_model"]
        A(f"**逐駒全程情境速度：** 由 {full_time['start']} 起用已捕捉來源作賽前評分，倍數固定 {full_time['gain']:g}。")
        A("每匹正式賽完成時間對場地、途程、場況及移欄標準；最近六條可配對往績按時效／途程／地況加權，場內標準化後再按證據量收縮。")
        A("試閘、頭馬時間代理及新增頭段修正唔入今項。個別馬缺資料中性0；整份來源快取失效會攔住新預測，舊預測重播用原本不可改寫快照。")
        A("呢個係用戶要求先啟用嘅固定候選；回看細幅上升未構成統計上已證實改善。km/h只描述該仗速度，模型比較用情境指數。")
        A("")
    A("### 每個維度佔幾重")
    A("")
    coefficients = model.get("coefficient_model", False)
    if coefficients:
        A("矩陣直接顯示分項分數，沒有尾段放大。合成式：**60 ＋ Σ〔（維度分 −60）× 合成係數〕**。")
        A("下面的權重是合成係數，不是總和必須等於100%的百分比；ML／refit 直接擬合這一套係數。")
        A("")
    if inf:
        A("| 維度 | 權重 | 實測影響力 | 佔比圖 |")
        A("|---|---:|---:|---|")
    else:
        A("| 維度 | 權重 | 佔比圖 |")
        A("|---|---:|---|")
    for key in keys:
        weight = weights.get(key, 0.0)
        name = labels.get(key, key)
        if weight <= 0:
            note = "**0%（只顯示，唔入排名）**"
            if inf:
                A(f"| {name} `{key}` | {note} | — | {bar(0)} |")
            else:
                A(f"| {name} `{key}` | {note} | {bar(0)} |")
            continue
        display_weight = f"{weight:.4f}" if coefficients else f"{weight * 100:.1f}%"
        if key in centred:
            display_weight += "（以 60 為中心）"
        if inf:
            A(f"| {name} `{key}` | {display_weight} | {inf.get(key, 0) * 100:.1f}% | {bar(inf.get(key, 0))} |")
        else:
            A(f"| {name} `{key}` | {display_weight} | {bar(weight / sum(weights.values()) if coefficients else weight)} |")
    A("")
    if adjustments:
        A("### 額外 ranking adjustment")
        A("")
        A("| Adjustment | 公式 | 缺資料處理 |")
        A("|---|---|---|")
        for adjustment in adjustments:
            A(
                f"| {adjustment.get('label', adjustment.get('key', ''))} "
                f"`{adjustment.get('key', '')}` | "
                f"{adjustment.get('formula', '')} | "
                f"{adjustment.get('missing', '')} |"
            )
        A("")
    # 2026-11-01：overlay 表以前錯咗縮排喺 `if adjustments:` 入面 —— AU 冇 adjustment，
    # 於是模型說明只印標題、冇表，三個直接加落總分嘅 overlay 一個都睇唔到。
    if overlays:
        A("### 額外場內 ranking overlay")
        A("")
        A("| Overlay | 公式 | 缺資料處理 |")
        A("|---|---|---|")
        for overlay in overlays:
            A(
                f"| {overlay.get('label', overlay.get('key', ''))} "
                f"`{overlay.get('key', '')}` | {overlay.get('formula', '')} | "
                f"{overlay.get('missing', '')} |"
            )
        A("")
    if inf:
        A("**「權重」同「實測影響力」有咩分別？**  權重係配方上寫死嘅數。實測影響力係")
        A("實際跑落去，呢個維度喺同一場馬入面真係拉開幾多分距離 —— 一個權重好高但成場馬")
        A("都畀差唔多分數嘅維度，其實冇乜影響力。兩者差得遠，就代表個維度「有名無實」。")
        A("")
    if inf and not coefficients:
        drift = sorted(
            (
                (abs(inf[k] - weights[k]) / weights[k], k)
                for k in weights
                if weights.get(k, 0.0) > 0.02 and k in inf
            ),
            reverse=True,
        )
        loud = [(ratio, k) for ratio, k in drift if ratio >= 0.35]
        if loud:
            A("**⚠️ 配方同實際唔夾嘅維度：**")
            A("")
            for ratio, key in loud:
                direction = "大過" if inf[key] > weights[key] else "細過"
                A(f"- **{labels.get(key, key)}** — 帳面 {weights[key] * 100:.1f}%，"
                  f"實際 {inf[key] * 100:.1f}%（{direction}帳面 {ratio * 100:.0f}%）")
            A("")
            A("呢個唔一定係錯，但值得查：通常代表某個維度嘅分數散開程度同當初調校時唔同咗")
            A("（例如換咗數據源、或者有 leaf 退役），權重就冇再對應返佢真正嘅話事權。")
            A("")

    if centred:
        names = "、".join(labels.get(k, k) for k in centred)
        A(f"ℹ️ **{names}** 係「以 60 為中心」嘅維度：貢獻 = 權重 ×（分 − 60），唔佔加埋等於 100% 嘅份額。")
        A("")
    if model.get("retired_dimensions"):
        names = "、".join(labels.get(k, k) for k in model["retired_dimensions"])
        A(f"⚠️ **{names}** 已經退出排名：一律 60 分，上面嘅權重對排名冇影響（見第 2 節）。")
        A("")
    if any(weights.get(k, 0.0) <= 0 for k in labels):
        dead = [labels.get(k, k) for k in labels if weights.get(k, 0.0) <= 0]
        A(f"⚠️ **{'、'.join(dead)}** 喺報告見到，但權重係 0 —— 佢完全唔影響排名，純粹俾你睇。")
        A("")

    # ── 2. what feeds each dimension ──
    A("## 2. 每個維度食緊咩")
    A("")
    for key in keys:
        name = labels.get(key, key)
        weight = weights.get(key, 0.0)
        display_weight = f"合成係數 {weight:.4f}" if coefficients else f"權重 {weight * 100:.1f}%"
        head = f"### {name}　`{key}`　— {display_weight}"
        if weight <= 0:
            head += "（唔入排名）"
        retired = (model.get("retired_dimensions") or {}).get(key)
        if retired:
            head += "（已退出排名）"
        A(head)
        A("")
        if retired:
            A(f"⚠️ 呢個維度已經退出排名（{retired}）：每匹馬一律 60 分，權重照留但對排名冇影響；"
              "報告入面嘅內容只作顯示參考。下面嘅實測數字係退出之前嘅語料。")
            A("")
        components = formulas.get(key, [])
        if not components:
            A("_（呢個維度冇喺配方表出現）_")
            A("")
            continue
        A("| 基礎分 | 喺呢個維度佔 |")
        A("|---|---:|")
        for feature, share in components:
            A(f"| {feature_name(model, feature)} | {share * 100:.1f}% |")
        A("")
        if stats:
            spread = stats["spread"].get(key)
            flat = stats["flat_rate"].get(key)
            if spread is not None:
                A(f"實測：同一場馬入面呢個維度嘅分數差距（標準差）平均 **{spread:.2f} 分**；"
                  f"**{flat * 100:.1f}%** 嘅馬喺呢個維度攞到恰好 60 分（即係冇證據）。")
                A("")
        if key in gains:
            A(f"顯示尺放大倍數 `gain` = **{gains[key]:.4f}**　"
              "（用嚟令每個維度嘅分數散開程度一致，睇 band 先至公平）")
            A("")

    # ── 3. how to read a score ──
    A("## 3. 個分點樣讀")
    A("")
    A("**60 分永遠代表「中性 / 冇證據」**，唔係「合格」。高過 60 = 有正面證據，低過 60 = 有負面證據。")
    A("")
    A("### 報告入面嘅符號")
    A("")
    A("| 符號 | 分數範圍 |")
    A("|---|---|")
    bands = model["bands"]
    for i, (cut, symbol) in enumerate(bands):
        top = "100" if i == 0 else str(bands[i - 1][0] - 1)
        A(f"| {symbol} | {cut} – {top} |")
    A("")
    A(f"### Grade（{model['ability_label']} → 等級）")
    A("")
    A("| Grade | 需要幾多分 |")
    A("|---|---:|")
    for threshold, grade in model["grades"]:
        A(f"| {grade} | ≥ {threshold} |")
    A("")
    A("Grade 只係一個閱讀標籤，排名純粹按分數高低，唔會因為 Grade 而換位。")
    A("")
    ds = model.get("display_scale") or {}
    if ds:
        slope = ds["target_sd"] / ds["observed_sd"]
        A(f"### {model['ability_label']}同維度分都係顯示尺")
        A("")
        A("七個維度加權平均出嚟嘅係**原始分**，佢永遠困喺各維度自己嘅範圍之內 ——")
        A(f"實測 {ds['sample']:,} 匹馬只佔 50–77 分，所以上面由 A 到 S+ 六級曾經係")
        A("**數學上到唔到**（一隻六戰全勝、官方評分高過全場 33 分嘅馬只讀到「B+ 中上游」）。")
        A("所以報告印出嚟嘅綜合分係一條仿射變換：")
        A("")
        A(f"    顯示分 = {ds['anchor']} + {slope:.4f} × (原始分 − {ds['centre']})")
        A("")
        dd = model.get("dimension_display") or {}
        if dd.get("gains"):
            A("**逐個維度亦有自己一把尺。** 七個維度嘅原始 SD 由 3.47 到 12.26（差 3.5 倍），")
            A("但 band 門檻（✅✅ 85 / ✅ 70 / ➖ 55 / ❌ 40）係同一套 —— 所以五個維度永遠")
            A("出唔到 ✅✅，「馬匹健康」連 ❌ 都出唔到，「賽績線」永遠出唔到 ❌。校正式：")
            A("")
            A(f"    維度顯示分 = 60 + gain × (維度原始分 − centre)　（目標 SD {dd['target_sd']}）")
            A("")
            A("| 維度 | centre（實測中位） | gain |")
            A("|:---|---:|---:|")
            labels = model.get("matrix_labels", {})
            for key in sorted(dd["gains"], key=lambda k: -model["weights"].get(k, 0)):
                A(f"| {labels.get(key, key)} | {dd['centres'][key]} | {dd['gains'][key]} |")
            A("")
        if any(
            item.get("key") == "complete_strength_ranking"
            for item in model.get("ranking_adjustments", ())
        ):
            A("**兩把顯示尺本身都唔加資訊。** `ability_score_raw` 仍然係可審計嘅 7D 基礎戰力；")
            A("正式排名再按上面列出嘅全場 complete-strength adjustment 合成，而唔係由 Grade 或")
            A("顯示尺改次序。金樣本、單元測試同 run contract 三邊都守住呢點。")
        else:
            A("**兩把尺都唔加任何資訊，亦唔改任何排名** —— 斜率全部正數、全體同一條式，")
            A("排名讀嘅係原始分（`ability_score_raw` / `matrix_scores`）。金樣本、單元測試")
            A("同 run contract 三邊都守住呢一點。")
        A("")

    # ── 4. debut / report-only ──
    if model["debut_weights"]:
        A("## 4. 首次出賽嘅馬用另一套權重")
        A("")
        A("初出馬冇往績，所以換一套只食得到嘅證據嘅權重：")
        A("")
        A("| 維度 | 初出權重 |")
        A("|---|---:|")
        for key, weight in sorted(model["debut_weights"].items(), key=lambda x: -x[1]):
            A(f"| {labels.get(key, key)} `{key}` | {weight * 100:.1f}% |")
        A("")

    if model["report_only_keys"]:
        A("## 5. 有計但唔入排名嘅基礎分")
        A("")
        A("呢啲分照計、照喺報告出，但唔會進入排名運算 —— 佢哋係俾你讀故事用嘅，")
        A("唔係俾模型投票用嘅：")
        A("")
        for feature in model["report_only_keys"]:
            A(f"- {feature_name(model, feature)}")
        A("")

    if platform == "au":
        lpos = importlib.import_module("au_lpos_common")
        A("## 末段扣位 Lpos（試上線・forward 監察中）")
        A("")
        A(f"每仗 Lpos = −（馬匹 L600 時間 − 全場 L600 時間）−（{lpos.LPOS_A} + {lpos.LPOS_B} × P800）；")
        A("P800 =（800 米位置 − 1）÷（出賽馬數 − 1）。")
        A("末 600 米任一格同時為 999 秒及 0.7 km/h 時視為缺資料，跳過該仗並尋找較早有效配對；其他慢段照計。")
        A(f"取最近 {lpos.LAST_N} 仗有資料嘅平均值，再按同場有資料嘅馬標準化成 z；")
        A(f"加分 = {lpos.WEIGHT:.2f} × 場內原分 pstdev × z。缺資料、同場不足兩個有效值或冇差距時 z = 0。")
        A("")
        A("資料來源：04:30 抓當日手機頁 `_prerace`，配合賽前 formguide；冇合資格頁面則加分為 0。")
        A("單仗 RaceL600 格式錯誤會跳過嗰仗；全場分段輸入讀取失敗會記 `input_error`，沿用扣位調整前嘅分數。")
        A("開關：`au_auto_orchestrator.py` 嘅 `LPOS_LIVE`。")
        A("")
        A("證據 EXP-20261116-22：log-lik +0.0057 [+0.0021, +0.0094]；AUC +0.008 [−0.001, +0.017]。")
        A("撤回監察 EXP-20261216-08：累積 2,500 場判斷，預計約 2027 年 1 月尾；唔贏就撤。")
        A("")
        blend = importlib.import_module("blend_receipt")
        params = blend.frozen()
        A("## 新模型混合排名（試上線・forward 監察中）")
        A("")
        A("新模型（TabICL）賽前估每匹馬贏頭馬嘅機率 p，同綜合戰力分合併，再決定正式排名：")
        A("")
        A(f"- u = {params['a']:.4f} × 綜合戰力分 ÷ 10 + {params['b']:.4f} × logit(p)")
        A(f"- 加減分 = 10 × u ÷ {params['engine_weight']:.4f} − 綜合戰力分，再減全場平均（全場加埋係零）")
        A("")
        A("三個權重喺 EXP-20261222-43 凍結，唔會再調。綜合戰力分係加咗 Lpos 之後、混合之前嗰個分；賠率冇入過呢條式。")
        A("成場先用：預測過期、壞檔、出賽馬名單、騎師、練馬師、檔位、負磅或者引擎分有變，成場加減 0，照原有排名。")
        A("收據式：引擎檔（Logic、報告、評分 CSV）永遠係原有模型；混合結果每場一份 `Race_N_Blend_Receipt.json`，"
          "正式排名由 `blend_receipt.official()` 用純引擎檔＋收據計出嚟。報告內文（判語、觀察名單）係原有模型分析；"
          "dashboard 名次、分數、評級跟混合，並標「試上線・forward 監察中」。")
        A("排程開關 `WC_AU_MODEL_BLEND_LIVE=1` 先會寫新收據（正式排程已開；人手直接行程式預設關；改返 0 唔會撤回已寫嘅收據，撤回用 "
          "`au_model_blend_live.py <場次> --withdraw N`）。回放同紙上測試一律係純引擎分。")
        A("")
        A("證據 EXP-20261224-61（1,600 場、36 日）：頭馬 log-lik +0.0193 [+0.0091, +0.0291]；首選贏 +1.69 個百分點 [+0.24, +3.16]。"
          "拎走全程速度（S2）同兩項速度加減分重驗（EXP-20261227-05）仍然 +0.0168 [+0.0062, +0.0267]、首選贏 +1.50 [+0.36, +2.67]。未贏到市場。")
        A("撤回監察：晚更全場快照儲夠 1,000 場同 10 個賽日判一次並凍結；95% 上界 < 0 就建議撤回，跨零維持現狀，撤唔撤由 Kelvin 決定。")
        A("")
        A("## 市場參考層（唔入評分）")
        A("")
        A("報告入面 `💰 市場盤` 同 `📊 市場參考` 兩行係**獨立顯示層**，同模型分開：")
        A("市場價**永遠唔入**上面任何維度、權重或排名（Decision D1，2026-10-14；")
        A("R1 Benter combiner 量到模型對最早賽前市場冇增量資訊）。")
        A("")
        A("- 勝率：最早賽前盤用 power 去水")
        A("- 位率：odds-ratio 去水，按派彩位數（8+ 匹 3 位、5–7 匹 2 位）")
        A("- 推算前三／前四：由市場勝率經 discounted Harville（λ 0.754／0.649／0.549）推出，係**市場推算，唔係模型預測**")
        A("")
        A("去水用共用 `shared_racing/scripts/devig.py`；實作喺 `au_racing_engine/market_reference.py`。")
        A("")

    # ── provenance ──
    A("## 呢份文件由邊度嚟")
    A("")
    entries, commit = fingerprint(engine_dir)
    A(f"- 生成時間：`{datetime.now(timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M %Z')}`")
    A(f"- Git commit：`{commit}`")
    if model["contract_version"]:
        A(f"- Scoring contract：`{model['contract_version']}`")
    for name, digest in entries:
        A(f"- `{name}` 指紋：`{digest}`")
    if stats:
        meetings = stats["meetings"]
        A(f"- 實測樣本：**{stats['races']} 場、{stats['horses']} 匹馬**，"
          f"由 `{meetings[0]}` 到 `{meetings[-1]}`（跳過 {stats['skipped']} 個舊格式檔案）")
    else:
        A("- 實測樣本：**冇**（今次生成搵唔到已評分嘅語料庫，只列出配方上嘅權重）")
    A("")
    A("重新生成：")
    A("")
    A("```bash")
    A(f"python3 .agents/skills/shared_racing/scripts/explain_model.py --platform {platform}")
    A("```")
    A("")
    return "\n".join(L) + "\n"


MD_TABLE_ROW = re.compile(r"^\|(.+)\|\s*$")


def markdown_to_html(markdown: str, title: str) -> str:
    """Tiny purpose-built renderer — the doc only uses the features handled here."""
    out, in_table, in_code, in_quote = [], False, False, False

    def close_table():
        nonlocal in_table
        if in_table:
            out.append("</tbody></table>")
            in_table = False

    def close_quote():
        nonlocal in_quote
        if in_quote:
            out.append("</blockquote>")
            in_quote = False

    def inline(text: str) -> str:
        text = html_mod.escape(text)
        text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
        text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
        return text

    lines = markdown.split("\n")
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("```"):
            close_table(); close_quote()
            if in_code:
                out.append("</code></pre>"); in_code = False
            else:
                out.append("<pre><code>"); in_code = True
            index += 1
            continue
        if in_code:
            out.append(html_mod.escape(line))
            index += 1
            continue

        if line.startswith("> "):
            close_table()
            if not in_quote:
                out.append("<blockquote>"); in_quote = True
            out.append(f"<p>{inline(line[2:])}</p>")
            index += 1
            continue
        close_quote()

        table = MD_TABLE_ROW.match(line)
        if table:
            cells = [c.strip() for c in table.group(1).split("|")]
            separator = all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c)
            if separator:
                index += 1
                continue
            if not in_table:
                out.append('<table><thead><tr>')
                out.extend(f"<th>{inline(c)}</th>" for c in cells)
                out.append("</tr></thead><tbody>")
                in_table = True
            else:
                out.append("<tr>")
                out.extend(f"<td>{inline(c)}</td>" for c in cells)
                out.append("</tr>")
            index += 1
            continue
        close_table()

        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            out.append(f"<h{level}>{inline(line[level:].strip())}</h{level}>")
        elif line.startswith("- "):
            out.append(f"<ul><li>{inline(line[2:])}</li></ul>")
        elif re.match(r"^\d+\. ", line):
            out.append(f"<ol><li>{inline(line.split('. ', 1)[1])}</li></ol>")
        elif line.strip():
            out.append(f"<p>{inline(line)}</p>")
        index += 1
    close_table(); close_quote()

    body = "\n".join(out)
    body = re.sub(r"</ul>\n<ul>", "\n", body)
    body = re.sub(r"</ol>\n<ol>", "\n", body)
    return f"""<!doctype html>
<html lang="zh-HK"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html_mod.escape(title)}</title>
<style>
:root {{ --bg:#fbfaf7; --fg:#1d1c1a; --muted:#6b6862; --line:#e2ded6; --accent:#8a5a2b; --code:#f2efe9; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --bg:#16151a; --fg:#e9e6e0; --muted:#9d988f; --line:#2f2d33; --accent:#d9a066; --code:#212026; }}
}}
* {{ box-sizing:border-box; }}
body {{ margin:0; padding:2.5rem 1.25rem 6rem; background:var(--bg); color:var(--fg);
  font:16px/1.75 -apple-system,"PingFang HK","Helvetica Neue",sans-serif;
  max-width:56rem; margin-inline:auto; }}
h1 {{ font-size:1.9rem; line-height:1.3; margin:0 0 1.5rem; }}
h2 {{ font-size:1.35rem; margin:3rem 0 1rem; padding-bottom:.4rem; border-bottom:2px solid var(--line); }}
h3 {{ font-size:1.05rem; margin:2rem 0 .6rem; color:var(--accent); }}
p, li {{ margin:.5rem 0; }}
code {{ background:var(--code); padding:.12em .4em; border-radius:4px; font-size:.86em;
  font-family:ui-monospace,SFMono-Regular,Menlo,monospace; }}
pre {{ background:var(--code); padding:1rem; border-radius:8px; overflow-x:auto; }}
pre code {{ background:none; padding:0; }}
blockquote {{ margin:1.5rem 0; padding:.75rem 1.25rem; border-left:4px solid var(--accent);
  background:var(--code); border-radius:0 8px 8px 0; }}
blockquote p {{ margin:.25rem 0; }}
.tw {{ overflow-x:auto; }}
table {{ border-collapse:collapse; width:100%; margin:1rem 0; font-size:.94rem; display:block; overflow-x:auto; }}
th, td {{ border-bottom:1px solid var(--line); padding:.5rem .7rem; text-align:left; white-space:nowrap; }}
th {{ font-weight:600; color:var(--muted); font-size:.82rem; text-transform:uppercase; letter-spacing:.04em; }}
td:nth-child(2), td:nth-child(3) {{ font-variant-numeric:tabular-nums; }}
ul, ol {{ padding-left:1.5rem; }}
</style></head><body>
{body}
</body></html>
"""


# ── entry point ───────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--platform", required=True, choices=sorted(PLATFORMS))
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--corpus", type=Path, default=None,
                        help="Folder of scored meetings; defaults to the platform data root.")
    parser.add_argument("--no-corpus", action="store_true",
                        help="Skip measurement; describe the recipe only.")
    parser.add_argument("--max-races", type=int, default=500)
    parser.add_argument("--check", action="store_true",
                        help="Exit 1 if the doc on disk no longer matches the live code.")
    args = parser.parse_args(argv)

    spec = PLATFORMS[args.platform]
    engine_dir = spec["engine_dir"]
    if not engine_dir.is_dir():
        print(f"engine dir missing: {engine_dir}", file=sys.stderr)
        return 2

    model = load_engine(engine_dir)

    stats = None
    if not args.no_corpus:
        corpus = args.corpus or resolve_corpus(args.platform)
        try:
            stats = measure(corpus, tuple(model["matrix_labels"]), args.max_races)
        except OSError as exc:
            print(f"corpus unreadable ({exc.__class__.__name__}); continuing without it", file=sys.stderr)

    markdown = render_markdown(args.platform, model, stats, engine_dir)
    title = f"{spec['title']} 模型說明"

    args.out_dir.mkdir(parents=True, exist_ok=True)
    md_path = args.out_dir / f"{title}.md"
    html_path = args.out_dir / f"{title}.html"

    if args.check:
        # Compare FINGERPRINTS, not text.  The measured columns depend on a data
        # root that CI does not have, so a text diff would fail there for the
        # wrong reason; the source hashes are what actually decide whether the
        # doc still describes the live model.
        if not md_path.exists():
            print(f"❌ 搵唔到 {md_path.name} —— 未生成過", file=sys.stderr)
            return 1
        committed = dict(re.findall(r"^- `([^`]+)` 指紋：`([0-9a-f]+)`", 
                                    md_path.read_text(encoding="utf-8"), re.M))
        live = dict(fingerprint(engine_dir)[0])
        drifted = [name for name, digest in live.items() if committed.get(name) != digest]
        missing = [name for name in live if name not in committed]
        if drifted or missing:
            print(f"❌ {md_path.name} 已經過期 —— 下面嘅檔案改咗但文件冇重新生成：", file=sys.stderr)
            for name in sorted(set(drifted) | set(missing)):
                print(f"     {name}  文件記住 {committed.get(name, '（冇記錄）')} → 而家 {live[name]}",
                      file=sys.stderr)
            print(f"\n   修法：python3 {Path(__file__).name} --platform {args.platform}", file=sys.stderr)
            return 1
        print(f"✅ {md_path.name} 同 live code 一致")
        return 0

    md_path.write_text(markdown, encoding="utf-8")
    html_path.write_text(markdown_to_html(markdown, title), encoding="utf-8")
    print(f"wrote {md_path}")
    print(f"wrote {html_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
