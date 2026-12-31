"""Design sensitivity only, from the prior experiment's five-season paired DAY sums; no tipoff model fits."""

import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import NormalDist
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from nba_absence_share_20261231 import judge_sealed_ref as ref

PREVIOUS = "a4f457a53d07a9eaa62499ecd17e25ce930b3cdfbd9f46963a0badbe22ff086f"
EFFECT = 0.0005  # prespecified design alternative in per-line log-loss units
SE_FLOOR = 0.000054  # EXP-20261231-01 conservative empirical reference


def sensitivity(se):
    if not math.isfinite(se) or se < 0:
        raise ValueError("invalid design SE")
    normal = NormalDist()
    return normal.cdf(EFFECT / max(SE_FLOOR, se) - normal.inv_cdf(1 - 0.05 / 3))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("previous_pred", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args()
    if hashlib.sha256(a.previous_pred.read_bytes()).hexdigest() != PREVIOUS:
        raise ValueError("wrong frozen EXP-01 p1 predictions")
    acc = ref.read(str(a.previous_pred), False)
    if set(acc.arms) != {"L", "base"}:
        raise ValueError("expected original EXP-01 p1 dev predictions")
    days = sorted(acc.days)
    ci = ref.delta(acc, "ll", "all", "L", "base", days, ref.weights(days))
    se = (ci["hi"] - ci["lo"]) / (2 * NormalDist().inv_cdf(0.975))
    power = sensitivity(se)
    data = dict(
        exp="EXP-20270101-01",
        effect=EFFECT,
        family=3,
        previous=PREVIOUS,
        se_proxy=se,
        power=power,
        dev_rows=sum(acc.per.values()),
        days=len(days),
    )
    with a.out.open("x") as stream:
        json.dump(data, stream, indent=1)
    print(f"固定 −0.0005 設計情境，功效 {power:.1%}；門檻 50%。")
    if power < 0.5:
        raise SystemExit("功效不足，四臂一齊停。")


if __name__ == "__main__":
    main()
