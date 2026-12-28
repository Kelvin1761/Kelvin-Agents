#!/usr/bin/env python3
"""只讀整理 EXP-20261227-01 Colab 輸出（本機 `colab_queue/{results,judges}/au-dimpit-20261227-*`），方便貼入實驗記錄。

用法：
  python3 docs/experiments/patches/au_dimpit_candidates_20261228/summarize_dimpit_01.py <dimpit.json>...
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def _fmt(ci) -> str:
    if not ci or len(ci) < 3:
        return "—"
    return f"{ci[0]:+.5f} [{ci[1]:+.5f}, {ci[2]:+.5f}]"


def main(argv: list[str]) -> int:
    if not argv:
        raise SystemExit("請傳入一個或多個 dimpit.json")
    rows = []
    for raw in argv:
        doc = json.loads(Path(raw).read_text(encoding="utf-8"))
        rows.extend(doc.get("results") or [])
    print("| 底 | 維度 | 對照 | 候選 | 判決 | Δlog-loss [95% CI] | p | AUC下界 | Gold pp | Good pp |")
    print("|---|---|---|---|---|---|---:|---:|---:|---:|")
    for r in rows:
        auc_lo = (r.get("auc_delta") or [None, None])[1]
        gold = (r.get("gold_pp") or [None])[0]
        good = (r.get("good_pp") or [None])[0]
        p = r.get("p_dlogloss_ge0_boot")
        print(
            f"| {r['base']} | {r['dim']} | {r['baseline']} | {r['candidate']} | {r['verdict']} | "
            f"{_fmt(r.get('dlogloss'))} | {('—' if p is None else f'{p:.4g}')} | "
            f"{('—' if auc_lo is None else f'{auc_lo:+.4f}')} | "
            f"{('—' if gold is None else f'{gold:+.2f}')} | "
            f"{('—' if good is None else f'{good:+.2f}')} |"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
