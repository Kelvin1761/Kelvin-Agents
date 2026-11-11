"""HKJC 換配備追蹤 — 逐個配備 × 逐種變動，只做診斷（EXP-20261111-15）。

Kelvin 2026-11-11 要求逐個配備分開睇「換配備會唔會改善表現」。答案：唔會 ——
初戴之後入位率由 13% 升到 24% 係均值回歸，市場已經計晒。呢個模組每週重量一次，
等我哋見到邊一格慢慢企穩（或者消失）。

**只報告，永遠唔入分。** 呢度嘅數字係對市場嘅 cohort 差距，唔准用嚟調權重或者
加規則（AGENTS.md「改模型嘅規矩」）；要入分就要另開實驗行 model-regression-gate。

數據 = 逐駒往績頁 cache（`<場次>/.hkjc_cache/profile_cache.json` 同排程 worktree
嗰份）。HKJC 喺配備欄自己標變動：`B1` 初戴、`B-` 除去、`B2` 除去之後重戴。

把尺（對「冇任何配備變動」嘅 control 仗）：
  對市場 = 今仗入位（頭三）− 同賠率段 control 嘅入位率。> 0 = 市場低估。
  對自己 = 今仗輸距 − 上仗輸距相同嘅 control 今仗輸距。< 0 = 進步多過均值回歸。
CI = 以馬匹做 cluster 嘅 bootstrap。終盤獨贏賠率只做 benchmark。

    python3 hkjc_gear_tracking.py            # 印每週 review 嗰段
    python3 hkjc_gear_tracking.py --table    # 印完整逐格表
"""
from __future__ import annotations

import bisect
import json
import math
import random
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
LEDGER_NAME = "HKJC_Gear_Events.jsonl"
TOKEN_RE = re.compile(r"([A-Z]+)([12-])?")
GEAR_ZH = {"B": "眼罩", "BO": "單邊眼罩", "CP": "羊毛面箍", "TT": "綁繫舌帶", "H": "頭罩", "V": "開縫眼罩",
           "XB": "交叉鼻箍", "SR": "鼻箍", "PC": "半掩防沙眼罩", "P": "防沙眼罩", "E": "耳塞", "SB": "羊毛額箍"}
EVENT_ZH = {"1": "初戴", "-": "除去", "2": "重戴"}
ANY = "任何配備"
MARGIN_BINS = [0.0, 0.01, 1, 2, 3.5, 5, 7.5, 10, 15, 99]
ODDS_BINS = 25
MIN_CELL = 40          # 細過呢個數嘅格唔報
N_BOOT = 1000
SEED = 20261111
MAX_FLAGGED = 6        # Telegram 最多列幾多個 CI 唔跨零嘅格


def cache_files(root: Path) -> list[Path]:
    files = sorted(Path(root).glob("*/.hkjc_cache/profile_cache.json"))
    extra = ROOT / ".hkjc_cache" / "profile_cache.json"
    return files + ([extra] if extra.is_file() else [])


def load_profiles(files: list[Path]) -> dict:
    """合併所有 cache，每匹馬取最新嗰份。壞 JSON（主 checkout 試過截斷）直接跳過。"""
    horses: dict = {}
    for path in files:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        for horse_id, record in data.items():
            if not isinstance(record, dict) or not isinstance(record.get("data"), dict):
                continue
            if horse_id not in horses or record.get("_ts", 0) > horses[horse_id].get("_ts", 0):
                horses[horse_id] = record
    return horses


def parse_gear(raw: str) -> list[tuple[str, str]]:
    out = []
    for token in re.split(r"[/,]", raw or ""):
        match = TOKEN_RE.fullmatch(token.strip())
        if match:
            out.append((match.group(1), match.group(2) or ""))
    return out


def _beaten(entry: dict) -> float | None:
    if entry.get("placing") == 1:
        return 0.0
    margin = entry.get("margin_numeric")
    return None if margin is None else min(float(margin), 25.0)


def build_rows(horses: dict) -> list[dict]:
    """每匹馬每一仗一行；初出嗰仗（冇上仗可以比）唔計，佢嘅「1」唔算換配備。"""
    rows = []
    for horse_id, record in horses.items():
        entries = [e for e in record["data"].get("entries") or []
                   if isinstance(e, dict) and e.get("race_date_full") and isinstance(e.get("placing"), int)
                   and e["placing"] > 0]
        entries.sort(key=lambda e: (e["race_date_full"], e.get("race_no") or 0))
        for i, entry in enumerate(entries[1:], start=1):
            odds = entry.get("_win_odds")
            rows.append({
                "horse": horse_id, "date": entry["race_date_full"],
                "top3": int(entry["placing"] <= 3),
                "odds": float(odds) if odds else None,
                "len": _beaten(entry), "prev_len": _beaten(entries[i - 1]),
                "prev_top3": int(entries[i - 1]["placing"] <= 3),
                "events": [(base, mark) for base, mark in parse_gear(entry.get("gear", "")) if mark],
            })
    return rows


def _quantile_edges(values: list[float], bins: int) -> list[float]:
    ordered = sorted(values)
    edges = []
    for k in range(1, bins):
        pos = k * (len(ordered) - 1) / bins
        lo = int(math.floor(pos))
        hi = min(lo + 1, len(ordered) - 1)
        edges.append(ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo))
    return edges


def fit_baselines(rows: list[dict]) -> int:
    """用 control 仗砌兩條基準線，寫返落每行（x_top3、x_len）。回傳 control 仗數。"""
    control = [r for r in rows if not r["events"]]
    log_odds = [math.log(r["odds"]) for r in control if r["odds"]]
    edges = _quantile_edges(log_odds, ODDS_BINS) if len(log_odds) >= ODDS_BINS else []
    market = defaultdict(lambda: [0, 0])
    lengths = defaultdict(lambda: [0, 0.0])
    for r in control:
        if r["odds"]:
            cell = market[bisect.bisect_left(edges, math.log(r["odds"]))]
            cell[0] += 1
            cell[1] += r["top3"]
        if r["len"] is not None and r["prev_len"] is not None:
            cell = lengths[bisect.bisect_right(MARGIN_BINS, r["prev_len"])]
            cell[0] += 1
            cell[1] += r["len"]
    for r in rows:
        r["x_top3"] = r["x_len"] = None
        if r["odds"]:
            cell = market.get(bisect.bisect_left(edges, math.log(r["odds"])))
            if cell:
                r["x_top3"] = cell[1] / cell[0]
        if r["len"] is not None and r["prev_len"] is not None:
            cell = lengths.get(bisect.bisect_right(MARGIN_BINS, r["prev_len"]))
            if cell:
                r["x_len"] = cell[1] / cell[0]
    return len(control)


def cluster_ci(pairs: list[tuple[float, str]], rng: random.Random, n_boot: int = N_BOOT):
    """(mean, lo, hi)；以馬匹做 cluster 重抽。冇數據回 None。"""
    if not pairs:
        return None
    sums: dict[str, list[float]] = {}
    for value, horse in pairs:
        cell = sums.setdefault(horse, [0.0, 0])
        cell[0] += value
        cell[1] += 1
    clusters = list(sums.values())
    mean = sum(c[0] for c in clusters) / sum(c[1] for c in clusters)
    means = []
    for _ in range(n_boot):
        picked = rng.choices(clusters, k=len(clusters))
        means.append(sum(c[0] for c in picked) / sum(c[1] for c in picked))
    means.sort()
    return mean, means[int(0.025 * (n_boot - 1))], means[int(math.ceil(0.975 * (n_boot - 1)))]


def measure(root: Path, *, files: list[Path] | None = None, min_cell: int | None = None,
            n_boot: int | None = None) -> dict:
    min_cell = MIN_CELL if min_cell is None else min_cell
    n_boot = N_BOOT if n_boot is None else n_boot
    horses = load_profiles(cache_files(root) if files is None else files)
    rows = build_rows(horses)
    control = fit_baselines(rows) if rows else 0
    cells: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        for base, mark in r["events"]:
            cells[(base, mark)].append(r)
        for mark in {mark for _, mark in r["events"]}:
            cells[(ANY, mark)].append(r)
    rng = random.Random(SEED)
    out = []
    for (gear, mark), members in sorted(cells.items(), key=lambda kv: ("1-2".index(kv[0][1]), -len(kv[1]))):
        if len(members) < min_cell:
            continue
        out.append({
            "gear": gear, "event": mark, "n": len(members),
            "prev_top3": sum(r["prev_top3"] for r in members) / len(members),
            "top3": sum(r["top3"] for r in members) / len(members),
            "vs_market": cluster_ci([(r["top3"] - r["x_top3"], r["horse"]) for r in members
                                     if r["x_top3"] is not None], rng, n_boot),
            "vs_own_len": cluster_ci([(r["len"] - r["x_len"], r["horse"]) for r in members
                                      if r["x_len"] is not None], rng, n_boot),
        })
    return {"horses": len(horses), "runs": len(rows), "control": control,
            "last_run": max((r["date"] for r in rows), default=None), "cells": out}


def _pp(ci) -> str:
    return "—" if ci is None else f"{ci[0] * 100:+.1f}pp [{ci[1] * 100:+.1f},{ci[2] * 100:+.1f}]"


def _name(cell: dict) -> str:
    event = EVENT_ZH[cell["event"]]
    gear = cell["gear"]
    return event if gear == ANY else f"{event} {gear}{GEAR_ZH.get(gear, '')}"


def record(result: dict, ledger: Path, today: date | None = None) -> None:
    """每週一行，同一日重跑就覆蓋嗰日嗰行。"""
    stamp = (today or date.today()).isoformat()
    kept = []
    if ledger.is_file():
        for line in ledger.read_text(encoding="utf-8").splitlines():
            try:
                if json.loads(line).get("date") != stamp:
                    kept.append(line)
            except ValueError:
                continue
    kept.append(json.dumps({"date": stamp, **result}, ensure_ascii=False))
    ledger.write_text("\n".join(kept) + "\n", encoding="utf-8")


def section(root: Path, *, write_ledger: bool = False, today: date | None = None) -> str:
    result = measure(Path(root))
    head = "\n\n🔧 配備變動追蹤（只做診斷，唔入分）"
    if not result["cells"]:
        return f"{head}：往績 cache 未夠數據（{result['runs']} 仗）"
    if write_ledger:
        record(result, Path(root) / LEDGER_NAME, today)
    lines = [f"{head}｜{result['horses']} 匹 {result['runs']} 仗（至 {result['last_run']}）",
             "對市場入位，+ = 市場低估："]
    for cell in result["cells"]:
        if cell["gear"] == ANY:
            lines.append(f"{_name(cell)} n={cell['n']}：上仗入位 {cell['prev_top3']:.0%} → 今仗 {cell['top3']:.0%}，"
                         f"{_pp(cell['vs_market'])}")
    flagged = [c for c in result["cells"] if c["gear"] != ANY and c["vs_market"]
               and (c["vs_market"][1] > 0 or c["vs_market"][2] < 0)]
    flagged.sort(key=lambda c: -abs(c["vs_market"][0]))
    if flagged:
        lines.append("CI 唔跨零嘅格（未做多重比較修正）：")
        lines.extend(f"・{_name(c)} n={c['n']}：{_pp(c['vs_market'])}" for c in flagged[:MAX_FLAGGED])
        if len(flagged) > MAX_FLAGGED:
            lines.append(f"・…另有 {len(flagged) - MAX_FLAGGED} 格")
    else:
        lines.append("逐個配備冇一格 CI 唔跨零。")
    return "\n".join(lines)


def table(root: Path) -> str:
    result = measure(Path(root))
    lines = [f"{result['horses']} 匹｜{result['runs']} 仗非初出｜control {result['control']} 仗"]
    for cell in result["cells"]:
        own = cell["vs_own_len"]
        lines.append(f"{_name(cell):<14} n={cell['n']:<5} 上仗入位 {cell['prev_top3']:.1%} "
                     f"今仗 {cell['top3']:.1%}  對市場 {_pp(cell['vs_market'])}  "
                     f"對自己輸距 {'—' if own is None else f'{own[0]:+.1f} [{own[1]:+.1f},{own[2]:+.1f}]'}")
    return "\n".join(lines)


if __name__ == "__main__":
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import wongchoi_paths

    hk_root = Path(wongchoi_paths.HK_RACING)
    print(table(hk_root) if "--table" in sys.argv else section(hk_root).strip())
