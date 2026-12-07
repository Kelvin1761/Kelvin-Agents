#!/usr/bin/env python3
"""Cross-platform meeting alignment and data-coverage gate.

The scanner deliberately reads only pre-race artifacts.  Result files are not
inputs, preventing the daily validation layer from becoming a leakage path.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# scripts -> shared_racing -> skills -> .agents -> repository root
PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from wongchoi_paths import is_materialized_file

# ⚠️ 呢個 set 一定要用 Logic 檔**真正**嘅 key 名。2026-08-21 之前 AU 呢行寫住
# {"speed","form","class","pace","weight","draw"} —— 六個名一個都唔存在（真名係
# `form_score` / `pace_map_score` 等），所以 MISSING_FEATURES 對**每匹馬**都會觸發，
# `deploy_allowed` 永遠 False。冇人發現，因為只有 hkjc_orchestrator 會叫呢個掃描；
# AU 主流程從來冇接 —— 而接落去就會 block 100% AU deploy。
#
# AU 用 `ABILITY_FEATURE_KEYS`（真正入 ability 嘅十個）。唔用全部 18 個：另外 8 個
# 係顯示／中間量，其中一個缺失唔代表評分壞咗，會製造噪音。
def _engine_scripts_dir(platform_dir: str, auto_dir: str) -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / platform_dir / auto_dir / "scripts"
        if candidate.is_dir():
            return candidate
    raise RuntimeError(f"cannot locate {platform_dir}/{auto_dir}/scripts")


def _hkjc_feature_keys() -> set[str]:
    """Every HKJC scoring leaf, taken from the engine.

    HKJC has no display-only split: all of `FEATURE_KEYS` scores, so the gate
    watches all of them. Derived rather than copied for the same reason as the
    AU set below -- a hand-written duplicate has drifted twice.
    """
    scripts = _engine_scripts_dir("hkjc_racing", "hkjc_wong_choi_auto")
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from hkjc_racing_engine.scoring import FEATURE_KEYS
    return set(FEATURE_KEYS)


def _au_ability_feature_keys() -> set[str]:
    """The AU keys that actually enter `ability`, taken from the engine.

    This used to be a hand-copied set. EXP-20260902-07 added `preparation_score`
    to `ABILITY_FEATURE_KEYS` and the copy did not follow, so the gate checked 10
    of the engine's 11 scoring leaves and a dead `preparation_score` would have
    passed unnoticed -- the same failure this file's own header describes from
    2026-08-21, one release later.
    """
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "au_racing" / "au_wong_choi_auto" / "scripts"
        if (candidate / "au_racing_engine" / "scoring.py").exists():
            if str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
            from au_racing_engine.scoring import ABILITY_FEATURE_KEYS
            return set(ABILITY_FEATURE_KEYS)
    raise RuntimeError("cannot locate au_racing_engine.scoring for EXPECTED_FEATURES")


EXPECTED_FEATURES = {
    "au": _au_ability_feature_keys(),
    "hkjc": _hkjc_feature_keys(),
}

HKJC_POLICY_NEUTRAL_PROVENANCE = {"policy_neutral"}
HKJC_POLICY_NEUTRAL_LABELS = {
    "track_going_score": "場地適性",
}


def _race_number(path: Path) -> int | None:
    match = re.search(r"Race[_ ](\d+)", path.name, re.I)
    return int(match.group(1)) if match else None


def _finite_number(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _horse_number_key(value: Any) -> tuple[int, str]:
    match = re.search(r"\d+", str(value))
    return (int(match.group()) if match else 9999, str(value))


def _find_facts_candidates(meeting_dir: Path, race_number: int) -> list[Path]:
    return sorted([
        path for path in meeting_dir.glob("*Facts.md")
        if _race_number(path) == race_number and is_materialized_file(path)
    ])


def _facts_numbers(path: Path | None) -> set[str]:
    if not path or not path.exists():
        return set()
    text = path.read_text(encoding="utf-8", errors="replace")
    patterns = (
        r"^###\s+馬號\s+(\d+)\b",
        r"^###\s+(?:馬匹|Horse)\s*#?\s*(\d+)\b",
        r"^##\s*#(\d+)\b",
    )
    values: set[str] = set()
    for pattern in patterns:
        values.update(re.findall(pattern, text, re.M | re.I))
    return values


_WITHDRAWN_NAME_RE = re.compile(
    r"(?:\s*[（(]\s*(?:退出|退賽|已退出|SCRATCHED|WITHDRAWN)\s*[)）]\s*|\s+(?:退出|退賽|已退出|SCRATCHED|WITHDRAWN)\s*)$",
    re.I,
)


def _is_withdrawn_name(value: Any) -> bool:
    return bool(_WITHDRAWN_NAME_RE.search(str(value or "").strip()))


def _normalize_horse_name(value: Any) -> str:
    text = _WITHDRAWN_NAME_RE.sub("", str(value or "").strip())
    text = re.sub(r"\s*[（(][A-Z]\d+[)）]\s*$", "", text)
    return re.sub(r"[^\w\u3400-\u9fff]", "", text, flags=re.UNICODE).casefold()


# Facts / Racecard 會喺馬名後面加註解括號 —— AU 係「Family Of League (檔位 11)」
# 或者「Family Of League (11)」。Logic 只存純馬名，所以逐字比會**每匹都唔夾**，
# 就係 2026-08-21 見到嘅 FACTS_NAME_MISMATCH / SOURCE_NAME_MISMATCH 全中。
# 只剝走睇落係註解嘅括號（內含數字或者「檔位」），唔會誤剝真係名字一部分嘅括號。
_NAME_ANNOTATION = re.compile(r"[（(]\s*(?:檔位\s*)?\d+\s*[)）]\s*$")


def _strip_name_annotation(value: str) -> str:
    return _NAME_ANNOTATION.sub("", str(value or "")).strip()


def _facts_runner_names(path: Path | None) -> dict[str, str]:
    if not path or not is_materialized_file(path):
        return {}
    text = path.read_text(encoding="utf-8", errors="replace")
    pairs = re.findall(r"^###\s+馬號\s+(\d+)\s+—\s*([^|\n]+)", text, re.M)
    if not pairs:
        pairs = re.findall(r"^###\s+(?:馬匹|Horse)\s*#?\s*(\d+)\s+([^|\n]+)", text, re.M | re.I)
    return {number: _strip_name_annotation(name) for number, name in pairs}


def _source_runner_numbers(
    meeting_dir: Path, race_number: int, platform: str
) -> tuple[set[str], list[Path]]:
    patterns = ("*Racecard.md", "*排位表.md") if platform == "hkjc" else ("*Racecard.md",)
    candidates = sorted({
        path
        for pattern in patterns
        for path in meeting_dir.glob(pattern)
        if _race_number(path) == race_number and is_materialized_file(path)
    })
    if len(candidates) != 1:
        return set(), candidates
    text = candidates[0].read_text(encoding="utf-8", errors="replace")
    # AU Racecard keeps withdrawals as numbered rows, for example
    # ``5. Beiwacht - status:Scratched``.  Logic/Facts correctly omit those
    # runners, so counting the raw numbered row creates a false alignment
    # failure and blocks an otherwise healthy meeting.
    if platform == "au":
        text = "\n".join(
            line for line in text.splitlines()
            if "status:scratched" not in line.replace(" ", "").casefold()
        )
    values = set(re.findall(r"馬號:\s*(\d+)\b", text))
    if not values:
        values.update(re.findall(r"^\s*\[?(\d{1,2})\]?\s*[.|)]\s+", text, re.M))
    if platform == "hkjc" and values:
        withdrawn: set[str] = set()
        for match in re.finditer(
            r"^馬號:\s*(\d+).*?(?=^馬號:\s*\d+|\Z)", text, re.M | re.S
        ):
            block = match.group(0)
            names = re.findall(r"^(?:馬名|英文馬名):\s*([^\n]+)", block, re.M)
            if any(_is_withdrawn_name(name) for name in names):
                withdrawn.add(match.group(1))
        values.difference_update(withdrawn)
    return values, candidates


def _source_runner_names(path: Path | None) -> dict[str, str]:
    if not path or not is_materialized_file(path):
        return {}
    text = path.read_text(encoding="utf-8", errors="replace")
    blocks = re.findall(r"^馬號:\s*(\d+).*?(?=^馬號:\s*\d+|\Z)", text, re.M | re.S)
    names: dict[str, str] = {}
    if blocks:
        for match in re.finditer(r"^馬號:\s*(\d+).*?(?=^馬號:\s*\d+|\Z)", text, re.M | re.S):
            block = match.group(0)
            name_match = re.search(r"^馬名:\s*([^\n]+)", block, re.M)
            number_match = re.search(r"^馬號:\s*(\d+)", block, re.M)
            if name_match and number_match:
                names[number_match.group(1)] = _strip_name_annotation(name_match.group(1))
        return names
    return {
        number: _strip_name_annotation(name)
        for number, name in re.findall(r"^\s*\[?(\d{1,2})\]?\s*[.)]\s*([^\n]+)", text, re.M)
        if "status:scratched" not in name.replace(" ", "").casefold()
    }


def _hkjc_coverage_detail(auto: dict) -> tuple[float | None, set[str]]:
    """Return applicable-evidence coverage and intentionally neutral leaves.

    A policy-neutral leaf is deliberately disabled because no reliable input
    exists; it is neither evidence nor missing data. Counting it as missing
    used to cap every HKJC meeting below 91.7%, making Telegram's generic
    ``coverage`` line look like an extraction failure on healthy runs.
    """
    provenance = auto.get("score_provenance")
    if not isinstance(provenance, dict):
        return None, set()
    policy_neutral = {
        key
        for key in EXPECTED_FEATURES["hkjc"]
        if str(provenance.get(key) or "").strip() in HKJC_POLICY_NEUTRAL_PROVENANCE
    }
    applicable = EXPECTED_FEATURES["hkjc"] - policy_neutral
    if not applicable:
        return None, policy_neutral
    covered = sum(
        1
        for key in applicable
        if str(provenance.get(key) or "").strip() not in {"", "missing_neutral"}
    )
    return round(covered / len(applicable) * 100.0, 2), policy_neutral


def _hkjc_coverage(auto: dict) -> float | None:
    """Compatibility wrapper returning applicable pre-race evidence coverage."""
    coverage, _ = _hkjc_coverage_detail(auto)
    return coverage


def _csv_runner_count(path: Path) -> int | None:
    if not is_materialized_file(path):
        return None
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return sum(1 for _ in csv.DictReader(handle))
    except (OSError, csv.Error, UnicodeError):
        return None


def _pipeline_freshness_issues(meeting_dir: Path) -> list[dict]:
    """Surface stale pre-race reference data recorded in pipeline_summary.json.

    呢個判決一直存在（run_prerace_pipeline.check_draw_stats_freshness），但只
    print 出 stdout，而排程只留 control-plane JSON，所以由 2026-06 起「檔位統計
    不匹配本賽日」嗌咗三個月、三個 launchd log 一行都冇，2026-09-06 每份 Facts.md
    照印 2026-05-31 沙田 "B" 賽道嘅檔位表。

    Warning only, never an error：檔位統計係**顯示層**（`features/draw.py` 用
    位置先驗，官方數據唔入分），所以唔應該攔 deploy，只要講得出就夠。
    """
    summary_path = meeting_dir / "pipeline_summary.json"
    if not is_materialized_file(summary_path):
        return []
    try:
        freshness = json.loads(summary_path.read_text(encoding="utf-8")).get("freshness") or {}
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
        return [{
            "severity": "warning",
            "code": "INVALID_PIPELINE_SUMMARY",
            "message": f"{summary_path.name}: {exc}",
        }]
    issues: list[dict] = []
    draw = freshness.get("draw_stats") or {}
    if draw.get("status") not in (None, "FRESH"):
        issues.append({
            "severity": "warning",
            "code": "STALE_DRAW_STATS",
            "message": (
                f"檔位統計 {draw.get('status')}：檔案 {draw.get('meeting') or '（空）'}"
                f"（scraped {draw.get('scraped_at') or '?'}）vs 本賽日 "
                f"{draw.get('expected') or meeting_dir.name} — 報告嘅檔位判讀會略過注入"
            ),
        })
    std = freshness.get("standard_times") or {}
    if std.get("status") not in (None, "FRESH"):
        issues.append({
            "severity": "warning",
            "code": "STALE_STANDARD_TIMES",
            "message": (
                f"標準時間 {std.get('status')}：scraped {std.get('scraped_at') or '?'}"
                f"（{std.get('age_days')} 日前，{std.get('entries')} 條）"
                " — 刷新會改段速分，要當一個獨立改動去過 model gate"
            ),
        })
    return issues


def _overseas_fallback_issues(meeting_dir: Path) -> list[dict]:
    """`inject_hkjc_fact_anchors` 用唔到 starter PDF 海外往績時留低嘅 sidecar
    （`Overseas_Fallback_R{n}.json`）→ 每場一個 warning，講明有幾多匹搵唔到。"""
    found: list[dict] = []
    for path in sorted(meeting_dir.glob("Overseas_Fallback_*.json")):
        if not is_materialized_file(path):
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            continue
        counts = payload.get("status_counts") or {}
        # `not_found`（fsc 404）唔算缺：2026-05～11 實測 1,761 個 404 匹次全部係
        # starter PDF 本身都冇列嘅馬（自購新馬／未出過賽）。真係要人睇嘅係
        # 網絡錯誤（`error:*`）同冇烙號（`no_brand`，多數係訪港馬）。
        unresolved = sum(v for k, v in counts.items()
                         if k.startswith("error") or k == "no_brand")
        detail = "、".join(f"{k} {v}" for k, v in sorted(counts.items())) or "冇馬"
        item = {
            "severity": "warning",
            "code": "OVERSEAS_FORM_FALLBACK" if payload.get("mode") == "fsc_fallback"
            else "OVERSEAS_FORM_MISSING",
            "message": (
                f"海外往績冇用 starter PDF（{payload.get('mode')}）：{detail}"
                + (f"；{unresolved} 匹攞唔到（網絡錯誤／冇烙號嘅訪港馬）" if unresolved else "")
            ),
        }
        if payload.get("race"):
            item["race"] = payload["race"]
        found.append(item)
    return found


def scan_meeting(platform: str, meeting_dir: Path) -> dict:
    platform = platform.lower()
    if platform not in EXPECTED_FEATURES:
        raise ValueError(f"Unsupported platform: {platform}")
    meeting_dir = meeting_dir.resolve()
    issues: list[dict] = []
    race_reports: list[dict] = []
    expected_races: int | None = None
    readiness_path = meeting_dir / "Extraction_Readiness.json"
    if platform == "hkjc" and is_materialized_file(readiness_path):
        try:
            readiness = json.loads(readiness_path.read_text(encoding="utf-8"))
            expected_races = int(readiness.get("expected_races") or 0) or None
            if readiness.get("status") != "ready":
                issues.append({
                    "severity": "error",
                    "code": "SOURCE_NOT_READY",
                    "message": (
                        f"racecards={readiness.get('racecards_ready', 0)}/"
                        f"{expected_races or '?'}; formguides="
                        f"{readiness.get('formguides_ready', 0)}/{expected_races or '?'}; "
                        f"starter_pdf={readiness.get('starter_pdf_ready', False)}"
                    ),
                })
            # 賽績刷新失敗但舊檔對得上排位表 → 已當齊（2026-11-22），照講出嚟。
            kept_fg = readiness.get("formguides_kept_verified") or []
            missing_runs = [
                f"R{row.get('race')}：" + "、".join(map(str, row['formguide_missing_latest']))
                for row in readiness.get('races', [])
                if row.get('formguide_missing_latest')
            ]
            if missing_runs:
                issues.append({
                    "severity": "warning",
                    "code": "FORMGUIDE_STALE_MISSING_RUN",
                    "message": "舊賽績欠已知賽果最近一仗，馬號：" + "；".join(missing_runs),
                })
            if kept_fg:
                issues.append({
                    "severity": "warning",
                    "code": "FORMGUIDE_KEPT_VERIFIED",
                    "message": (
                        "賽績用舊有效檔（今次刷新失敗，已逐匹對過排位表）："
                        + "、".join(f"R{r}" for r in kept_fg)
                    ),
                })
            # starter PDF 2026-11-03 起唔再入發佈閘（見 batch_extract），但出事
            # 一定要喺 Data_Health 睇得到：海外往績改用 fsc 後備、官方傷患記錄缺。
            if readiness.get("starter_pdf_soft_fail"):
                issues.append({
                    "severity": "warning",
                    "code": "STARTER_PDF_MISSING",
                    "message": (
                        f"starter PDF {readiness.get('starter_pdf_state', '?')}："
                        f"{(readiness.get('starter_pdf_error') or '冇記錄原因')[:120]}"
                        "（唔阻塞；海外往績改用 fsc 來港前賽績）"
                    ),
                })
        except (OSError, UnicodeError, ValueError, TypeError, json.JSONDecodeError) as exc:
            issues.append({
                "severity": "error",
                "code": "INVALID_EXTRACTION_READINESS",
                "message": str(exc),
            })
    if platform == "hkjc":
        issues.extend(_pipeline_freshness_issues(meeting_dir))
        issues.extend(_overseas_fallback_issues(meeting_dir))
    logic_paths = sorted(
        (
            path
            for path in meeting_dir.glob("Race_*_Logic.json")
            if is_materialized_file(path)
        ),
        key=lambda path: (_race_number(path) or 999, path.name),
    )
    if not logic_paths:
        issues.append({"severity": "error", "code": "NO_LOGIC", "message": "冇 Race_X_Logic.json"})
    elif expected_races is not None and len(logic_paths) != expected_races:
        issues.append({
            "severity": "error",
            "code": "INCOMPLETE_RACE_SET",
            "message": f"Logic races={len(logic_paths)} expected={expected_races}",
        })

    seen_races: set[int] = set()
    coverage_values: list[float] = []
    policy_neutral_features: set[str] = set()
    total_horses = 0
    for logic_path in logic_paths:
        race_number = _race_number(logic_path)
        if race_number is None:
            continue
        if race_number in seen_races:
            issues.append({"severity": "error", "code": "DUPLICATE_RACE", "race": race_number, "message": "重複 race number"})
            continue
        seen_races.add(race_number)
        race_issues: list[dict] = []
        try:
            logic = json.loads(logic_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            race_issues.append({"severity": "error", "code": "INVALID_LOGIC", "message": str(exc)})
            logic = {}
        horses = logic.get("horses") if isinstance(logic, dict) else None
        if not isinstance(horses, dict) or not horses:
            race_issues.append({"severity": "error", "code": "NO_HORSES", "message": "Logic 冇馬匹資料"})
            horses = {}
        numbers = {str(value) for value in horses}
        total_horses += len(horses)
        facts_paths = _find_facts_candidates(meeting_dir, race_number)
        facts_path = facts_paths[0] if len(facts_paths) == 1 else None
        facts_numbers = _facts_numbers(facts_path)
        facts_names = _facts_runner_names(facts_path)
        source_numbers, source_paths = _source_runner_numbers(
            meeting_dir, race_number, platform
        )
        source_names = _source_runner_names(source_paths[0]) if len(source_paths) == 1 else {}
        if len(facts_paths) > 1:
            race_issues.append({
                "severity": "error",
                "code": "AMBIGUOUS_FACTS",
                "message": ", ".join(path.name for path in facts_paths),
            })
        elif not facts_path:
            race_issues.append({"severity": "error", "code": "MISSING_FACTS", "message": "搵唔到 Facts.md"})
        elif facts_numbers and facts_numbers != numbers:
            race_issues.append({
                "severity": "error", "code": "FACTS_LOGIC_MISMATCH",
                "message": f"Facts={sorted(facts_numbers, key=_horse_number_key)} Logic={sorted(numbers, key=_horse_number_key)}",
            })
        if not source_paths:
            race_issues.append({
                "severity": "error",
                "code": "MISSING_RACECARD",
                "message": "搵唔到唯一 pre-race Racecard／排位表",
            })
        elif len(source_paths) > 1:
            race_issues.append({
                "severity": "error",
                "code": "AMBIGUOUS_RACECARD",
                "message": ", ".join(path.name for path in source_paths),
            })
        elif not source_numbers:
            race_issues.append({
                "severity": "error",
                "code": "EMPTY_RACECARD_RUNNERS",
                "message": source_paths[0].name,
            })
        elif source_numbers != numbers:
            race_issues.append({
                "severity": "error", "code": "SOURCE_LOGIC_MISMATCH",
                "message": f"Racecard={sorted(source_numbers, key=_horse_number_key)} Logic={sorted(numbers, key=_horse_number_key)}",
            })

        if platform == "hkjc" and source_numbers:
            trackwork_paths = [p for p in meeting_dir.glob("*晨操.json")
                               if _race_number(p) == race_number and is_materialized_file(p)]
            present = set()
            no_recent = set()
            if len(trackwork_paths) == 1:
                try:
                    tw = json.loads(trackwork_paths[0].read_text(encoding="utf-8"))
                    rows = tw.get("horses", {})
                    if isinstance(rows, dict):
                        for n, row in rows.items():
                            n = str(n)
                            if n not in source_numbers or not isinstance(row, dict):
                                continue
                            if row.get("status") not in ("failed", "missing"):
                                present.add(n)
                            elif row.get("status") == "missing" and row.get("page_verified") is True:
                                present.add(n)
                                no_recent.add(n)
                            expected = source_names.get(n)
                            actual = _strip_name_annotation(row.get("horse_name") or "")
                            if expected and actual != expected:
                                race_issues.append({"severity": "error", "code": "TRACKWORK_NAME_MISMATCH",
                                                    "horse": n, "message": f"排位={expected} 晨操={actual or '（冇馬名）'}"})
                except (OSError, ValueError, TypeError, AttributeError):
                    pass
            missing = source_numbers - present
            if missing:
                race_issues.append({"severity": "warning", "code": "MISSING_TRACKWORK_RUNNERS",
                                    "message": f"晨操未能確認馬號: {sorted(missing, key=_horse_number_key)}"})
            if no_recent:
                race_issues.append({"severity": "warning", "code": "NO_RECENT_TRACKWORK",
                                    "message": f"冇近期晨操馬號: {sorted(no_recent, key=_horse_number_key)}"})

        ranks: list[int] = []
        names: list[str] = []
        horse_coverages: list[float] = []
        for number, horse in horses.items():
            if not isinstance(horse, dict):
                race_issues.append({"severity": "error", "code": "INVALID_HORSE", "horse": number, "message": "horse row 唔係 object"})
                continue
            name = str(horse.get("horse_name") or horse.get("name") or "").strip()
            if not name:
                race_issues.append({"severity": "error", "code": "MISSING_NAME", "horse": number, "message": "冇馬名"})
            elif _is_withdrawn_name(name):
                race_issues.append({
                    "severity": "error",
                    "code": "WITHDRAWN_RUNNER_PRESENT",
                    "horse": number,
                    "message": f"{name} 仍留喺 Logic／排名；要先套用賽日退出名單再重新排名",
                })
            elif name.casefold() in names:
                race_issues.append({"severity": "error", "code": "DUPLICATE_NAME", "horse": number, "message": name})
            names.append(name.casefold())
            normalized_name = _normalize_horse_name(name)
            if number in facts_names and normalized_name != _normalize_horse_name(facts_names[number]):
                race_issues.append({
                    "severity": "error",
                    "code": "FACTS_NAME_MISMATCH",
                    "horse": number,
                    "message": f"Facts={facts_names[number]} Logic={name}",
                })
            if number in source_names and normalized_name != _normalize_horse_name(source_names[number]):
                race_issues.append({
                    "severity": "error",
                    "code": "SOURCE_NAME_MISMATCH",
                    "horse": number,
                    "message": f"Racecard={source_names[number]} Logic={name}",
                })
            if horse.get("career_tag") == "HISTORY_UNVERIFIED":
                race_issues.append({
                    "severity": "warning",
                    "code": "HISTORY_UNVERIFIED",
                    "horse": number,
                    "message": f"{name} 換馬後未能核實歷史；評分當歷史未知，唔係初出馬",
                })
            auto = horse.get("python_auto")
            if not isinstance(auto, dict):
                race_issues.append({"severity": "error", "code": "MISSING_AUTO", "horse": number, "message": "冇 python_auto"})
                continue
            if not _finite_number(auto.get("ability_score")):
                race_issues.append({"severity": "error", "code": "INVALID_SCORE", "horse": number, "message": "ability_score 非數值"})
            rank = auto.get("rank")
            try:
                ranks.append(int(rank))
            except (TypeError, ValueError):
                race_issues.append({"severity": "error", "code": "INVALID_RANK", "horse": number, "message": f"rank={rank!r}"})
            features = auto.get("feature_scores")
            if not isinstance(features, dict):
                race_issues.append({"severity": "error", "code": "NO_FEATURES", "horse": number, "message": "冇 feature_scores"})
            else:
                missing_features = sorted(EXPECTED_FEATURES[platform] - set(features))
                if missing_features:
                    race_issues.append({"severity": "error", "code": "MISSING_FEATURES", "horse": number, "message": ", ".join(missing_features)})
                invalid_features = [key for key, value in features.items() if not _finite_number(value)]
                if invalid_features:
                    race_issues.append({"severity": "error", "code": "INVALID_FEATURES", "horse": number, "message": ", ".join(sorted(invalid_features))})
            coverage = auto.get("data_coverage")
            if isinstance(coverage, dict) and _finite_number(coverage.get("coverage_pct")):
                horse_coverages.append(float(coverage["coverage_pct"]))
            elif platform == "au":
                race_issues.append({"severity": "warning", "code": "NO_COVERAGE", "horse": number, "message": "冇 data_coverage.coverage_pct"})
            else:
                derived_coverage, neutral_features = _hkjc_coverage_detail(auto)
                policy_neutral_features.update(neutral_features)
                if derived_coverage is None:
                    race_issues.append({
                        "severity": "error",
                        "code": "NO_PROVENANCE",
                        "horse": number,
                        "message": "冇 score_provenance，無法核實 HKJC 資料覆蓋",
                    })
                else:
                    horse_coverages.append(derived_coverage)

        if ranks and sorted(ranks) != list(range(1, len(horses) + 1)):
            race_issues.append({"severity": "error", "code": "RANK_NOT_PERMUTATION", "message": f"ranks={sorted(ranks)} runners={len(horses)}"})
        analysis_path = meeting_dir / f"Race_{race_number}_Auto_Analysis.md"
        csv_path = meeting_dir / f"Race_{race_number}_Auto_Scoring.csv"
        if not is_materialized_file(analysis_path):
            race_issues.append({"severity": "error", "code": "MISSING_ANALYSIS", "message": analysis_path.name})
        csv_count = _csv_runner_count(csv_path)
        if csv_count is None:
            race_issues.append({"severity": "error", "code": "MISSING_SCORING_CSV", "message": csv_path.name})
        elif csv_count != len(horses):
            race_issues.append({"severity": "error", "code": "CSV_RUNNER_MISMATCH", "message": f"CSV={csv_count} Logic={len(horses)}"})
        race_coverage = round(sum(horse_coverages) / len(horse_coverages), 2) if horse_coverages else None
        if race_coverage is not None:
            coverage_values.append(race_coverage)
            if race_coverage < 70:
                race_issues.append({"severity": "warning", "code": "LOW_COVERAGE", "message": f"平均 coverage {race_coverage:.1f}%"})
        for item in race_issues:
            issues.append({"race": race_number, **item})
        race_reports.append({
            "race": race_number,
            "runners": len(horses),
            "facts_file": facts_path.name if facts_path else None,
            "source_alignment_checked": bool(source_numbers),
            "facts_alignment_checked": bool(facts_numbers),
            "coverage_pct": race_coverage,
            "status": "error" if any(i["severity"] == "error" for i in race_issues) else ("warning" if race_issues else "ok"),
            "issues": race_issues,
        })

    errors = sum(item["severity"] == "error" for item in issues)
    warnings = sum(item["severity"] == "warning" for item in issues)
    status = "error" if errors else ("warning" if warnings else "ok")
    return {
        "schema_version": 1,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "platform": platform,
        "meeting_dir": str(meeting_dir),
        "meeting": meeting_dir.name,
        "expected_races": expected_races,
        "status": status,
        "deploy_allowed": errors == 0,
        "summary": {
            "races": len(race_reports),
            "horses": total_horses,
            "errors": errors,
            "warnings": warnings,
            "average_coverage_pct": round(sum(coverage_values) / len(coverage_values), 2) if coverage_values else None,
            "coverage_metric": (
                "applicable_pre_race_evidence"
                if platform == "hkjc" and policy_neutral_features
                else (
                    "legacy_provenance_coverage"
                    if platform == "hkjc"
                    else "reported_data_coverage"
                )
            ),
            "policy_neutral_features": sorted(policy_neutral_features),
        },
        "races": race_reports,
        "issues": issues,
    }


def status_line(report: dict) -> str:
    icon = {"ok": "✅", "warning": "⚠️", "error": "❌"}[report["status"]]
    summary = report["summary"]
    coverage = summary.get("average_coverage_pct")
    metric = summary.get("coverage_metric")
    coverage_label = (
        "evidence coverage"
        if metric == "applicable_pre_race_evidence"
        else ("legacy coverage" if report.get("platform") == "hkjc" else "coverage")
    )
    coverage_text = f"｜{coverage_label} {coverage:.1f}%" if coverage is not None else ""
    policy_features = summary.get("policy_neutral_features") or []
    policy_text = ""
    if policy_features:
        labels = [HKJC_POLICY_NEUTRAL_LABELS.get(key, key) for key in policy_features]
        policy_text = f"｜policy-neutral {','.join(labels)}"
    return (
        f"{icon} Data health {report['meeting']}：{summary['races']}場／{summary['horses']}匹"
        f"｜{summary['errors']} errors／{summary['warnings']} warnings{coverage_text}{policy_text}"
    )


def render_markdown(report: dict) -> str:
    lines = [
        f"# Data Health — {report['meeting']}", "",
        f"- 平台：{report['platform'].upper()}",
        f"- 狀態：**{report['status'].upper()}**",
        f"- 允許部署：{'是' if report['deploy_allowed'] else '否'}",
        f"- 摘要：{status_line(report)}", "",
        "## Race coverage", "",
        "| Race | Runners | Coverage | Status |",
        "|---:|---:|---:|---|",
    ]
    for race in report["races"]:
        coverage = "—" if race["coverage_pct"] is None else f"{race['coverage_pct']:.1f}%"
        lines.append(f"| {race['race']} | {race['runners']} | {coverage} | {race['status']} |")
    lines.extend(["", "## Issues", ""])
    if not report["issues"]:
        lines.append("- 冇發現 alignment、coverage 或 scoring output 問題。")
    else:
        for issue in report["issues"]:
            race = f"R{issue['race']} " if issue.get("race") else ""
            horse = f"馬{issue['horse']} " if issue.get("horse") else ""
            lines.append(f"- [{issue['severity'].upper()}] {race}{horse}{issue['code']}：{issue['message']}")
    lines.extend(["", "> 本報告只讀 pre-race artifacts；賽果不會進入呢個 gate。", ""])
    return "\n".join(lines)


def write_report(report: dict, output_json: Path | None = None, output_md: Path | None = None) -> None:
    output_json = output_json or Path(report["meeting_dir"]) / "Data_Health.json"
    output_md = output_md or Path(report["meeting_dir"]) / "Data_Health.md"
    output_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    output_md.write_text(render_markdown(report), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan Wong Choi meeting data alignment and coverage")
    parser.add_argument("--platform", required=True, choices=sorted(EXPECTED_FEATURES))
    parser.add_argument("--meeting-dir", required=True, type=Path)
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--output-md", type=Path)
    parser.add_argument("--no-fail", action="store_true", help="Report errors but return exit 0")
    args = parser.parse_args(argv)
    report = scan_meeting(args.platform, args.meeting_dir)
    write_report(report, args.output_json, args.output_md)
    print(status_line(report))
    if report["issues"]:
        for issue in report["issues"]:
            print(json.dumps(issue, ensure_ascii=False, sort_keys=True))
    return 0 if report["deploy_allowed"] or args.no_fail else 2


if __name__ == "__main__":
    raise SystemExit(main())
