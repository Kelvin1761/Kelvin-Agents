#!/usr/bin/env python3
"""Golden-file regression test for the scoring layer.

WHY THIS EXISTS
---------------
Weights, formulas and display gains are entangled: `MATRIX_WEIGHTS`,
`MATRIX_FORMULAS` and `MATRIX_DISPLAY_GAINS` all multiply into the same ranking,
so a change meant for one dimension routinely moves three.  Reading the diff
does not tell you that — only re-scoring real horses does.

This freezes a sample of REAL horses (their feature scores, straight out of
scored races) together with the dimension scores and ability score the current
code gives them.  Change anything in the scoring path and the test prints
exactly which horses moved, on which dimension, by how much.

It is deliberately confined to the pure, deterministic part of the engine —
features in, ability out.  No scrapers, no data root, no network, so it runs in
under a second and never flakes.

⚠️ WHAT THIS DOES **NOT** COVER — read before treating a green run as proof.
The fixtures are frozen feature vectors lifted out of already-scored Logic
files.  Everything UPSTREAM of `feature_scores` is invisible here:

  * Formguide / Racecard parsing (`_parse_formguide_pf_metrics`, PF tokens,
    margin, in-running positions)
  * anything that changes what a leaf CONSUMES rather than how it combines
  * **the overlays.** `ability` here is `60 + (core-60)/MATRIX_ABILITY_SCALE`
    — the pure matrix score. The real engine's 綜合戰力分 is
    `pure_7d + wet_form_feature + proven_class_feature`. Both overlays are
    OUTSIDE this file. 2026-08-31: `WET_FORM_PRIOR` was corrected 0.5 → 0.3758
    (the measured pooled wet place rate); 43.7% of runners' overlay moved and
    this file still said "120 匹馬全部一致".
    Coverage lives in `au_wong_choi_auto/tests/test_confidence_radar.py`
    (`WetOverlayGoingSpecificTests`).

2026-08-31 worked example: `pace_figure_score` was changed to individualise a
race-level L600 with the runner's own beaten margin.  Live scoring moved on
half the field, and this file still reported "120 匹馬全部一致" — because the
frozen Logic fixtures carry no `margin`, so the new code path never ran.
Coverage for that layer lives in
`au_wong_choi_auto/tests/test_pace_figure_individualised.py`.

2026-12-24（變異測試 K14④）：將 HKJC `scoring.py` 細項加減分改 10%，37 個有 20 個冇任何測試發覺，
因為樣本由已計好嘅細項分開始。所以另外凍結引擎 package 入面**所有函數以外嘅賦值同語句**
（`scoring_constants.json`）：邊個常數變咗就紅燈兼印出名。函數入面寫死嘅數字仍然唔喺保護範圍。

Rule of thumb: green here means "the combination maths did not move".  It does
NOT mean "scoring did not move".

Usage
-----
    python golden_scoring.py --platform au --record    # after an INTENDED change
    python golden_scoring.py --platform au             # verify
    python golden_scoring.py --platform au --record-constants   # 淨係常數改咗（唔重抽樣本馬）

One platform per process: AU and HKJC both ship a top-level `scoring` module.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib
import json
import random
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]

PLATFORMS = {
    "au": {
        "engine": REPO_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine",
        "golden": REPO_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/tests/golden/scoring_golden.json",
        "data_root_attr": "AU_RACING",
    },
    "hkjc": {
        "engine": REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine",
        "golden": REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/tests/golden/scoring_golden.json",
        "data_root_attr": "HK_RACING",
    },
}

SAMPLE_SIZE = 120
SAMPLE_SEED = 20260821          # fixed so re-recording keeps the same horses
TOLERANCE = 0.005               # scores are rounded to 2dp; anything larger is real


def load(platform: str):
    """Import the platform's engine PACKAGE (never its loose modules).

    AU and HKJC used to both expose a top-level `scoring`; importing by bare
    name silently gave whichever landed on sys.path first.  Going through the
    uniquely-named package makes that impossible.
    """
    engine = PLATFORMS[platform]["engine"]
    sys.path.insert(0, str(engine.parent))
    package = engine.name
    scoring = importlib.import_module(f"{package}.scoring")
    matrix_mapper = importlib.import_module(f"{package}.matrix_mapper")
    return scoring, matrix_mapper


class _Skeleton(ast.NodeTransformer):
    """去走函數內容同說明字串；函數以外嘅 code、預設參數同裝飾器照留。"""

    def visit_FunctionDef(self, node):
        node.body = []
        return node

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Expr(self, node):
        return ast.Pass() if isinstance(node.value, ast.Constant) else self.generic_visit(node)


def _tree(node) -> str:
    """語法樹轉文字。唔用 ast.unparse／ast.dump：3.9 同 3.12 出嘅字唔同。"""
    if isinstance(node, ast.AST):
        fields = ((k, v) for k, v in ast.iter_fields(node) if k not in ("ctx", "kind", "type_comment", "type_params"))
        return type(node).__name__ + "(" + ",".join(f"{k}={_tree(v)}" for k, v in fields) + ")"
    if isinstance(node, list):
        return "[" + ",".join(map(_tree, node)) + "]"
    return repr(node)


def _flatten(node, path: str, out: dict) -> None:
    """dict 逐個 key 拆開，咁先印得出係邊個數變咗；其餘照原樣記。"""
    if isinstance(node, ast.Dict) and node.keys:
        for key, value in zip(node.keys, node.values):
            _flatten(value, f"{path}[{ast.unparse(key) if key is not None else '**'}]", out)
        return
    out[path] = ast.unparse(node)


def engine_constants(engine: Path) -> dict[str, str]:
    """引擎 package 每個 module 函數以外嘅 code（讀 source，唔使 import、唔讀資料）。

    每個檔一個骨架指紋：任何改動（數字、標籤、次序、if／del）都會變。
    另外逐個列出賦值，淨係為咗印得出邊個變咗。
    """
    out: dict[str, str] = {}
    for path in sorted(engine.rglob("*.py")):
        module = path.relative_to(engine).as_posix()
        tree = _Skeleton().visit(ast.parse(path.read_text(encoding="utf-8")))
        out[f"{module}:<骨架>"] = hashlib.sha256(_tree(tree).encode("utf-8")).hexdigest()[:16]
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if not any(isinstance(x, ast.comprehension) for x in ast.walk(node)):    # 3.9／3.12 寫法唔同，靠骨架
                        _flatten(node.value, f"{module}:{ast.unparse(target)}", out)
    return out


def constants_path(platform: str) -> Path:
    return PLATFORMS[platform]["golden"].with_name("scoring_constants.json")


def record_constants(platform: str) -> int:
    values = engine_constants(PLATFORMS[platform]["engine"])
    path = constants_path(platform)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(values, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"記錄咗 {len(values)} 個評分常數 → {path}")
    return 0


def verify_constants(platform: str) -> list[str]:
    path = constants_path(platform)
    if not path.exists():
        return [f"未有常數基準：{path}（先跑 --record-constants）"]
    want = json.loads(path.read_text(encoding="utf-8"))
    got = engine_constants(PLATFORMS[platform]["engine"])
    diff = {k: f"  • {k}：{want.get(k, '（冇）')} → {got.get(k, '（剷走咗）')}"
            for k in sorted(set(want) | set(got)) if want.get(k) != got.get(k)}
    # 只由骨架判變咗未；逐項文字係俾人睇，3.9 同 3.12 嘅 ast.unparse 出字可以唔同（例如 lambda）。
    # 所以淨係列骨架有變嗰啲檔案。
    moved = {k.split(":", 1)[0] for k in diff if k.endswith(":<骨架>")}
    diff = [text for k, text in diff.items() if k.split(":", 1)[0] in moved]
    if not diff:
        return []
    more = [f"  …仲有 {len(diff) - 40} 個冇列出"] if len(diff) > 40 else []
    return [f"{len(diff)} 個評分常數變咗：", *diff[:40], *more, "", "如果係你想要嘅（入分改動要過 model-regression-gate），跑：",
            f"  python3 .agents/skills/shared_racing/scripts/golden_scoring.py --platform {platform} --record-constants"]


def score_one(scoring, matrix_mapper, features: dict) -> dict:
    matrix = matrix_mapper.map_features_to_matrix_scores(features)
    weights = scoring.MATRIX_WEIGHTS
    core = sum(float(matrix.get(k, 60.0)) * w for k, w in weights.items())
    # AU 2026-08-26 起 ability 軸多咗一個 `MATRIX_ABILITY_SCALE` 除法（抵銷
    # pace_perf gain 修正之後嘅權重歸一，見 au_racing_engine/scoring.py）。
    # HKJC 冇呢個常數，所以 getattr 預設 1.0 —— 兩個平台行同一段 code。
    # ⚠️ ability 呢條式喺 repo 入面有幾份複本（engine_core、au_eval、
    # au_matrix_refit、呢度）。改其中一份就要四份一齊改，否則 golden 同 A/B
    # 會靜靜同真引擎分岔。
    ability = 60.0 + (core - 60.0) / float(getattr(scoring, "MATRIX_ABILITY_SCALE", 1.0))
    if hasattr(scoring, "compose_matrix_score"):
        ability = scoring.compose_matrix_score(matrix)
    # HKJC 2026-09-04 起 `ability_score` 同每個維度分都係顯示尺
    # （`to_display_scale` / `to_dimension_display`）。金樣本一定要一齊行埋呢兩步，
    # 唔然改 `DISPLAY_SCALE` 或者 `MATRIX_DISPLAY_*` 會令每份報告嘅數字同評級全部
    # 變，而 golden 仍然報「全部一致」。原始值另外記做 `ability_raw` / `matrix`，
    # 所以維度層同顯示層邊層變咗，diff 分得出。
    ability_raw = ability
    if hasattr(scoring, "to_display_scale"):
        ability = scoring.to_display_scale(ability_raw)
    matrix_display = {}
    if hasattr(scoring, "to_dimension_display"):
        matrix_display = {k: round(float(scoring.to_dimension_display(k, v)), 4)
                          for k, v in sorted(matrix.items())}
    return {
        "matrix": {k: round(float(v), 4) for k, v in sorted(matrix.items())},
        "matrix_display": matrix_display,
        "ability_raw": round(ability_raw, 4),
        "ability": round(ability, 4),
        "grade": scoring.compute_grade(ability),
    }


def collect_samples(platform: str) -> list[dict]:
    """Pull real feature vectors out of the scored corpus."""
    sys.path.insert(0, str(REPO_ROOT))
    import wongchoi_paths
    root = getattr(wongchoi_paths, PLATFORMS[platform]["data_root_attr"])
    # Include archived meetings — see corpus_paths for why one level is not enough.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from corpus_paths import logic_files as corpus_logic_files
    paths = corpus_logic_files(root)

    rows = []
    for path in paths:
        if len(rows) >= SAMPLE_SIZE * 8:
            break
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception:
            continue
        meeting = Path(path).parent.name
        race = Path(path).stem
        for number, horse in (data.get("horses") or {}).items():
            auto = horse.get("python_auto", {})
            # HKJC 有一半維度食 derived leaf（race_shape、form_line…），唔加就會靜靜
            # 用 60 頂上，量緊一個唔存在嘅模型。AU 冇呢個 block。
            features = {**(auto.get("feature_scores") or {}), **(auto.get("derived_feature_scores") or {})}
            if not features:
                continue
            rows.append({
                "id": f"{meeting}/{race}/#{number}",
                "features": {k: round(float(v), 4) for k, v in sorted(features.items())
                             if isinstance(v, (int, float))},
            })
    random.Random(SAMPLE_SEED).shuffle(rows)
    return rows[:SAMPLE_SIZE]


def record(platform: str) -> int:
    scoring, matrix_mapper = load(platform)
    samples = collect_samples(platform)
    if len(samples) < 20:
        print(f"只搵到 {len(samples)} 匹馬，唔夠做基準", file=sys.stderr)
        return 2
    cases = [{**row, "expected": score_one(scoring, matrix_mapper, row["features"])} for row in samples]
    golden = {
        "platform": platform,
        "note": "由真實已評分賽事抽樣。改動評分邏輯之後，先確認下面嘅變化係你想要嘅，"
                "再跑 --record 更新呢個檔。",
        "sample_size": len(cases),
        "cases": cases,
    }
    path = PLATFORMS[platform]["golden"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(golden, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"記錄咗 {len(cases)} 匹馬 → {path}")
    return 0


def verify(platform: str, quiet: bool = False) -> tuple[int, list[str]]:
    path = PLATFORMS[platform]["golden"]
    if not path.exists():
        return 1, [f"未有基準檔：{path}（先跑 --record）"]
    golden = json.loads(path.read_text(encoding="utf-8"))
    scoring, matrix_mapper = load(platform)

    problems = []
    moved_horses = 0
    per_dimension = {}
    for case in golden["cases"]:
        actual = score_one(scoring, matrix_mapper, case["features"])
        expected = case["expected"]
        deltas = []
        for key, want in expected["matrix"].items():
            got = actual["matrix"].get(key)
            if got is None:
                deltas.append(f"{key}: 維度消失")
                per_dimension[key] = per_dimension.get(key, 0) + 1
            elif abs(got - want) > TOLERANCE:
                deltas.append(f"{key} {want:.2f}→{got:.2f} ({got - want:+.2f})")
                per_dimension[key] = per_dimension.get(key, 0) + 1
        for key in set(actual["matrix"]) - set(expected["matrix"]):
            deltas.append(f"{key}: 新維度")
            per_dimension[key] = per_dimension.get(key, 0) + 1
        # 原始尺、維度顯示尺同綜合顯示尺分開報 —— 唔然「維度層變咗」同
        # 「顯示尺變咗」讀落一樣，而兩者要嘅覆核完全唔同。
        want_raw = expected.get("ability_raw", expected["ability"])
        if abs(actual["ability_raw"] - want_raw) > TOLERANCE:
            deltas.append(f"維度加權和 {want_raw:.2f}→{actual['ability_raw']:.2f} "
                          f"({actual['ability_raw'] - want_raw:+.2f})")
        for key, want in (expected.get("matrix_display") or {}).items():
            got = (actual.get("matrix_display") or {}).get(key)
            if got is not None and abs(got - want) > TOLERANCE:
                deltas.append(f"{key}（顯示尺） {want:.2f}→{got:.2f} ({got - want:+.2f})")
                per_dimension[key] = per_dimension.get(key, 0) + 1
        if abs(actual["ability"] - expected["ability"]) > TOLERANCE:
            deltas.append(f"綜合戰力分（顯示尺） {expected['ability']:.2f}→{actual['ability']:.2f} "
                          f"({actual['ability'] - expected['ability']:+.2f})")
        if actual["grade"] != expected["grade"]:
            deltas.append(f"Grade {expected['grade']}→{actual['grade']}")
        if deltas:
            moved_horses += 1
            if len(problems) < 12:
                problems.append(f"{case['id']}\n      " + "\n      ".join(deltas))

    if not moved_horses:
        if not quiet:
            print(f"✅ {platform.upper()} 評分golden：{len(golden['cases'])} 匹馬全部一致")
        return 0, []

    summary = [
        f"{moved_horses}/{len(golden['cases'])} 匹馬嘅分數變咗。",
        "受影響維度：" + "、".join(f"{k}×{v}" for k, v in sorted(per_dimension.items(), key=lambda x: -x[1])),
        "",
    ]
    summary.extend(f"  • {p}" for p in problems)
    if moved_horses > 12:
        summary.append(f"  …仲有 {moved_horses - 12} 匹馬冇列出")
    summary += [
        "",
        "如果呢個變化係你想要嘅，跑：",
        f"  python3 .agents/skills/shared_racing/scripts/golden_scoring.py --platform {platform} --record",
    ]
    return 1, summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--platform", required=True, choices=sorted(PLATFORMS))
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--record-constants", action="store_true")
    args = parser.parse_args(argv)

    if args.record:
        return record(args.platform) or record_constants(args.platform)
    if args.record_constants:
        return record_constants(args.platform)
    status, messages = verify(args.platform)
    constants = verify_constants(args.platform)
    if constants:
        status, messages = 1, messages + constants     # 冇基準都係紅燈，唔准當 SKIP
    else:
        print(f"✅ {args.platform.upper()} 評分常數：冇變")
    if messages:
        print(f"\n❌ {args.platform.upper()} 評分 golden 唔一致\n")
        print("\n".join(messages))
        print()
    return status


if __name__ == "__main__":
    raise SystemExit(main())
