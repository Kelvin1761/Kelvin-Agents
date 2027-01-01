#!/usr/bin/env python3
"""獨立核實：今日賽事分析咗未？上咗 dashboard 未？唔得就補、補唔到就嗌。

⚠️ **要獨立過個排程 process 先有意義。** 現有嘅補救（補發、補覆盤、補抽）全部住喺
排程自己入面 —— 個 run 早死、crash、或者根本冇開（部機瞓咗、launchd 出事、鎖俾
人霸住），就冇任何嘢會發現。2026-08-05 至 08-10 三次多日空白，每次都係「有嘢
失敗咗，而冇人去問今日到底出咗未」。

判斷一律睇**實物**，唔睇 log：live JSON 有冇今日場次，本機有冇評分檔。一個報
「成功」嘅 run log 已經呃過我哋兩次。

自愈只做一件事：**由本機已評分嘅場次重建再發佈**（唔出網、成本低、唔會同人爭）。
「分析根本冇做」修唔到 —— 嗰個要抽幾百版，唔應該由一個 healthcheck 靜靜咁觸發，
所以出通知畀人決定。
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[3]))

from odds_quality import (  # noqa: E402
    has_snapshot, misfiled_snapshots, snapshot_day, split_unopened_markets, starter_count)

LIVE_URL = "https://wongchoi-dashboard.pages.dev/dashboard-data.json"
RUNNER = HERE / "run_au_daily_schedule.sh"
JT_COVERAGE_MIN = float(os.environ.get("WC_AU_HEALTH_JT_MIN", "0.80"))
MORNING_ODDS_READY_HOUR = int(os.environ.get("WC_AU_MORNING_ODDS_READY_HOUR", "11"))



# Cloudflare Pages 拒收任何超過 25 MiB 嘅單一檔案。2026-10-31 snapshot 去到
# 25.7–26.9 MiB，16 個 AU 場次只上咗 9 個；「逼近上限」警告由 10-27 起已經
# 喺 run log 出現，但淨係寫 log，冇人睇到。所以 live snapshot 一過上限 60% 就
# 喺健康通知出聲 —— 打包之後一個 17 場次嘅星期六係 11 MiB，到 15 MiB 即係有
# 嘢喺度只增唔減，要喺爆之前搵出嚟。
CLOUDFLARE_ASSET_LIMIT = 25 * 1024 * 1024
SNAPSHOT_HEADROOM_WARN = float(os.environ.get("WC_SNAPSHOT_HEADROOM_WARN", "0.60"))
_live_snapshot_bytes: int | None = None


def read_live_dashboard() -> dict | None:
    """⚠️ 一定要繞開 CDN cache，否則會攞到舊副本而誤判成「冇發佈」。"""
    global _live_snapshot_bytes
    url = f"{LIVE_URL}?cb={int(datetime.now().timestamp() * 1000)}"
    req = urllib.request.Request(url, headers={
        "User-Agent": "WongChoi-Healthcheck/1.0",
        "Cache-Control": "no-cache, max-age=0", "Pragma": "no-cache"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
        d = json.loads(body)
    except Exception:  # noqa: BLE001
        return None
    _live_snapshot_bytes = len(body)
    return d if isinstance(d, dict) else None


def snapshot_headroom_advisories(size: int | None = None) -> list[str]:
    """Live snapshot 對住 Cloudflare 單檔上限嘅餘裕；唔夠就預警。"""
    size = _live_snapshot_bytes if size is None else size
    if not size or size < CLOUDFLARE_ASSET_LIMIT * SNAPSHOT_HEADROOM_WARN:
        return []
    return [f"dashboard snapshot {size / 1048576:.1f} MiB，已用 Cloudflare 單檔 25 MiB "
            f"上限嘅 {size / CLOUDFLARE_ASSET_LIMIT:.0%} —— 再大啲就會有場次被拒發佈"
            f"（2026-10-31 就係咁漏咗 7 個場次）。睇 deploy log 嘅「最大嘅部份」"]


def live_odds_issues(day: str, *, payload=None) -> list[str]:
    if payload is None:
        payload = read_live_dashboard()
    if payload is None:
        return ["live dashboard odds 未能核實（讀取失敗）"]
    # 同 run 嘅判斷一樣（一樣嘢只准一個標準）：整個場次未開盤唔算問題
    import au_daily_schedule as S
    return split_unopened_markets(payload, day, started=S.dashboard_odds_unobtainable)[0]



def unopened_markets(day: str, payload) -> list[str]:
    """成個場次未開盤而其他場次抓價正常（同 run、live_odds_issues 同一個判斷）。"""
    if payload is None:
        return []
    import au_daily_schedule as S
    return split_unopened_markets(payload, day, started=S.dashboard_odds_unobtainable)[1]


def au_venues_today(day: str, *, observation=None) -> set[str] | None:
    """今日應該有邊幾個澳洲馬場（Sportsbet API，curl 得到，唔使瀏覽器）。"""
    try:
        import au_daily_schedule as S

        class _Quiet:
            def warn(self, *a, **k): pass
            def step(self, *a, **k): pass
            def retry(self, *a, **k): pass
            data: dict = {}

        try:
            by_day = S.events_by_day(S.api_next_events(_Quiet()))
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            by_day = {}
        # 全場取消（每場 statusCode 'B'）冇嘢好分析，唔算「應該有」。
        venues = {v for v, slot in (by_day.get(day) or {}).items()
                  if slot.get("status_codes") != [S.ABANDONED_STATUS]}
        # NextEvents 只有最近約 30 場 —— 後面嘅場次（2026-10-26 Newcastle）唔喺
        # 度，用佢做「應該有咩」會令漏咗嘅場次睇落似冇漏。AllRacing 有成日名單。
        opts = {'observation': observation} if observation is not None else {}
        for name in S.api_day_meetings(_Quiet(), day, **opts):
            if not any(S._venue_key(name) == S._venue_key(v) for v in venues):
                venues.add(name)
        return venues
    except Exception:  # noqa: BLE001
        return None


def local_scored(day: str) -> dict[str, int]:
    """{venue: 已評分場數}，本機（未歸檔）嗰批。"""
    from wongchoi_paths import AU_RACING

    out = {}
    for d in Path(AU_RACING).glob(f"{day} *"):
        if not d.is_dir():
            continue
        venue = re.sub(r"\s+Race\s+[\d\-]+$", "", d.name[11:]).strip()
        out[venue] = len(list(d.glob("Race_*_Auto_Analysis.md")))
    return out


def _has_nonempty(paths) -> bool:
    return any(path.exists() and path.is_file() and path.stat().st_size > 0
               for path in paths)


def _require_morning_odds(day: str, now: datetime | None = None) -> bool:
    """09:15 checks run before the 10:00 refresh; 11:00 checks must enforce it."""
    now = now or datetime.now().astimezone()
    today = now.date().isoformat()
    return day < today or (day == today and now.hour >= MORNING_ODDS_READY_HOUR)


MORNING_TAGS = ("morning-refresh", "morning-rebuild")


def is_current_day_odds_snapshot(key: str, day: str) -> bool:
    """Whether an odds key proves a price was captured on the race day.

    A meeting first discovered by the 10:00 catch-up path is labelled
    ``analysis`` because it is a full initial build. Its timestamp is still a
    race-day price and must not be reported as last night's price. An overnight
    ``analysis`` timestamp remains invalid for this check.
    """
    return snapshot_day(key) == day


def local_quality_issues(day: str, *, root: Path | None = None,
                         require_morning: bool | None = None, unopened=()) -> list[str]:
    """Verify real per-race artifacts, provenance and time-appropriate odds freshness."""
    if root is None:
        from wongchoi_paths import AU_RACING
        root = Path(AU_RACING)
    if require_morning is None:
        require_morning = _require_morning_odds(day)

    issues: list[str] = []
    for folder in sorted(root.glob(f"{day} *")):
        if not folder.is_dir():
            continue
        match = re.search(r"\sRace\s+1-(\d+)$", folder.name)
        if not match:
            issues.append(f"{folder.name}：folder 名解析唔到預期場數")
            continue
        expected = int(match.group(1))
        odds_path = folder / "odds_history.json"
        try:
            odds = json.loads(odds_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            odds = {}

        missing_artifacts: list[str] = []
        stale_odds: list[int] = []
        missing_odds: list[int] = []
        missing_going_audit: list[int] = []
        unavailable_official_going: list[int] = []
        for race in range(1, expected + 1):
            required = {
                "Racecard": folder.glob(f"* Race {race} Racecard.md"),
                "Formguide": folder.glob(f"* Race {race} Formguide.md"),
                "Facts": folder.glob(f"* Race {race} Facts.md"),
                "Logic": [folder / f"Race_{race}_Logic.json"],
                "Analysis": [folder / f"Race_{race}_Auto_Analysis.md"],
                "Scoring": [folder / f"Race_{race}_Auto_Scoring.csv"],
            }
            for label, paths in required.items():
                if not _has_nonempty(paths):
                    missing_artifacts.append(f"R{race} {label}")

            snapshots = (odds.get(str(race)) or {}) if isinstance(odds, dict) else {}
            starters = starter_count(folder, race)   # ≤4 匹冇位置盤，同排程同一口徑
            if not has_snapshot(snapshots, field_size=starters):
                missing_odds.append(race)
            if require_morning and not has_snapshot(snapshots, day=day, field_size=starters):
                stale_odds.append(race)

            logic = folder / f"Race_{race}_Logic.json"
            try:
                payload = json.loads(logic.read_text(encoding="utf-8"))
                race_analysis = payload.get("race_analysis") or {}
                refresh = race_analysis.get("going_refresh")
                stored_going = str(race_analysis.get("going") or "").strip()
            except (OSError, ValueError, AttributeError):
                refresh = None
                stored_going = ""
            # going_refresh 係 10:00 早更用最新官方 going 重評分時先寫入。
            # 晚更完成至 11:00 deadline 之前冇 audit 係正常生命週期，唔係資料壞。
            if require_morning and logic.exists() and not refresh:
                if stored_going and stored_going.lower() != "unknown":
                    missing_going_audit.append(race)
                else:
                    unavailable_official_going.append(race)

        # 賠率快照入錯場（odds_quality 統一判斷）。硬證據 = 已被落注單跳過；軟證據 = 要人核對。
        if isinstance(odds, dict):
            for race_key, snap_key, why in misfiled_snapshots(folder, odds):
                if snap_key.startswith(day):
                    issues.append(f"{folder.name} R{race_key}：賠率快照 {snap_key.split('|')[-1]} 疑似入錯場（{why}）")
        if missing_artifacts:
            issues.append(f"{folder.name}：輸出唔齊（{', '.join(missing_artifacts[:8])}"
                          + ("…" if len(missing_artifacts) > 8 else "") + "）")
        # 空歷史同抓價失敗無法區分；直到有來源成功嘅證據先可以豁免。
        if missing_odds:
            issues.append(f"{folder.name}：未有可用 win/place odds "
                          f"R{','.join(map(str, missing_odds))}（來源未提供或抽取未完成）")
        if stale_odds:
            issues.append(f"{folder.name}：11:00 後仍冇 morning odds "
                          f"R{','.join(map(str, stale_odds))}")
        if missing_going_audit:
            issues.append(f"{folder.name}：going_refresh audit 缺 "
                          f"R{','.join(map(str, missing_going_audit))}")
        if unavailable_official_going:
            issues.append(f"{folder.name}：官方 going 未有資料 "
                          f"R{','.join(map(str, unavailable_official_going))}")

        summary = folder / "Meeting_Summary.md"
        try:
            text = summary.read_text(encoding="utf-8")
        except OSError:
            text = ""
        coverage = re.search(
            r"Jockey/trainer LY tokens filled:\s*(\d+);\s*missing:\s*(\d+)", text)
        if coverage:
            filled, missing = map(int, coverage.groups())
            total = filled + missing
            ratio = filled / total if total else 0.0
            if ratio < JT_COVERAGE_MIN:
                issues.append(f"{folder.name}：騎練資料覆蓋 {ratio:.1%} "
                              f"低過門檻 {JT_COVERAGE_MIN:.0%}")
    return issues


def blend_health(day: str, *, log_dir: Path | None = None) -> list[dict]:
    """賽日各班混合需求；同班同場重試以最後一次為準。純診斷，唔觸發補發或警報。"""
    from collections import Counter
    from au_run_summary import BLEND_REASONS, blend_outcomes
    target = date.fromisoformat(day)
    rows = []
    for started in (target - timedelta(days=1), target):
        for path in sorted((log_dir or HERE / "logs").glob(f"run-*-{started:%Y%m%d}T*.json")):
            try:
                steps = json.loads(path.read_text(encoding="utf-8"))["steps"]
                blend = [s for s in steps if s.get("step") == "model-blend"
                         and s["meeting"].startswith(day + " ")]
                outcomes = list(blend_outcomes(blend).values())
                uncounted = [s["meeting"] for s in blend if s["result"] == "error" and not s["wanted"]]
                deferred = Counter(BLEND_REASONS[s["result"]] for s in blend if s["result"] in
                                   {"no_time", "unknown_start", "own_start_near", "other_start_near", "budget"})
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                rows.append({"run": path.stem, "error": f"混合統計讀唔到：{exc}"})
                continue
            if outcomes or uncounted:
                reasons = Counter(BLEND_REASONS.get(code, BLEND_REASONS["receipt"]) for code in outcomes if code)
                row = {"run": path.stem, "wanted": len(outcomes), "used": outcomes.count(None),
                       "fallback": dict(reasons), "deferred_attempts": dict(deferred)}
                if uncounted:
                    row["error"] = "未能點算所需場次：" + "、".join(sorted(set(uncounted)))
                rows.append(row)
    return rows


def latest_step_issue(step_name: str, *, log_dir: Path | None = None) -> str | None:
    """Read the latest completed occurrence of a critical pipeline step."""
    log_dir = log_dir or (HERE / "logs")
    files = sorted(log_dir.glob("run-*.json"),
                   key=lambda path: path.stat().st_mtime, reverse=True)[:20]
    for path in files:
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for step in reversed(run.get("steps") or []):
            if step.get("step") != step_name or step.get("status") == "start":
                continue
            if step.get("status") not in ("ok", "deploy-skipped-no-change"):
                detail = step.get("detail") or step.get("first_error") or step.get("status")
                return f"{step_name} 最近狀態係 {step.get('status')}：{detail}"
            return None
    return f"搵唔到最近 {step_name} 完成記錄"


def latest_step(step_name: str, *, log_dir: Path | None = None) -> dict | None:
    """最近一次跑完（唔係 `start`）嘅 step 記錄。"""
    log_dir = log_dir or (HERE / "logs")
    files = sorted(log_dir.glob("run-*.json"),
                   key=lambda path: path.stat().st_mtime, reverse=True)[:20]
    for path in files:
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for step in reversed(run.get("steps") or []):
            if step.get("step") == step_name and step.get("status") != "start":
                return step
    return None


def _mirror_stat(path: Path):
    """Return stat, ``None`` for absent, or sentinel for inaccessible.

    Missing and TCC-denied are not the same fact.  Treating both as ``None``
    made a current `.latest` fallback look absent whenever File Provider denied
    stat, so healthcheck kept reporting a stale mirror after a successful run.
    """
    try:
        return path.stat()
    except FileNotFoundError:
        return None
    except OSError:
        return _MIRROR_STAT_UNKNOWN


_MIRROR_STAT_UNKNOWN = object()


def mirror_behind(day: str, *, root: Path | None = None,
                  mirror: Path | None = None) -> list[str] | None:
    """Drive 鏡像實物落後咗邊幾個檔。`None` = 睇唔到鏡像，答唔到。

    **睇實物，唔睇 log** —— 呢個係本檔開頭嗰條紀律，而鏡像檢查之前偏偏犯咗：
    佢報最近一個 mirror step 嘅狀態，所以一個朝早失敗、下午已經修好嘅 run，
    會一路嗌到下一個 run 覆蓋咗個 log 為止。2026-08-21 就係咁：10:27 嗰 run
    因為 TCC 冇授權而 `copied:0`，Kelvin 15:02 授咗 Full Disk Access，鏡像
    其實已經追返 —— 但體檢繼續照嗌同一句。
    """
    if mirror is None:
        from wongchoi_paths import AU_RACING_MIRROR
        if AU_RACING_MIRROR is None:
            return []
        mirror = Path(AU_RACING_MIRROR)
    if root is None:
        from wongchoi_paths import AU_RACING
        root = Path(AU_RACING)

    mirror_stat = _mirror_stat(mirror)
    if mirror_stat is None or mirror_stat is _MIRROR_STAT_UNKNOWN:
        return None

    # 鏡像名單只有一份真源，喺排程模組 —— 抄一份落嚟就一定有一日走樣。
    from au_daily_schedule import MIRRORED_ROOT_FILES

    sources: list[Path] = [root / name for name in MIRRORED_ROOT_FILES]
    for folder in sorted(root.glob(f"{day} *")):
        if folder.is_dir():
            sources.extend(sorted(folder.rglob("*")))

    behind: list[str] = []
    destination_unknown = False
    for src in sources:
        src_st = _mirror_stat(src)
        if (
            src_st is None
            or src_st is _MIRROR_STAT_UNKNOWN
            or not src.is_file()
            or src.name == ".DS_Store"
        ):
            continue
        rel = src.relative_to(root)
        canonical = mirror / rel
        # 個別檔寫唔入會退去 `.latest` 兄弟檔（睇 au_daily_schedule.atomic_copy2），
        # consumers 由 wongchoi_paths 取最新嗰份 —— 所以兩個名有一個夠新就算追到。
        latest = canonical.with_name(f"{canonical.stem}.latest{canonical.suffix}")
        destination_stats = (_mirror_stat(canonical), _mirror_stat(latest))
        if any(st is _MIRROR_STAT_UNKNOWN for st in destination_stats):
            destination_unknown = True
        if any(st is not None and st is not _MIRROR_STAT_UNKNOWN
               and st.st_size == src_st.st_size
               and int(st.st_mtime) >= int(src_st.st_mtime)
               for st in destination_stats):
            continue
        if any(st is _MIRROR_STAT_UNKNOWN for st in destination_stats):
            # We cannot prove absence or staleness. The latest run log remains
            # the fallback source of truth for this best-effort mirror.
            continue
        behind.append(str(rel))
    if behind:
        return behind
    return None if destination_unknown else []


def mirror_issue(day: str | None = None, *, log_dir: Path | None = None) -> str | None:
    """Drive 鏡像值唔值得嗌人。

    鏡像係 best-effort：本機係正本，Cloudflare 由本機發，所以鏡像斷咗**唔影響
    預測同發佈**，只係 Kelvin 同 Windows 機喺 Drive 邊會睇到舊版本。

    先問實物（`mirror_behind`）。睇唔到鏡像嗰陣才退去睇 log，而 log 只有「成步
    完全冇做到嘢」才算 —— 個別檔退去 `.latest` fallback 係設計之內，「263 個
    入咗、1 個用 fallback」報上去只係製造雜訊，而雜訊嘅代價就係下次真出事嗰下
    冇人再睇。
    """
    if day is not None:
        behind = mirror_behind(day)
        if behind is not None:
            if not behind:
                return None
            sample = "、".join(behind[:3]) + ("…" if len(behind) > 3 else "")
            return f"Drive 鏡像落後 {len(behind)} 個檔（{sample}）"

    step = latest_step("mirror", log_dir=log_dir)
    if step is None:
        return "搵唔到最近 mirror 完成記錄"
    status = step.get("status")
    if status in ("ok", "not-configured"):
        return None
    copied, failed = step.get("copied") or 0, step.get("failed") or 0
    if copied and not step.get("gave_up"):
        return None  # 大部分入咗，個別檔退咗去 fallback —— best-effort 做到嘢。
    detail = step.get("first_error") or step.get("reason") or status
    return f"Drive 鏡像今次冇更新到任何檔（{status}，失敗 {failed} 個）：{detail}"


def morning_odds_gaps(day: str, *, root: Path | None = None) -> list[str]:
    """指定日期有邊啲場次由頭到尾冇攞過早更賠率快照。

    ⚠️ 同 `local_quality_issues` 嗰個 `stale_odds` 檢查**唔係重複**，分別喺三點，
    而三點都係 2026-08-27 至 08-29 靜靜過咗嘅原因：

      * **唔理時間。** `_require_morning_odds` 喺 `day == today` 而未夠 11:00 就
        直接放行，所以 02:30 同 09:15 兩程體檢由設計上唔會睇。一日得 11:00 嗰程
        一次機會。
      * **搵埋 Archive。** 原檢查淨係行 live root，場次一入 Archive 就再查唔到，
        即係事後永遠追唔返。
      * **可以查尋日。** `main()` 一次只查一日；11:00 嗰程冇跑到、或者 `check()`
        喺 in-progress／unknown／unpublished 早退，嗰日就冇任何嘢驗過賠率。

    點解值得補：嗰三日 control plane 將 10:00 早更當 `duplicate_skipped` 跳過
    （`heal()` 霸咗 canonical slot，已修），於是「落注單（當朝定價）」出嘅其實係
    前一晚嘅價，而張單本身睇唔出。實測嗰三日 5.5% 注落咗喺冇出賽嘅馬，有早更嘅
    日子只係 1.5%。呢個係「報成功但乜都冇做」嗰類故障 —— 一定要靠實物（快照個
    tag）去驗，唔可以信 run 嘅 status。
    """
    if root is None:
        from wongchoi_paths import AU_RACING  # noqa: PLC0415
        root = Path(AU_RACING)
    root = Path(root)
    seen: dict[str, Path] = {}
    for base in (root, root / "Archive"):
        try:
            folders = sorted(base.glob(f"{day} *"))
        except OSError:
            continue
        for folder in folders:
            if folder.is_dir():
                seen.setdefault(folder.name, folder)

    gaps: list[str] = []
    for name, folder in sorted(seen.items()):
        try:
            odds = json.loads((folder / "odds_history.json")
                              .read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(odds, dict) or not odds:
            continue
        keys = {key for snaps in odds.values()
                if isinstance(snaps, dict) for key in snaps}
        tags = {key.partition("|")[2] for key in keys}
        if tags and not any(is_current_day_odds_snapshot(key, day) for key in keys):
            gaps.append(f"{name}：由頭到尾冇早更快照（"
                        f"{'、'.join(sorted(t for t in tags if t))}）"
                        " —— 嗰日張落注單用緊前一晚嘅價")
    return gaps


def yesterday_odds_advisories(day: str) -> list[str]:
    """尋日嘅早更到底跑咗未 —— 補返「一日得一次機會」嗰個窿。

    做 advisory 唔做 blocking 係刻意：嗰日已經完咗，補唔到，而 `degraded` 係
    留返畀「今日仲救得到」嘅嘢。但一定要出聲，因為呢個係排程靜靜失效嘅唯一證據。
    """
    try:
        prev = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    except ValueError:
        return []
    return morning_odds_gaps(prev)


MOBILE_RETENTION_DAYS = 10     # Sportsbet AllRacing 只回溯約 11 日（EXP-20261124-21），留 1 日餘量
MOBILE_STALE_HOURS = 36
MOBILE_MIN_SHARE = 0.8


def _yesterday_fetch_pending(day: str, status_path: Path | None = None) -> bool:
    """尋日嘅手機分段要今朝 04:30 job 先抓；今日嗰次未開始就唔應該報尋日抓唔齊（12-22 02:00 誤報）。"""
    path = status_path or (HERE / "work" / "au-mobile-sectionals-fetch.json")
    try:
        started = json.loads(path.read_text(encoding="utf-8")).get("started_at") or ""
        return started[:10] < day
    except (OSError, ValueError, AttributeError):
        return False


def mobile_sectionals_advisories(day: str, *, root: Path | None = None,
                                 status_path: Path | None = None,
                                 now: datetime | None = None) -> list[str]:
    """手機逐駒分段抓取（EXP-20261116-20）有冇斷。

    呢份數據**過咗約 11 日就永遠補唔返**（Sportsbet 只保留咁耐），而段速 leaf 要靠逐日累積先有覆蓋
    （2026-11-24 只有 6% 馬有抓到嘅往績）。所以抓取停咗、或者某日抓唔齊，要喺仲救得返嘅時候出聲。
    做 advisory 唔做 blocking：今日嘅預測同發佈唔靠佢。
    """
    sys.path.insert(0, str(HERE.parent / "au_wong_choi_auto" / "scripts"))
    try:
        import au_mobile_sectionals as ams  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return [f"手機分段檢查載入唔到（{type(exc).__name__}）"]
    out: list[str] = []
    now = now or datetime.now()
    path = status_path or (HERE / "work" / "au-mobile-sectionals-fetch.json")
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = None
    if not status:
        out.append("手機分段抓取冇狀態檔 —— 04:30 job 可能冇跑（過咗約 11 日嘅賽事就永遠補唔返）")
    else:
        try:
            finished = datetime.fromisoformat(status.get("finished_at") or status.get("started_at") or "")
            age_h = (now - finished).total_seconds() / 3600
        except ValueError:
            age_h = None
        if age_h is not None and age_h > MOBILE_STALE_HOURS:
            out.append(f"手機分段抓取 {age_h:.0f} 個鐘冇跑過（過咗約 11 日就永遠補唔返）")
        if status.get("state") not in ("ok", "page_cap", "outside_window", "window_closed"):
            out.append(f"手機分段抓取停咗：{status.get('state')}（{status.get('stop_reason') or '冇原因'}）")
    try:
        today = date.fromisoformat(day)
    except ValueError:
        return out
    store = ams.store_dir(root)
    for back in range(1, MOBILE_RETENTION_DAYS + 1):
        d = (today - timedelta(days=back)).isoformat()
        if d < ams.FORWARD_START:
            break
        if back == 1 and _yesterday_fetch_pending(day, status_path):
            continue
        wanted = len(ams.analysed_races(d, root))
        if not wanted:
            continue
        folder = store / d
        got = len(list(folder.glob("*.json.gz"))) if folder.exists() else 0
        if got < MOBILE_MIN_SHARE * wanted:
            left = MOBILE_RETENTION_DAYS + 1 - back
            out.append(f"手機分段 {d} 抓咗 {got}／{wanted} 場（分析場次），大約仲有 {left} 日可以補")
    return out


def mobile_coverage_advisories(day: str, *, root: Path | None = None,
                               status_path: Path | None = None) -> list[str]:
    """Recent seven completed race days; missing legacy records are informational."""
    try:
        today = date.fromisoformat(day)
    except ValueError:
        return ["⚠️ 手機分段 coverage 日期無效"]
    if root is None:
        from wongchoi_paths import AU_RACING
        root = Path(AU_RACING)
    folder = Path(root) / "AU_Mobile_Sectionals" / "_coverage"
    out, old = [], []
    for back in range(1, 8):
        d = (today - timedelta(days=back)).isoformat()
        path = folder / f"{d}.json"
        if back == 1 and _yesterday_fetch_pending(day, status_path):
            continue
        if d < "2026-12-16":
            old.append(d)
            continue
        if not path.exists():
            if d < "2026-12-16":
                old.append(d)
            else:
                out.append(f"⚠️ 手機分段 {d} 冇 coverage 記錄")
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            expected, missing = data["expected"], data["missing"]
            if not isinstance(expected, list) or not isinstance(missing, list):
                raise ValueError("invalid lists")
            rate = (len(expected) - len(missing)) / len(expected) if expected else None
            if missing or (rate is not None and rate < 0.9):
                out.append(f"⚠️ 手機分段 {d} 覆蓋 {rate:.0%}，缺 {len(missing)} 場"
                           if rate is not None else f"⚠️ 手機分段 {d} 缺 {len(missing)} 場")
            if data.get("expected_unknown") or data.get("unknown_status_count") or not expected:
                out.append(f"ℹ️ 手機分段 {d} 預期名單未明，未知狀態 {data.get('unknown_status_count', 0)} 場")
            if data.get("interrupted"):
                out.append(f"⚠️ 手機分段 {d} 抓取中斷")
        except (OSError, ValueError, KeyError, TypeError):
            out.append(f"⚠️ 手機分段 {d} coverage 讀取失敗")
    if old:
        out.append(f"ℹ️ 手機分段舊日子不評估 coverage：{'、'.join(old)}")
    return out


def current_sectional_advisories(day, *, root=None, now=None):
    """Today's already completed seals only. No changes to scores or recovery decisions."""
    from zoneinfo import ZoneInfo
    try:
        zone = ZoneInfo("Australia/Sydney")
        now = now or datetime.now(zone)
        if now.utcoffset() is None or now.astimezone(zone).date().isoformat() != day:
            return []
        scripts = str(HERE.parent / "au_wong_choi_auto" / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        import au_sectional_audit as audit
        if root is None:
            from wongchoi_paths import AU_RACING
            root = AU_RACING
        report = audit.current_sources(Path(root), day, now)
        lines = []
        if report["unverified"]:
            lines.append("今日有馬場嘅分段封存未能核實，未計入已核對場數。")
        parts = []
        if report["problems"]:
            parts.append(audit.source_summary(report["problems"]))
        if report["unused"]:
            parts.append(f"{report['unused']} 場評分時全場未用到分段頁")
        if partial := audit.partial_summary(report):
            parts.append(partial)
        if exposure := audit.input_summary(report):
            parts.append(exposure)
        if report.get("invalid_cells"):
            parts.append(f"異常分段 {report['invalid_cells']} 格，冇計入覆蓋")
        if report.get("input_error"):
            parts.append(f"{report['input_error']} 匹分段輸入讀取失敗")
        if report["mismatch"]:
            parts.append(f"{report['mismatch']} 匹評分時身份對唔上")
        if parts:
            lines.append(f"今日已封存 {report['sealed']} 場，" + "，".join(parts) + "。")
        return lines
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError):
        return ["今日分段來源核對未完成，請查封存同場次時間。"]


def _lpos_daily_coverage(root, day, at):
    """Verified, completed pre-race seals, using the same measure for every day."""
    scripts = str(HERE.parent / "au_wong_choi_auto" / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import au_sectional_audit as audit
    picked, info = audit.collect(root, day)
    sealed = [r for r in picked if r["seal"].completed is not None
              and r["seal"].completed <= at]
    return audit.coverage(sealed), info, len(sealed)


def _current_lpos_context(root, day, at, *, daily=None):
    """Latest completed per-race inputs. No forward denominator or results."""
    from zoneinfo import ZoneInfo
    if at.tzinfo is None or at.astimezone(ZoneInfo("Australia/Sydney")).date().isoformat() != day:
        return ""
    stats, info, sealed_count = daily or _lpos_daily_coverage(root, day, at)
    total = stats.get("horses", 0)
    if not total:
        return "今日未有可核實嘅逐場封存。"
    covered = stats.get("ok", 0)
    expected = info.get("expected")
    scope = str(sealed_count)
    if type(expected) is int and expected >= sealed_count:
        scope += f"/{expected}"
    lines = [f"今日已記錄場次中，核實 {scope} 場嘅最新賽前封存",
             f"{covered}/{total} 匹（{covered / total:.1%}）有可用數據"]
    if info.get("unverified_meeting") or info.get("duplicate_or_linked_meeting"):
        lines.append("另有馬場未能核實")
    for key, label in (("no_history", "欠合用往績"), ("no_prerace_page", "欠分段頁"),
                       ("identity_mismatch", "身份未對上"), ("input_error", "分段輸入讀取失敗")):
        if stats.get(key):
            lines.append(f"{stats[key]} 匹{label}")
    return "，".join(lines) + "。"


def lpos_coverage_advisories(day: str, *, root: Path | None = None) -> list[str]:
    """Completed seven Sydney days; missing verified seals are not zero coverage."""
    from zoneinfo import ZoneInfo
    try:
        from wongchoi_paths import AU_RACING
        root = Path(root or AU_RACING)
        end = date.fromisoformat(day)
        at = datetime.now(ZoneInfo("Australia/Sydney"))
        total = covered = 0
        missing = []
        for offset in range(7, 0, -1):
            d = (end - timedelta(days=offset)).isoformat()
            stats, _, _ = _lpos_daily_coverage(root, d, at)
            if not stats.get("horses", 0):
                missing.append(d)
                continue
            total += stats["horses"]
            covered += stats.get("ok", 0)
        missing_text = ("無可核實封存日子：" + "、".join(missing) + "；唔當零。") if missing else ""
        lines = []
        if not total:
            lines.append("ℹ️ 過去 7 個已完成日逐場最新賽前封存不足，未能核對末段及位置。" + missing_text)
        elif covered / total < 0.5:
            lines.append(f"⚠️ 末段 600 米配合餘 800 米位置，過去 7 個已完成日逐場最新賽前封存計，"
                         f"可用率 {covered / total:.1%}（{covered}/{total} 匹）低於 50%。" + missing_text)
        elif missing:
            lines.append("ℹ️ 過去 7 個已完成日逐場最新賽前封存計，" + missing_text)
        if at.date().isoformat() == day:
            try:
                daily = _lpos_daily_coverage(root, day, at)
                stats = daily[0]
                all_missing_page = (stats.get("horses", 0) > 0 and
                                    stats.get("no_prerace_page", 0) == stats["horses"])
                if lines or all_missing_page or stats.get("input_error"):
                    context = _current_lpos_context(root, day, at, daily=daily)
                    if context:
                        lines.append("ℹ️ " + context)
            except Exception:
                if lines:
                    lines.append("ℹ️ 今日逐場資料暫時未能核實。")
        return lines
    except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        return [f"⚠️ 末段及位置 7 日覆蓋讀取失敗：{type(exc).__name__}"]


def quality_issues(day: str, *, payload=None) -> tuple[list[str], list[str]]:
    """`(阻塞, best-effort)`。

    ⚠️ 兩者一定要分開。之前係同一個 list，所以一個 Drive 鏡像落後會出一句
    「資料品質未過」—— 個訊息本身就係錯嘅：本機係正本、Cloudflare 由本機發，
    鏡像落後影響唔到預測同發佈。報得比實際嚴重同報得比實際輕微一樣壞，因為兩樣
    都會令人開始唔信呢條通知。
    """
    odds = live_odds_issues(day) if payload is None else live_odds_issues(day, payload=payload)
    unopened = unopened_markets(day, payload)
    blocking = local_quality_issues(day, unopened=unopened) + odds
    for critical_step in ("data-contract", "ingest-results"):
        issue = latest_step_issue(critical_step)
        if issue:
            blocking.append(issue)

    advisories: list[str] = []
    issue = mirror_issue(day)
    if issue:
        advisories.append(issue)
    # 尋日嘅早更 —— 做 advisory 唔做 blocking，因為嗰日完咗補唔到，而 `degraded`
    # 要留返畀「今日仲救得到」嘅嘢。但一定要出聲：呢個係排程靜靜失效嘅唯一證據。
    advisories.extend(yesterday_odds_advisories(day))
    advisories.extend(snapshot_headroom_advisories())
    advisories.extend(mobile_sectionals_advisories(day))
    advisories.extend(mobile_coverage_advisories(day))
    advisories.extend(lpos_coverage_advisories(day))
    advisories.extend(current_sectional_advisories(day))
    return blocking, advisories


def heal_failure_detail(stdout: str, stderr: str) -> str:
    """Keep the domain error, rather than the tail of control-result JSON."""
    for line in reversed((stdout or "").splitlines()):
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        detail = payload.get("detail") or {}
        source = detail.get("source_payload") or {}
        errors = source.get("errors") or []
        messages = [f"{e.get('step', 'run')}: {e['message']}"
                    for e in errors if isinstance(e, dict) and e.get("message")]
        if messages:
            return "；".join(messages)[:600]
        reason = detail.get("error") or detail.get("stderr_tail")
        if reason:
            return str(reason)[-600:]
    return (stderr or stdout or "補發佈失敗，請查 run log")[-600:]


def heal() -> tuple[bool, str]:
    """由本機重建再發佈。唔出網抽頁，所以安全、快、唔會同排程爭資源。

    ⚠️ `--slot` 唔可以慳。control plane 見到 `--mode morning` 就會將個 run 釘落
    canonical slot `10:00`（`control_plane.FIXED_MODE_SLOTS`），**唔理實際幾點跑**。
    2026-08-27 至 08-29 三日實測：02:30 體檢叫嘅 `heal()` 攞咗
    `wc:au:run:<date>:morning:10:00` 呢條 idempotency key，於是同一次體檢跟住開
    嘅真補跑、同埋之後 10:00 嗰程 launchd 早更，兩個都變 `duplicate_skipped` ——
    即係當日唯一會補抽場次嘅兩條路都俾一次「重新發佈」封死咗。個補跑仲會 log
    「已自動開始一次補跑」，所以連通知都係報喜。

    每次體檢有自己嘅 slot（`heal-HH:MM`）：一日三次體檢各自有 manifest，互相唔
    撞，亦永遠唔會食到排程嗰兩格。
    """
    slot = f"heal-{datetime.now().strftime('%H:%M')}"
    try:
        r = subprocess.run([str(RUNNER), "morning", "--slot", slot, "--skip-refresh"],
                           capture_output=True, text=True, timeout=3600)
        ok = r.returncode in (0, 75)
        return ok, ((r.stdout or "")[-400:] if ok
                    else heal_failure_detail(r.stdout, r.stderr))
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def start_analysis_recovery(day: str) -> tuple[bool, str]:
    """今日完全冇分析時，受控地補開一次正常 morning pipeline。

    呢個唔係「見錯就亂 retry」：caller 已經用 live dashboard、Sportsbet 今日場次
    同本機評分檔三方確認係 `unanalysed`。同一日只開一次，而且 runner 自己仲有
    共用 flock、cache、circuit breaker、完整驗證同 Telegram 完場通知。
    """
    key = f"auto-analysis-{day}"
    if key in _attempted():
        return False, "今日已經自動補跑過一次，唔會無限重試"
    if run_in_progress():
        return False, "而家已有 AU run 跑緊"
    if not RUNNER.exists():
        return False, f"搵唔到 runner：{RUNNER}"

    out = HERE / "logs" / f"auto-recovery-{day}.out"
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        _mark(key)  # 開 process 前先記；crash 都唔會變成每次 healthcheck 再開一個。
        with out.open("w") as fh:
            # `--slot recovery`：同上面 `heal()` 一樣，唔可以佔住排程嗰格 10:00。
            # 呢度用一個**固定**名（唔加時間）係有意嘅 —— 補跑一日只應該開一次，
            # 個 manifest 就係 `autofix_attempted.json` 之外嘅第二道防線。
            subprocess.Popen(
                [str(RUNNER), "morning", "--slot", "recovery", "--today", day,
                 "--rounds", "3", "--round-gap", "420"],
                stdout=fh, stderr=fh, start_new_session=True)
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    return True, f"已開始 morning recovery；log：{out.name}"


def run_in_progress() -> bool:
    """而家有冇排程 run 跑緊。

    ⚠️ 冇呢個判斷嘅話，任何排喺個 run 完成之前嘅體檢都**必然**報「冇上線」——
    因為發佈本身就係最後一步 —— 跟住去補發佈，俾把鎖擋住，再send一條假警報。
    假警報係最快令人開始無視通知嘅嘢，而下一次真出事就係嗰個習慣害死你。

    用嗰把共用鎖做判斷，唔數 process：鎖住喺資料根，兩個 checkout 共用，而且
    正正就係「有人喺度郁緊呢批資料」嘅權威訊號。
    """
    import fcntl

    from wongchoi_paths import AU_RACING

    lock = Path(AU_RACING) / ".au_daily_schedule.lock"
    try:
        handle = lock.open("w")
    except OSError:
        return False
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    else:
        fcntl.flock(handle, fcntl.LOCK_UN)
        return False
    finally:
        handle.close()


ATTEMPTED = HERE / "logs" / "autofix_attempted.json"


def _attempted() -> set[str]:
    try:
        return set(json.loads(ATTEMPTED.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def _mark(name: str) -> None:
    seen = _attempted()
    seen.add(name)
    ATTEMPTED.parent.mkdir(parents=True, exist_ok=True)
    # 只留最近 40 個 —— 夠防重複，又唔會無限膨脹。
    ATTEMPTED.write_text(json.dumps(sorted(seen)[-40:]), encoding="utf-8")


@contextlib.contextmanager
def hold_scheduler_lock():
    """非阻塞揸住 AU scheduler 共用鎖；yield True 代表揸鎖成功，False 代表有嘢跑緊或鎖開唔到。"""
    import fcntl

    from wongchoi_paths import AU_RACING

    lock = Path(AU_RACING) / ".au_daily_schedule.lock"
    try:
        handle = lock.open("a+")
    except OSError:
        yield False
        return
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        yield False
        return
    try:
        yield True
    finally:
        try:
            fcntl.flock(handle, fcntl.LOCK_UN)
        finally:
            handle.close()


def recover_killed_evening(
    now: datetime | None = None,
    *,
    log_dir: Path | None = None,
    runner: Path | None = None,
    popen=None,
) -> tuple[str, str] | None:
    """檢查最近一次 evening／evening-analyse 有冇被中途殺（冇 finish 或 SIGTERM）。

    - 喺揸住 scheduler 共用鎖（非阻塞）期間一次過完成掃描、標記同 spawn 補跑，
      避免放鎖同 spawn 之間被另一個 run 插隊。
    - 補跑 run 自己帶住有界 `WC_AU_LOCK_WAIT_SECONDS`，等父程序放鎖後順利接手。
    - 已過窗口：唔自動補跑，回傳 `("alert", msg)` 交 caller 發 primary Telegram。
    """
    import au_daily_schedule as sched  # noqa: PLC0415

    current = now or datetime.now().astimezone()
    base = Path(log_dir) if log_dir is not None else HERE / "logs"
    with hold_scheduler_lock() as acquired:
        if not acquired:
            return None
        info = sched.classify_killed_evening_recovery(current, log_dir=base, attempted=_attempted())
        if info is None:
            return None
        path = info["path"]
        mode = info["mode"]
        review_day = info.get("review_day") or current.date().isoformat()
        reason_label = "SIGTERM" if info["reason"] == "sigterm" else "有 start 冇 finish"
        started = info.get("started_at") or "時間不明"
        _mark(path.name)
        if info["action"] == "rerun":
            exe = Path(runner) if runner is not None else RUNNER
            if not exe.exists():
                return (
                    "alert",
                    f"❌ AU {mode} 被中途殺（{path.name}，{reason_label}），搵唔到 runner 補跑：{exe}",
                )
            wait_seconds = (
                sched.EVENING_LOCK_WAIT_SECONDS
                if mode == "evening"
                else sched.LOCK_WAIT_SECONDS
            )
            child_env = {**os.environ, "WC_AU_LOCK_WAIT_SECONDS": str(wait_seconds)}
            out = base / f"killed-recovery-{mode}-{review_day}.out"
            try:
                out.parent.mkdir(parents=True, exist_ok=True)
                spawn = popen or subprocess.Popen
                with out.open("w") as fh:
                    spawn(
                        [str(exe), mode, "--slot", f"killed-recovery-{review_day}",
                         "--today", review_day],
                        stdout=fh, stderr=fh, start_new_session=True,
                        env=child_env,
                    )
            except Exception as exc:  # noqa: BLE001
                return (
                    "alert",
                    f"❌ AU {mode} 被中途殺（{path.name}，{reason_label}），自動補跑啟動失敗：{type(exc).__name__}: {exc}",
                )
            return (
                "rerun",
                f"🔄 AU {mode} 被中途殺（{path.name}，{reason_label}，開始：{started}）\n"
                f"仍喺當晚可補窗口內，已自動補跑一次；log：{out.name}",
            )
    return (
        "alert",
        f"❌ AU {mode} 被中途殺（{path.name}，{reason_label}，開始：{started}）\n"
        "已過當晚可補窗口，唔自動補跑，請用 /diag 或 /retry 跟進",
    )


def last_failed_run(*, not_after: datetime | None = None) -> tuple[Path, dict] | None:
    """最近一個未正常收尾而且未處理過嘅 run。

    `running` 但共用 flock 已經冇人持有 = process crash／被 kill，唔係仲做緊。
    放鎖後先開跑（`started_at` 或檔名時間 > `not_after`）嘅新 run 唔會被當死。
    """
    import au_daily_schedule as sched  # noqa: PLC0415

    files = sorted((HERE / "logs").glob("run-*.json"),
                   key=lambda p: p.stat().st_mtime, reverse=True)[:6]
    done = _attempted()
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        is_newer = (
            not_after is not None
            and sched._runlog_started_after(f, d, not_after)
        )
        if is_newer:
            if d.get("status") == "running":
                # 判斷時間後先開跑嘅新 run 正在執行，唔好當死亦唔好插手補救。
                return None
            continue
        if d.get("status") in ("failed", "partial", "running") and f.name not in done:
            return f, d
        if d.get("status") == "ok":
            # 之後有成功嘅 run，之前嗰個失敗已經冇意義。
            return None
    return None


def autofix_last_failure(*, not_after: datetime | None = None) -> str | None:
    """對得上已知模式先修，而且一個 run 只試一次。

    ⚠️ 兩道限制都係刻意：
      * **只修已知模式** —— 一個估出嚟嘅補救可以令情況變差，仲會遮蓋「呢個係新
        問題」呢個最重要嘅訊號。對唔上就淨係報告。
      * **一個 run 只試一次** —— 唔係嘅話，一個修唔到嘅問題會令每次體檢都重跑
        一次發佈，一日三次，而且每次都 send 一條通知。
    """
    import au_diagnose  # noqa: PLC0415

    with hold_scheduler_lock() as acquired:
        if not acquired:
            return None
        got = last_failed_run() if not_after is None else last_failed_run(not_after=not_after)
        if not got:
            return None
        path, run = got
        if run.get("status") == "running":
            _mark(path.name)
            started = run.get("started_at") or "時間不明"
            return (f"❌ AU 排程冇正常收尾（{path.name}）\n"
                    f"開始：{started}\n"
                    "run log 仲係 running，但共用鎖已經釋放 —— process 應該中途死亡，"
                    "請用 /diag 或 /retry 跟進")
        remedy = au_diagnose.remedy_for(run)
        if not remedy:
            return None
        _mark(path.name)
    if remedy != "republish":
        return f"⚠️ 認得個模式但唔識執行補救「{remedy}」 —— 要人睇"
    ok, detail = heal()
    after = check(date.today().isoformat())
    good = ok and after.get("state") in (
        "ok", "ok-with-advisories", "degraded", "in-progress"
    )
    head = "✅" if good else "❌"
    return (f"{head} 自動補救（{path.name}）\n"
            f"對上已知模式 → 重建並重新發佈\n"
            + ("今日場次已上線：" + "、".join(after.get("live") or [])
               if good else f"仲未修好：{detail[-200:]}"))


def post_heal_result(day: str, after: dict) -> tuple[int, str] | None:
    """Render a successful republish separately from remaining data quality."""
    state = after.get("state")
    if state not in ("ok", "ok-with-advisories", "degraded"):
        return None
    live = "、".join(after.get("live") or [])
    message = f"✅ AU 體檢 {day}\n已補發佈，今日場次全部上線：{live}"
    if state == "degraded":
        message += ("\n⚠️ 發佈成功，但資料品質仍未過：\n- "
                    + "\n- ".join(after.get("issues") or []))
        return 1, message
    advisories = after.get("advisories") or []
    if advisories:
        message += ("\nbest-effort 落後（唔影響預測同發佈）：\n- "
                    + "\n- ".join(advisories))
    return 0, message


def check_after_heal(day: str, *, heal_ok: bool, attempts: int = 6,
                     delay_seconds: float = 3.0) -> dict:
    """Recheck the public alias until Cloudflare edges converge after deploy.

    The deploy pipeline already polls the production alias, but Pages edges are
    not updated in lockstep: the next request can still land on an older edge.
    A single immediate read therefore cannot overturn a successful deploy.  We
    only retry states consistent with that propagation window; real data-quality
    and unanalysed states return immediately.
    """
    after = check(day)
    if not heal_ok:
        return after
    for _ in range(max(1, attempts) - 1):
        if after.get("state") not in ("unpublished", "unknown"):
            break
        time.sleep(max(0.0, delay_seconds))
        after = check(day)
    return after


def unresolved_post_heal_message(day: str, after: dict, *, heal_ok: bool,
                                 detail: str) -> str:
    """Render an unresolved post-heal state without leaking raw success JSON."""
    missing = "、".join(after.get("missing", [])) or "未能讀取場次名單"
    if heal_ok:
        return (f"⚠️ AU 體檢 {day}\n"
                "補發佈程序已成功收尾，但公開 dashboard 經多次查證仍未收斂。\n"
                f"暫時未能確認：{missing}\n"
                "系統會保留為驗證警告，唔會誤報成發佈失敗。")
    compact = " ".join((detail or "冇錯誤詳情").split())[:600]
    return (f"❌ AU 體檢 {day}\n補發佈真正失敗，仍未上線：{missing}\n"
            f"{compact}")


# 語料 CSV 嘅欄位級健康。呢個 CSV 唔影響今日發佈，但係檔位偏差表同幾個
# calibration 路徑嘅唯一輸入 —— 所以係 advisory，唔係 blocker。
#
# 呢一族缺陷已經中過兩次，兩次都係靜靜死：
#   2026-08-26  `Time` 欄     99% → 0%（`au_results_ingest` 硬寫空字串）
#   2026-08-31  `Barrier` 欄  99% → 0%（同一個硬寫，修 Time 時冇一齊掃）
# 兩次都係「檔案仍在、行數仲加、零錯誤」。所以要逐欄睇覆蓋率，唔係睇檔案存在。
# 2026-10-10：加 Weight／Jockey／Trainer —— 2026-09 起佢哋同 Barrier／Distance
# 一齊死（`sb_results_csv.FIELDS` 得 8 欄），而舊清單一條都冇覆蓋到。
CORPUS_COLUMNS = ("Barrier", "Distance", "Weight", "Jockey", "Trainer", "SP", "Pos")


def default_corpus_csv() -> Path:
    """語料 CSV 嘅正式路徑（同 `au_archive_calibrator` 同一個來源）。"""
    # HERE = .../au_racing/au_daily_auto → HERE.parent = .../au_racing
    scripts = HERE.parent / "au_wong_choi_auto" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from au_archive_calibrator import HISTORICAL_RESULTS_CSV
    return Path(HISTORICAL_RESULTS_CSV)
CORPUS_COLUMN_FLOOR = 0.90


def corpus_column_advisories(csv_path=None, *, recent_days: int = 60) -> list[str]:
    """最近 `recent_days` 日內，語料 CSV 每條關鍵欄嘅覆蓋率。

    只睇最近窗 —— 舊行由已退役嘅寫入路徑產生，覆蓋率天生唔同，混埋一齊算會
    令一條剛剛死掉嘅欄被歷史數據稀釋到睇唔出。
    """
    import csv as _csv
    from datetime import timedelta

    if csv_path is None:
        try:
            csv_path = default_corpus_csv()
        except Exception as exc:  # noqa: BLE001
            # 以前呢度靜靜回 `[]`，而路徑本身錯咗（`HERE.parents[1]` 指去
            # `skills/`），所以 production 由頭到尾冇檢查過 —— 2026-09 起語料
            # CSV 死咗 7 條欄五個星期都冇人知。搵唔到就要講出嚟。
            return [f"語料 CSV 覆蓋率檢查自己壞咗（{exc.__class__.__name__}: {exc}）"]
    csv_path = Path(csv_path)
    if not csv_path.exists():
        return [f"語料 CSV 唔存在：{csv_path.name}"]
    try:
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(_csv.DictReader(handle))
    except OSError as exc:
        return [f"語料 CSV 讀唔到（{exc.__class__.__name__}）：{csv_path.name}"]
    if not rows:
        return [f"語料 CSV 係空：{csv_path.name}"]
    dates = sorted({(r.get("Date") or "").strip() for r in rows if (r.get("Date") or "").strip()})
    if not dates:
        return [f"語料 CSV 冇日期欄：{csv_path.name}"]
    try:
        cutoff = (date.fromisoformat(dates[-1]) - timedelta(days=recent_days)).isoformat()
    except ValueError:
        cutoff = dates[max(0, len(dates) - recent_days)]
    recent = [r for r in rows if (r.get("Date") or "").strip() >= cutoff]
    if not recent:
        return []
    out = []
    for column in CORPUS_COLUMNS:
        if column not in rows[0]:
            out.append(f"語料 CSV 冇 `{column}` 欄")
            continue
        filled = sum(1 for r in recent if str(r.get(column) or "").strip())
        rate = filled / len(recent)
        if rate < CORPUS_COLUMN_FLOOR:
            out.append(
                f"語料 CSV `{column}` 欄最近 {recent_days} 日覆蓋 {rate:.0%}"
                f"（{filled}/{len(recent)} 行，下限 {CORPUS_COLUMN_FLOOR:.0%}）"
                f" —— 檔位偏差表同 calibration 會靜靜變薄"
            )
    return out


SHARED_SCRIPTS = HERE.parents[1] / "shared_racing" / "scripts"
DIGEST_MARKER = ".field_health_digest_last"


def weekly_field_health_digest(today: date | None = None, *, root: Path | None = None,
                               send=None) -> str | None:
    """每個 ISO 週發一次欄位健康 + 失手體檢摘要。已經發過就回 None。

    放喺 healthcheck 而唔係晚更：healthcheck 獨立過排程，晚更死咗都照發。
    記錄同摘要失敗只會 print，唔改 healthcheck 嘅退出碼 —— 摘要係資訊，唔係警報。
    """
    today = today or date.today()
    if root is None:
        from wongchoi_paths import AU_RACING
        root = Path(AU_RACING)
    year, week, _ = today.isocalendar()
    this_week = f"{year}-W{week:02d}"
    marker = Path(root) / DIGEST_MARKER
    try:
        if marker.read_text(encoding="utf-8").strip() == this_week:
            return None
    except OSError:
        pass
    if str(SHARED_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SHARED_SCRIPTS))
    import field_health
    import field_health_digest

    since = (today - timedelta(weeks=field_health.DEFAULT_RECORD_WEEKS)).isoformat()
    field_health.record("au", Path(root), since, field_health.ledger_path("au", Path(root)))
    text = field_health_digest.build("au", Path(root), today=today)
    if send is None:
        import au_notify
        send = au_notify.push
    send(text)
    marker.write_text(this_week + "\n", encoding="utf-8")
    return text


def _board_inputs(day, *, root=None):
    """Read the live board only once, then compare an independent schedule."""
    import au_daily_schedule as schedule
    import au_board_coverage as coverage
    from wongchoi_paths import AU_RACING
    payload = read_live_dashboard()
    if not isinstance(payload, dict) or not isinstance(payload.get("meetings"), list):
        return None, None, None, []
    if not isinstance(payload.get('races'), dict):
        return None, None, None, []
    today = []
    for m in payload['meetings']:
        if not isinstance(m, dict):
            return None, None, None, []
        try:
            if date.fromisoformat(m['date']).isoformat() != m['date']:
                return None, None, None, []
        except (KeyError, TypeError, ValueError):
            return None, None, None, []
        if m['date'] != day:
            continue
        if not isinstance(m.get('region'), str) or not m['region'].strip():
            return None, None, None, []
        if m['region'] == 'au':
            today.append(m)
    if (any(not isinstance(m.get('venue'), str) or not m['venue'].strip() for m in today)
            or len({schedule._venue_key(m['venue']) for m in today}) != len(today)):
        return None, None, None, []
    live = {m['venue'] for m in today}
    observation = {}
    discovered = au_venues_today(day, observation=observation)
    try:
        times = coverage.roster(observation, day)
    except (coverage.Incomplete, ValueError, TypeError, OSError, OverflowError, KeyError, AttributeError):
        # Existing scored folders can still expose a missing publication, but
        # NextEvents alone cannot establish whether an entire meeting is absent.
        return live, None, payload, ['未能核對今日全日賽程，場次完整度未確認']
    expected = {v for v, slot in times.items() if slot['races']}
    issues = []
    if discovered and {schedule._venue_key(v) for v in discovered} - {schedule._venue_key(v) for v in times}:
        issues.append('即將開跑名單有場地未見於全日賽程')
    try:
        live_keys = {schedule._venue_key(v) for v in live}
        missing = [v for v in expected if schedule._venue_key(v) not in live_keys]
        issues.extend(coverage.compare(day, times, payload, Path(root or AU_RACING), missing_live=missing))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        issues.append('公開頁與全日賽程未能逐場核對')
    return live, expected, payload, issues


def check(day: str, *, review_withdrawals=False) -> dict:
    if run_in_progress():
        note = {"state": "in-progress", "detail": "賽事資料更新緊，未核實整批發佈"}
        if review_withdrawals:
            try:
                import au_withdrawal_audit as withdrawals
                report = withdrawals.during_refresh(day, read_live_dashboard)
                if report:
                    note["withdrawals"] = report
                    message = withdrawals.message(report)
                    if message:
                        note["withdrawal_notice"] = message
            except Exception:
                note["withdrawal_notice"] = "更新期間未能核對官方退出表，請留意最新出馬名單。"
        return note
    import au_daily_schedule as schedule
    live_today, expect, payload, mismatches = _board_inputs(day)
    scored = local_scored(day)
    if live_today is None:
        return {"state": "unknown", "detail": "讀唔到 live dashboard"}
    live_keys = {schedule._venue_key(v) for v in live_today}
    if expect is None:
        # Keep local discrepancies for diagnosis, never use an unconfirmed card
        # to start analysis or publish a stale / cancelled meeting.
        possible = sorted(v for v in scored if schedule._venue_key(v) not in live_keys)
        return {"state": "degraded", "issues": mismatches or ["未能核對全日賽程"],
                "missing": possible, "publishable": [], "scored": scored,
                "live": sorted(live_today), "expected": None}
    missing_live = sorted(v for v in expect if schedule._venue_key(v) not in live_keys)
    if not missing_live:
        try:
            issues, advisories = quality_issues(day, payload=payload)
        except (OSError, KeyError, AttributeError, TypeError, ValueError, OverflowError):
            issues, advisories = ['未能核對本機資料或公開價格'], []
        issues = mismatches + issues
        advisories = list(advisories) + corpus_column_advisories()
        base = {"live": sorted(live_today), "expected": sorted(expect),
                "advisories": advisories}
        if issues:
            return {"state": "degraded", "issues": issues, **base}
        if review_withdrawals:
            try:
                import au_withdrawal_audit as withdrawals
                report = withdrawals.assess(day, payload)
                if report:
                    base["withdrawals"] = report
                    note = withdrawals.message(report)
                    if note:
                        base["withdrawal_notice"] = note
            except Exception:  # Separate advisory; never recover or publish on a scratchings lookup.
                base["withdrawal_notice"] = "未能核對官方退出表，請留意最新出馬名單。"
        if advisories or base.get("withdrawal_notice"):
            # 「best-effort 項目落後」唔係 degraded：發佈同資料都過關。照出通知
            # 講件事，但退出碼要係 0，唔可以令 ./健康.sh 見到個排程好似壞咗。
            return {"state": "ok-with-advisories", **base}
        return {"state": "ok", **base}
    if mismatches:
        return {"state": "degraded", "issues": mismatches, "missing": missing_live,
                "live": sorted(live_today), "expected": sorted(expect),
                "scored": scored, "publishable": []}
    # Only a fully matched local card and no other data issues allow republishing.
    scored_keys = {schedule._venue_key(k) for k, n in scored.items() if n > 0}
    publishable = [v for v in missing_live if schedule._venue_key(v) in scored_keys]
    unanalysed = sorted(set(missing_live) - set(publishable))
    return {"state": "unanalysed" if unanalysed else "unpublished", "unanalysed": unanalysed,
            "missing": missing_live, "publishable": publishable,
            "live": sorted(live_today), "expected": sorted(expect),
            "scored": scored}


def main(argv: list[str] | None = None) -> int:
    # Exit 1 is reserved for a completed check that found an issue.
    try:
        return _main(argv)
    except Exception:
        import traceback
        traceback.print_exc()
        return 2


def _main(argv):
    args = list(sys.argv[1:] if argv is None else argv)
    known = lambda a: a == "--recover-killed-evening-only" or re.fullmatch(r"\d{4}-\d{2}-\d{2}", a)
    if not all(map(known, args)):      # 打錯參數唔好當成正式體檢照跑照發訊息
        print("用法：au_healthcheck.py [YYYY-MM-DD] [--recover-killed-evening-only]（會真跑體檢、發 Telegram）")
        return 0 if {"-h", "--help"} & set(args) else 2

    def notify(text: str):
        try:
            import au_notify
            print("通知:", au_notify.push(text) or "冇出口")  # push 預設 primary
        except Exception as exc:  # noqa: BLE001
            print("通知送唔出:", exc)

    if args == ["--recover-killed-evening-only"]:
        killed = recover_killed_evening()
        if killed:
            kind, kmsg = killed
            print(kmsg)
            notify(kmsg)
            return 0 if kind == "rerun" else 1
        print("冇需要處理嘅被殺 evening run")
        return 0

    day = args[0] if args else date.today().isoformat()
    decision_at = datetime.now().astimezone()
    res = check(day, review_withdrawals=True)
    # 最後一轉日間體檢後仲有午更；翌朝照列尋日收市，唔會漏咗午後補跑。
    previous = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    for race_day in (previous, day):
        if blend := blend_health(race_day):
            res.setdefault("model_blend", {})[race_day] = blend
    print(json.dumps(res, ensure_ascii=False, indent=2))
    try:
        digest = weekly_field_health_digest()
        if digest:
            print(digest)
    except Exception as exc:  # noqa: BLE001
        print("欄位健康週報失敗（唔影響體檢）:", exc)

    try:
        return _handle_result(day, decision_at, res, notify)
    except Exception:
        affected = res.get("unanalysed") or res.get("missing") or []
        details = [*affected, *(res.get("issues") or [])]
        notify(f"⚠️ AU 體檢 {day}（{res['state']}）後續處理中斷" +
               ("\n" + "\n".join(details) if details else ""))
        raise


def _handle_result(day, decision_at, res, notify):
    def advisory_text() -> str:
        notice = res.get("withdrawal_notice")
        extra = "\n⚠️ " + notice if notice else ""
        if res.get("advisories"):
            extra += "\n其他資料提示\n- " + "\n- ".join(res["advisories"])
        return extra

    if res["state"] != "in-progress":
        killed = recover_killed_evening(now=decision_at)
        if killed:
            kind, kmsg = killed
            print(kmsg)
            notify(kmsg)
            if kind == "rerun":
                return 0

    if res["state"] in ("ok", "ok-with-advisories"):
        # 今日場次上晒線唔代表上一個 run 冇死喺第二度（例如剪走失敗、合併空殼）。
        fixed = autofix_last_failure(not_after=decision_at)
        if fixed:
            print(fixed)
            notify(fixed + advisory_text())
        elif res.get("withdrawal_notice"):
            notify(f"⚠️ AU 出馬名單待確認 {day}" + advisory_text())
        elif res.get("advisories"):
            notify(f"ℹ️ AU 體檢 {day}\n場次已上線、資料品質過關。"
                   + advisory_text())
        return 0
    if res["state"] == "in-progress":
        # Active work alone isn't a problem. Independent roster evidence matters.
        if res.get("withdrawal_notice"):
            notify(f"⚠️ AU 更新期間嘅出馬名單 {day}" + advisory_text())
        return 0
    if res["state"] == "degraded":
        missing_note = ("公開頁待核對：" + "、".join(res["missing"]) + "\n") if res.get("missing") else ""
        notify(f"⚠️ AU 體檢 {day}\n{missing_note}資料完整度未過，暫停自動補發佈\n- "
               + "\n- ".join(res.get("issues") or []) + advisory_text())
        return 1
    if res["state"] == "unknown":
        notify(f"⚠️ AU 體檢 {day}\n讀唔到 live dashboard —— 未能核實今日賽事有冇上線")
        return 1
    if res["state"] == "unanalysed":
        started, detail = start_analysis_recovery(day)
        if started:
            notify(f"🔄 AU 體檢 {day}\n未分析：{'、'.join(res.get('unanalysed') or res['missing'])}\n"
                   "已自動開始一次受保護補跑；完成後會再發分析／部署結果")
            return 0
        notify(f"❌ AU 體檢 {day}\n未分析：{'、'.join(res.get('unanalysed') or res['missing'])}\n"
               f"自動補跑冇開：{detail}\n需要人手處理")
        return 1

    notify(f"⚠️ AU 體檢 {day}\n分析做咗但冇上 dashboard：{'、'.join(res['publishable'])}\n"
           f"正在自動補發佈…")
    ok, detail = heal()
    after = check_after_heal(day, heal_ok=ok)
    published = post_heal_result(day, after)
    if published is not None:
        code, message = published
        notify(message)
        return code
    if after["state"] == "unanalysed":
        started, reason = start_analysis_recovery(day)
        if started:
            notify(f"🔄 AU 體檢 {day}\n補發佈後仍有未分析場次："
                   f"{'、'.join(after.get('missing', []))}\n已自動開始一次補跑")
            return 0
        detail = f"{detail}\n自動補跑冇開：{reason}"
    notify(unresolved_post_heal_message(
        day, after, heal_ok=ok, detail=detail))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
