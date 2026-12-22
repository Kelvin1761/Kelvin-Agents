"""AU 全 leaf 體檢（只診斷）：逐個現役 leaf 設做中性 60，量頭五位排序 AUC 變化。

    python3 checkup.py BASE.json out.json
全 dev（回放語料首 85% 日期之內，由輸入檔 SHA 鎖定）；按賽日配對 bootstrap 2,000 次，seed 20261222；
p = 賽日 sign-flip 雙尾，Holm 校正。正數 = 剷走反而準咗（可能係負累）。結果只可以出假設，唔准直接改權重。
"""
import hashlib
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts"))
import au_eval  # noqa: E402
import numpy as np  # noqa: E402
from au_racing_engine.dimensions import MATRIX_FORMULAS  # noqa: E402

SHA = "344bffdee2cae4e7bd0c633507356efb3f6c64ee5d1d226fa8b8b7d9c44aee90"


def leaves():
    out = {}
    for dim, parts in MATRIX_FORMULAS.items():
        w = float(au_eval.MATRIX_WEIGHTS.get(dim, 0))
        for part in parts:
            leaf, share = (part[0], part[1]) if isinstance(part, (tuple, list)) else (part, parts[part])
            if w and share:
                out[leaf] = out.get(leaf, 0) + w * float(share)
    return out


def main(src, dst):
    raw = Path(src).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SHA, "唔係凍結咗嘅 dev 語料"
    races = au_eval.load_races(src)
    day = np.array([r["date"] for r in races])
    days, di = np.unique(day, return_inverse=True)

    def by_day(scorer, top=True):
        p = np.array(au_eval._pairs(races, scorer, top), float)
        return np.bincount(di, p[:, 0], len(days)), np.bincount(di, p[:, 1], len(days))

    base = au_eval.default_scorer
    drift = max(abs(base(x) - x["ability"]) for r in races for x in r["rows"] if x.get("ability") is not None)
    assert drift < 1e-3, f"語料同現行公式唔一致：{drift}"
    b0, c0 = by_day(base)
    a0 = b0.sum() / c0.sum()
    top3 = au_eval._counts(races, base)
    rng = np.random.default_rng(20261222)
    idx = rng.integers(0, len(days), (2000, len(days)))
    flips = rng.choice([-1., 1.], (5000, len(days)))
    rows = []
    for leaf, weight in leaves().items():
        def scorer(row, leaf=leaf):
            return base(dict(row, features={**row["features"], leaf: 60.0}))
        b, c = by_day(scorer)
        d = b.sum() / c.sum() - a0
        boot = b[idx].sum(1) / c[idx].sum(1) - b0[idx].sum(1) / c0[idx].sum(1)
        part = b - b0 - d * 0                       # 每日一致對數差；分母一樣時就係 AUC 差
        p = float((1 + np.sum(np.abs(flips @ part) >= abs(part.sum()))) / 5001)
        sixth = [float(b[s].sum() / c[s].sum() - b0[s].sum() / c0[s].sum()) for s in np.array_split(np.arange(len(days)), 6)]
        vals = [x["features"].get(leaf) for r in races for x in r["rows"]]
        live = float(np.mean([v is not None and abs(float(v) - 60) > 1e-9 for v in vals]))
        k = au_eval._counts(races, scorer)
        rows.append(dict(leaf=leaf, weight=round(weight, 4), non_neutral=live, d_auc=float(d),
                         ci=[float(x) for x in np.percentile(boot, [2.5, 97.5])], p=p, blocks=sixth,
                         d_good=k["good_positional"] - top3["good_positional"], d_gold=k["gold"] - top3["gold"]))
    rows.sort(key=lambda r: r["p"])
    run = 0
    for i, r in enumerate(rows):
        run = max(run, min(1, r["p"] * (len(rows) - i)))
        r["p_holm"] = run
    rows.sort(key=lambda r: -r["d_auc"])
    Path(dst).write_text(json.dumps(dict(exploratory=True, model_changed=False, sha=SHA, races=len(races), days=len(days),
                                         first=days[0], last=days[-1], base_auc=a0, rows=rows), ensure_ascii=False, indent=1))
    print(f"{len(races)} 場 {len(days)} 日 {days[0]}→{days[-1]} base 頭五位 AUC {a0:.4f} drift {drift:.6f}")
    for r in rows:
        print(f"{r['leaf']:28s} 權重 {r['weight']:.3f} 有料 {r['non_neutral']:.0%} 剷走ΔAUC {r['d_auc']:+.4f} [{r['ci'][0]:+.4f},{r['ci'][1]:+.4f}] "
              f"Holm p {r['p_holm']:.3f} 正段 {sum(x > 0 for x in r['blocks'])}/6 Good {r['d_good']:+.2f} Gold {r['d_gold']:+.2f}")


if __name__ == "__main__":
    main(*sys.argv[1:])
