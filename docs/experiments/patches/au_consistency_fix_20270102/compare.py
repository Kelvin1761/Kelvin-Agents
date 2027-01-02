"""EXP-20270102-21 第一步：比較兩份 au_dump_engine_leaves 輸出（唔讀賽果）。

    python3 compare.py BASE.json NEW.json [--until 2026-11-23]

報：f consistency_score 有變匹數／場次、改變幅度分佈、ability 有變匹數，同埋其他有郁嘅 feature 欄（核對用）。
`pos`／`sp` 一律唔讀。
"""
from __future__ import annotations

import argparse
import json
from collections import Counter

EPS = 1e-9


def load(path, until):
    races = json.load(open(path, encoding="utf-8"))["races"]
    return {(r["date"], r["meeting"], r["race"]): {row["n"]: row for row in r["rows"]}
            for r in races if not until or r["date"] <= until}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("new")
    ap.add_argument("--until", default="2026-11-23", help="只計呢日或之前（空字串＝全部）")
    a = ap.parse_args()
    base, new = load(a.base, a.until), load(a.new, a.until)
    assert base.keys() == new.keys(), f"場次唔同：base 多 {len(base.keys() - new.keys())}、new 多 {len(new.keys() - base.keys())}"

    runners = 0
    deltas, ability_moved, other = [], 0, Counter()
    races_c, races_a = set(), set()
    for key, brows in base.items():
        nrows = new[key]
        assert brows.keys() == nrows.keys(), f"{key} 馬匹名單唔同"
        for n, b in brows.items():
            c = nrows[n]
            runners += 1
            d = c["features"]["consistency_score"] - b["features"]["consistency_score"]
            if abs(d) > EPS:
                deltas.append(d)
                races_c.add(key)
            if abs(c["ability"] - b["ability"]) > EPS:
                ability_moved += 1
                races_a.add(key)
            for k, v in b["features"].items():
                if k != "consistency_score" and abs(c["features"][k] - v) > EPS:
                    other[k] += 1

    print(f"場次 {len(base)}  匹 {runners}  （--until {a.until or '全部'}）")
    print(f"consistency 有變：{len(deltas)} 匹（{100 * len(deltas) / max(1, runners):.2f}%）、{len(races_c)} 場")
    if deltas:
        ups = sum(d > 0 for d in deltas)
        mags = sorted(abs(d) for d in deltas)
        print(f"  升 {ups}、跌 {len(deltas) - ups}；|Δ| 平均 {sum(mags) / len(mags):.3f}、"
              f"中位 {mags[len(mags) // 2]:.3f}、最大 {mags[-1]:.3f}")
        print("  Δ 分佈（兩位小數）：" + "、".join(f"{k:+.2f}×{v}" for k, v in sorted(Counter(round(d, 2) for d in deltas).items())))
    print(f"ability 有變：{ability_moved} 匹、{len(races_a)} 場")
    print("其他 feature 有變（應該只有 consistency 下游，例如 performance_quality 後備）：" +
          ("、".join(f"{k} {v}" for k, v in other.most_common()) or "冇"))


if __name__ == "__main__":
    main()
