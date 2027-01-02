"""EXP-20270102-21 第一步：比較兩份 `build.py replay` 輸出（唔讀賽果）。

    python3 compare.py <ROOT>/replay_base <ROOT>/replay_arm1

只收 `build.py replay` 喺重播階段已經按場次夾到 2026-11-23 嘅資料夾（之後嘅場次資料夾根本冇打開）：
- 打開 features.csv.gz 之前先核 arm_env.json：dev_end = 2026-11-23、場次日期範圍係真實日期而且 ≤ 11-23，
  兩份同一個引擎、同一份名單；唔啱即拒絕，唔會讀入任何特徵行。
- 之後逐行讀（唔係成份載入先篩），一見唔存在／唔係 ISO／dev 窗以外嘅日期即停。
- 重播特徵本身冇名次、冇 SP（replay_official 已剝走賽果同市場），所以呢度冇賽果可讀。
報：f_consistency_score 有變匹數／場次、改變幅度分佈、ability 有變匹數，同埋其他有郁嘅欄（核對用）。
舊 `au_dump_engine_leaves.py` dump（掃全 archive、帶 pos／sp）一律唔收。
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

EPS = 1e-9
START, DEV_END = "2026-08-05", "2026-11-23"
ID_COLS = ("race_id", "date", "horse_no", "horse")
TARGET = "f_consistency_score"


def iso_day(s) -> bool:
    """YYYY-MM-DD 而且係真實存在嘅日期（2026-09-31、2026-10-00 唔收）。"""
    s = str(s)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return False
    try:
        date.fromisoformat(s)
    except ValueError:
        return False
    return True


def num(s: str):
    if s == "":
        return None
    try:
        return float(s)
    except ValueError:
        return s


def changed(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) > EPS
    return a != b


def check_meta(d: Path) -> dict:
    meta_path = d / "arm_env.json"
    if not meta_path.is_file():
        raise SystemExit(f"{d} 冇 arm_env.json：只收 `build.py replay` 夾咗日期嘅重播，拒絕")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    md = meta.get("meeting_dates") or []
    if (meta.get("dev_end") != DEV_END or len(md) != 2 or not all(iso_day(x) for x in md)
            or not (START <= md[0] <= md[1] <= DEV_END)):
        raise SystemExit(f"{d} 唔係喺重播階段夾到 {DEV_END} 嘅輸出（arm_env.json：dev_end {meta.get('dev_end')!r}、"
                         f"場次日期 {md}），拒絕；未讀任何特徵行")
    return meta


def load(d: Path):
    cols, rows = None, {}
    with gzip.open(d / "features.csv.gz", "rt", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        cols = [c for c in (reader.fieldnames or []) if c not in ID_COLS]
        if TARGET not in cols or "ability" not in cols:
            raise SystemExit(f"{d} features.csv.gz 冇 {TARGET}／ability 欄")
        for r in reader:
            day = r["date"]
            if not iso_day(day) or not (START <= day <= DEV_END):
                raise SystemExit(f"{d} 有 dev 窗（{START} → {DEV_END}）以外或者唔存在嘅日期 {day!r}，即停、拒絕")
            key = (r["race_id"], int(r["horse_no"]))
            if key in rows:
                raise SystemExit(f"{d} 有重覆馬匹 {key}")
            rows[key] = {c: num(r[c]) for c in cols}
    return cols, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=Path, help="build.py replay 輸出資料夾（replay_base）")
    ap.add_argument("new", type=Path, help="build.py replay 輸出資料夾（replay_arm1／replay_arm2／另一次 replay_base）")
    a = ap.parse_args()
    mb, mn = check_meta(a.base), check_meta(a.new)          # 兩邊都過咗先開任何特徵檔
    if mb.get("engine_sha256") != mn.get("engine_sha256") or mb.get("roster_sha256") != mn.get("roster_sha256"):
        raise SystemExit("兩份重播唔係同一個引擎版本／名單，拒絕")
    cols_b, base = load(a.base)
    cols_n, new = load(a.new)
    if cols_b != cols_n:
        raise SystemExit("兩份重播欄位唔同")
    assert base.keys() == new.keys(), f"馬匹唔同：base 多 {len(base.keys() - new.keys())}、new 多 {len(new.keys() - base.keys())}"

    deltas, ability_moved, other = [], 0, Counter()
    races_c, races_a = set(), set()
    for key, b in base.items():
        c = new[key]
        if changed(b[TARGET], c[TARGET]):
            if isinstance(b[TARGET], float) and isinstance(c[TARGET], float):
                deltas.append(c[TARGET] - b[TARGET])
            else:
                other[f"{TARGET}（有一邊空白）"] += 1
            races_c.add(key[0])
        if changed(b["ability"], c["ability"]):
            ability_moved += 1
            races_a.add(key[0])
        for k in cols_b:
            if k not in (TARGET, "ability") and changed(b[k], c[k]):
                other[k] += 1

    runners = len(base)
    print(f"{mb['arm']}（{mb.get('flags')}）對 {mn['arm']}（{mn.get('flags')}）")
    print(f"場次 {len({k[0] for k in base})}  匹 {runners}  （全部 {START} → {DEV_END}）")
    print(f"consistency 有變：{len(deltas)} 匹有數值差（{100 * len(deltas) / max(1, runners):.2f}%）、{len(races_c)} 場")
    if deltas:
        ups = sum(d > 0 for d in deltas)
        mags = sorted(abs(d) for d in deltas)
        print(f"  升 {ups}、跌 {len(deltas) - ups}；|Δ| 平均 {sum(mags) / len(mags):.3f}、"
              f"中位 {mags[len(mags) // 2]:.3f}、最大 {mags[-1]:.3f}")
        print("  Δ 分佈（兩位小數）：" + "、".join(f"{k:+.2f}×{v}" for k, v in sorted(Counter(round(d, 2) for d in deltas).items())))
    print(f"ability 有變：{ability_moved} 匹、{len(races_a)} 場")
    print("其他欄有變（應該只有 consistency 下游：f_performance_quality_score、f_form_quality_score、含佢哋嘅 m_ 維度）：" +
          ("、".join(f"{k} {v}" for k, v in other.most_common()) or "冇"))


if __name__ == "__main__":
    main()
