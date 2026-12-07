#!/usr/bin/env python3
"""Field-level data contract for scored Wong Choi meetings.

WHY THIS EXISTS
---------------
Every expensive data bug this project has shipped had the same shape: a field
kept existing, the code kept running, no test failed — and the VALUES quietly
went empty, constant, or stale.  A unit test cannot see that.  It asserts on
inputs it supplies itself; it never looks at what the live scrapers produced.

    - Sportsbet form pages leaked the race being predicted (17.1% of runs)
    - Racenet generic slugs all silently returned race 1
    - Seven state calendars froze 11 days behind a permanent cache
    - `speedmaps=` was written to every call site with 0 rows of real data
    - AU results CSV ingestion stopped for a month with green tests

So this checks the OUTPUT of a real run against what the corpus historically
looked like:

    presence  - the field still exists                (catches renames/drops)
    neutral   - share of horses scored exactly 60.0   (catches "stopped filling")
    spread    - within-race standard deviation        (catches "went constant")
    range     - min/max stay plausible                (catches unit/parse flips)

`--calibrate` learns the baseline from the existing corpus, so the thresholds
are measured rather than guessed.  `--check` enforces it and exits non-zero.

Usage
-----
    python data_contract.py --platform au --calibrate          # refresh baseline
    python data_contract.py --platform au --meeting <dir>      # gate one meeting
    python data_contract.py --platform au --check              # gate recent corpus
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import re
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
BASELINE_DIR = Path(__file__).resolve().parent.parent / "resources"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from corpus_paths import logic_files as _corpus_logic_files  # noqa: E402

PLATFORMS = {
    "au": {
        "data_root_attr": "AU_RACING",
        "baseline": "au_data_contract.json",
        "engine": REPO_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine",
    },
    "hkjc": {
        "data_root_attr": "HK_RACING",
        "baseline": "hkjc_data_contract.json",
        "engine": REPO_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine",
        # HKJC 有三個入分 leaf 唔喺 `feature_scores`，而喺 `derived_feature_scores`：
        # race_shape（27.4% 權重）、賽績線（8%）、晨操。2026-10-10 之前呢個閘門
        # 完全睇唔到佢哋 —— 死咗一樣綠燈發佈，同 AU 08-22 `pace_figure` 同一個形狀。
        # 只收入分嘅 key；`margin_trend_score`／`same_distance_signal_score` 係展示用。
        # 晨操 2026-10-29 退出排名（EXP-20261029-02，恆定 60）—— 留喺度會被當死欄位攔發佈。
        "extra_score_blocks": {
            "derived_feature_scores": (
                "race_shape_context_score",
                "formline_strength_score",
            ),
        },
    },
}

# Files whose contents decide what a feature score means.  A baseline learned
# under a different engine describes a model that no longer exists — the AU
# `weight_score` neutralisation (2026-07-24) alone moved that field from 0%
# neutral to 93% neutral, which reads exactly like a broken scraper if you
# compare across the change.  So the baseline carries the engine fingerprint and
# refuses to be trusted silently once the engine moves.
ENGINE_FILES = ("scoring.py", "matrix_mapper.py", "engine_core.py")


def engine_fingerprint(platform: str) -> str:
    digest = hashlib.sha256()
    engine_dir = PLATFORMS[platform]["engine"]
    # AU 引擎已經拆成一個維度一個模組（stability／track_going／jockey_trainer／data_prep…），
    # 寫死三個檔名會令改呢啲模組時指紋唔郁（2026-11-04 發現）—— AU 一律包晒成個 package。
    names = (tuple(sorted(p.name for p in engine_dir.glob("*.py"))) if platform == "au"
             else ENGINE_FILES)
    for name in names:
        path = engine_dir / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]

# How far a live run may drift from the calibrated corpus before it is a defect.
# Deliberately loose: this gate exists to catch a field going DEAD, not to police
# normal meeting-to-meeting variation.  A tight gate that cries every Saturday
# gets switched off, and then it protects nothing.
NEUTRAL_SLACK = 0.25        # +25 percentage points of "no evidence" horses
SPREAD_FLOOR_RATIO = 0.40   # a field may lose 60% of its spread before we call it
RANGE_SLACK = 15.0          # points outside the historical min/max

# ── Severity tiers ────────────────────────────────────────────────────────
# A single meeting is NOT a corpus. Small country cards legitimately have thin
# trial / sectional / weight evidence — measured 2026-08-22, a 5-race Gympie
# card runs `trial_score` at 72.7% neutral against a 36.6% pooled baseline.
# Gating publication on that would block every country meeting, and a gate that
# blocks normal days gets switched off.
#
# What must block is a field going DEAD: essentially every runner neutral on a
# field the baseline says is almost always populated. That is what happened on
# 2026-08-22 — `pace_figure_score` 100% neutral / SD 0.00 against a 2.5%
# baseline, because a swallowed ImportError killed the L600 benchmark lookup.
# 12.2% of the ranking weight was gone and nothing else noticed: extraction
# reported success, nine test suites were green, the logs were clean.
DEAD_NEUTRAL_RATE = 0.99    # ~every runner has no evidence
DEAD_BASELINE_MAX = 0.20    # ...on a field that is normally populated
DEAD_SPREAD = 0.01          # within-race spread indistinguishable from constant

# Retained in reports/debug payloads but deliberately excluded from ranking.
# An all-neutral value can be the intended result, so these still warn but must
# not block publication.  Keep the list explicit and covered by signal-map
# tests so a live ranking field can never be downgraded accidentally.
# Capped completeness scores: constant at the cap = full data, not dead.
CEILING_FIELDS = {"confidence_score"}

ADVISORY_DEAD_FIELDS = {
    "au": {"weight_score"},
    "hkjc": set(),
}


@dataclass
class Violation:
    field_name: str
    check: str
    detail: str
    severity: str = "error"


@dataclass
class Observation:
    """What one field looked like across a set of scored races."""
    present_races: int = 0
    horses: int = 0
    neutral: int = 0
    spreads: list = field(default_factory=list)
    lo: float | None = None
    hi: float | None = None

    def summarise(self) -> dict:
        return {
            "horses": self.horses,
            "neutral_rate": round(self.neutral / self.horses, 4) if self.horses else None,
            "mean_within_race_spread": round(statistics.fmean(self.spreads), 4) if self.spreads else 0.0,
            "min": self.lo,
            "max": self.hi,
        }


def resolve_root(platform: str) -> Path | None:
    sys.path.insert(0, str(REPO_ROOT))
    try:
        import wongchoi_paths
    except Exception:
        return None
    return getattr(wongchoi_paths, PLATFORMS[platform]["data_root_attr"], None)


MEETING_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def logic_files(root: Path, limit: int | None = None, since: str | None = None) -> list[str]:
    # Must include `<root>/Archive/` — the daily schedule moves finished
    # meetings there, and 49.1% of scored races (including almost every clean
    # point-in-time one) live in it.  See corpus_paths for the measurement.
    paths = _corpus_logic_files(root)
    if since:
        kept = []
        for path in paths:
            match = MEETING_DATE.search(Path(path).parent.name)
            if match and match.group(1) >= since:
                kept.append(path)
        paths = kept
    return paths[:limit] if limit else paths


# Leaf 中性 = 60（「冇證據」）。Overlay 中性 = 0（「冇調整」）。
# 用錯中性點會令 overlay 嘅 neutral_rate 完全冇意義。
OVERLAY_NEUTRAL = {"wet_form_feature": 0.0, "proven_class_feature": 0.0}


def neutral_point(field: str) -> float:
    return OVERLAY_NEUTRAL.get(field, 60.0)


def _scored_row(python_auto: dict, platform: str | None) -> dict:
    row = dict(python_auto.get("feature_scores") or {})
    if not row:
        return row
    extra = (PLATFORMS.get(platform) or {}).get("extra_score_blocks") or {}
    for block, keys in extra.items():
        values = python_auto.get(block) or {}
        for key in keys:
            if key in values:
                row[key] = values[key]
    return row


# 只喺大場次先有分嘅 AU 欄位（門檻嚟自引擎 `draw.MIN_FIELD`，唔另抄一個數）。
BIG_FIELD_ONLY_FIELDS = frozenset({"pace_map_score"})


def _au_draw_min_field() -> int:
    scripts = Path(__file__).resolve().parents[2] / "au_racing" / "au_wong_choi_auto" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from au_racing_engine.draw import MIN_FIELD  # noqa: PLC0415
    return int(MIN_FIELD)


def observe(paths, platform: str | None = None,
            context: dict | None = None) -> tuple[dict, int, int, list]:
    """Collect per-field statistics from scored races.

    `context`（可選）會收到 `wet_races` —— 有幾多場適用 wet overlay。
    """
    fields: dict[str, Observation] = {}
    if context is not None:
        context.setdefault("wet_races", 0)
        context.setdefault("big_field_races", 0)
    big_field_min = _au_draw_min_field() if platform == "au" else None
    races = 0
    unreadable = []
    horses_total = 0

    for path in paths:
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception as exc:
            unreadable.append((path, f"{type(exc).__name__}: {exc}"))
            continue
        horses = list((data.get("horses") or {}).values())
        rows = [_scored_row(h.get("python_auto") or {}, platform) for h in horses]
        rows = [r for r in rows if r]
        # ── Overlay（2026-08-31）───────────────────────────────────────────
        # `wet_form_feature` / `proven_class_feature` 直接加落綜合戰力分，但
        # 佢哋係 `python_auto` 嘅 sibling 而唔係 `feature_scores` 嘅 key，
        # 所以呢個閘門由來睇唔到佢哋。後果：濕地 overlay 嘅 prior 校錯咗
        # （0.5 vs 實測 0.3758），中位數 −1.49 咁多個月，而九個 suite 全綠、
        # 發佈閘全綠 —— 冇任何閘門睇到。見 EXP-20260831-08。
        #
        # ⚠️ Overlay 嘅中性點係 **0.0** 唔係 60，而且有**適用性條件**：
        # 乾地嗰日 `wet_form_feature` 全場 0.0 係**正確行為**，唔係死欄位。
        # 所以只喺適用嘅場次觀察。
        going = ""
        for h in horses:
            g = ((h.get("python_auto") or {}).get("race_context") or {}).get("going")
            if g:
                going = str(g)
                break
        wet_applicable = ("soft" in going.lower() or "heavy" in going.lower())
        if context is not None and wet_applicable and len(rows) >= 3:
            context["wet_races"] += 1
        # AU 檔位分（`pace_map_score`，EXP-20261102-08）只喺 ≥ draw.MIN_FIELD 匹先計分；細場全場中性係設計，唔係死欄位。
        if context is not None and big_field_min is not None and len(rows) >= big_field_min:
            context["big_field_races"] += 1
        if rows:
            for row, h in zip(rows, [h for h in horses
                                     if _scored_row(h.get("python_auto") or {}, platform)]):
                pa = h.get("python_auto") or {}
                if wet_applicable and "wet_form_feature" in pa:
                    row["wet_form_feature"] = pa["wet_form_feature"]
                # proven_class_feature 2026-11-13 退出綜合分（EXP-20261113-22），永遠 0 係正確行為，唔觀察，
                # 否則會被當死欄位攔住發佈。`WC_AU_PROVEN_CLASS_LIVE=1` 回退嘅話要加返呢兩行。
        if len(rows) < 3:
            continue
        races += 1
        horses_total += len(rows)
        keys = set().union(*(set(r) for r in rows))
        for key in keys:
            obs = fields.setdefault(key, Observation())
            obs.present_races += 1
            values = []
            for row in rows:
                try:
                    value = float(row[key])
                except (KeyError, TypeError, ValueError):
                    continue
                values.append(value)
                obs.horses += 1
                if abs(value - neutral_point(key)) < 1e-9:
                    obs.neutral += 1
            if len(values) > 1:
                obs.spreads.append(statistics.pstdev(values))
            if values:
                lo, hi = min(values), max(values)
                obs.lo = lo if obs.lo is None else min(obs.lo, lo)
                obs.hi = hi if obs.hi is None else max(obs.hi, hi)
    return fields, races, horses_total, unreadable


def calibrate(platform: str, paths, out_path: Path) -> dict:
    fields, races, horses, unreadable = observe(paths, platform)
    meetings = sorted({Path(p).parent.name for p in paths})
    baseline = {
        "platform": platform,
        "engine_fingerprint": engine_fingerprint(platform),
        "calibrated_from": {
            "races": races,
            "horses": horses,
            "files": len(paths),
            "first_meeting": meetings[0] if meetings else None,
            "last_meeting": meetings[-1] if meetings else None,
        },
        "fields": {name: obs.summarise() for name, obs in sorted(fields.items())},
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(baseline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if unreadable:
        print(f"⚠️  {len(unreadable)} unreadable file(s); first: {unreadable[0][1]}", file=sys.stderr)
    return baseline


def check(baseline: dict, paths, platform: str) -> tuple[list, dict]:
    context: dict = {}
    fields, races, horses, unreadable = observe(paths, platform, context)
    violations: list[Violation] = []

    recorded = baseline.get("engine_fingerprint")
    current = engine_fingerprint(platform)
    if recorded and recorded != current:
        violations.append(Violation(
            "(baseline)", "stale-baseline",
            f"基準係喺引擎 {recorded} 之下建立，而家引擎係 {current} —— "
            "下面嘅比較唔可信，請重新 --calibrate",
            "warning",
        ))

    if not races:
        violations.append(Violation("(meeting)", "empty", "冇一場可以讀到嘅已評分賽事"))
        return violations, {"races": 0, "horses": 0}

    for path, err in unreadable:
        violations.append(Violation(Path(path).name, "unreadable", err))

    for name, expected in baseline.get("fields", {}).items():
        obs = fields.get(name)
        if obs is None or not obs.horses:
            # wet overlay 只喺軟／重地場次觀察；全乾地樣本冇呢個欄位係正確行為，
            # 唔係「消失」。以前每個乾地場次都出一次 ❌（production log 238 次）。
            if name == "wet_form_feature" and not context.get("wet_races"):
                continue
            violations.append(Violation(name, "presence", "欄位完全消失（改名？抽取失敗？）"))
            continue
        # 成個場次冇一場夠大場次門檻（例：2026-11-27 Cairns 7 場全部 4–7 匹）→ 檔位分全部中性係正確行為。
        if (platform == "au" and name in BIG_FIELD_ONLY_FIELDS and not context.get("big_field_races")):
            violations.append(Violation(
                name, "small-fields",
                f"成個場次冇一場 ≥{_au_draw_min_field()} 匹 —— 檔位分設計上唔計分（EXP-20261102-08），唔當死欄位",
                "warning",
            ))
            continue
        actual = obs.summarise()
        dead_severity = "warning" if name in ADVISORY_DEAD_FIELDS[platform] else "error"
        dead_suffix = (" —— 呢個係已退出排名嘅展示欄位，只提示、唔攔發佈"
                       if dead_severity == "warning" else "")

        want_neutral = expected.get("neutral_rate")
        got_neutral = actual["neutral_rate"]
        if want_neutral is not None and got_neutral is not None:
            if got_neutral >= DEAD_NEUTRAL_RATE and want_neutral <= DEAD_BASELINE_MAX:
                violations.append(Violation(
                    name, "dead-field",
                    f"整個場次 {got_neutral:.1%} 冇證據，而基準只有 {want_neutral:.1%}"
                    f" —— 呢個欄位死咗，唔係稀疏{dead_suffix}",
                    dead_severity,
                ))
            elif got_neutral > want_neutral + NEUTRAL_SLACK:
                violations.append(Violation(
                    name, "neutral",
                    f"「冇證據」比例 {got_neutral:.1%}，基準 {want_neutral:.1%}"
                    f"（超出容忍 {NEUTRAL_SLACK:.0%}）—— 細場次資料稀疏屬正常",
                    "warning",
                ))

        want_spread = expected.get("mean_within_race_spread") or 0.0
        got_spread = actual["mean_within_race_spread"]
        # A sparse feature can legitimately be neutral for an entire country
        # card (Armidale 2026-10-24: no runner met the trial bonus threshold).
        # Do not let the spread test contradict the neutral-rate test above.
        # Constant non-neutral scores and normally populated fields still block.
        sparse_neutral = (want_neutral is not None
                          and want_neutral > DEAD_BASELINE_MAX
                          and got_neutral == 1.0)
        # A capped completeness score (HKJC confidence_score = 48+6×5+5 = 83)
        # is legitimately constant when every runner has full data and no
        # debutant (2026-12-09 HappyValley: 108/108 at 83.0). Only the
        # ceiling case is exempt; constant values anywhere else still block.
        at_ceiling = (name in CEILING_FIELDS
                      and expected.get("max") is not None
                      and actual["min"] is not None
                      and actual["min"] == actual["max"] == expected["max"])
        if want_spread > 1.0 and got_spread <= DEAD_SPREAD and at_ceiling:
            violations.append(Violation(
                name, "spread",
                f"全場同分而且係上限 {expected['max']:g}（資料齊全、冇初出）—— 只提示",
                "warning",
            ))
        elif want_spread > 1.0 and got_spread <= DEAD_SPREAD and sparse_neutral:
            violations.append(Violation(
                name, "spread",
                f"全場中性，基準亦有 {want_neutral:.1%} 中性 —— 稀疏證據，只提示",
                "warning",
            ))
        elif want_spread > 1.0 and got_spread <= DEAD_SPREAD:
            violations.append(Violation(
                name, "dead-field",
                f"場內分數散開度 {got_spread:.2f}（基準 {want_spread:.2f}）"
                f" —— 逐匹馬完全同分，個欄位死咗{dead_suffix}",
                dead_severity,
            ))
        elif want_spread > 1.0 and got_spread < want_spread * SPREAD_FLOOR_RATIO:
            violations.append(Violation(
                name, "spread",
                f"場內分數散開度 {got_spread:.2f}，基準 {want_spread:.2f} —— 偏平，細場次屬正常",
                "warning",
            ))

        for bound, actual_value, expected_value, comparator in (
            ("min", actual["min"], expected.get("min"), "below"),
            ("max", actual["max"], expected.get("max"), "above"),
        ):
            if actual_value is None or expected_value is None:
                continue
            if comparator == "below" and actual_value < expected_value - RANGE_SLACK:
                violations.append(Violation(
                    name, "range", f"最低 {actual_value:.1f} 遠低於歷史 {expected_value:.1f}", "warning"))
            if comparator == "above" and actual_value > expected_value + RANGE_SLACK:
                violations.append(Violation(
                    name, "range", f"最高 {actual_value:.1f} 遠高於歷史 {expected_value:.1f}", "warning"))

    new_fields = set(fields) - set(baseline.get("fields", {}))
    for name in sorted(new_fields):
        violations.append(Violation(name, "new-field", "新欄位，基準未涵蓋 —— 記得重新 --calibrate", "warning"))

    return violations, {"races": races, "horses": horses}


def report(violations, summary, label: str, gate: bool = False) -> int:
    errors = [v for v in violations if v.severity == "error"]
    warnings = [v for v in violations if v.severity == "warning"]
    print(f"\n數據合約檢查 — {label}")
    print(f"樣本：{summary['races']} 場 / {summary['horses']} 匹馬")
    if not violations:
        print("✅ 全部欄位符合基準\n")
        return 0
    for group, title in ((errors, "❌ 唔合格"), (warnings, "⚠️  留意")):
        if not group:
            continue
        print(f"\n{title}")
        for v in group:
            print(f"  [{v.check}] {v.field_name}: {v.detail}")
    print()
    if gate:
        # Only a dead field blocks. Everything else is information.
        return 1 if any(v.check == "dead-field" for v in errors) else 0
    return 1 if errors else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--platform", required=True, choices=sorted(PLATFORMS))
    parser.add_argument("--meeting", type=Path, help="Check one meeting folder.")
    parser.add_argument("--calibrate", action="store_true", help="Rewrite the baseline from the corpus.")
    parser.add_argument("--check", action="store_true", help="Check the most recent corpus races.")
    parser.add_argument("--limit", type=int, default=150, help="How many recent races to use.")
    parser.add_argument("--since", help="Only meetings on/after this date (YYYY-MM-DD).")
    parser.add_argument("--gate", action="store_true",
                        help="發佈閘模式：只有『死欄位』會令 exit 1，稀疏只印警告。"
                             "適合逐場次喺 pipeline 入面跑。")
    args = parser.parse_args(argv)

    baseline_path = BASELINE_DIR / PLATFORMS[args.platform]["baseline"]

    # A check must compare against races the baseline actually describes.  The
    # corpus spans several model generations — mixing them in reads as a data
    # regression when the model simply changed (AU weight_score went from 0% to
    # 93% neutral by design on 2026-07-24).  So unless the caller says otherwise,
    # the check window starts where the calibration window started.
    since = args.since
    if since is None and not args.calibrate and baseline_path.exists():
        try:
            recorded = json.loads(baseline_path.read_text(encoding="utf-8"))
            first = (recorded.get("calibrated_from") or {}).get("first_meeting")
            match = MEETING_DATE.search(first or "")
            if match:
                since = match.group(1)
        except Exception:
            since = None

    if args.meeting:
        paths = sorted(glob.glob(str(args.meeting / "Race_*_Logic.json")))
        label = args.meeting.name
        if args.platform == "au":
            # 只警告唔攔：同日賽後抽 = 頁面累積統計已計埋賽果（EXP-20261015-04）。
            from corpus_exclusions import STATUS_POST_RACE, detect_post_race_extraction
            hit = detect_post_race_extraction(args.meeting)
            if hit["status"] == STATUS_POST_RACE:
                print(f"⚠️  {label} 係賽後抽（丟棄 {hit['dropped']} 行當日往績）："
                      "頁面累積統計已計埋賽果；唔好當賽前預測，回測要加入 "
                      "au_corpus_exclusions.json 或者用 PIT 模式重抽")
    else:
        root = resolve_root(args.platform)
        if root is None:
            print("搵唔到資料根目錄（wongchoi_paths）", file=sys.stderr)
            return 2
        paths = logic_files(root, args.limit, since)
        label = f"{args.platform.upper()} 最近 {len(paths)} 場"
        if since:
            label += f"（{since} 之後，同基準同一個窗口）"

    if not paths:
        print(f"冇搵到已評分賽事：{label}", file=sys.stderr)
        return 2

    if args.calibrate:
        baseline = calibrate(args.platform, paths, baseline_path)
        print(f"已由 {baseline['calibrated_from']['races']} 場 / "
              f"{baseline['calibrated_from']['horses']} 匹馬建立基準")
        print(f"引擎指紋 {baseline['engine_fingerprint']}　"
              f"場次 {baseline['calibrated_from']['first_meeting']} → "
              f"{baseline['calibrated_from']['last_meeting']}")
        print(f"寫入 {baseline_path}")
        return 0

    if not baseline_path.exists():
        print(f"未有基準檔：{baseline_path}\n先跑一次 --calibrate", file=sys.stderr)
        return 2
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    violations, summary = check(baseline, paths, args.platform)
    return report(violations, summary, label, gate=args.gate)


if __name__ == "__main__":
    raise SystemExit(main())
