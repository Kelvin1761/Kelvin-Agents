"""EXP-20261202-04：MS2 分歧保險掣（D1）對 C0（live 凍結 MS2）同 C1（純重擬合）—— walk-forward，唔寫 production。"""
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wf_base as ev  # EXP-20261201-23 嘅配對同 walk-forward 原件（凍結複本）

THRESH = 0.15
ev.ARMS = ("C0", "C1", "D1")


def flag(r):
    return abs(r["s2"] - 1 / r["price"]) >= THRESH


_design = ev.design


def design(rows, arm):
    if arm == "D1":
        base = _design(rows, "C1")
        hi = np.array([1.0 if flag(r) else 0.0 for r in rows])
        return np.column_stack((base, base[:, -1] * hi))
    return _design(rows, arm)


ev.design = design


def main():
    ledger = Path.home() / "WongChoiData/NBA_Market_Eval/ledger"
    rows = []
    for path in sorted(ledger.glob("????-??-??.jsonl")):
        day = path.stem
        if day < "2026-11-03":
            continue
        records = [json.loads(l) for l in path.open() if l.strip()]
        paired, _ = ev.paired_legs(records, day)
        rows.extend(paired)
    paired, failures = ev.walk_forward(rows, start="2026-11-27")
    out = {"evaluation_start": "2026-11-27", "days": dict(sorted(Counter(r["day"] for r in paired).items())),
           "n_legs": len(paired), "fit_failures": failures}
    # walk_forward 輸出每腿各臂 loss（同 baseline 嘅差）；轉成「對 C0」
    flags = {r["key"]: flag(r) for r in rows}
    rel = [{"day": r["day"], "C1": r["C1"] - r["C0"], "D1": r["D1"] - r["C0"], "f": flags.get(r["key"], False)} for r in paired]
    ev.ARMS = ("C1", "D1")                      # Holm 家族 = 兩臂（預先登記）
    out["vs_C0"] = ev.bootstrap_holm(rel, seed=20261202)
    sub = [r for r in rel if r["f"]]
    out["flagged_legs"] = len(sub)
    if len({r["day"] for r in sub}) >= 2:
        out["vs_C0_flagged_subset"] = ev.bootstrap_holm(sub, seed=20261202)
    d1c1 = [{"day": r["day"], "C1": 0.0, "D1": r["D1"] - r["C1"]} for r in rel]
    out["D1_minus_C1"] = ev.bootstrap_holm(d1c1, seed=20261202)["D1"]
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
