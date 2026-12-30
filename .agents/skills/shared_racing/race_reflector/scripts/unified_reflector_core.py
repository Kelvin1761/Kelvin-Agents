#!/usr/bin/env python3
from __future__ import annotations

import csv
import io
import json
import importlib
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from datetime import datetime, timedelta, timezone


PROJECT_ROOT = Path(__file__).resolve().parents[5]
import sys as _sys; _sys.path.insert(0, str(PROJECT_ROOT))
from wongchoi_paths import AU_RACING, HK_RACING, is_snapshot_staging_dir, prediction_snapshot_dir
SHARED_ROOT = Path(__file__).resolve().parent
_sys.path.insert(0, str(SHARED_ROOT.parent.parent / "scripts"))
from sealed_snapshot import SealedSnapshot, SnapshotCorrupt, load_manifest, sort_snapshot_candidates  # noqa: E402
_sys.path.insert(0, str(SHARED_ROOT.parent.parent))
AU_REFLECTOR_SCRIPTS = PROJECT_ROOT / ".agents" / "skills" / "au_racing" / "au_reflector" / "scripts"
HKJC_REFLECTOR_SCRIPTS = PROJECT_ROOT / ".agents" / "skills" / "hkjc_racing" / "hkjc_reflector" / "scripts"
HKJC_EXTRACTOR_SCRIPTS = PROJECT_ROOT / ".agents" / "skills" / "hkjc_racing" / "hkjc_race_extractor" / "scripts"
# AU 賽果由 Sportsbet cache 生成，零網絡請求。以前呢度指向
# `claw_racenet_results.py` —— Racenet 全封之後（2026-08-02 起 profile 403 /
# results 202 / Playwright 202）嗰條路只會靜靜咁失敗，而且已經連檔都剷咗。
# `ensure_results_file()` 會喺 meeting 目錄搵唔到現成賽果嘅時候自動 call 佢，
# 所以 AU 覆盤唔再需要 results URL，亦唔使人手行多一句。
AU_RESULTS_EXTRACTOR = PROJECT_ROOT / ".agents" / "skills" / "au_racing" / "sb_results.py"
HKJC_RESULTS_EXTRACTOR = HKJC_EXTRACTOR_SCRIPTS / "fast_extract_results.py"


def _add_sys_path(path: Path) -> None:
    path_text = str(path)
    if path_text not in sys.path:
        sys.path.insert(0, path_text)


def _import_reflector_auto_stats():
    _add_sys_path(HKJC_REFLECTOR_SCRIPTS)
    # `.agents/scripts` has an older file of the same name, so load this one by path.
    import importlib.util
    name = "hkjc_reflector_auto_stats"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, HKJC_REFLECTOR_SCRIPTS / "reflector_auto_stats.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(name, None)
            raise
    return sys.modules[name].run_stats


def _import_au_review():
    _add_sys_path(AU_REFLECTOR_SCRIPTS)
    from au_review_auto_weighting import run_review

    return run_review


def _import_au_shadow_bundle():
    _add_sys_path(AU_REFLECTOR_SCRIPTS)
    from au_shadow_bundle_benchmark import VARIANTS, run_variant

    return VARIANTS, run_variant


def _import_au_class_shadow():
    _add_sys_path(AU_REFLECTOR_SCRIPTS)
    from au_class_normalization_shadow_test import VARIANTS, run_variant

    return VARIANTS, run_variant


def _import_hkjc_review():
    _add_sys_path(HKJC_REFLECTOR_SCRIPTS)
    from hkjc_results_db import (
        find_meeting_results_file,
        get_analysis_archive_root,
        get_season_csvs,
        get_season_results_roots,
    )
    from review_auto_weighting import run_review

    return {
        "find_meeting_results_file": find_meeting_results_file,
        "get_analysis_archive_root": get_analysis_archive_root,
        "get_season_csvs": get_season_csvs,
        "get_season_results_roots": get_season_results_roots,
        "run_review": run_review,
    }


def _import_hkjc_sync():
    _add_sys_path(HKJC_REFLECTOR_SCRIPTS)
    from sync_hkjc_results_database import sync_meeting_results

    return sync_meeting_results


DOMAIN_LABELS = {"au": "AU", "hkjc": "HKJC"}
DOMAIN_ARCHIVES = {
    "au": AU_RACING,
    "hkjc": HK_RACING,
}
DEFAULT_REPORT_NAMES = {
    "au": "{meeting}_Reflector_Report.md",
    "hkjc": "HKJC_Reflection_Report.md",
}


# 呢個 dict 以前係手抄嘅，於是每次引擎加一個 leaf 就靜靜咁飄多一格。
# 2026-09-04 實測 `2026-09-03 Warrnambool` 嘅生產報告：`pace_figure_score` 出現 5 次、
# `performance_quality_score` 6 次、`rating_score` 2 次 —— 全部係原始英文 key 印咗
# 落中文報告度（「短板 `performance_quality_score / 負磅`」）。`pace_figure_score`
# 佔 11.49% 權重，正正係最值得睇嗰個。所以改成由兩邊引擎嘅 renderer 推導，
# 手寫嗰份只留低引擎冇、但舊 CSV 仍然帶住嘅 legacy key。
_LEGACY_SCORE_LABELS = {
    "speed_score": "速度",
    "track_going_score": "場地狀況",
    "draw_score": "檔位",
    "risk_score": "風險",
    "speed_rating_score": "速度評級",
}

# 合成分唔係 factor。佢哋係模型自己嘅輸出，混入 factor_scores 之後會排喺
# 前列，然後報告會寫「短板 final_rank_score」——「模型排佢低係因為模型排佢低」,
# 一句冇資訊嘅循環論證。實測生產報告出現過一次。
COMPOSITE_SCORE_KEYS = frozenset({
    "ability_score",
    "rank_score",
    "pure_7d_score",
    "base_7d_score",
    "final_rank_score",
    "composite_score",
})


# ── 賽前版本（2026-10-10）────────────────────────────────────────────────────
# 覆盤要評「開跑之前」嗰個版本。meeting 目錄入面嘅 CSV／Logic 會喺開跑後被重新
# 評分覆蓋（10-07 跑馬地就評咗 21:05 HKT 嘅版本，第一場 18:35 開跑），而
# `Prediction_Snapshots/` 嗰份標住 immutable 嘅快照亦係開跑後先寫。所以由兩套
# 快照目錄揀「最後一個 created_at 早過第一場開跑時間」嘅版本。
HKT = timezone(timedelta(hours=8))
SNAPSHOT_DIRS = ("Prediction_Snapshots", "_prediction_snapshots")


def first_post_time(meeting_dir: Path) -> datetime | None:
    day = meeting_dir.name[:10]
    cards = sorted(meeting_dir.glob("*排位表.md"))
    if not cards:
        return None
    times: list[datetime] = []
    numbered: dict[int, datetime | None] = {}
    for card in cards:
        try:
            text = card.read_text(encoding="utf-8")
        except OSError:
            parsed = None
        else:
            match = re.search(r"^(?:開跑)?時間[:：]\s*(\d{1,2}):(\d{2})", text, re.M)
            try:
                parsed = (
                    datetime.fromisoformat(f"{day}T{int(match.group(1)):02d}:{match.group(2)}:00").replace(tzinfo=HKT)
                    if match else None
                )
            except ValueError:
                parsed = None
        race_match = re.search(r"Race\s*(\d+)", card.name, re.I)
        if race_match:
            numbered[int(race_match.group(1))] = parsed
        if parsed is not None:
            times.append(parsed)
    if numbered:
        if numbered.get(1) is None:
            return None
        return min(times) if times else None
    return min(times) if len(times) == len(cards) and times else None


# AU 排位卡冇開跑時間。悉尼時間 11:30 早過幾乎所有 AU 第一場（東岸約 12:00 起，西澳更遲），
# 所以用佢做保守截止：寧願評早少少嘅快照，都唔好評開跑後重評（2026-10-10 實測
# 222 個 AU 場次有 17 個喺比賽日 12:00 後重寫過評分檔）。
AU_PRERACE_CUTOFF = (11, 30)


def au_prerace_cutoff(meeting_dir: Path) -> datetime | None:
    from zoneinfo import ZoneInfo

    try:
        day = datetime.fromisoformat(meeting_dir.name[:10])
    except ValueError:
        return None
    return day.replace(hour=AU_PRERACE_CUTOFF[0], minute=AU_PRERACE_CUTOFF[1], tzinfo=ZoneInfo("Australia/Sydney"))


def select_prerace_snapshot(
    meeting_dir: Path, platform: str = "hkjc", *, names=SNAPSHOT_DIRS,
    required_glob="Race_*_Auto_Scoring.csv", prefer_deployed: bool = True,
) -> tuple[Path | None, datetime | None, datetime | None]:
    """→ (snapshot dir, its created_at, first post time / cutoff). None when none qualifies."""
    directory, created, post, _deployment = _prerace_selection(meeting_dir, platform, names, required_glob, prefer_deployed=prefer_deployed)
    return directory, created, post


def _prerace_selection(meeting_dir, platform, names=SNAPSHOT_DIRS,
                       required_glob="Race_*_Auto_Scoring.csv", *, prefer_deployed=True):
    post = first_post_time(meeting_dir) if platform == "hkjc" else au_prerace_cutoff(meeting_dir)
    if post is None:
        return None, None, None, None
    candidates = []
    meeting_paths = {}
    # Resolve every directory first. An offline archive is an error even if
    # a different tree contains an otherwise valid candidate.
    # 壞咗嘅 manifest／scope 一律拋 SnapshotCorrupt：跳過 = 靜靜用咗舊版。
    for name in names:
        for manifest in prediction_snapshot_dir(meeting_dir, name).glob("*/manifest.json"):
            if is_snapshot_staging_dir(manifest.parent):  # 封存緊嘅臨時資料夾，未係正式快照
                continue
            try:
                created = datetime.fromisoformat(load_manifest(manifest)[0]["created_at"])
            except (ValueError, KeyError, TypeError) as exc:
                raise SnapshotCorrupt(f"{manifest}：建立時間壞咗") from exc
            if created.tzinfo is None:
                raise SnapshotCorrupt(f"{manifest}：建立時間冇時區")
            if created < post:
                candidates.append((created, manifest.parent))
                meeting_paths[manifest.parent] = str(Path(name) / manifest.parent.name)

    candidates = sort_snapshot_candidates(candidates)
    deployment = None
    if platform == "hkjc" and prefer_deployed and candidates:
        _add_sys_path(SHARED_ROOT.parents[2])
        from shared_wong_choi.hkjc_prediction_deployments import last_prerace_deployment

        deployment = last_prerace_deployment(meeting_dir, candidates[-1][0], post)
        if deployment:
            at, deployed_path, _source = deployment
            # Stable sort keeps the existing fallback order for all other candidates.
            candidates.sort(key=lambda c: meeting_paths[c[1]] == deployed_path and c[0] <= at, reverse=True)
    for created, directory in candidates:
        scope_path = directory / "Race_Snapshot_Scope.json"
        sealed = SealedSnapshot(directory)
        if sealed.names(scope_path.name):
            try:
                scope = json.loads(sealed.read(scope_path.name))
            except ValueError as exc:
                raise SnapshotCorrupt(f"{scope_path}：scope 壞咗") from exc
            if not isinstance(scope, dict) or scope.get("scope") == "per_race":
                continue
        required = sealed.names(required_glob)
        if required:
            for filename in required:
                sealed.read(filename)
            matched = deployment and meeting_paths[directory] == deployment[1] and created <= deployment[0]
            return directory, created, post, deployment if matched else None
    return None, None, post, None


def _strip_score_suffix(label: str) -> str:
    # 引擎標籤帶「分」字尾（「近績分」），報告呢度想要短名（「近績」）。
    return label[:-1].strip() if label.endswith("分") and len(label) > 1 else label


def _engine_score_labels() -> dict[str, dict[str, str]]:
    """Pull leaf labels from the AU and HKJC renderers instead of copying them.

    Both engines are packages with colliding module names, so each import is
    done with its own `scripts` dir on the path and popped straight after.
    A missing engine is not fatal -- the reflector still runs for the other
    domain, it just falls back to the legacy names.
    """
    labels: dict[str, dict[str, str]] = {}
    engines = (
        ("au", PROJECT_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts",
         "au_racing_engine.renderer"),
        ("hkjc", PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts",
         "hkjc_racing_engine.renderer"),
    )
    for domain, scripts_dir, module_name in engines:
        labels.setdefault(domain, {})
        if not scripts_dir.exists():
            continue
        sys.path.insert(0, str(scripts_dir))
        try:
            module = importlib.import_module(module_name)
            labels[domain].update({
                key: _strip_score_suffix(value)
                for key, value in (getattr(module, "FEATURE_LABELS", {}) or {}).items()
            })
        except Exception:
            # Deliberately soft: a reflector that dies because a label lookup
            # failed is worse than one that prints a raw key.
            continue
        finally:
            if sys.path and sys.path[0] == str(scripts_dir):
                sys.path.pop(0)
    return labels


_ENGINE_SCORE_LABELS = _engine_score_labels()

# ⚠️ 兩個引擎有 2 個 key 同名唔同義 —— `class_score` AU 叫「級數」HKJC 叫「班次」，
# `confidence_score` AU 叫「信心」HKJC 叫「資料完整度」。扁平合併會靜靜咁揀後
# import 嗰個，令 AU 報告印 HKJC 嘅字。所以標籤要跟 domain 攞。
def _merge_with_legacy(engine_table: dict[str, str]) -> dict[str, str]:
    """Engine labels win; a legacy label that renders as the same word gets tagged.

    AU renamed `draw_score` to `pace_map_score` on 2026-08-05 and both render
    as 「檔位」, so an old CSV column and a live leaf would print identically and
    「短板 檔位」 would not say which one was weak. Same concept, two names --
    the recurring AU/HKJC divergence -- so mark the archival one rather than
    dropping it, because old CSVs still carry it.
    """
    merged = dict(engine_table)
    taken = set(engine_table.values())
    for key, label in _LEGACY_SCORE_LABELS.items():
        if key in merged:
            continue
        merged[key] = f"{label}（舊欄）" if label in taken else label
    return merged


SCORE_LABELS_BY_DOMAIN = {
    domain: _merge_with_legacy(table)
    for domain, table in _ENGINE_SCORE_LABELS.items()
}

# 冇 domain 嘅舊 caller 用得返，但撞名 key 就交返英文出去好過報錯字。
# 一定要**用最終 per-domain 表**去計撞名，唔可以只比較兩個引擎 —— `track_going_score`
# 就係只喺 HKJC 引擎有、AU 側跌返 legacy「場地狀況」而 HKJC 係「場地」，
# 只比較引擎表嘅話捉唔到佢。
_AMBIGUOUS_LABEL_KEYS = {
    key
    for key in set().union(*(set(t) for t in SCORE_LABELS_BY_DOMAIN.values()))
    if len({t[key] for t in SCORE_LABELS_BY_DOMAIN.values() if key in t}) > 1
}
SCORE_LABELS = {
    k: v
    for t in SCORE_LABELS_BY_DOMAIN.values()
    for k, v in t.items()
    if k not in _AMBIGUOUS_LABEL_KEYS
}


def score_labels_for(domain: str | None) -> dict[str, str]:
    return SCORE_LABELS_BY_DOMAIN.get((domain or "").lower(), SCORE_LABELS)


SUGGESTION_DESCRIPTIONS = {
    "candidate_draw_micro_tiebreak_hv_mid_shape60_gap08_edge05": "細化 Happy Valley 中距離微檔位 / 形勢 tie-break",
    "candidate_draw_micro_tiebreak_hv_mid_shape60_gap06": "收緊 Happy Valley 中距離檔位 gap 門檻",
    "candidate_draw_tiebreak_ordering": "用檔位 context 做前列排序 tie-break",
    "candidate_outer_weights_retune": "微調 7D 外層權重分配",
    "candidate_trainer_signal_context": "加強騎練部署信號",
    "candidate_class_distance_weight_joint": "聯動班次 / 路程 / 負磅 context",
    "candidate_sectional_context": "加強操練段速 context",
    "candidate_race_sectional_score": "加強實戰 sectional 訊號",
    "candidate_race_sectional_score_non_debut": "只對非初出馬加強實戰 sectional 訊號",
    "candidate_horse_health_context": "加強健康 / 醫療 / freshness context",
    "candidate_horse_health_risk_only": "將健康維度收窄為純 risk context",
    "candidate_draw_hkjc_anchor_no_bleed": "加入 HKJC draw anchor，但限制 bleed-over",
    "candidate_consistency_context": "加強 consistency / form stability context",
    "bundle_recommended": "調整 AU 6D 內部 factor balance（sectional / jockey-fit / class / formline）",
    "bundle_conservative": "保守版 AU factor balance 微調",
    "class_venue_weight_med": "加入 AU class ladder + venue depth + 負磅 context",
    "class_venue_weight_soft": "柔性加入 AU class ladder + venue depth + 負磅 context",
}


INCIDENT_KEYWORDS = {
    "interference": ("interference", "checked", "held up", "blocked", "crowded", "bumped", "hampered", "受擠迫", "受阻", "被碰撞", "碰撞", "勒避", "失去平衡", "收慢避開"),
    "slow_start": ("slow away", "slow to begin", "began awkwardly", "stumbled", "missed the start", "出閘緩慢", "出閘笨拙", "起步時俯首前跪", "起步時發生碰撞"),
    "wide_run": ("wide", "three wide", "without cover", "外疊", "無遮擋", "走三疊"),
    "vet_issue": ("lame", "bled", "cardiac", "fractious", "vet", "injury", "不良於行", "流鼻血", "心律不正常", "獸醫"),
    "ride_issue": ("rider", "apprentice", "tactics", "hung", "poor ride", "騎師", "部署", "催策"),
}


@dataclass
class RacePerformance:
    race_num: int
    label: str
    model_top3: list[dict[str, Any]]
    model_top5: list[dict[str, Any]]
    actual_top3: list[dict[str, Any]]
    actual_rows: list[dict[str, Any]]
    prediction_rows: list[dict[str, Any]]
    top5_actual_top3_hits: int
    top5_actual_top3_covered: list[dict[str, Any]]
    top5_actual_top3_missed: list[dict[str, Any]]
    winner_in_model_top5: bool
    missed_actual_top3: list[dict[str, Any]]
    incident_analysis: dict[str, Any]


def default_report_path(platform: str, meeting_dir: Path) -> Path:
    pattern = DEFAULT_REPORT_NAMES[platform]
    report_dir = meeting_dir
    if platform == "hkjc":
        archive_root = DOMAIN_ARCHIVES[platform].resolve()
        resolved_meeting_dir = meeting_dir.resolve()
        try:
            resolved_meeting_dir.relative_to(archive_root)
        except ValueError:
            report_dir = archive_root / meeting_dir.name
        else:
            report_dir = resolved_meeting_dir
    return report_dir / pattern.format(meeting=meeting_dir.name)


def run_logged_command(cmd: list[str], label: str, ok_codes: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str]:
    print(f"\n{'=' * 72}")
    print(f"🔍 {label}")
    print(" ".join(str(part) for part in cmd))
    print(f"{'=' * 72}")
    result = subprocess.run(
        cmd,
        cwd=PROJECT_ROOT,
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.stdout:
        print(result.stdout)
    if result.stderr:
        print(result.stderr)
    if result.returncode not in ok_codes:
        error = SystemExit(result.returncode)
        error.output = result.stdout + result.stderr
        raise error
    return result


def resolve_meeting_dir(platform: str, meeting_ref: str | None = None, meeting_dir: str | Path | None = None) -> Path:
    if meeting_dir:
        path = Path(meeting_dir).expanduser()
        return path.resolve()

    if not meeting_ref:
        raise SystemExit("❌ meeting_ref / meeting_dir 不能留空。")

    archive_root = DOMAIN_ARCHIVES[platform]
    exact = archive_root / meeting_ref
    if exact.is_dir():
        return exact.resolve()

    needle = meeting_ref.lower()
    matches = [path for path in sorted(archive_root.iterdir()) if path.is_dir() and needle in path.name.lower()]
    if len(matches) == 1:
        return matches[0].resolve()
    if not matches:
        raise SystemExit(f"❌ 找不到 {DOMAIN_LABELS[platform]} meeting: {meeting_ref}")
    candidates = ", ".join(path.name for path in matches[:5])
    raise SystemExit(f"❌ {DOMAIN_LABELS[platform]} meeting 匹配到多個資料夾，請指定更完整名稱: {candidates}")


def infer_hkjc_date_and_venue(meeting_dir: Path, results_url: str | None) -> tuple[str, str]:
    parsed = urlparse(results_url or "")
    query = parse_qs(parsed.query)
    race_date = query.get("RaceDate", [""])[0].replace("/", "-")
    if not race_date and len(meeting_dir.name) >= 10:
        race_date = meeting_dir.name[:10]

    venue = ""
    lower_name = meeting_dir.name.lower()
    lower_url = (results_url or "").lower()
    if "happyvalley" in lower_name or "跑馬地" in meeting_dir.name or "happyvalley" in lower_url:
        venue = "HappyValley"
    elif "shatin" in lower_name or "sha_tin" in lower_name or "沙田" in meeting_dir.name or "shatin" in lower_url:
        venue = "ShaTin"

    if not race_date:
        raise SystemExit("❌ 無法從 meeting / URL 推斷 HKJC 賽日日期。")
    return race_date, venue or "Unknown"


def find_existing_results_file(platform: str, meeting_dir: Path) -> Path | None:
    if platform == "au":
        json_candidates = sorted(meeting_dir.glob("Race_Results_*.json"))
        if json_candidates:
            return json_candidates[0]
        md_candidates = sorted(meeting_dir.glob("Race_Results_Reflector.md"))
        return md_candidates[0] if md_candidates else None

    local_candidates = sorted(meeting_dir.glob("*全日賽果.json"))
    if local_candidates:
        return local_candidates[0]

    hkjc = _import_hkjc_review()
    return hkjc["find_meeting_results_file"](meeting_dir, hkjc["get_season_results_roots"]())


RACE_GAP = "冇確認賽果"


def hkjc_results_problems(meeting_dir: Path, path: Path) -> list[str]:
    """正式賽果檔對排位（Race_*_Logic.json）逐場核：每場要有確認賽果，每匹排位馬要出現（馬號或者退出行馬名）。

    以前見檔即用：缺場、缺馬、暫定、壞檔都照評。HKJC 而家冇可讀嘅官方「本場取消」證據，
    所以缺場先重抓一次，仍然缺就報警兼照評其他場；缺馬、壞檔先停。返回空 = 齊。"""
    _add_sys_path(PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_daily_auto")
    from hkjc_result_position import is_confirmed_race, normalize_horse_name, strict_venue_key

    def number(value):
        text = str(value or "").strip()
        return str(int(text)) if text.isdigit() else text

    def name(value):
        try:
            return normalize_horse_name(value)
        except ValueError:
            return ""

    try:
        data = json.loads(path.read_text(encoding="utf-8"))  # UnicodeDecodeError 都係 ValueError
    except (OSError, ValueError):
        return [f"{path.name} 讀唔到或者唔係 JSON"]
    if not isinstance(data, dict):
        return [f"{path.name} 頂層唔係 object"]
    day, venue = infer_hkjc_date_and_venue(meeting_dir, None)
    cards = {int(m.group(1)): p for p in meeting_dir.glob("Race_*_Logic.json")
             if (m := re.fullmatch(r"Race_(\d+)_Logic\.json", p.name))}
    if not cards:
        return ["搵唔到排位 Race_*_Logic.json，核對唔到賽果"]
    problems = []
    confirmed = 0
    for race_no, card in sorted(cards.items()):
        race = data.get(str(race_no))
        if race is None or (isinstance(race, dict) and race.get('results') == []
                            and race.get('provisional', False) is False
                            and race.get('racedate') == day and strict_venue_key(race.get('venue')) == strict_venue_key(venue)
                            and type(race.get('race_no')) is int and race['race_no'] == race_no):
            problems.append(f"R{race_no} {RACE_GAP}（缺場／空場）")
            continue
        if not is_confirmed_race(race, day, venue, race_no):
            # 漏咗中間名次時，只作缺馬診斷；身份、狀態同其餘名次仍須核實。
            try:
                from hkjc_result_position import result_position, validate_horse_identities
                horses = json.loads(card.read_text(encoding="utf-8"))["horses"]
                rows = race["results"]
                validate_horse_identities(rows, horses)
                nums = [number(row.get("horse_no")) for row in rows]
                ranks = {result_position(row.get("pos")) for row in rows} - {None}
                gaps = set(range(1, max(ranks) + 1)) - ranks
                missing = set(map(number, horses)) - set(nums)
                filled = {**race, "results": rows + [{"pos": str(n)} for n in sorted(gaps)]}
                if (gaps and len(gaps) <= len(missing)
                        and all(nums) and len(nums) == len(set(nums))
                        and set(nums) <= set(map(number, horses))
                        and is_confirmed_race(filled, day, venue, race_no)):
                    problems.append(f"R{race_no} 賽果缺馬：{', '.join(sorted(missing))}")
                    continue
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                pass
            problems.append(f"R{race_no} 賽果未確認或身份不符")
            continue
        confirmed += 1
        try:
            horses = json.loads(card.read_text(encoding="utf-8")).get("horses")
        except (OSError, ValueError, AttributeError):
            horses = None
        if not isinstance(horses, dict):
            problems.append(f"R{race_no} 排位讀唔到，核對唔到馬匹")
            continue
        rows = [row for row in race["results"] if isinstance(row, dict)]
        numbers = {number(row.get("horse_no")) for row in rows}
        names = {name(row.get("horse_name")) for row in rows} - {""}
        missing = sorted((n for n, h in horses.items() if number(n) not in numbers
                          and name(h.get("horse_name") if isinstance(h, dict) else None) not in names),
                         key=lambda n: (len(str(n)), str(n)))
        if missing:
            problems.append(f"R{race_no} 賽果缺馬：{', '.join(map(str, missing))}")
    if not confirmed:
        problems.append("全日未有任何有效結果")
    return problems


def ensure_results_file(platform: str, meeting_dir: Path, results_url: str | None, force_extract: bool = False) -> Path:
    def single_local_file() -> None:
        local = sorted(meeting_dir.glob("*全日賽果.json"))
        if len(local) > 1:  # 唔估用邊份，亦唔自動刪
            raise SystemExit(f"❌ HKJC 同一賽日有多份賽果檔，停結：{[p.name for p in local]}")

    existing = None
    problems = []
    if platform == "hkjc":
        single_local_file()
    if not force_extract:
        existing = find_existing_results_file(platform, meeting_dir)
        if existing and existing.exists():
            problems = hkjc_results_problems(meeting_dir, existing) if platform == "hkjc" else []
            if not problems:
                return existing.resolve()
            # 未齊／壞檔：重抓一次（install_results 只補未有效場次，壞檔會被原子取代）
            print(f"⚠️ 現有賽果未齊，重新抓取：{'；'.join(problems)}")
            if not results_url:
                if all(RACE_GAP in item for item in problems):
                    return existing.resolve()    # 同以前一樣照評其他場；上面已出聲
                raise SystemExit(f"❌ HKJC 賽果未齊而且冇 results URL，唔評：{'；'.join(problems)}")

    if platform == "au":
        # AU 賽果由 Sportsbet cache 生成，零網絡請求，所以**唔需要** results URL。
        # 舊路係 Racenet（全封），而且 flag 都對唔上：`sb_results.py` 收
        # `--meeting-dir`，唔收 `--url / --output_dir / --json`。
        if results_url:
            print("⚠️ AU 唔再用 results URL（Racenet 已全封）；今次由 Sportsbet cache 生成，--results-url 略過。")
        run_logged_command(
            [
                sys.executable,
                str(AU_RESULTS_EXTRACTOR),
                "--meeting-dir",
                str(meeting_dir),
            ],
            "Generate AU Results From Sportsbet Cache",
            ok_codes=(0, 1),
        )
    else:
        if not results_url:
            raise SystemExit(f"❌ {DOMAIN_LABELS[platform]} 未找到現成賽果，而且未提供 results URL。")
        race_date, venue = infer_hkjc_date_and_venue(meeting_dir, results_url)
        output_json = meeting_dir / f"{race_date}_{venue}_全日賽果.json"
        safe = existing and problems and all(RACE_GAP in p or "賽果缺馬" in p for p in problems)
        original = existing.read_bytes() if safe else None
        try:
            run_logged_command(
                [sys.executable, str(HKJC_RESULTS_EXTRACTOR), race_date, str(output_json), venue],
                "Extract HKJC Results",
            )
        except (Exception, SystemExit) as exc:
            # 只容許欠場／缺馬；衝突、暫定、身份錯誤同空檔一律唔沿用。
            if (safe and "衝突" not in str(getattr(exc, "output", exc))
                    and existing.exists() and existing.read_bytes() == original):
                print(f"⚠️ 警告：重抓失敗，沿用現有確認賽果：{exc}")
                return existing.resolve()
            raise

    extracted = find_existing_results_file(platform, meeting_dir)
    if not extracted:
        if platform == "au":
            raise SystemExit(
                "❌ AU: Sportsbet cache 生成唔到賽果 —— 呢個場次未抽過，或者仲未跑。\n"
                "   先跑 `.agents/skills/au_racing/sb_backfill_archive.py` 補 cache，再重試。"
            )
        raise SystemExit(f"❌ {DOMAIN_LABELS[platform]} 賽果擷取完成後仍然找不到輸出檔。")
    if platform == "hkjc":
        single_local_file()
        problems = hkjc_results_problems(meeting_dir, extracted)
        if problems and all(RACE_GAP in item for item in problems):
            # 成場冇賽果（例如臨場取消，2026-11-14 沙田 R6）：唔好一場拖冧成日，照評其他場
            print(f"⚠️ HKJC 重抓後仍有場次冇賽果，照評其他場，請核實係咪取消：{'；'.join(problems)}")
        elif problems:
            raise SystemExit("❌ HKJC 賽果重抓後仍未齊，唔評：" + "；".join(problems))
        sync_meeting_results = _import_hkjc_sync()
        copies = sync_meeting_results(meeting_dir)
        print(f"✅ HKJC results sync completed: {len(copies)} file copies")
    return extracted.resolve()


def load_structured_results(platform: str, results_file: Path, data=None) -> dict[int, dict[str, Any]]:
    if results_file.suffix.lower() == ".json":
        data = data if data is not None else json.loads(results_file.read_text(encoding="utf-8"))
        if platform == "au":
            results: dict[int, dict[str, Any]] = {}
            event_meta = data.get("events") or {}
            event_results = data.get("results") or {}
            for race_key, rows in event_results.items():
                try:
                    race_num = int(race_key)
                except (TypeError, ValueError):
                    continue
                normalized = []
                scratched_horse_numbers = []
                for row in rows:
                    raw_placing = row.get("finish_position")
                    marker = str(raw_placing or "").strip().upper()
                    try:
                        placing = int(raw_placing or 99)
                    except (TypeError, ValueError):
                        placing = 99
                    horse_no = int(row.get("competitor_number") or 0)
                    if row.get("is_scratched"):
                        if horse_no > 0:
                            scratched_horse_numbers.append(horse_no)
                        continue
                    if placing <= 0:
                        continue
                    normalized.append(
                        {
                            "placing": placing,
                            "finish_marker": marker if marker in ("DNF", "LR") else "",
                            "horse_no": horse_no,
                            "horse_name": str(row.get("horse_name") or "").strip(),
                            "margin": row.get("margin"),
                            "odds": row.get("starting_price"),
                            "race_time": row.get("finish_time"),
                            "comments": str(row.get("comments") or "").strip(),
                            "running_positions": row.get("position_summaries") or [],
                        }
                    )
                normalized.sort(key=lambda item: item["placing"])
                results[race_num] = {
                    "meta": event_meta.get(str(race_num), {}),
                    "incident_report": "",
                    "results": normalized,
                    "scratched_horse_numbers": scratched_horse_numbers,
                }
            return results

        results = {}
        for race_key, race_data in data.items():
            try:
                race_num = int(race_key)
            except (TypeError, ValueError):
                continue
            rows = []
            scratched_names = []
            scratched_numbers_hk = []
            for row in race_data.get("results", []):
                pos_text = str(row.get("pos") or "").strip()
                # HKJC 賽果頁退出馬（賽前／入閘後著令退出）嗰行：名次空白、WV／WV-A／WX…（馬號可能空白）。
                # 以前呢行靜靜 skip，退出咗嘅模型首選照計落「頭三」（2026-11-22 沙田 R3 滿利時入閘後退出 → 記做 Pass）。
                # 拉停／墮馬／未完成（PU／UR／FE／DNF）有起步，照當出賽、唔入位。
                if not pos_text or pos_text.upper().startswith("W") or pos_text in ("退出", "---"):
                    name = re.sub(r"\s*\([A-Z]\d+\)\s*$", "", str(row.get("horse_name") or "")).strip()
                    if name:
                        scratched_names.append(name)
                    if str(row.get("horse_no") or "").strip().isdigit():
                        scratched_numbers_hk.append(int(row["horse_no"]))
                    continue
                # 平頭馬係「3 平頭馬」（或舊格式 3DH）：攞開頭數字。以前 int() 失敗成行丟走，平頭入位嘅馬唔計入實際頭三。
                lead = re.match(r"\d+", pos_text)
                try:
                    placing = int(lead.group()) if lead else 99
                    horse_no = int(row.get("horse_no") or 0)
                except (TypeError, ValueError):
                    continue
                rows.append(
                    {
                        "placing": placing,
                        "pos_text": pos_text,
                        "horse_no": horse_no,
                        "horse_name": str(row.get("horse_name") or "").strip(),
                        "margin": row.get("lbw"),
                        "odds": row.get("win_odds"),
                        "race_time": row.get("finish_time"),
                        "comments": "",
                        "running_positions": str(row.get("running_positions") or "").strip(),
                    }
                )
            rows.sort(key=lambda item: item["placing"])
            results[race_num] = {
                "meta": {
                    "venue": race_data.get("venue"),
                    "sectional_times": race_data.get("sectional_times") or [],
                    "cumulative_times": race_data.get("cumulative_times") or [],
                },
                "incident_report": str(race_data.get("incident_report") or "").strip(),
                "results": rows,
                "scratched_horse_names": scratched_names,
                "scratched_horse_numbers": scratched_numbers_hk,
            }
        return results

    results: dict[int, dict[str, Any]] = {}
    current_race: int | None = None
    header_re = re.compile(r"^##\s*(?:Race\s*|第)(\d+)", re.IGNORECASE)
    for raw_line in results_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        match = header_re.match(line)
        if match:
            current_race = int(match.group(1))
            results[current_race] = {"meta": {}, "incident_report": "", "results": []}
            continue
        if current_race is None:
            continue
        result_match = re.match(
            r"(?:(\d+)(?:st|nd|rd|th)|第(\d+)名)[：:.\s]+#?(\d+)\s+(.+?)(?:\s+\(([^)]+)\))?(?:\s+SP\$?([\d.]+))?$",
            line,
            re.IGNORECASE,
        )
        if not result_match:
            continue
        placing = int(result_match.group(1) or result_match.group(2))
        results[current_race]["results"].append(
            {
                "placing": placing,
                "horse_no": int(result_match.group(3)),
                "horse_name": result_match.group(4).strip(),
                "margin": result_match.group(5),
                "odds": result_match.group(6),
                "race_time": "",
                "comments": "",
                "running_positions": [],
            }
        )
    return results


def _to_float(value: Any) -> float | None:
    if value in (None, "", "nan"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def placed_rows(actual_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """實際入位（名次 1–3）嘅馬，平頭全部計：並列第三有兩匹就係四匹。

    以前用 `actual_rows[:3]`，平頭第三會被任意截走一匹（2026-06-24 跑馬地 R8 由 Good 變 Pass 先發現）。
    冇有效名次就返回空列表。"""
    placed = [row for row in actual_rows if 1 <= int(row.get("placing") or 99) <= 3]
    return placed


def scratched_numbers(race_result: dict[str, Any], prediction_list: list[dict[str, Any]]) -> set[int]:
    """退出馬嘅馬號：AU 賽果直接有；HKJC 賽果頁退出馬冇馬號，用馬名對返預測檔。"""
    numbers = set(race_result.get("scratched_horse_numbers") or [])
    names = set(race_result.get("scratched_horse_names") or [])
    if names:
        by_name: dict[str, list[int]] = defaultdict(list)
        for row in prediction_list:
            by_name[str(row.get("horse_name") or "").strip()].append(row["horse_no"])
        # 只接受唯一配對（HKJC 同場唔會同名；萬一有就唔估）
        numbers |= {nums[0] for name, nums in by_name.items() if name in names and len(nums) == 1}
    return numbers


def load_prediction_rows(meeting_dir: Path, platform: str, *, sealed=None) -> dict[int, list[dict[str, Any]]]:
    meeting_csv = {
        "au": meeting_dir / "Meeting_Auto_Scoring.csv",
        "hkjc": meeting_dir / "HKJC_Auto_Scoring.csv",
    }[platform]
    # 快照 = 只解析核實過嘅 bytes；場次目錄冇 manifest，照讀
    sealed = sealed or SealedSnapshot(meeting_dir)
    names = sealed.names(meeting_csv.name) or sealed.names("Race_*_Auto_Scoring.csv")
    return _prediction_rows(io.StringIO(sealed.read(name).decode("utf-8-sig"), newline="") for name in names)


def official_prediction_rows(meeting_dir: Path, platform: str) -> dict[int, list[dict[str, Any]]]:
    """正式（已發佈）排名：`load_prediction_rows`（純引擎）＋ 逐場混合收據 `blend_receipt.overlay`。

    AU 有效收據嘅場次：rank／分數／grade 跟混合，另帶 `engine_ability_score`、`engine_rank`（純引擎）。
    冇收據（或者 HKJC）= 同 `load_prediction_rows` 一模一樣（同一份 dict）。
    紙上／前向測試要純引擎，繼續用 `load_prediction_rows`。
    """
    rows = load_prediction_rows(meeting_dir, platform)
    if platform != "au":
        return rows
    _add_sys_path(SHARED_ROOT.parent.parent / "scripts")   # shared_racing/scripts
    import blend_receipt
    return blend_receipt.overlay_races(meeting_dir, rows, platform)


def prediction_rows_from_csvs(csv_paths) -> dict[int, list[dict[str, Any]]]:
    """Parse already-chosen scoring CSVs (callers that verified a snapshot pass its exact file list)."""
    return _prediction_rows(path.open(encoding="utf-8-sig", newline="") for path in csv_paths)


def _prediction_rows(handles) -> dict[int, list[dict[str, Any]]]:
    by_race: dict[int, list[dict[str, Any]]] = defaultdict(list)
    score_key = "ability_score"

    for opened in handles:
        with opened as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                try:
                    race_num = int(float(row.get("race_number") or 0))
                    horse_no = int(float(row.get("horse_number") or 0))
                except (TypeError, ValueError):
                    continue
                composite_score = _to_float(row.get(score_key))
                if composite_score is None:
                    composite_score = _to_float(row.get("ability_score")) or _to_float(row.get("rank_score")) or 0.0
                factor_scores = {
                    key: _to_float(value)
                    for key, value in row.items()
                    if key.endswith("_score") and key not in COMPOSITE_SCORE_KEYS
                }
                by_race[race_num].append(
                    {
                        "race_num": race_num,
                        "horse_no": horse_no,
                        "horse_name": str(row.get("horse_name") or "").strip(),
                        "rank": int(float(row.get("rank") or 999)),
                        "grade": str(row.get("grade") or "").strip(),
                        "model_pick_status": str(row.get("model_pick_status") or "").strip(),
                        "composite_score": composite_score,
                        "ability_score": _to_float(row.get("ability_score")),
                        "rank_score": _to_float(row.get("rank_score")),
                        "factor_scores": factor_scores,
                        # 新模型混合分（AU 試上線）：有先帶出，紙上測試用 engine_score 扣返
                        **({"model_blend_p": row["model_blend_p"]} if row.get("model_blend_p") else {}),
                        **({"model_blend_delta": _delta if (_delta := _to_float(row["model_blend_delta"])) is not None else float("nan")} if row.get("model_blend_delta") else {}),
                    }
                )

    for race_num, rows in by_race.items():
        rows.sort(key=lambda item: (-float(item["composite_score"] or 0.0), item["rank"], item["horse_no"]))
        for idx, row in enumerate(rows, start=1):
            row["derived_rank"] = idx
    return dict(by_race)


def performance_label_from_rows(model_picks: list[dict[str, Any]], actual_top3: list[dict[str, Any]]) -> str:
    # Delegates to the canonical shared ruler so reflector labels can never
    # drift from backtest/calibration labels.
    _add_sys_path(SHARED_ROOT.parents[1])
    from eval_metrics import exclusive_label, complete_top_three

    if not complete_top_three(actual_top3):
        return None
    actual_set = {row["horse_no"] for row in actual_top3}
    pick_nums = [row["horse_no"] for row in model_picks]
    top3_hits = sum(1 for horse_no in pick_nums[:3] if horse_no in actual_set)
    top2_hits = sum(1 for horse_no in pick_nums[:2] if horse_no in actual_set)
    gold = bool(actual_set) and actual_set.issubset(set(pick_nums[:4]))
    return exclusive_label(top3_hits, top2_hits, gold=gold)


def label_rank(label: str) -> int:
    order = {"Miss": 0, "1 Hit": 1, "Pass": 2, "Good": 3, "Gold": 4}
    return order.get(label, 0)


def summarize_factors(row: dict[str, Any], domain: str | None = None) -> tuple[list[str], list[str]]:
    labels = score_labels_for(domain)
    factors = [(name, score) for name, score in row.get("factor_scores", {}).items() if score is not None]
    if not factors:
        return [], []
    factors.sort(key=lambda item: item[1], reverse=True)
    strengths = [labels.get(name, name) for name, _score in factors[:3]]
    weaknesses = [labels.get(name, name) for name, _score in sorted(factors, key=lambda item: item[1])[:3]]
    return strengths, weaknesses


def derive_improvement_theme(row: dict[str, Any]) -> tuple[str, str]:
    factors = row.get("factor_scores", {})
    ranked = sorted(
        ((name, score) for name, score in factors.items() if score is not None),
        key=lambda item: item[1],
    )
    # Improvement themes must come from the weakest leaves.  The old
    # descending sort selected the horse's strengths and then described those
    # strengths as the reason it was missed.
    # 2026-09-04：呢條梯本身都係手抄嘅，`pace_figure_score`（11.49% 權重）、
    # `preparation_score`（試閘備戰維度）、`performance_quality_score`、
    # `rating_score` 四個都冇喺任何一格，所以佢哋做主導 factor 嗰陣一律跌落
    # "general"（「微調綜合戰力分矩陣權重」）—— 即係最無用嗰個建議。
    # 2026-10-26：舊版喺最弱四個 leaf 入面按「主題次序」揀，班次／路程排第一，
    # 而 weight_score／distance_score 差唔多每匹馬都喺最弱四個之內，所以 10-25
    # 19 匹漏馬有 15 匹都係「加強班次 / 路程」。而家由最弱嗰個有主題嘅 leaf 決定。
    for name, _score in ranked:
        theme = IMPROVEMENT_THEMES_BY_LEAF.get(name)
        if theme:
            return theme
    return "general", "微調綜合戰力分矩陣權重"


_THEME_LEAVES = (
    (("class_score", "distance_score", "weight_score", "formline_score", "rating_score"),
     ("class_distance", "加強班次 / 路程 / form line interpretation")),
    (("draw_score", "pace_map_score", "track_score", "track_going_score"),
     ("draw_pace", "細化檔位 / 步速 / 場地偏差 context")),
    (("trainer_score", "jockey_score", "jockey_horse_fit_score"),
     ("jockey_trainer", "加強騎師 / 練馬師 / 人馬配搭權重")),
    (("sectional_score", "speed_score", "trial_score", "speed_rating_score", "pace_figure_score",
      "preparation_score", "trial_speed_score"),
     ("sectional", "加強段速 / 試閘 / 速度訊號")),
    (("consistency_score", "form_score", "health_score", "risk_score", "performance_quality_score",
      "confidence_score", "form_quality_score"),
     ("stability", "改善近況 / 穩定性 / 風險寬恕")),
)
IMPROVEMENT_THEMES_BY_LEAF = {leaf: theme for leaves, theme in _THEME_LEAVES for leaf in leaves}


def extract_incident_signals(text: str) -> list[str]:
    lower = text.lower()
    hits = []
    for label, keywords in INCIDENT_KEYWORDS.items():
        if any(keyword.lower() in lower for keyword in keywords):
            hits.append(label)
    return hits


def _incident_segments(text: str) -> dict[int, str]:
    """Split a HKJC incident report on ``placing horse_no`` markers."""
    compact = re.sub(r"\s+", " ", str(text or "")).strip()
    if not compact:
        return {}
    markers = list(re.finditer(r"(?<!\S)(\d{1,2})\s+(\d{1,2})\s+", compact))
    segments: dict[int, str] = {}
    for index, marker in enumerate(markers):
        horse_no = int(marker.group(2))
        end = markers[index + 1].start() if index + 1 < len(markers) else len(compact)
        segments[horse_no] = compact[marker.start():end].strip()
    return segments


def incident_excerpt(text: str, horse_name: str, horse_no: int | None = None) -> str:
    if not text:
        return ""
    segments = _incident_segments(text)
    base_name = re.sub(r"\s*[（(][A-Z]\d+[)）]\s*$", "", str(horse_name or "")).strip()
    if horse_no is not None and horse_no in segments:
        segment = segments[horse_no]
        if not base_name or base_name in segment:
            return segment
    for segment in segments.values():
        if base_name and base_name in segment:
            return segment
    match = re.search(re.escape(base_name), text, re.IGNORECASE) if base_name else None
    if not match:
        # Never borrow the first horse's incident for an unmatched runner.
        return ""
    start = max(0, match.start() - 60)
    end = min(len(text), match.end() + 120)
    return text[start:end].strip()


def analyse_missed_horse(
    actual_row: dict[str, Any],
    prediction_rows: list[dict[str, Any]],
    incident_text: str,
    domain: str | None = None,
) -> dict[str, Any]:
    prediction_map = {row["horse_no"]: row for row in prediction_rows}
    candidate = prediction_map.get(actual_row["horse_no"])
    if not candidate:
        return {
            "horse_no": actual_row["horse_no"],
            "horse_name": actual_row["horse_name"],
            "placing": actual_row["placing"],
            "verdict": "資料不足",
            "reason": "現有 scoring CSV 找不到此馬，代表 archive / analysis 輸出不完整。",
            "suggestion_theme": "general",
            "suggestion_text": "先補齊 scoring / archive artifacts，再評估是否屬模型問題。",
        }

    strengths, weaknesses = summarize_factors(candidate, domain)
    theme, theme_text = derive_improvement_theme(candidate)
    third_score = prediction_rows[2]["composite_score"] if len(prediction_rows) >= 3 else None
    gap = None if third_score is None else round(float(third_score) - float(candidate["composite_score"] or 0.0), 3)
    incident = incident_excerpt(incident_text, actual_row["horse_name"], actual_row["horse_no"])
    incident_signals = extract_incident_signals(incident)

    # 呢度嘅馬全部係「實際跑入前三但模型冇揀」。佢受阻都照樣上名，代表模型低估得
    # 更多，唔係寬恕理由 —— 舊版將佢標做「可寬恕」，10-25 沙田 19 匹漏馬有 6 匹嘅
    # 模型失誤就咁被遮咗。寬恕只適用於模型揀咗但跑唔入前三嘅馬（見
    # analyse_race_incidents）。
    if candidate["derived_rank"] <= 6 and (gap is None or gap <= 3.0):
        verdict = "模型有訊號但低估"
        reason = "其實模型已經將呢匹馬放喺前列邊緣，只係未能推入 Top 3，較似權重排序問題多過完全 miss。"
    else:
        verdict = "模型失誤"
        reason = "現有綜合戰力分未有足夠把呢匹馬推上前列，較似矩陣權重或 context factor 漏捉。"
    if incident_signals:
        verdict += "（受阻仍上名）"
        reason += f" 官方報告見到 {', '.join(incident_signals)}，但佢照樣跑入前三 —— 唔係寬恕理由，反而代表低估得更多。"

    evidence = "N/A" if gap is None else f"{gap:.2f} 分"
    hidden_signals = " / ".join(strengths[:2]) if strengths else "未見明顯隱藏訊號"
    weakness_text = " / ".join(weaknesses[:2]) if weaknesses else "未見清晰短板"

    return {
        "horse_no": actual_row["horse_no"],
        "horse_name": actual_row["horse_name"],
        "placing": actual_row["placing"],
        "predicted_rank": candidate["derived_rank"],
        "grade": candidate["grade"],
        "composite_score": candidate["composite_score"],
        "gap_to_model_top3": gap,
        "verdict": verdict,
        "reason": reason,
        "evidence_level": evidence,
        "hidden_signals": hidden_signals,
        "weaknesses": weakness_text,
        "suggestion_theme": theme,
        "suggestion_text": theme_text,
        "incident_excerpt": incident,
    }


def analyse_race_incidents(
    platform: str,
    model_top3: list[dict[str, Any]],
    actual_top3: list[dict[str, Any]],
    incident_text: str,
) -> dict[str, Any]:
    if not incident_text:
        if platform == "au":
            return {
                "classification": "資料不足",
                "summary": "AU source 未抽到官方 stewards / incident note，今場只可用賽果同原分析檔覆盤。",
                "signals": [],
            }
        return {
            "classification": "無明顯事故",
            "summary": "今場未見可用 競賽事件報告內容。",
            "signals": [],
        }

    # 寬恕只可以用喺「模型揀咗但跑唔入前三」嘅馬。舊版將實際前三嘅事故都計埋，
    # 仲會喺搵唔到逐駒段落時用成份報告，結果幾乎場場（連 Gold 場）都係「可寬恕」。
    placed = {row["horse_no"] for row in actual_top3}
    failed_picks = [row for row in model_top3 if row.get("horse_no") not in placed]
    if not failed_picks:
        return {
            "classification": "不適用",
            "summary": "模型頭三全部跑入前三，冇失手需要寬恕。",
            "signals": [],
        }
    matched_excerpts = [
        incident_excerpt(incident_text, row["horse_name"], row.get("horse_no"))
        for row in failed_picks
        if row.get("horse_name")
    ]
    matched_excerpts = [excerpt for excerpt in matched_excerpts if excerpt]
    signal_counter = Counter(extract_incident_signals(" ".join(matched_excerpts)))
    failed_text = "、".join(f"#{row['horse_no']} {row['horse_name']}" for row in failed_picks)
    if not signal_counter:
        return {
            "classification": "無明顯事故",
            "summary": f"跑唔入前三嘅模型頭三（{failed_text}）未見干擾 / 慢閘 / 外疊 / 獸醫等可歸因訊號。",
            "signals": [],
            "excerpt": matched_excerpts[:2],
        }

    top_signal = signal_counter.most_common(1)[0][0]
    mapping = {
        "interference": "可寬恕事故",
        "slow_start": "起步問題",
        "wide_run": "走位 / 位置消耗",
        "vet_issue": "健康 / 獸醫風險",
        "ride_issue": "部署 / 騎乘因素",
    }
    return {
        "classification": mapping.get(top_signal, "可寬恕事故"),
        "summary": f"跑唔入前三嘅模型頭三（{failed_text}）有 {top_signal} 記錄，呢部份失手具備寬恕基礎。",
        "signals": list(signal_counter.elements()),
        "excerpt": matched_excerpts[:2],
    }


def result_identities_match(platform, actual_rows, prediction_rows):
    if platform != "hkjc":
        return True
    _add_sys_path(PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_daily_auto")
    from hkjc_result_position import validate_horse_identities
    try:
        validate_horse_identities(actual_rows, {str(p["horse_no"]): p for p in prediction_rows})
        return True
    except (ValueError, TypeError, KeyError):
        return False


def build_race_performances(
    platform: str,
    meeting_stats: dict[str, Any],
    structured_results: dict[int, dict[str, Any]],
    prediction_rows: dict[int, list[dict[str, Any]]],
    target_races: set[int] | None = None,
) -> list[RacePerformance]:
    performances = []
    for race in meeting_stats.get("races", []):
        race_num = int(race["race_num"])
        if target_races and race_num not in target_races:
            continue

        actual_rows = structured_results.get(race_num, {}).get("results", [])
        if not actual_rows:
            # 冇賽果（腰斬、抽唔到）唔係失手：以前會當 Miss 兼寫「clean model failure」，
            # 2026-10-23 Ballarat 得 2 場有賽果，報告就話 7 場 Miss。
            continue
        actual_top3 = placed_rows(actual_rows)
        from eval_metrics import complete_top_three
        if not complete_top_three(actual_top3):
            continue
        prediction_list = prediction_rows.get(race_num, [])
        identity_picks = prediction_list or [{'horse_no': n, 'horse_name': name} for _, n, name in race.get('top_picks', [])[:3]]
        if not result_identities_match(platform, actual_rows, identity_picks):
            continue
        prediction_map = {row["horse_no"]: row for row in prediction_list}
        scratched_horse_numbers = scratched_numbers(structured_results.get(race_num, {}), prediction_list)
        if scratched_horse_numbers and prediction_list:
            prediction_list = [
                dict(row)
                for row in prediction_list
                if row["horse_no"] not in scratched_horse_numbers
            ]
            for idx, row in enumerate(prediction_list, start=1):
                row["derived_rank"] = idx
            prediction_map = {row["horse_no"]: row for row in prediction_list}
        model_top5 = [
            {
                "rank": row.get("derived_rank") or row.get("rank"),
                "horse_no": row["horse_no"],
                "horse_name": row["horse_name"],
                "grade": row.get("grade", ""),
                "composite_score": row.get("composite_score"),
            }
            for row in prediction_list[:5]
        ]
        model_top3 = []
        if prediction_list:
            model_top3 = [
                {
                    "rank": row.get("derived_rank") or row.get("rank"),
                    "horse_no": row["horse_no"],
                    "horse_name": row["horse_name"],
                    "grade": row.get("grade", ""),
                    "composite_score": row.get("composite_score"),
                }
                for row in prediction_list[:3]
            ]
        else:
            for rank, horse_no, horse_name in race.get("top_picks", [])[:3]:
                row = prediction_map.get(horse_no, {})
                model_top3.append(
                    {
                        "rank": rank,
                        "horse_no": horse_no,
                        "horse_name": horse_name,
                        "grade": row.get("grade", ""),
                        "composite_score": row.get("composite_score"),
                    }
                )
        actual_top3_view = [
            {
                "placing": row["placing"],
                "horse_no": row["horse_no"],
                "horse_name": row["horse_name"],
                "margin": row.get("margin"),
                "odds": row.get("odds"),
            }
            for row in actual_top3
        ]
        top5_nums = {row["horse_no"] for row in model_top5}
        top5_actual_top3_covered = [
            row for row in actual_top3_view if row["horse_no"] in top5_nums
        ]
        top5_actual_top3_missed = [
            row for row in actual_top3_view if row["horse_no"] not in top5_nums
        ]

        label = performance_label_from_rows(model_top5[:4], actual_top3_view)
        incident_text = structured_results.get(race_num, {}).get("incident_report", "")
        incident_analysis = analyse_race_incidents(platform, model_top3, actual_top3_view, incident_text)
        missed_horses = [
            analyse_missed_horse(row, prediction_list, incident_text, platform)
            for row in actual_top3
            if row["horse_no"] not in {pick["horse_no"] for pick in model_top3}
        ]
        from eval_metrics import race_metrics
        race_kpis = race_metrics([row["horse_no"] for row in model_top5],
                                 [row["horse_no"] for row in actual_top3_view],
                                 actual_pos={row["horse_no"]: row["placing"] for row in actual_top3_view})
        performances.append(
            RacePerformance(
                race_num=race_num,
                label=label,
                model_top3=model_top3,
                model_top5=model_top5,
                actual_top3=actual_top3_view,
                actual_rows=actual_rows,
                prediction_rows=prediction_list,
                top5_actual_top3_hits=len(top5_actual_top3_covered),
                top5_actual_top3_covered=top5_actual_top3_covered,
                top5_actual_top3_missed=top5_actual_top3_missed,
                winner_in_model_top5=race_kpis["winner_in_top5"],
                missed_actual_top3=missed_horses,
                incident_analysis=incident_analysis,
            )
        )
    return performances


def summarize_label_distribution(races: list[RacePerformance]) -> dict[str, int]:
    counts = Counter(race.label for race in races)
    return {label: counts.get(label, 0) for label in ("Gold", "Good", "Pass", "1 Hit", "Miss")}


def summarize_shortlist_metrics(races: list[RacePerformance]) -> dict[str, Any]:
    total = len(races)
    if not total:
        return {
            "races": 0,
            "top5_3plus": 0,
            "top5_2plus": 0,
            "winner_in_top5": 0,
            "avg_actual_top3_in_top5": 0.0,
            "top5_3plus_rate": 0.0,
            "top5_2plus_rate": 0.0,
            "winner_in_top5_rate": 0.0,
        }

    top5_3plus = sum(1 for race in races if race.top5_actual_top3_hits >= 3)
    top5_2plus = sum(1 for race in races if race.top5_actual_top3_hits >= 2)
    winner_in_top5 = sum(1 for race in races if race.winner_in_model_top5)
    avg_hits = sum(race.top5_actual_top3_hits for race in races) / total
    return {
        "races": total,
        "top5_3plus": top5_3plus,
        "top5_2plus": top5_2plus,
        "winner_in_top5": winner_in_top5,
        "avg_actual_top3_in_top5": round(avg_hits, 3),
        "top5_3plus_rate": round(top5_3plus / total * 100, 1),
        "top5_2plus_rate": round(top5_2plus / total * 100, 1),
        "winner_in_top5_rate": round(winner_in_top5 / total * 100, 1),
    }


def normalize_metrics(raw: dict[str, Any]) -> dict[str, Any]:
    if "Champion" in raw:
        return {
            "meetings": raw.get("meetings", 0),
            "races": raw.get("races", 0),
            "champion": raw.get("Champion", 0),
            "gold": raw.get("Gold", 0),
            "good": raw.get("Good", 0),
            "pass": raw.get("Minimum", 0),
            "order_issue": raw.get("Order Issue", 0),
            "mrr": raw.get("MRR", 0.0),
            "avg_top4_hits": raw.get("Avg Top4 Hits", 0.0),
        }
    return {
        "meetings": raw.get("meetings", 0),
        "races": raw.get("races", 0),
        "champion": raw.get("champion", 0),
        "gold": raw.get("gold", 0),
        "good": raw.get("good", 0),
        "pass": raw.get("min_threshold", 0),
        "order_issue": raw.get("order_issue", 0),
        "mrr": raw.get("mrr", 0.0),
        "avg_top4_hits": raw.get("avg_top4_hits", 0.0),
    }


def diff_metrics(candidate: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    return {
        key: round(float(candidate.get(key, 0)) - float(baseline.get(key, 0)), 4)
        for key in ("champion", "gold", "good", "pass", "order_issue", "mrr", "avg_top4_hits")
    }


def extract_au_race_labels(details: list[dict[str, Any]]) -> dict[str, str]:
    labels = {}
    for meeting in details:
        meeting_name = meeting.get("meeting", "")
        for race in meeting.get("races_detail", []):
            key = f"{meeting_name} / R{race.get('race_num')}"
            label = performance_label_from_rows(
                [{"horse_no": pick[1]} for pick in race.get("top_picks", [])[:4]],
                [{"horse_no": row[1], "placing": row[0]} for row in race.get("actual_top3", [])],
            )
            labels[key] = label
    return labels


def extract_hkjc_race_labels(race_records: list[dict[str, Any]], model_name: str) -> dict[str, str]:
    labels = {}
    for record in race_records:
        model = (record.get("models") or {}).get(model_name)
        if not model:
            continue
        top4 = [{"horse_no": horse_no} for horse_no in model.get("picks", [])[:4]]
        actual_top3 = [{"horse_no": horse_no, "placing": pos} for horse_no, pos in (record.get("actual_pos") or {}).items() if 1 <= pos <= 3]
        label = performance_label_from_rows(top4, actual_top3)
        labels[f"{Path(record.get('meeting', '')).name} / R{record.get('race')}"] = label
    return labels


def compare_label_maps(baseline: dict[str, str], candidate: dict[str, str]) -> tuple[list[str], list[str]]:
    helped = []
    worsened = []
    for key, baseline_label in baseline.items():
        candidate_label = candidate.get(key)
        if candidate_label is None:
            continue
        delta = label_rank(candidate_label) - label_rank(baseline_label)
        if delta > 0:
            helped.append(key)
        elif delta < 0:
            worsened.append(key)
    return helped[:3], worsened[:3]


def pick_best_candidate(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        rows,
        key=lambda item: (
            item["delta"]["pass"],
            item["delta"]["good"],
            item["delta"]["champion"],
            -item["delta"]["order_issue"],
            item["delta"]["mrr"],
            item["delta"]["avg_top4_hits"],
        ),
        reverse=True,
    )


def meaningful_candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if row["helped_examples"]
        or any(float(row["delta"].get(key, 0.0)) > 0 for key in ("champion", "gold", "good", "pass", "mrr", "avg_top4_hits"))
        or float(row["delta"].get("order_issue", 0.0)) < 0
    ]


def run_au_backtests(meeting_dir: Path) -> list[dict[str, Any]]:
    archive_root = DOMAIN_ARCHIVES["au"]
    overall_started = time.perf_counter()
    print(f"🔍 AU backtests: scanning archive candidates for {meeting_dir.name}", flush=True)
    baseline_run_review = _import_au_review()
    baseline_started = time.perf_counter()
    baseline_report = baseline_run_review(archive_root, mode="recomputed")
    baseline = normalize_metrics(baseline_report["current_live"])
    baseline_labels = extract_au_race_labels(baseline_report["details"])
    print(
        "✅ AU backtests: recomputed baseline ready "
        f"({baseline['races']} races, {time.perf_counter() - baseline_started:.2f}s)",
        flush=True,
    )

    suggestions = []
    class_variants, class_runner = _import_au_class_shadow()
    for variant_name in ("class_venue_weight_soft",):
        stage_started = time.perf_counter()
        print(f"🔍 AU backtests: running {variant_name}", flush=True)
        result = class_runner(archive_root, variant_name, class_variants[variant_name])
        metrics = normalize_metrics(result["current_live"])
        delta = diff_metrics(metrics, baseline)
        candidate_labels = extract_au_race_labels(result["details"])
        helped, worsened = compare_label_maps(baseline_labels, candidate_labels)
        print(f"✅ AU backtests: {variant_name} finished ({time.perf_counter() - stage_started:.2f}s)", flush=True)
        suggestions.append(
            {
                "name": result["variant"],
                "description": SUGGESTION_DESCRIPTIONS.get(result["variant"], result["variant"]),
                "metrics": metrics,
                "delta": delta,
                "helped_examples": helped,
                "worsened_examples": worsened,
                "source": "au_class_normalization_shadow_test",
            }
        )

    bundle_variants, bundle_runner = _import_au_shadow_bundle()
    stage_started = time.perf_counter()
    print("🔍 AU backtests: running bundle_recommended", flush=True)
    result = bundle_runner(archive_root, "bundle_recommended", bundle_variants["bundle_recommended"])
    metrics = normalize_metrics(result["current_live"])
    delta = diff_metrics(metrics, baseline)
    candidate_labels = extract_au_race_labels(result["details"])
    helped, worsened = compare_label_maps(baseline_labels, candidate_labels)
    print(f"✅ AU backtests: bundle_recommended finished ({time.perf_counter() - stage_started:.2f}s)", flush=True)
    suggestions.append(
        {
            "name": result["variant"],
            "description": SUGGESTION_DESCRIPTIONS.get(result["variant"], result["variant"]),
            "metrics": metrics,
            "delta": delta,
            "helped_examples": helped,
            "worsened_examples": worsened,
            "source": "au_shadow_bundle_benchmark",
        }
    )

    print(f"✅ AU backtests complete ({time.perf_counter() - overall_started:.2f}s)", flush=True)
    return pick_best_candidate(meaningful_candidates(suggestions))[:3]


def run_hkjc_backtests(meeting_dir: Path) -> list[dict[str, Any]]:
    """Retired 2026-10-10. The archive review replays through a path with known
    lookahead (no race_date on old Logic), scores on the v1 metrics and returned
    the same hard-coded draw-tiebreak candidates every day. Suggestions now come
    from `hkjc_eval_harness.py` + Stage 4 v3 via the hypothesis queue."""
    return []


def _legacy_run_hkjc_backtests(meeting_dir: Path) -> list[dict[str, Any]]:
    hkjc = _import_hkjc_review()
    review = hkjc["run_review"](
        [hkjc["get_analysis_archive_root"]()],
        hkjc["get_season_results_roots"](),
        hkjc["get_season_csvs"](),
        include_races=True,
    )
    race_records = review.get("race_records") or []
    model_roles = review.get("model_roles") or {}
    model_summary = review.get("model_summary") or {}
    meeting_name = meeting_dir.name
    meeting_summary = (review.get("meeting_summary") or {}).get(meeting_name) or {}
    meeting_models = meeting_summary.get("models") or {}
    baseline_name = "published_mainline" if meeting_models.get("published_mainline") and model_summary.get("published_mainline") else "current_live"
    baseline_metrics = normalize_metrics(model_summary.get(baseline_name) or {})
    baseline_labels = extract_hkjc_race_labels(race_records, baseline_name)

    suggestions = []
    for model_name, metrics_raw in model_summary.items():
        if model_name in {"current_live", "published_mainline", "previous_calibrated"}:
            continue
        if model_roles.get(model_name) != "experimental":
            continue
        metrics = normalize_metrics(metrics_raw)
        delta = diff_metrics(metrics, baseline_metrics)
        candidate_labels = extract_hkjc_race_labels(race_records, model_name)
        helped, worsened = compare_label_maps(baseline_labels, candidate_labels)
        meeting_delta = {}
        if meeting_models.get(model_name):
            meeting_metrics = normalize_metrics(meeting_models[model_name])
            baseline_meeting_metrics = normalize_metrics(meeting_models.get(baseline_name) or {})
            meeting_delta = diff_metrics(meeting_metrics, baseline_meeting_metrics)
        suggestions.append(
            {
                "name": model_name,
                "description": SUGGESTION_DESCRIPTIONS.get(model_name, model_name),
                "metrics": metrics,
                "delta": delta,
                "meeting_delta": meeting_delta,
                "helped_examples": helped,
                "worsened_examples": worsened,
                "source": "review_auto_weighting",
            }
        )

    return pick_best_candidate(meaningful_candidates(suggestions))[:3]


def summarize_meeting_strengths(races: list[RacePerformance]) -> list[str]:
    if not races:
        return ["未有可反映場次。"]
    counts = summarize_label_distribution(races)
    shortlist = summarize_shortlist_metrics(races)
    strengths = []
    if counts["Gold"] or counts["Good"]:
        strengths.append(f"前列排序有一定命中力，Gold/Good 合共有 {counts['Gold'] + counts['Good']} 場。")
    if counts["Pass"]:
        strengths.append(f"至少 2/3 Top picks 入實際前三的場次有 {counts['Pass']} 場。")
    if shortlist["top5_2plus"]:
        strengths.append(
            f"Top 5 shortlist 有 {shortlist['top5_2plus']}/{shortlist['races']} 場包到至少兩匹實際前三，"
            f"平均每場包 {shortlist['avg_actual_top3_in_top5']} 匹。"
        )
    if not strengths:
        strengths.append("今次 meeting 幾乎冇明顯命中優勢，強項主要只剩個別單場細節。")
    return strengths


def summarize_meeting_failures(races: list[RacePerformance]) -> list[str]:
    misses = [race for race in races if race.label == "Miss"]
    one_hits = [race for race in races if race.label == "1 Hit"]
    lines = []
    if misses:
        lines.append(f"完全 Miss 場次有 {len(misses)} 場，代表綜合戰力分前列排序仍有結構性落差。")
    if one_hits:
        lines.append(f"只有 1 Hit 的場次有 {len(one_hits)} 場，通常屬排序未夠準而唔係完全冇訊號。")
    if not lines:
        lines.append("今次未見大規模崩盤，主要係零碎排序微誤差。")
    return lines


def race_verdict(race: RacePerformance) -> str:
    if race.label in {"Gold", "Good"}:
        return "達標"
    classification = race.incident_analysis.get("classification")
    if classification in {"無明顯事故", "資料不足", "不適用"}:
        return "偏向 clean model failure" if race.label in {"Miss", "1 Hit"} else "部份命中，失手冇事故可歸因"
    return "失手有部份可歸因於模型首選嘅賽事事故"


def render_markdown_report(
    platform: str,
    meeting_dir: Path,
    results_file: Path,
    race_performances: list[RacePerformance],
    backtests: list[dict[str, Any]],
    evaluated_version: str | None = None,
    attribution_lines: list[str] | None = None,
    no_result_races: list[int] | None = None,
) -> str:
    distribution = summarize_label_distribution(race_performances)
    shortlist = summarize_shortlist_metrics(race_performances)
    reflected_races = ", ".join(str(race.race_num) for race in race_performances) or "N/A"
    unresulted = sorted(set(no_result_races or ()))
    lines = [
        f"# Unified {DOMAIN_LABELS[platform]} Race Reflector Report",
        "",
        "## Workflow Summary",
        f"- Domain: `{DOMAIN_LABELS[platform]}`",
        f"- Meeting: `{meeting_dir.name}`",
        f"- 評估版本: {evaluated_version or '目錄現行版本（未揀賽前快照）'}",
        f"- Reflected races: `{reflected_races}`",
        *([f"- 未能評估（賽果缺失、殘缺或身份不符）、唔計入表現: `{', '.join(str(r) for r in unresulted)}`"] if unresulted else []),
        f"- Results file: `{results_file.name}`",
        f"- Approval gate: **任何 improvement suggestion 只供審批，不會自動改 code / matrix。**",
        "",
        "## Meeting Performance Summary",
        f"- Gold: {distribution['Gold']}",
        f"- Good: {distribution['Good']}",
        f"- Pass: {distribution['Pass']}",
        f"- 1 Hit: {distribution['1 Hit']}",
        f"- Miss: {distribution['Miss']}",
        f"- Top 5 包齊實際前三: {shortlist['top5_3plus']}/{shortlist['races']} ({shortlist['top5_3plus_rate']}%)",
        f"- Top 5 包至少兩匹實際前三: {shortlist['top5_2plus']}/{shortlist['races']} ({shortlist['top5_2plus_rate']}%)",
        f"- 冠軍在模型 Top 5: {shortlist['winner_in_top5']}/{shortlist['races']} ({shortlist['winner_in_top5_rate']}%)",
        f"- 平均每場 Top 5 包實際前三匹數: {shortlist['avg_actual_top3_in_top5']}",
        "",
        "## What The Model Did Well",
    ]
    lines.extend(f"- {item}" for item in summarize_meeting_strengths(race_performances))
    lines.extend(["", "## What The Model Missed"])
    lines.extend(f"- {item}" for item in summarize_meeting_failures(race_performances))

    for race in race_performances:
        model_top3_text = ", ".join(
            f"#{row['horse_no']} {row['horse_name']}" for row in race.model_top3
        ) or "N/A"
        model_top5_text = ", ".join(
            f"#{row['horse_no']} {row['horse_name']}" for row in race.model_top5
        ) or "N/A"
        actual_top3_text = ", ".join(
            f"{row['placing']}. #{row['horse_no']} {row['horse_name']}" for row in race.actual_top3
        ) or "N/A"
        lines.extend(
            [
                "",
                f"## Race {race.race_num}",
                f"- Performance label: **{race.label}**",
                f"- Model Top 3: {model_top3_text}",
                f"- Model Top 5 shortlist: {model_top5_text}",
                f"- Actual Top 3: {actual_top3_text}",
                f"- Top 5 shortlist coverage: {race.top5_actual_top3_hits}/3 actual Top 3; winner in Top 5: {'Yes' if race.winner_in_model_top5 else 'No'}",
                f"- Incident / forgiveness: **{race.incident_analysis.get('classification', 'N/A')}** — {race.incident_analysis.get('summary', 'N/A')}",
            ]
        )
        if race.top5_actual_top3_missed:
            missed_top5_text = ", ".join(
                f"#{row['horse_no']} {row['horse_name']}" for row in race.top5_actual_top3_missed
            )
            lines.append(f"- Actual Top 3 outside model Top 5: {missed_top5_text}")
        if race.incident_analysis.get("excerpt"):
            for excerpt in race.incident_analysis["excerpt"]:
                lines.append(f"- Incident excerpt: {excerpt}")
        if not race.missed_actual_top3:
            lines.append("- Missed Top 3 horses: 無。模型 Top 3 已全中實際前三。")
        else:
            lines.append("- Missed Top 3 horses:")
            for missed in race.missed_actual_top3:
                lines.append(
                    f"  - #{missed['horse_no']} {missed['horse_name']}: {missed['verdict']}。"
                    f" 原模型排第 {missed.get('predicted_rank', 'N/A')}，"
                    f" 隱藏訊號 `{missed.get('hidden_signals', 'N/A')}`，"
                    f" 短板 `{missed.get('weaknesses', 'N/A')}`。"
                )
                lines.append(f"  - 原因: {missed['reason']}")
                lines.append(f"  - 落後模型第三名: {missed.get('evidence_level', 'N/A')}")
                lines.append(f"  - 建議測試方向: {missed.get('suggestion_text', 'N/A')}")
                if missed.get("incident_excerpt"):
                    lines.append(f"  - Incident / notes excerpt: {missed['incident_excerpt']}")
        lines.append(f"- Race verdict: {race_verdict(race)}")

    lines.extend(attribution_lines or [])
    lines.extend(["", "## Backtested Improvement Suggestions"])
    if not backtests and platform == "hkjc":
        lines.append("- 舊式「全庫 backtest 建議」已停用（2026-10-10）：佢經有前視嘅回放、用 v1 指標，"
                     "而且每日都出同一批寫死嘅候選。改善建議改由 `hkjc_eval_harness.py` + Stage 4 v3 "
                     "判決，失誤先累積入假設佇列，夠樣本先開實驗。")
    elif not backtests:
        lines.append("- 今次未有可用 backtest candidate。")
    else:
        for candidate in backtests:
            metrics = candidate["metrics"]
            delta = candidate["delta"]
            meeting_delta = candidate.get("meeting_delta") or {}
            consistency = "較一致" if len(candidate["helped_examples"]) >= len(candidate["worsened_examples"]) else "有 overfit 風險"
            lines.append(f"- **{candidate['name']}**: {candidate['description']}")
            lines.append(
                f"  - 全庫: Champion {metrics['champion']} ({delta['champion']:+.0f}), Gold {metrics['gold']} ({delta['gold']:+.0f}), "
                f"Good {metrics['good']} ({delta['good']:+.0f}), Pass {metrics['pass']} ({delta['pass']:+.0f}), "
                f"Order Issue {metrics['order_issue']} ({delta['order_issue']:+.0f}), MRR {metrics['mrr']:.4f} ({delta['mrr']:+.4f})"
            )
            if meeting_delta:
                lines.append(
                    f"  - 今場 / meeting replay: Champion {meeting_delta.get('champion', 0):+.0f}, Good {meeting_delta.get('good', 0):+.0f}, "
                    f"Pass {meeting_delta.get('pass', 0):+.0f}, Order Issue {meeting_delta.get('order_issue', 0):+.0f}, "
                    f"MRR {meeting_delta.get('mrr', 0):+.4f}"
                )
            lines.append(f"  - Consistency: {consistency}")
            lines.append(
                f"  - Helped examples: {', '.join(candidate['helped_examples']) if candidate['helped_examples'] else '未見明顯改善例子'}"
            )
            lines.append(
                f"  - Worse examples: {', '.join(candidate['worsened_examples']) if candidate['worsened_examples'] else '未見明顯轉差例子'}"
            )
            lines.append("  - Status: **只供審批，未實裝。**")

    lines.extend(
        [
            "",
            "## Recommended Next Step",
            "- 先審核今份反射報告與 backtest evidence。",
            "- 如你批准某個 suggestion，我哋先會再做 code / matrix 更新。",
            "- 無批准之前，最終排名仍以現行 `綜合戰力分` 排序結果為準，唔會有任何 override。",
        ]
    )
    return "\n".join(lines) + "\n"


def build_json_summary(
    platform: str,
    meeting_dir: Path,
    results_file: Path,
    races: list[RacePerformance],
    backtests: list[dict[str, Any]],
    report_path: Path,
) -> dict[str, Any]:
    return {
        "platform": platform,
        "meeting_dir": str(meeting_dir),
        "results_file": str(results_file),
        "report_path": str(report_path),
        "meeting_summary": summarize_label_distribution(races),
        "shortlist_summary": summarize_shortlist_metrics(races),
        "races": [
            {
                "race_num": race.race_num,
                "label": race.label,
                "model_top3": race.model_top3,
                "model_top5": race.model_top5,
                "actual_top3": race.actual_top3,
                "top5_actual_top3_hits": race.top5_actual_top3_hits,
                "top5_actual_top3_covered": race.top5_actual_top3_covered,
                "top5_actual_top3_missed": race.top5_actual_top3_missed,
                "winner_in_model_top5": race.winner_in_model_top5,
                "missed_actual_top3": race.missed_actual_top3,
                "incident_analysis": race.incident_analysis,
            }
            for race in races
        ],
        "backtests": backtests,
    }


def _hkjc_dimension_attribution(meeting_dir: Path, analysis_dir: Path,
                                structured_results: dict[int, dict[str, Any]],
                                race_filter: set[int] | None,
                                record_ledger: bool = True) -> list[str]:
    """逐維度歸因 + 寫入跨賽日假設佇列。失敗只會少咗一節，唔會令覆盤失敗。"""
    try:
        sys.path.insert(0, str(SHARED_ROOT))
        from live_record_exclusions import is_excluded
        if is_excluded("hkjc", meeting_dir):
            return ["", "## 逐維度歸因", "- 此賽日 live 紀錄已排除，未作歸因。"]
        import dimension_attribution as attribution

        placings = {race: {row["horse_no"]: row["placing"] for row in data.get("results") or []}
                    for race, data in structured_results.items() if not race_filter or race in race_filter}
        rows = attribution.attribute_meeting(analysis_dir, placings)
        ledger = meeting_dir.parent / attribution.LEDGER_NAME
        if record_ledger:
            attribution.write_ledger(ledger, meeting_dir.name, rows)
        lines = attribution.render_markdown(rows, attribution.queue_summary(ledger))
        if not record_ledger:
            note = "- ⚠️ 未找到開跑前快照，本次歸因只顯示喺當日報告，唔會寫入跨賽日假設佇列。"
            if len(lines) >= 2:
                lines.insert(2, note)
            else:
                lines.append(note)
        return lines
    except Exception as exc:  # noqa: BLE001 — report must still be written
        return ["", "## 逐維度歸因（邊個維度令模型錯）", f"- ⚠️ 歸因失敗：{type(exc).__name__}: {exc}"]


def _hkjc_record_rail_bias(meeting_dir: Path) -> None:
    """賽道配置 → 當日偏差 ledger（EXP-20261010-14）。失敗只印警告。"""
    try:
        sys.path.insert(0, str(HKJC_REFLECTOR_SCRIPTS))
        import hkjc_rail_bias_ledger as rail_ledger

        print(f"✅ Rail-bias ledger: {rail_ledger.record(meeting_dir)} races")
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️ Rail-bias ledger 失敗：{type(exc).__name__}: {exc}")


def write_reflected_evaluation_summary(meeting_dir: Path, races: list[RacePerformance],
                                      evaluated_version: str | None) -> Path:
    """Replace the pre-race `evaluation_summary.json` with the reflector's labels.

    The HKJC auto orchestrator writes this file before the races, so it used to
    sit at `evaluated_race_count: 0` with every KPI at 0 next to a reflector
    report saying Gold 3 (2026-10-25 Sha Tin).  Pre-race fields are kept; the
    KPIs become the canonical exclusive labels (Gold = capture-at-4).
    """
    path = meeting_dir / "evaluation_summary.json"
    try:
        summary = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, json.JSONDecodeError):
        summary = {}
    from eval_metrics import race_metrics
    distribution = summarize_label_distribution(races)
    summary.update({
        "status": "reflected",
        "evaluated_version": evaluated_version,
        "evaluated_race_count": len(races),
        "kpi_definition": "eval_metrics.exclusive_label（Gold = 實際頭三全部喺模型頭四）",
        "kpis": {
            "gold": distribution["Gold"],
            "good": distribution["Good"],
            "pass": distribution["Pass"],
            "one_hit": distribution["1 Hit"],
            "miss": distribution["Miss"],
            "champion": sum(
                1 for race in races
                if race.model_top3 and race.actual_top3
                and race_metrics([row["horse_no"] for row in race.model_top3],
                                 [row["horse_no"] for row in race.actual_top3],
                                 actual_pos={row["horse_no"]: row["placing"] for row in race.actual_top3})["champion"]
            ),
        },
        "race_labels": {str(race.race_num): race.label for race in races},
    })
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def run_unified_reflector(
    platform: str,
    meeting_ref: str | None = None,
    meeting_dir: str | Path | None = None,
    results_file: str | Path | None = None,
    results_url: str | None = None,
    target_races: list[int] | None = None,
    report_path: str | Path | None = None,
    force_extract: bool = False,
    skip_backtest: bool = False,
) -> dict[str, Any]:
    if platform not in {"au", "hkjc"}:
        raise SystemExit("❌ platform 必須係 `au` 或 `hkjc`。")

    resolved_meeting_dir = resolve_meeting_dir(platform, meeting_ref=meeting_ref, meeting_dir=meeting_dir)
    resolved_results_file = Path(results_file).resolve() if results_file else ensure_results_file(
        platform,
        resolved_meeting_dir,
        results_url,
        force_extract=force_extract,
    )

    print(f"✅ Using meeting dir: {resolved_meeting_dir}")
    print(f"✅ Using results file: {resolved_results_file}")

    analysis_dir = resolved_meeting_dir
    evaluated_version = None
    has_prerace_snapshot = False
    if platform in {"hkjc", "au"}:
        snapshot, created, post, deployment = _prerace_selection(resolved_meeting_dir, platform)
        if platform == "hkjc" and post is None:
            raise SystemExit("❌ 無法核實賽前快照：缺少首場開跑時間，跳過評分")
        if snapshot is not None:
            has_prerace_snapshot = True
            sealed_ok = SealedSnapshot(snapshot).verify()  # 下面幾個 reader 都讀呢個資料夾
            analysis_dir = snapshot
            if platform == "au":
                evaluated_version = (f"賽前快照 `{snapshot.parent.name}/{snapshot.name}`（建立 "
                                     f"{created.astimezone(post.tzinfo):%m-%d %H:%M} 悉尼；截止 11:30 悉尼）")
            else:
                evaluated_version = (f"賽前快照 `{snapshot.parent.name}/{snapshot.name}`（建立 "
                                     f"{created.astimezone(HKT):%m-%d %H:%M} HKT；第一場 "
                                     f"{post.astimezone(HKT):%H:%M} HKT）" if post else f"賽前快照 `{snapshot.name}`")
                if deployment:
                    at, _, source = deployment
                    evaluated_version += f"；已核實賽前部署（{source} {at.astimezone(HKT):%m-%d %H:%M:%S} HKT）"
                else:
                    evaluated_version += "；⚠️ 未能核實賽前部署，沿用開跑前最新快照"
        else:
            evaluated_version = ("⚠️ 搵唔到開跑前嘅快照 —— 評緊目錄現行版本，可能係開跑後重評，"
                                 "唔可以當賽前表現")
            sealed_ok = True
        if not sealed_ok:
            evaluated_version += "；舊快照冇 SHA，未能核實內容"
        print(f"✅ Evaluated version: {evaluated_version}")

    run_stats = _import_reflector_auto_stats()
    meeting_stats = run_stats(str(analysis_dir), str(resolved_results_file))
    if meeting_stats.get("error"):
        raise SystemExit(f"❌ reflector_auto_stats 失敗: {meeting_stats['error']}")

    structured_results = load_structured_results(platform, resolved_results_file)
    prediction_rows = official_prediction_rows(analysis_dir, platform)   # 覆盤跟已發佈（正式）排名
    race_filter = set(target_races) if target_races else None
    races = build_race_performances(
        platform,
        meeting_stats,
        structured_results,
        prediction_rows,
        target_races=race_filter,
    )
    reflected = {race.race_num for race in races}
    no_result_races = [
        int(race["race_num"]) for race in meeting_stats.get("races", [])
        if int(race["race_num"]) not in reflected and (not race_filter or int(race["race_num"]) in race_filter)
    ]
    attribution_lines = None
    if platform == "hkjc":
        attribution_lines = _hkjc_dimension_attribution(
            resolved_meeting_dir, analysis_dir, structured_results, race_filter,
            record_ledger=has_prerace_snapshot,
        )
        _hkjc_record_rail_bias(resolved_meeting_dir)
    backtests = [] if skip_backtest else (run_au_backtests(resolved_meeting_dir) if platform == "au" else run_hkjc_backtests(resolved_meeting_dir))

    final_report_path = Path(report_path).resolve() if report_path else default_report_path(platform, resolved_meeting_dir)
    final_report_path.parent.mkdir(parents=True, exist_ok=True)
    final_report_path.write_text(
        render_markdown_report(platform, resolved_meeting_dir, resolved_results_file, races, backtests,
                               evaluated_version=evaluated_version, attribution_lines=attribution_lines,
                               no_result_races=no_result_races),
        encoding="utf-8",
    )
    print(f"✅ Unified reflector report written: {final_report_path}")
    if platform == "hkjc":
        write_reflected_evaluation_summary(resolved_meeting_dir, races, evaluated_version)

    return build_json_summary(
        platform,
        resolved_meeting_dir,
        resolved_results_file,
        races,
        backtests,
        final_report_path,
    )
