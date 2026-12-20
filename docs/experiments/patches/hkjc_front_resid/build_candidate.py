#!/usr/bin/env python3
"""EXP-20261220-301 候選：表現數字以外嘅前段殘差（規格見 EXP 記錄「候選規格凍結」）。

用法：python3 build_candidate.py <arm_dir> <excluded_manifest.json> <out_dir>
  <arm_dir> 入面係 replay_two_arms.py 寫嘅逐賽日 part 檔；輸出 base.jsonl、cand.jsonl、fit.json。
  剔除 identity_audit 7 場（filtered_outcome_roster_manifest.json 嘅 excluded_keys =（日期, 場次））。
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression

CLIP = 2.0


def season(d):
    return int(d[:4]) if int(d[5:7]) >= 9 else int(d[:4]) - 1


def load_rows(arm_dir):
    rows = []
    for p in sorted(Path(arm_dir).glob("*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            rows.append(json.loads(line))
    return rows


def excluded_keys(manifest):
    m = json.loads(Path(manifest).read_text(encoding="utf-8"))
    out = set()
    for d, race in m["excluded_keys"]:
        out.add((str(d), int(race)))
    assert len(out) == 7, out
    return out


def design_ols(xs, means):
    """[1, figW, miss, total_v, miss, habit, miss]，缺值填訓練平均。"""
    out = [1.0]
    for k in ("figW", "total_v", "habit"):
        v = xs.get(k)
        out += [means[k] if v is None else v, 1.0 if v is None else 0.0]
    return out


def fit_ols(horses):
    use = [h for h in horses if h["x"].get("first_v") is not None]
    means = {k: float(np.mean([h["x"][k] for h in use if h["x"].get(k) is not None])) for k in ("figW", "total_v", "habit")}
    X = np.array([design_ols(h["x"], means) for h in use])
    y = np.array([h["x"]["first_v"] for h in use])
    coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    pred = X @ coef
    r2 = 1 - float(np.sum((y - pred) ** 2) / np.sum((y - y.mean()) ** 2))
    return {"coef": coef.tolist(), "means": means, "n": len(use), "r2": r2}


def race_z(race, ols):
    """{馬號: z}；同場 <2 匹有值 → 全部 0。"""
    coef = np.array(ols["coef"])
    rs = {}
    for h in race["horses"]:
        fv = h["x"].get("first_v")
        if fv is not None:
            rs[h["n"]] = fv - float(np.array(design_ols(h["x"], ols["means"])) @ coef)
    if len(rs) < 2:
        return {h["n"]: 0.0 for h in race["horses"]}
    mu = sum(rs.values()) / len(rs)
    return {h["n"]: (rs[h["n"]] - mu) if h["n"] in rs else 0.0 for h in race["horses"]}


def field_logit(n):
    n = max(int(n), 4)
    return math.log((3 / n) / (1 - 3 / n))


def fit_k(races, ols):
    X, y = [], []
    for r in races:
        hs = [h for h in r["horses"] if h.get("pos")]
        if sum(1 for h in hs if h["pos"] <= 3) < 3:
            continue
        mu = sum(h["raw"] for h in r["horses"]) / len(r["horses"])
        z = race_z(r, ols)
        fl = field_logit(len(r["horses"]))
        for h in hs:
            X.append([h["raw"] - mu, fl, z[h["n"]]])
            y.append(1 if h["pos"] <= 3 else 0)
    lr = LogisticRegression(C=1e6, max_iter=2000).fit(np.array(X), np.array(y))
    a, g, b = lr.coef_[0]
    return {"alpha": float(a), "gamma": float(g), "beta": float(b), "k": float(b / a), "n": len(y)}


def main():
    arm_dir, manifest, out_dir = sys.argv[1:4]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    excl = excluded_keys(manifest)
    rows = load_rows(arm_dir)
    errors = [r for r in rows if "error" in r]
    races = [r for r in rows if "horses" in r and (r["date"], int(r["race"])) not in excl]
    races.sort(key=lambda r: (r["date"], r["meeting"], int(r["race"])))
    # baseline picks 必須 = raw 排序（否則加 Δraw 重排唔公平）
    tie_bad = sum(1 for r in races if [h["n"] for h in sorted(r["horses"], key=lambda h: (-h["raw"], h["n"]))][:len(r["picks"])] != r["picks"])
    fits, changed, cov, tot = {}, 0, 0, 0
    with (out / "base.jsonl").open("w") as fb, (out / "cand.jsonl").open("w") as fc:
        for s in sorted({season(r["date"]) for r in races}):
            test = [r for r in races if season(r["date"]) == s]
            train = [r for r in races if season(r["date"]) < s]
            if train:
                ols = fit_ols([h for r in train for h in r["horses"]])
                kfit = fit_k(train, ols)
                fits[s] = {"ols": ols, "k": kfit, "train_races": len(train)}
            for r in test:
                fb.write(json.dumps(r, ensure_ascii=False) + "\n")
                c = json.loads(json.dumps(r))
                tot += len(c["horses"])
                if train:
                    z = race_z(c, fits[s]["ols"])
                    k = fits[s]["k"]["k"]
                    for h in c["horses"]:
                        if z[h["n"]] != 0.0:
                            cov += 1
                            h["raw"] = round(h["raw"] + max(-CLIP, min(CLIP, k * z[h["n"]])), 6)
                new = [h["n"] for h in sorted(c["horses"], key=lambda h: (-h["raw"], h["n"]))][:len(c["picks"])]
                changed += new != c["picks"]
                c["picks"] = new
                c["arm"] = c.get("arm", "") + "+front_resid"
                fc.write(json.dumps(c, ensure_ascii=False) + "\n")
    summary = {"arm_dir": arm_dir, "races": len(races), "excluded_matched": sum(1 for r in rows if "horses" in r and (r["date"], int(r["race"])) in excl),
               "errors": len(errors), "error_samples": errors[:5], "baseline_picks_not_raw_order": tie_bad,
               "runners": tot, "runners_with_delta": cov, "races_picks_changed": changed,
               "fits": {str(k): v for k, v in fits.items()}}
    (out / "fit.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(json.dumps({k: v for k, v in summary.items() if k != "fits"}, ensure_ascii=False))
    for s, f in fits.items():
        print(s, "train", f["train_races"], "OLS r2", round(f["ols"]["r2"], 3), "n", f["ols"]["n"], "k", round(f["k"]["k"], 4), "beta", round(f["k"]["beta"], 4))


if __name__ == "__main__":
    main()
