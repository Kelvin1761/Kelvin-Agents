"""逐仗往績（賽績檔）：負磅、路程、分段時間 —— 畀段速維度做負磅換算同「對馬會標準」顯示。

Logic 只有近仗字串（L400、名次、輸頭馬），冇逐仗負磅同分段時間；賽績檔（`*Race N 賽績.md`）有。
呢個 module 喺評分前由 orchestrator 叫一次（`attach`），將以下寫入每匹馬 `_data`：

* ``formguide_today_weight``：今仗實際負磅（已扣見習減磅）。有排位表就用排位表解析後嘅
  ``racecard_carried_weight``，冇先用賽績檔頂部 `負磅:`（2026-12-26 審計 #5；key 名照舊，下游唔使改）
* ``l400_last_run``：上仗 {date, distance, weight, l400}
  —— 段速分「L400 絕對值」按負磅換算用（EXP-20261112-05／-13，入分）
* ``std_pace``：近 6 仗對馬會標準分段嘅偏差（EXP-20261112-09 定義，**只顯示，唔入分**；forward shadow 見 EXP-20261112-13）

全部只用賽日之前嘅仗。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from .starts import is_valid_start
from .runner_blocks import runner_blocks

# .agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine/past_runs.py → .agents/
_AGENTS = Path(__file__).resolve().parents[5]
STANDARD_TIMES_JSON = _AGENTS / "scripts" / "hkjc_standard_times.json"

# EXP-20261112-09：早段每慢 1 秒，末段平均追返 0.382 秒（馬匹 FE，只用 2026-05-03 之前 5,541 仗估）。
PACE_RECOVERY_RHO = 0.382
# EXP-20261112-06：每多 1 磅，完成時間慢 0.01123 秒／公里（只用 2026-05-03 之前賽果估）。
WEIGHT_SECONDS_PER_KM_PER_LB = 0.01123
STD_PACE_RUNS = 6

_RUN_HEAD = re.compile(r"^\s*\[(\d+)\]\s+(\d{2}/\d{2}/\d{4})\s*\|[^|\n]*\|\s*(\S+)\s+\"([^\"]*)\"\s+(\d{3,4})\b")
_RUN_WEIGHT = re.compile(r"負磅:\s*(\d+)")
_RUN_POS = re.compile(r"名次:\s*([^\s/]+)")
_RUN_SPLITS = re.compile(r"分段時間:\s*([\d\., ]+)")
_CLASS_CODES = {"第一班": "C1", "第二班": "C2", "第三班": "C3", "第四班": "C4", "第五班": "C5",
                "一級賽": "G", "二級賽": "G", "三級賽": "G", "分級賽": "G", "新馬賽": "GR"}
_RECENT_CLASS = re.compile(r"第\d仗\((\d{2}/\d{2}/\d{4})\s+([^)]*?)\)")


_FG_HEADER = re.compile(
    r"賽事日期[^:\n]*:\s*(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})\s*/\s*第\s*(\d+)\s*場\s*/\s*([^\n]*)")
# 身份核對唔過嘅馬，呢幾個由賽績檔寫入嘅欄位要清走（唔可以留住舊 Logic 帶返嚟嘅值）。
PAST_RUN_KEYS = ("formguide_today_weight", "l400_last_run", "std_pace", "sectional_ft")


def venue_code(text) -> str | None:
    t = re.sub(r"\s+", "", str(text or "")).lower()
    if "跑馬地" in t or "happyvalley" in t or t == "hv":
        return "HV"
    if "沙田" in t or "shatin" in t or t == "st":
        return "ST"
    return None


def formguide_header(text: str) -> dict | None:
    """賽績檔表頭 {date, race_number, venue}；冇表頭返 None。"""
    m = _FG_HEADER.search(str(text or "").split("#### 全場馬匹分析")[0])
    if not m:
        return None
    raw = m.group(1)
    try:
        day = datetime.strptime(raw, "%d/%m/%Y" if "/" in raw else "%Y-%m-%d").date()
    except ValueError:
        return None
    first = (m.group(3).split() or [""])[0]
    return {"date": day, "race_number": int(m.group(2)), "venue": venue_code(first)}


def identity_error(header: dict | None, race_context: dict, race_date: date) -> str | None:
    """賽績檔係咪今場：日期一定要對；場次、場地喺 race_context 有先對（審計 #1：10-19 沙田收咗 10-21 跑馬地賽績）。"""
    if header is None:
        return "賽績檔冇賽事日期／場次表頭"
    if header["date"] != race_date:
        return f"賽績檔日期 {header['date'].isoformat()} 唔係賽日 {race_date.isoformat()}"
    want_no = str(race_context.get("race_number") or "").strip()
    if want_no.isdigit() and header["race_number"] != int(want_no):
        return f"賽績檔係第{header['race_number']}場，唔係第{want_no}場"
    want_venue = venue_code(race_context.get("venue"))
    if want_venue and header["venue"] != want_venue:
        return f"賽績檔場地 {header['venue']} 唔係 {want_venue}"
    return None


def _norm_name(value) -> str:
    return re.sub(r"\s*\(退出\)\s*$", "", str(value or "")).strip()


def parse_formguide(text: str) -> dict[int, dict]:
    """{馬號: {"name": str, "today_weight": int|None, "runs": [run, ...]}}，run 由新到舊（照檔案次序）。"""
    out: dict[int, dict] = {}
    blocks, duplicates = runner_blocks(text)
    for number, block in blocks.items():
        if number in duplicates:
            continue
        name = re.search(r"^馬名:[ \t]*(.+?)[ \t]*$", block, re.M)
        today = re.search(r"^負磅:\s*(\d+)", block, re.M)
        runs, cur = [], None
        for line in block.splitlines():
            head = _RUN_HEAD.match(line)
            if head:
                try:
                    run_date = datetime.strptime(head.group(2), "%d/%m/%Y").date()
                except ValueError:
                    cur = None
                    continue
                cur = {"date": run_date, "venue": head.group(3), "course": head.group(4),
                       "awt": "AWT" in head.group(4).upper(), "distance": int(head.group(5)),
                       "weight": None, "pos": None, "placing_raw": "", "splits": []}
                runs.append(cur)
                continue
            if cur is None:
                continue
            if cur["weight"] is None and "負磅:" in line:
                w = _RUN_WEIGHT.search(line)
                cur["weight"] = int(w.group(1)) if w else None
            p = _RUN_POS.search(line)
            if p:
                cur["placing_raw"] = p.group(1)
                if p.group(1).isdigit():
                    cur["pos"] = int(p.group(1))
            if not cur["splits"] and "分段時間:" in line:
                s = _RUN_SPLITS.search(line)
                cur["splits"] = [float(x) for x in re.findall(r"\d+\.\d+", s.group(1))] if s else []
        out[number] = {"name": name.group(1) if name else "",
                                "today_weight": int(today.group(1)) if today else None, "runs": runs}
    return out


def class_code(text) -> str | None:
    compact = re.sub(r"\s+", "", str(text or ""))
    for label, code in _CLASS_CODES.items():
        if label in compact:
            return code
    m = re.search(r"(?:CLASS|C)\s*([1-5])", compact, re.I)
    return f"C{m.group(1)}" if m else None


@lru_cache(maxsize=1)
def _reference_sectionals() -> dict:
    try:
        return json.loads(STANDARD_TIMES_JSON.read_text(encoding="utf-8")).get("reference_sectionals", {}).get("venues", {})
    except (OSError, ValueError):
        return {}


def standard_sections(venue: str, awt: bool, distance: int, code: str | None) -> list[float] | None:
    """馬會標準分段（場地、路程、班次）；搵唔到返 None，唔借第二個班次。"""
    if not code:
        return None
    vkey = "sha_tin_awt" if awt else ("happy_valley_turf" if "跑馬地" in str(venue) else "sha_tin_turf")
    entry = ((_reference_sectionals().get(vkey) or {}).get(str(distance)) or {}).get(code) or {}
    sections = entry.get("sections")
    return [float(x) for x in sections] if sections else None


def std_pace(runs: list[dict], today_weight: int | None, today_class: str | None, run_classes: dict) -> dict | None:
    """EXP-20261112-09：近 6 仗對馬會標準嘅偏差（秒，越細越好）。

    標準一律用今仗班次（令唔同班次嘅往績可以比）；今仗班次喺嗰個場地路程冇標準先用嗰仗自己班次。
    p0 = Σ(分段 − 標準分段)；p1 = p0 − (1 − ρ) × 早段偏差；p2 = p1 ＋ 每仗換算到今仗負磅。近 6 仗 1/k 加權，最少 2 仗。
    """
    use = []
    for run in runs[:STD_PACE_RUNS]:      # 最近 6 仗入面有標準嘅先計（同 EXP-09 一樣，唔向更舊嘅仗補數）
        std = standard_sections(run["venue"], run["awt"], run["distance"], today_class) or \
            standard_sections(run["venue"], run["awt"], run["distance"], run_classes.get(run["date"]))
        if not std or len(std) != len(run["splits"]) or run["weight"] is None:
            continue
        diffs = [a - b for a, b in zip(run["splits"], std)]
        dev, early = sum(diffs), sum(diffs[:-1])
        adj = dev - (1 - PACE_RECOVERY_RHO) * early
        conv = (WEIGHT_SECONDS_PER_KM_PER_LB * run["distance"] / 1000.0 * (today_weight - run["weight"])
                if today_weight is not None else 0.0)
        use.append({"date": run["date"].isoformat(), "distance": run["distance"], "weight": run["weight"],
                    "p0": round(dev, 2), "p1": round(adj, 2), "p2": round(adj + conv, 2), "weight_conversion": round(conv, 2)})
    if len(use) < 2:
        return None
    wts = [1.0 / k for k in range(1, len(use) + 1)]
    avg = {key: round(sum(u[key] * w for u, w in zip(use, wts)) / sum(wts), 4) for key in ("p0", "p1", "p2")}
    return {**avg, "runs": use, "n": len(use)}


def attach(formguide_text: str, horses: dict, race_context: dict, race_date: date | None) -> int:
    """寫入 `_data`：formguide_today_weight、l400_last_run、std_pace、sectional_ft。返回處理咗幾多匹。

    段速入口自己守身份（審計 #1）：賽績檔表頭日期／場次／場地要係今場，每匹馬名要同（排位表對齊後嘅）
    `horse_name` 一樣，先寫；對唔上就清走嗰幾個欄位、記低原因，唔再淨係按馬號配對。
    今仗負磅用排位表解析後嘅實際負磅（`_data.racecard_carried_weight`，已扣見習減磅）；
    冇排位表先用賽績檔頂部負磅（審計 #5：換騎後賽績檔仍係舊騎師負磅）。
    """
    for horse in horses.values():
        if isinstance(horse, dict) and isinstance(horse.get("_data"), dict):
            for key in PAST_RUN_KEYS:
                horse["_data"].pop(key, None)
    race_context.pop("past_runs_rejected", None)
    race_context.pop("past_runs_name_mismatch", None)
    race_context.pop("past_runs_duplicate_numbers", None)
    if race_date is None:
        return 0
    problem = identity_error(formguide_header(formguide_text), race_context, race_date)
    if problem:
        for horse in horses.values():
            if isinstance(horse, dict) and isinstance(horse.get("_data"), dict):
                for key in PAST_RUN_KEYS:
                    horse["_data"].pop(key, None)
        race_context["past_runs_rejected"] = problem
        return 0
    _, duplicates = runner_blocks(formguide_text)
    if duplicates:
        race_context["past_runs_duplicate_numbers"] = sorted(duplicates)
        print(f"賽績檔馬號重複，未核實：{sorted(duplicates)}", file=sys.stderr)
    parsed = parse_formguide(formguide_text)
    today_class = class_code(race_context.get("race_class"))
    count = 0
    for num, horse in horses.items():
        if not isinstance(horse, dict) or not str(num).isdigit():
            continue
        entry = parsed.get(int(num))
        if not entry:
            continue
        data = horse.setdefault("_data", {})
        want = _norm_name(horse.get("horse_name"))
        if not want or _norm_name(entry.get("name")) != want:
            for key in PAST_RUN_KEYS:
                data.pop(key, None)
            race_context.setdefault("past_runs_name_mismatch", []).append(
                {"horse_number": str(num), "horse_name": horse.get("horse_name") or "",
                 "formguide_name": entry.get("name") or ""})
            continue
        carried = data.get("racecard_carried_weight")
        today_weight = int(carried) if carried not in (None, "") else entry["today_weight"]
        attach_entry(data, entry, race_date, today_class, today_weight)
        count += 1
    return count


def attach_entry(data: dict, entry: dict, race_date: date, today_class: str | None, today_weight: int | None) -> None:
    """一匹馬：由已核對身份嘅賽績 entry 寫入 `_data`（量度腳本亦用，同 live 同一段）。"""
    runs = [r for r in entry["runs"] if r["date"] < race_date and is_actual_start(r)]
    runs.sort(key=lambda r: r["date"], reverse=True)
    if today_weight is not None:
        data["formguide_today_weight"] = today_weight
    if runs and runs[0]["weight"] is not None and runs[0]["splits"]:
        last = runs[0]
        data["l400_last_run"] = {"date": last["date"].isoformat(), "distance": last["distance"],
                                 "weight": last["weight"], "l400": last["splits"][-1]}
    run_classes = {}
    for d, cls in _RECENT_CLASS.findall(str(data.get("recent_6_detail") or "")):
        try:
            run_classes[datetime.strptime(d, "%d/%m/%Y").date()] = class_code(cls)
        except ValueError:
            continue
    pace = std_pace(runs, today_weight, today_class, run_classes)
    if pace:
        data["std_pace"] = pace
    ft = _sectional_ft(runs, race_date, today_class, run_classes)
    if ft:
        data["sectional_ft"] = ft


def _sectional_ft(runs: list[dict], race_date: date, today_class: str | None, run_classes: dict) -> dict | None:
    """段速 FT 組件（EXP-20261114-04；Kelvin 2026-11-14 決定上線）：前段＋全程對 as-of 標準、扣當日快慢。
    計法喺 `pit_sections.ft_values`（同離線回放 arm 同一個 function）；冇表（本機資料根冇 pit_sections.json）= 唔計。"""
    from . import pit_sections
    table = pit_sections.load_table()
    if not table:
        return None
    rows = []
    for r in runs:
        if not r.get("splits"):
            continue
        track = "AWT" if r.get("awt") else ("HV" if "跑馬地" in str(r.get("venue")) else "ST")
        rows.append({"date": r["date"].isoformat(), "track": track, "dist": r["distance"],
                     "cls": run_classes.get(r["date"]) or "OT", "secs": r["splits"]})
    first_v, total_v = pit_sections.ft_values(rows, race_date.isoformat(), today_class, table)
    if first_v is None and total_v is None:
        return None
    return {"first_v": first_v, "total_v": total_v, "points": round(pit_sections.ft_points(first_v, total_v, table), 4)}


def is_actual_start(entry: dict) -> bool:
    """Count using replay semantics; withdrawal display uses its own whitelist."""
    if __import__("os").environ.get("WC_HKJC_LEGACY_SCRATCH_COUNT") == "1":
        raw = str(entry.get("placing_raw") or entry.get("placing") or "").strip().upper()
        return not (raw.startswith(("WV", "WX")) or raw in {"W", "退出"})
    raw = entry.get("placing_raw") or entry.get("placing")
    return str(raw or "").strip() != "退出" and is_valid_start(raw)
