#!/usr/bin/env python3
"""逐週欄位健康時間序列 —— 捉「慢慢死」嘅欄位。

點解要有呢個
------------
`data_contract.py` 係**發佈閘**：每個場次同一份 calibrate 好嘅基準比較，只攔死
欄位。佢捉唔到三類嘢：

1. **漸變**。佢唔留紀錄，所以「上個月 5% 冇證據、今個月 30%」睇唔到。
2. **evidence state**。engine 自己講明 exact 60 唔係可靠嘅完整性測試
   （`engine_core.py` `feature_evidence_state`）。一個 leaf 可以全部 fallback
   但分數唔係 60，`neutral_rate` 照樣靚。
3. **結果 CSV**。佢只讀 `Race_X_Logic.json`。`AU_Historical_Raw_Race_Results.csv`
   嘅 `Time` 由 99% 跌到 0%、之後 `Barrier`／`Weight` 又逐條死，全部係人手
   發現。2026-10-13 第一次跑呢個工具，即刻量到 live CSV 嘅 `Margin` 由
   2026-W35 起 0%（之前約 50%）。EXP-20261012-01 嘅修補工具只喺研究副本補過；
   `au_healthcheck.CORPUS_COLUMNS` 唔包 `Margin`／`Time`，所以一直冇警報。

所以呢度只做兩件事：

    --record   按 ISO 週將每個欄位嘅健康度寫入 <資料根>/<平台>_Field_Health.jsonl
               （同一個 (week, source, field) 重跑會覆蓋，唔會重複）
    --trend    將目標週同之前 4 週嘅中位數比較，出 degrading／dead／missing

**只出警告，永遠唔攔 deploy。** 攔 deploy 係 `data_contract --gate` 嘅工作。

Usage
-----
    python field_health.py --platform au --record                    # 重錄最近 8 週
    python field_health.py --platform au --record --since 2026-08-01 # backfill
    python field_health.py --platform au --trend
    python field_health.py --platform au --trend --week 2026-W35     # 回溯某一週
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data_contract as dc  # noqa: E402
import ledger_io  # noqa: E402

LAGGED_FIELDS = {("results_csv", "Time"): 3}

# 每個平台「一定要有紀錄」嘅 lagged 欄位：成個 series 冇紀錄 = 未判，唔係冇事。
# HKJC 冇量 results_csv（results_csv_path 淨係 AU），所以暫時冇預期欄位；將來量咗就喺度加。
EXPECTED_LAGGED = {"au": (("results_csv", "Time"),), "hkjc": ()}

SOURCES = ("leaf", "evidence", "provenance", "results_csv")

# 每週最少樣本先判。一個 5 場鄉郊場次唔係一個星期。
MIN_HORSES = 200
MIN_ROWS = 200
BASELINE_WEEKS = 4
MIN_BASELINE_WEEKS = 2
DEFAULT_RECORD_WEEKS = 8

# 門檻沿用 data_contract 嘅尺度，唔另外發明。
NEUTRAL_RISE = dc.NEUTRAL_SLACK            # 「冇證據」比例升 25pp
SPREAD_FLOOR_RATIO = dc.SPREAD_FLOOR_RATIO  # 散開度跌剩 40%
WEAK_RISE = dc.NEUTRAL_SLACK               # fallback／missing 比例升 25pp
PROVENANCE_RISE = dc.NEUTRAL_SLACK         # 單一來源比例升 25pp
FILL_DROP = 0.20                           # 結果 CSV 非空率跌 20pp
DEAD_HEALTHY_FLOOR = 0.50                  # 曾經 ≥50% 有值先叫得「死」

# 證據弱率跳升（degrading）但同一 leaf 三個數都冇明顯變 = 多數係引擎改咗 evidence 標籤口徑
# （例：AU trial_speed_score 2026-12-11 弱率 0→0.59，中性率同 SD 冇變），降做低級提示 `label_change`。
# 只郁證據 degrading；dead／leaf／填充率／來源警報門檻全部照舊。
LABEL_STABLE_NEUTRAL = Fraction(5, 100)   # 中性率同前幾週中位數差 <5pp
LABEL_STABLE_FILL = Fraction(5, 100)      # 逐匹馬同逐場填充率各自差 <5pp
LABEL_STABLE_SPREAD = Fraction(20, 100)   # 場內 SD 相對差 <20%
REAL_ALARMS = frozenset({"dead", "missing", "degrading"})

# 已知死咗、而且講得出點解嘅欄位。仍然照報，但狀態係 `known`、縮成一行，唔再
# 用 💀 —— 一個每週都嗌同一句嘅警報好快冇人睇，咁真嘅新問題就會被淹沒。
# 修好咗就要由呢度剷走，否則佢復活亦睇唔到。
ACKNOWLEDGED = {}

# 已退出排名／監測嘅 leaf，只由退役週起排除；歷史週仍可追查。
RETIRED_LEAVES = {
    "proven_class_feature": "2026-W46",  # EXP-20261113-22
    "trackwork_trend_score": "2026-W44",  # EXP-20261029-02
}

WEAK_STATES = frozenset({"fallback", "missing"})
EMPTY_CELLS = frozenset({"", "—", "-", "nan", "None"})

# AU 結果 CSV 嘅欄位（au_results_ingest.py COLUMNS）。Date／Track／Race 係 key，唔量。
RESULTS_COLUMNS = ("Distance", "Condition", "Pos", "Horse", "Barrier", "Weight",
                   "Jockey", "Trainer", "Margin", "SP", "Time")
LEDGER_NAMES = {"au": "AU_Field_Health.jsonl", "hkjc": "HKJC_Field_Health.jsonl"}

# 騎練訊號加減項（HKJC `python_auto.trainer_signal_detail.adjustments`）逐週出現率。
# 2026-10-07 → 10-18 騎師同程／練馬師同程每匹馬都消失（統計寫 `1200.0`、引擎查
# `1200`），leaf 分佈只係細幅移位，data_contract 同上面四個來源全部睇唔到
# （EXP-20261018-02/04）。只量平時出現率高嘅項；「除去配備」本身罕見，唔量。
ADJUSTMENT_FACTORS = {"hkjc": ("人馬歷史", "騎練組合", "騎師同程", "練馬師同程", "換騎")}
ADJUSTMENT_MIN_HORSES = 100       # 一個香港賽日 ~100–145 匹；單日週都要判到
ADJUSTMENT_HEALTHY_FLOOR = 0.30   # 曾經 ≥30% 匹馬有呢項先叫得「死」


def iso_week(date_text: str) -> str | None:
    try:
        year, week, _ = dt.date.fromisoformat(date_text[:10]).isocalendar()
    except (TypeError, ValueError):
        return None
    return f"{year}-W{week:02d}"


def week_start(week: str) -> str:
    year, num = week.split("-W")
    return dt.date.fromisocalendar(int(year), int(num), 1).isoformat()


def default_since(today: dt.date) -> str:
    """Always recompute whole historical buckets before replacing ledger rows."""
    start = today - dt.timedelta(weeks=DEFAULT_RECORD_WEEKS)
    return week_start(iso_week(start.isoformat()))


def ledger_path(platform: str, root: Path) -> Path:
    return Path(root) / LEDGER_NAMES[platform]


# ── 量度 ──────────────────────────────────────────────────────────────────────

def _group_by_week(paths) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = defaultdict(list)
    for path in paths:
        match = dc.MEETING_DATE.search(Path(path).parent.name)
        week = iso_week(match.group(1)) if match else None
        if week:
            groups[week].append(path)
    return groups


def _evidence_and_provenance(paths) -> tuple[dict, dict, int]:
    """逐 leaf 數 fallback／missing 同 score_provenance 分佈。"""
    weak: dict[str, Counter] = defaultdict(Counter)
    provenance: dict[str, Counter] = defaultdict(Counter)
    races = 0
    for path in paths:
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            raise ValueError(f"Logic 檔讀唔到 {path}: {exc}") from exc
        horses = [h.get("python_auto") or {} for h in (data.get("horses") or {}).values()]
        horses = [pa for pa in horses if pa.get("feature_scores")]
        if len(horses) < 3:
            continue
        races += 1
        for pa in horses:
            for leaf, state in (pa.get("feature_evidence_state") or {}).items():
                if (pa.get("score_provenance") or {}).get(leaf) == "disabled_neutral":
                    weak[leaf]["disabled"] += 1
                    continue
                weak[leaf]["n"] += 1
                if state in WEAK_STATES:
                    weak[leaf]["weak"] += 1
            for leaf, source in (pa.get("score_provenance") or {}).items():
                provenance[leaf][str(source)] += 1
    return weak, provenance, races


def _adjustment_presence(paths, factors) -> tuple[Counter, int, int]:
    """每個加減項有幾多匹馬帶住（有記錄就算，±0 都計）。"""
    present: Counter = Counter()
    horses = races = 0
    for path in paths:
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            raise ValueError(f"Logic 檔讀唔到 {path}: {exc}") from exc
        autos = [h.get("python_auto") or {} for h in (data.get("horses") or {}).values() if isinstance(h, dict)]
        autos = [pa for pa in autos if pa.get("feature_scores")]
        if not autos:
            continue
        races += 1
        for pa in autos:
            horses += 1
            seen = {a.get("factor") for a in ((pa.get("trainer_signal_detail") or {}).get("adjustments") or [])
                    if isinstance(a, dict)}
            for factor in factors:
                if factor in seen:
                    present[factor] += 1
    return present, horses, races


def measure_logic_week(week: str, paths, platform: str) -> list[dict]:
    rows = []
    fields, _, total_horses, unreadable = dc.observe(paths, platform)
    if unreadable:
        path, error = unreadable[0]
        raise ValueError(f"{len(unreadable)} 個 Logic 檔讀唔到，首個 {path}: {error}")
    for name, obs in sorted(fields.items()):
        summary = obs.summarise()
        rows.append({
            "week": week, "source": "leaf", "field": name,
            "n": summary["horses"], "total_horses": total_horses, "races": obs.present_races,
            "neutral_rate": summary["neutral_rate"],
            "spread": summary["mean_within_race_spread"],
            "min": summary["min"], "max": summary["max"],
        })
    weak, provenance, ev_races = _evidence_and_provenance(paths)
    for leaf, counts in sorted(weak.items()):
        rows.append({
            "week": week, "source": "evidence", "field": leaf,
            "n": counts["n"], "races": ev_races,
            "weak_rate": round(counts["weak"] / counts["n"], 4) if counts["n"] else None,
            "disabled_rate": round(counts["disabled"] / (counts["n"] + counts["disabled"]), 4) if counts["n"] + counts["disabled"] else None,
        })
    for leaf, counts in sorted(provenance.items()):
        total = sum(counts.values())
        top_value, top_count = counts.most_common(1)[0]
        rows.append({
            "week": week, "source": "provenance", "field": leaf,
            "n": total, "races": ev_races,
            "top_value": top_value,
            "top_share": round(top_count / total, 4),
            "distinct": len(counts),
        })
    factors = ADJUSTMENT_FACTORS.get(platform, ())
    if factors:
        present, horses, adj_races = _adjustment_presence(paths, factors)
        for factor in factors:  # 0 次都要寫一行，唔係就變咗「消失」而唔係「死」
            rows.append({
                "week": week, "source": "adjustment", "field": factor,
                "n": horses, "races": adj_races,
                "fill_rate": round(present[factor] / horses, 4) if horses else None,
            })
    return rows


def results_csv_path(platform: str, root: Path | None = None) -> Path | None:
    if platform != "au":
        return None
    sys.path.insert(0, str(dc.REPO_ROOT))
    try:
        import wongchoi_paths
        return Path(wongchoi_paths.au_historical_results_csv(root))
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"搵唔到 AU 結果 CSV 路徑：{exc}") from exc


def measure_results_csv(csv_path: Path, since: str | None = None) -> list[dict]:
    if not csv_path or not Path(csv_path).exists():
        # 只有 Time 係 lagged，其餘欄位「今週冇行」唔會出警報（見 trend），所以喺度講明。
        raise FileNotFoundError(f"AU 結果 CSV 唔存在（{csv_path or '冇路徑'}），今次冇量 results_csv")
    counts: dict[str, Counter] = defaultdict(Counter)
    with open(csv_path, encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            date_text = (row.get("Date") or "").strip()
            if since and date_text < since:
                continue
            week = iso_week(date_text)
            if not week:
                continue
            counts[week]["_rows"] += 1
            for column in RESULTS_COLUMNS:
                if column in row and str(row.get(column) or "").strip() not in EMPTY_CELLS:
                    counts[week][column] += 1
    rows = []
    for week, counter in sorted(counts.items()):
        n = counter["_rows"]
        for column in RESULTS_COLUMNS:
            rows.append({
                "week": week, "source": "results_csv", "field": column,
                "n": n, "fill_rate": round(counter[column] / n, 4) if n else None,
            })
    return rows


def record(platform: str, root: Path, since: str | None, out: Path,
           csv_path: Path | None = None) -> list[dict]:
    """量度 `since` 之後每一週，覆蓋 ledger 入面同一個 key 嘅舊紀錄。"""
    paths = dc.logic_files(root, None, since)
    rows: list[dict] = []
    for week, week_paths in sorted(_group_by_week(paths).items()):
        rows.extend(measure_logic_week(week, week_paths, platform))
    if platform == "au":
        rows.extend(measure_results_csv(csv_path or results_csv_path(platform, root), since))
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    for row in rows:
        row["recorded_at"] = stamp
    write_ledger(out, rows)
    return rows


# ── Ledger ────────────────────────────────────────────────────────────────────

def _key(row) -> tuple[str, str, str] | None:
    if not isinstance(row, dict):
        return None
    key = row.get("week"), row.get("source"), row.get("field")
    if not all(isinstance(value, str) and value for value in key):
        return None
    try:
        return key if iso_week(week_start(key[0])) == key[0] else None
    except (ValueError, OverflowError):
        return None


def read_ledger(path: Path) -> list[dict]:
    """只讀（--trend／digest 用）：壞行略過，唔郁檔。"""
    return ledger_io.read_jsonl(path)


def write_ledger(path: Path, new_rows: list[dict]) -> None:
    """同一個 (week, source, field) 只留最新一行。揸鎖＋原子寫入；壞行抄去 .corrupt（ledger_io）。"""
    def build(old_rows):
        merged, unkeyed = {}, []
        for row in old_rows:
            key = _key(row)
            if key is None:
                unkeyed.append(row)  # 舊行冇法歸週，保留原有內容畀人追查。
            else:
                merged[key] = row
        for row in new_rows:
            key = _key(row)
            if key is None:
                raise ValueError("新欄位健康紀錄缺有效 week／source／field")
            merged[key] = row
        return unkeyed + [merged[key] for key in sorted(merged)]
    ledger_io.rewrite_jsonl(path, build)


# ── 趨勢判斷 ──────────────────────────────────────────────────────────────────

def field_rows(rows):
    """逐行核實週帳鍵；壞數值當缺值，其他可用指標照判。"""
    for row in rows:
        if _key(row) is None:
            continue
        invalid = {}
        for name in ("n", "weak_rate", "neutral_rate", "spread", "fill_rate", "top_share"):
            value = row.get(name)
            if value is None or type(value) is int or (type(value) is float and math.isfinite(value)):
                continue
            invalid[name] = None
        yield {**row, **invalid} if invalid else row


def _enough(row: dict) -> bool:
    if row.get("source") == "adjustment":
        return (row.get("n") or 0) >= ADJUSTMENT_MIN_HORSES
    minimum = MIN_ROWS if row.get("source") == "results_csv" else MIN_HORSES
    return (row.get("n") or 0) >= minimum


def _median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def _judge(source: str, current: dict, history: list[dict]) -> tuple[str, str] | None:
    """回傳 (status, detail) 或 None。history 由舊到新，已經過濾樣本量。"""
    baseline = history[-BASELINE_WEEKS:]
    if source in ("results_csv", "adjustment"):
        now = current.get("fill_rate")
        med = _median(r.get("fill_rate") for r in baseline)
        best = max((r.get("fill_rate") or 0.0) for r in history)
        floor = ADJUSTMENT_HEALTHY_FLOOR if source == "adjustment" else DEAD_HEALTHY_FLOOR
        if now is None:
            return None
        if now <= 0.01 and best >= floor:
            word = "出現率" if source == "adjustment" else "非空率"
            return "dead", f"{word} {now:.0%}，以前最高 {best:.0%}"
        if med is not None and med - now >= FILL_DROP:
            word = "出現率" if source == "adjustment" else "非空率"
            return "degrading", f"{word} {now:.0%}，前 {len(baseline)} 週中位數 {med:.0%}"
        return None
    if source == "leaf":
        now = current.get("neutral_rate")
        med = _median(r.get("neutral_rate") for r in baseline)
        best = min((r.get("neutral_rate") if r.get("neutral_rate") is not None else 1.0) for r in history)
        spread = current.get("spread") or 0.0
        med_spread = _median(r.get("spread") for r in baseline) or 0.0
        if now is not None and now >= dc.DEAD_NEUTRAL_RATE and best <= dc.DEAD_BASELINE_MAX:
            return "dead", f"{now:.0%} 匹馬停喺中性點，以前最低 {best:.0%}"
        if med_spread > 1.0 and spread <= dc.DEAD_SPREAD:
            return "dead", f"場內散開度 {spread:.2f}（前 {len(baseline)} 週中位數 {med_spread:.2f}）—— 變咗常數"
        if now is not None and med is not None and now - med >= NEUTRAL_RISE:
            return "degrading", f"中性比例 {now:.0%}，前 {len(baseline)} 週中位數 {med:.0%}"
        if med_spread > 1.0 and spread < med_spread * SPREAD_FLOOR_RATIO:
            return "degrading", f"場內散開度 {spread:.2f}，前 {len(baseline)} 週中位數 {med_spread:.2f}"
        return None
    if source == "evidence":
        now = current.get("weak_rate")
        med = _median(r.get("weak_rate") for r in baseline)
        best = min((r.get("weak_rate") if r.get("weak_rate") is not None else 1.0) for r in history)
        if now is None:
            return None
        if now >= dc.DEAD_NEUTRAL_RATE and best <= dc.DEAD_BASELINE_MAX:
            return "dead", f"{now:.0%} 匹馬係 fallback／missing，以前最低 {best:.0%}"
        if med is not None and now - med >= WEAK_RISE:
            return "degrading", f"fallback／missing {now:.0%}，前 {len(baseline)} 週中位數 {med:.0%}"
        return None
    if source == "provenance":
        now = current.get("top_share")
        med = _median(r.get("top_share") for r in baseline)
        if now is not None and med is not None and now - med >= PROVENANCE_RISE:
            return "degrading", (f"「{current.get('top_value')}」佔 {now:.0%}，"
                                 f"前 {len(baseline)} 週中位數 {med:.0%} —— 來源收窄")
        return None
    return None


def _label_stable(series: dict, field: str, current: dict, baseline: list[dict]) -> str | None:
    """逐週對齊原有 evidence 判決嘅基準；任何一週缺資料都保留警報。"""
    if len(baseline) != BASELINE_WEEKS:
        return None
    evidence = [*baseline, current]
    weeks = [r["week"] for r in evidence]
    if weeks[:-1] != [_previous_week(w) for w in weeks[1:]]:
        return None

    # Ledger key 係 (source, field, week)。有缺週、重複或矛盾，唔好任揀一行降級。
    leaves = sorted((r for r in series.get(("leaf", field), []) if r["week"] in weeks),
                    key=lambda r: r["week"])
    ev_weeks = sorted(r["week"] for r in series["evidence", field] if r["week"] in weeks)
    if [r["week"] for r in leaves] != weeks or ev_weeks != weeks:
        return None
    samples = []
    for leaf, ev in zip(leaves, evidence):
        if not _enough(leaf):
            return None
        total, horses = leaf.get("total_horses"), leaf["n"]
        races, all_races = leaf.get("races"), ev.get("races")
        if (not all(type(n) is int for n in (total, horses, races, all_races, ev["n"]))
                or not 0 < races <= all_races <= total or max(horses, ev["n"]) > total
                or total - horses < all_races - races):
            return None
        neutral, spread, weak = leaf.get("neutral_rate"), leaf.get("spread"), ev.get("weak_rate")
        if (neutral is None or not 0 <= neutral <= 1 or weak is None or not 0 <= weak <= 1
                or spread is None or spread < 0):
            return None
        # 週帳嘅十進位數、馬數／場數比例同中位數都用有理數，等號唔會因浮點相減而走漏。
        samples.append((Fraction(str(neutral)), Fraction(horses, total),
                        Fraction(races, all_races), Fraction(str(spread))))
    neutral, fill, race_fill, spread = samples[-1]
    m_neutral, m_fill, m_races, m_spread = map(statistics.median, zip(*samples[:-1]))
    if (abs(neutral - m_neutral) >= LABEL_STABLE_NEUTRAL or abs(fill - m_fill) >= LABEL_STABLE_FILL
            or abs(race_fill - m_races) >= LABEL_STABLE_FILL
            or abs(spread - m_spread) >= m_spread * LABEL_STABLE_SPREAD):
        return None
    return (f"中性率 {float(neutral):.1%}（前 {len(baseline)} 週中位數 {float(m_neutral):.1%}）、"
            f"逐匹馬填充率 {float(fill):.1%}（{float(m_fill):.1%}）、"
            f"場次填充率 {float(race_fill):.1%}（{float(m_races):.1%}）、"
            f"場內 SD {float(spread):.2f}（{float(m_spread):.2f}）")


def label_change_hints(rows: list[dict], weeks, today: dt.date | None = None,
                       platform: str | None = None) -> dict[tuple[str, str], str]:
    """保留每個 (field, week) 嘅提示；同欄位窗內有真警報就全部保留警報。"""
    hints, alarmed = {}, set()
    for week in sorted(weeks):
        _w, findings = trend(rows, week=week, today=today, platform=platform)
        for f in findings:
            if f["status"] == "label_change":
                hints[f["field"], f["week"]] = f["detail"]
            elif f["status"] in REAL_ALARMS:
                alarmed.add(f["field"])
    return {key: detail for key, detail in hints.items() if key[0] not in alarmed}


def latest_week(rows: list[dict], today: dt.date | None = None) -> str | None:
    """最近一個**完整**週。今個星期未完，CSV 樣本未夠，判咗只會漏報。"""
    current = iso_week((today or dt.date.today()).isoformat())
    weeks = sorted({r["week"] for r in rows if _enough(r) and r["week"] < current})
    return weeks[-1] if weeks else None


def _dead_since(source: str, items: list[dict], week: str) -> str:
    """同一個 dead 狀態由邊週開始連續至今。"""
    usable = [r for r in items if _enough(r) and r["week"] <= week]
    since = week
    for index in range(len(usable) - 1, -1, -1):
        history = usable[:index]
        if len(history) < MIN_BASELINE_WEEKS:
            break
        verdict = _judge(source, usable[index], history)
        if not verdict or verdict[0] != "dead":
            break
        since = usable[index]["week"]
    return since


def mature_week(week: str, source: str = "", field: str = "", today: dt.date | None = None) -> bool:
    current_monday = (today or dt.date.today()) - dt.timedelta(days=(today or dt.date.today()).weekday())
    start = dt.date.fromisoformat(week_start(week))
    age = (current_monday - start).days // 7
    return age >= max(1, LAGGED_FIELDS.get((source, field), 1))


def _expected_check_week(target_week: str, source: str = "", field: str = "", today: dt.date | None = None) -> str:
    ref = today or dt.date.today()
    current_monday = ref - dt.timedelta(days=ref.weekday())
    lag = max(1, LAGGED_FIELDS.get((source, field), 1))
    max_mature = iso_week((current_monday - dt.timedelta(weeks=lag)).isoformat())
    return min(target_week, max_mature) if max_mature else target_week


def trend(rows: list[dict], week: str | None = None,
          today: dt.date | None = None, platform: str | None = None) -> tuple[str | None, list[dict]]:
    """目標週每條 series 同之前幾週比較。回傳 (week, findings)。"""
    rows = list(field_rows(rows))
    target_week = week or latest_week(rows, today)
    if not target_week:
        return None, []
    if not mature_week(target_week, today=today):
        return target_week, []
    series: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        series[(row["source"], row["field"])].append(row)
    findings, relabel = [], []
    for source, field in EXPECTED_LAGGED.get(platform or "", ()):
        if (source, field) not in series:
            findings.append({
                "week": _expected_check_week(target_week, source, field, today), "source": source,
                "field": field, "status": "unjudged", "detail": "未判（成個帳冇呢個欄位嘅紀錄）",
            })
    for (source, field), items in sorted(series.items()):
        check_week = _expected_check_week(target_week, source, field, today)
        if source == "leaf" and check_week >= RETIRED_LEAVES.get(field, "9999-W99"):
            continue
        items = sorted(items, key=lambda r: r["week"])
        history = [r for r in items if r["week"] < check_week and _enough(r)]
        lagged = (source, field) in LAGGED_FIELDS
        current = next((r for r in items if r["week"] == check_week), None)
        if len(history) < MIN_BASELINE_WEEKS:
            if lagged:       # 要等成熟週嘅欄位：基準唔夠 = 未判，唔可以靜靜當冇事
                findings.append({
                    "week": check_week, "source": source, "field": field, "status": "unjudged",
                    "detail": f"未判（基準只有 {len(history)} 週，需要 {MIN_BASELINE_WEEKS} 週）",
                })
            continue
        if current is None:
            if (source, field) in LAGGED_FIELDS:
                findings.append({
                    "week": check_week, "source": source, "field": field,
                    "status": "unjudged", "detail": f"未判（缺 {check_week} 資料）",
                })
            # 上一週仲有、今週冇 —— 欄位消失。只限 Logic 來源（CSV 欄位每週都會寫）。
            elif source != "results_csv" and history[-1]["week"] == _previous_week(check_week):
                week_has_data = any(r["week"] == check_week and _enough(r) and r["source"] == source
                                    for r in rows)
                if week_has_data:
                    findings.append({"week": check_week, "source": source, "field": field,
                                     "status": "missing", "detail": "上週仲有，今週完全消失"})
            continue
        if not _enough(current):
            if lagged:
                findings.append({
                    "week": check_week, "source": source, "field": field, "status": "unjudged",
                    "detail": f"未判（{check_week} 樣本不足：n={current.get('n') or 0}）",
                })
            continue
        verdict = _judge(source, current, history)
        if verdict:
            status, detail = verdict
            provenance = next((r for r in series.get(("provenance", field), [])
                               if r["week"] == check_week), {})
            if source in {"leaf", "evidence"} and provenance.get("top_value") == "disabled_neutral":
                share = provenance.get("top_share")
                if share is not None:
                    detail += f"；其中 {share:.1%} 係引擎明確停用（disabled_neutral），唔等於抽取缺失"
            if source == "leaf":
                evidence = next((r for r in series.get(("evidence", field), [])
                                 if r["week"] == check_week), {})
                weak = evidence.get("weak_rate")
                if weak is not None:
                    detail += f"；同期證據 fallback／missing {weak:.1%}"
            finding = {"week": check_week, "source": source, "field": field,
                       "status": status, "detail": detail, "n": current.get("n")}
            if status == "dead":
                finding["since"] = _dead_since(source, items, check_week)
            reason = ACKNOWLEDGED.get((source, field))
            if reason and status == "dead":
                finding["status"] = "known"
                finding["detail"] = reason
            if source == "evidence" and status == "degrading" and current.get("weak_rate", 0) < dc.DEAD_NEUTRAL_RATE:
                stable = _label_stable(series, field, current, history[-BASELINE_WEEKS:])
                if stable:
                    relabel.append((finding, stable))
            findings.append(finding)
    # 同欄位同週另一來源有真警報（例如來源收窄）就唔降級，照報 degrading
    alarmed = {f["field"] for f in findings if f["status"] in REAL_ALARMS and f["source"] != "evidence"}
    for finding, stable in relabel:
        if finding["field"] not in alarmed:
            finding["status"] = "label_change"
            finding["detail"] = f"標籤口徑可能改咗（唔似資料壞）：{finding['detail']}；但{stable}"
    order = {"dead": 0, "missing": 1, "degrading": 2, "unjudged": 3, "label_change": 4, "known": 5}
    findings.sort(key=lambda f: (order.get(f["status"], 9), f["source"], f["field"]))
    return target_week, findings


def _previous_week(week: str) -> str:
    start = dt.date.fromisoformat(week_start(week)) - dt.timedelta(days=7)
    year, num, _ = start.isocalendar()
    return f"{year}-W{num:02d}"


SOURCE_LABELS = {"leaf": "leaf 分數", "evidence": "證據狀態",
                 "provenance": "分數來源", "results_csv": "結果 CSV",
                 "adjustment": "騎練調整項"}
STATUS_ICONS = {"dead": "💀", "missing": "❓", "degrading": "📉", "unjudged": "⏸️",
                "label_change": "🏷️", "known": "ℹ️"}


def known_line(known: list[dict]) -> str:
    """已知死欄縮成一行：「ℹ️ 已知死欄：結果 CSV Time（2026-W30 起）」。"""
    parts = [f"{SOURCE_LABELS.get(f['source'], f['source'])} {f['field']}"
             + (f"（{f['since']} 起）" if f.get("since") else "") for f in known]
    return f"{STATUS_ICONS['known']} 已知死欄：" + "、".join(parts)


def format_findings(platform: str, week: str | None, findings: list[dict], limit: int | None = None,
                    *, today: dt.date | None = None) -> str:
    title = f"欄位健康趨勢 — {platform.upper()} {week or '(冇數據)'}"
    if not week:
        return f"{title}\n未有足夠紀錄，先跑 --record"
    if not mature_week(week, today=today):
        return f"{title}\n⏸️ 未判（{week} 尚未結束）"
    active = [f for f in findings if f["status"] != "known"]
    known = [f for f in findings if f["status"] == "known"]
    lines = [title]
    if not any(f["status"] != "label_change" for f in active):
        lines.append("✅ 冇欄位變差")
    shown = active[:limit] if limit else active
    for f in shown:
        since = f.get("since")
        diff_week = f.get("week") and f["week"] != week
        parts = []
        if diff_week:
            parts.append(f"比較 {f['week']}")
        if since and since != f["week"]:
            parts.append(f"{since} 起")
        elif since:
            parts.append("該週新出現" if diff_week else "今週新出現")
        tail = f"（{'；'.join(parts)}）" if parts else ""
        lines.append(f"{STATUS_ICONS.get(f['status'], '•')} [{SOURCE_LABELS.get(f['source'], f['source'])}] "
                     f"{f['field']}: {f['detail']}{tail}")
    if limit and len(active) > limit:
        lines.append(f"…另外 {len(active) - limit} 項（跑 field_health.py --trend 睇全部）")
    if known:
        lines.append(known_line(known))
    if any(f["status"] in ("dead", "missing", "degrading") for f in active):
        lines.append("（只係警告。如果呢週改過引擎，leaf／來源變化可能係設計使然。）")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--platform", required=True, choices=sorted(dc.PLATFORMS))
    parser.add_argument("--record", action="store_true", help="量度並寫入 ledger")
    parser.add_argument("--trend", action="store_true", help="同之前幾週比較")
    parser.add_argument("--since", help="--record 由呢日開始（YYYY-MM-DD，週中日期只含該週餘下日子）。預設由 8 週前嘅星期一起")
    parser.add_argument("--week", help="--trend 目標週，例如 2026-W35；預設最新一週")
    parser.add_argument("--ledger", type=Path, help="覆寫 ledger 路徑（測試用）")
    parser.add_argument("--json", action="store_true", help="--trend 輸出 JSON")
    args = parser.parse_args(argv)
    if not (args.record or args.trend):
        parser.error("要揀 --record 或者 --trend")

    root = dc.resolve_root(args.platform)
    if root is None and (args.record or not args.ledger):
        print("搵唔到資料根目錄（wongchoi_paths）", file=sys.stderr)
        return 2
    out = args.ledger or ledger_path(args.platform, root)

    if args.record:
        since = args.since or default_since(dt.date.today())
        try:
            rows = record(args.platform, root, since, out)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"欄位健康記錄失敗：{exc}", file=sys.stderr)
            return 1
        weeks = sorted({r["week"] for r in rows})
        span = f"{weeks[0]} → {weeks[-1]}" if weeks else "冇"
        print(f"已記錄 {len(rows)} 行（{span}）→ {out}")

    if args.trend:
        week, findings = trend(read_ledger(out), args.week, platform=args.platform)
        if args.json:
            payload = {"week": week, "findings": findings}
            if week and not mature_week(week):
                payload["status"] = "unjudged"
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(format_findings(args.platform, week, findings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
