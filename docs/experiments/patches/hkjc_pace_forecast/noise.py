"""EXP-20261223-20 描述：步速估到相關 ρ 時對 C 嘅 Δlog-loss（v5 校準）＋目標健全性。用法：noise.py <out_dir>"""
import json, sys
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[4]; sys.path.insert(0, str(ROOT / ".agents/skills/hkjc_racing/hkjc_reflector/scripts"))
import hkjc_replay_compare_v5 as v
o = Path(sys.argv[1]); L = lambda n: v.load(o / f"{n}.jsonl"); B = L("C"); keys = v.dev_scored_keys(B, sorted(B)); S = lambda k: v.season(B[k]["date"])
def losses(X):
    r = {}
    for s in (2021, 2022, 2023):
        ab = v.fit([X[k] for k in sorted(X) if S(k) < s])
        for k in keys:
            if S(k) == s: r[k] = v.ll(X[k], ab)
    return np.array([r[k][0] for k in keys])
b = losses(B); n_h = sum(sum(1 for h in B[k]["horses"] if h["pos"]) for k in keys); print("場次", len(keys), "C 每匹", b.sum() / n_h)
for n in ("O", "R"): print(n, round(float((losses(L(n)) - b).sum() / n_h), 5))
for rho in (20, 30, 40, 50, 70):
    d = [float((losses(L(f"_N{rho}_{s}")) - b).sum() / n_h) for s in range(5)]; print(f"ρ={rho/100}", round(np.mean(d), 5), [round(x, 5) for x in d])
