"""EXP-20261224-47 試上線 ②：final.pkl（xgboost）→ 純數字樹檔（numpy 計），再同原模型逐行對。

用法（隔離 Python，要有 xgboost／scipy／pandas；final.pkl 只可以係自己 Colab 單嘅輸出）：
  python -I export_trees.py <final.pkl> <repo> <輸出資料夾（資料根）> <feat.2027.csv> [--rows N] [--pred pred27.npz] [--force]

做咩：
  1. 每個 booster（minutes、四項 × two／direct）經 xgboost 自己 save_raw('json') 轉成補齊陣列；
     softprob 起點（base_score）用「同 xgboost output_margin 逐位一樣」揀，揀唔到就停。
  2. 寫 <輸出資料夾>/new_base_trees.npz.tmp，用 repo 嘅 nba_engine/new_base.py（生產同一份 code）計；
     同 predict.py 原算法（xgboost＋scipy，唔做最後 float32）逐行比：樹 margin、分鐘分格、每 stat 每條線 P(X≥線)。
  3. 全部 P(X≥線) 差 ≤1e-9 先改名做 new_base_trees.npz 同寫 repo manifest 嘅 sha256；唔過就留 .tmp、exit 1。
只用 2026-11-30 或之前、剔走 10-29／11-01／11-02／11-03 嘅特徵行；唔讀任何賽果。
"""
import argparse
import hashlib
import json
import os
import pickle
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dev_inputs import feature_rows, prediction_rows
STATS = ("PTS", "REB", "AST", "FG3M")
EDGES = [0, 6, 10, 14, 18, 21, 24, 27, 30, 33, 36, 39, 100]
YMAX = {"PTS": 90, "REB": 40, "AST": 32, "FG3M": 18}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def booster(xgb, raw):
    b = xgb.Booster()
    b.load_model(bytearray(raw))
    b.set_param({"device": "cpu"})
    return b


def arrays(b, names):
    """一個 booster → 補齊陣列。葉值喺 xgboost JSON 嘅 split_conditions（同 split_cond 共用一格）。"""
    if "best_iteration" in (b.attributes() or {}):
        raise ValueError("booster 有 best_iteration：predict 唔會用晒啲樹，numpy 版會唔同")
    js = json.loads(bytes(b.save_raw("json")))
    learner = js["learner"]
    if learner["gradient_booster"]["name"] != "gbtree":
        raise ValueError(learner["gradient_booster"]["name"])
    if list(learner.get("feature_names") or []) != list(names):
        raise ValueError("feature_names 唔同")
    model = learner["gradient_booster"]["model"]
    trees, info = model["trees"], model["tree_info"]
    T, N = len(trees), max(len(t["left_children"]) for t in trees)
    out = dict(feature=np.zeros((T, N), np.int32), threshold=np.zeros((T, N), np.float32), left=np.full((T, N), -1, np.int32),
               right=np.full((T, N), -1, np.int32), default_left=np.zeros((T, N), bool), value=np.zeros((T, N), np.float32))
    depth = 0
    for i, t in enumerate(trees):
        if any(int(x) != 0 for x in t.get("split_type") or []):
            raise ValueError("有類別分裂")
        L, R = t["left_children"], t["right_children"]
        for j in range(len(L)):
            if L[j] == -1:
                out["value"][i, j] = np.float32(t["split_conditions"][j])
            else:
                out["feature"][i, j], out["threshold"][i, j] = t["split_indices"][j], np.float32(t["split_conditions"][j])
                out["left"][i, j], out["right"][i, j], out["default_left"][i, j] = L[j], R[j], bool(t["default_left"][j])
        stack = [(0, 0)]
        while stack:
            node, d = stack.pop()
            if L[node] == -1:
                depth = max(depth, d)
            else:
                stack += [(L[node], d + 1), (R[node], d + 1)]
    base = str(learner["learner_model_param"]["base_score"]).strip("[]")
    return out, np.array(info, np.int32), depth, [float(x) for x in base.split(",")], learner["objective"]["name"]


def max_finite_difference(got, ref):
    """非有限數唔可以當對數通過。"""
    if not np.isfinite(got).all() or not np.isfinite(ref).all():
        raise ValueError("對數含非有限數")
    difference = np.abs(got - ref)
    if not np.isfinite(difference).all():
        raise ValueError("對數差含非有限數")
    return float(difference.max())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pkl"), ap.add_argument("repo"), ap.add_argument("out"), ap.add_argument("feat")
    ap.add_argument("--rows", type=int, default=0), ap.add_argument("--pred"), ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    import pandas as pd
    import xgboost as xgb
    from scipy.stats import nbinom
    sys.path.insert(0, str(Path(a.repo) / ".agents/skills/nba"))
    from nba_engine import new_base

    src_sha = sha256(a.pkl)
    with open(a.pkl, "rb") as fh:
        m = pickle.load(fh)
    cols = list(m["columns"])
    assert len(cols) == 102 and list(m["edges"]) == EDGES and dict(m["ymax"]) == YMAX and len(m["mids"]) == 12, "final.pkl 結構唔同"
    assert all(set(m[s]) >= {"two", "direct", "q", "q3", "rounds"} for s in STATS)

    _, records = feature_rows(a.feat)
    if not records:
        raise SystemExit("冇合資格特徵行")
    t = pd.DataFrame.from_records(records)
    for c in ("player_id", *cols):
        t[c] = pd.to_numeric(t[c])
    if a.rows:
        t = t.sample(n=min(a.rows, len(t)), random_state=0).sort_index()
    for c in t.select_dtypes("float"):                                    # predict.py 原句
        t[c] = t[c].map(("%.5g" if c.startswith(("z_rate_s_", "z_rate_k_")) or c == "z_minutes_s" else "%.3g").__mod__).astype(float)
    X = t[cols].astype("float32")
    Xn = X.to_numpy()

    store, report = {}, {"source_final_pkl_sha256": src_sha, "rows": len(t), "xgboost": xgb.__version__, "numpy": np.__version__}
    specs = [("minutes", m["minutes"], cols)] + [(f"{s}_{k}", m[s][k], cols + ["actual"] if k == "two" else cols) for s in STATS for k in ("two", "direct")]
    for name, raw, names in specs:
        b = booster(xgb, raw)
        arr, group, depth, base, objective = arrays(b, names)
        for k, v in arr.items():
            store[f"{name}__{k}"] = v
        store[f"{name}__group"], store[f"{name}__depth"] = group, np.array(depth)
        G = int(group.max()) + 1
        if name == "minutes":
            assert objective == "multi:softprob" and G == 12, objective
            want = b.predict(xgb.DMatrix(X), output_margin=True).reshape(len(X), G)
            base = base * G if len(base) == 1 else base
            for cand, label in ((base, "identity"), (np.log(base).tolist(), "log")):
                store[f"{name}__bias"] = np.array(cand, np.float32)
                got = new_base.Forest(store, name).margin(Xn)
                if np.array_equal(got, want):
                    report["minutes_bias"] = label
                    break
            else:
                raise SystemExit("softprob 起點對唔上 xgboost output_margin（numpy 版唔准用）")
        else:
            assert objective == "count:poisson" and G == 1, objective
            store[f"{name}__bias"] = np.zeros(1, np.float32)              # 一定用 base_margin，起點唔用
        report[f"{name}_trees"], report[f"{name}_depth"] = len(group), depth
    meta = dict(exp="EXP-20261224-47", columns=cols, mids=[float(x) for x in m["mids"]], ymax=YMAX, edges=EDGES,
                cal={s: {"q": [float(v) for v in m[s]["q"]], "q3": [float(v) for v in m[s]["q3"]], "rounds": list(m[s]["rounds"])} for s in STATS},
                source_final_pkl_sha256=src_sha, xgboost=xgb.__version__)
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    final, tmp = out_dir / "new_base_trees.npz", out_dir / "new_base_trees.npz.tmp"
    if final.exists() and not a.force:
        raise SystemExit(f"{final} 已存在（要覆蓋先加 --force）")
    with open(tmp, "wb") as fh:
        np.savez_compressed(fh, meta=np.array(json.dumps(meta, sort_keys=True)), **store)
    sha = sha256(tmp)
    model = new_base.Model(tmp, sha)

    # ── 原算法（predict.py，xgboost＋scipy），只係最後唔轉 float32 ──
    def nbp(mu, k, top):
        p = nbinom.pmf(np.arange(top + 1)[None], k[:, None], (k / (k + mu))[:, None])
        p[:, -1] += 1 - p.sum(1)
        return np.clip(p, 1e-12, 1)

    def apply(q, mu):
        v = np.exp(q[0] + q[1] * np.log(np.clip(mu, .02, None)))
        return v, np.exp(np.clip(q[2] + q[3] * np.log(v), -3, 7))

    pm = booster(xgb, m["minutes"]).predict(xgb.DMatrix(X))
    report["minutes_prob_max_abs_diff"] = float(np.abs(new_base.softmax(model.minutes.margin(Xn)) - pm).max())
    ours = model.distributions(t[cols].to_dict("records"))
    worst = 0.0
    for s in STATS:
        smu = np.clip(t[f"z_rate_s_{s.lower()}"].to_numpy(), .05, None)
        start, two, b = np.log(smu / t.z_minutes_s.to_numpy()), 0, booster(xgb, m[s]["two"])
        bad = 0
        for j, c in enumerate(m["mids"]):
            dm = xgb.DMatrix(X.assign(actual=np.float32(c)), base_margin=start + np.log(c))
            mine = model.two[s].margin(np.column_stack([Xn, np.full(len(Xn), np.float32(c))]), start + np.log(c))[:, 0]
            bad += int((b.predict(dm, output_margin=True) != mine).sum())
            two = two + pm[:, j:j + 1] * nbp(*apply(m[s]["q"], b.predict(dm)), YMAX[s])
        d = booster(xgb, m[s]["direct"])
        dm = xgb.DMatrix(X, base_margin=np.log(smu))
        bad_direct = int((d.predict(dm, output_margin=True) != model.direct[s].margin(Xn, np.log(smu))[:, 0]).sum())
        ref = (two + nbp(*apply(m[s]["q3"], d.predict(dm)), YMAX[s])) / 2
        got = np.stack([r[s] for r in ours])
        tails = lambda p: np.cumsum(p[:, ::-1], 1)[:, ::-1][:, 1:]  # noqa: E731  P(X≥1..ymax)
        diff = max_finite_difference(tails(got), tails(ref))
        worst = max(worst, diff)
        report[s] = {"two_margin_mismatch": bad, "direct_margin_mismatch": bad_direct,
                     "pmf_max_abs_diff": float(np.abs(got - ref).max()), "tail_max_abs_diff": diff}
    if a.pred:
        z = prediction_rows(a.pred, STATS, set(t.date))
        idx = {(str(d), int(p)): i for i, (d, p) in enumerate(zip(z["date"], z["player_id"]))}
        rows = [idx.get((str(d), int(p))) for d, p in zip(t.date, t.player_id)]
        keep = [i for i, r in enumerate(rows) if r is not None]
        report["vs_pred27"] = {"rows": len(keep), **{s: float(np.abs(np.stack([ours[i][s] for i in keep]) - z[s][[rows[i] for i in keep]]).max())
                                                    for s in STATS}, "_note": "pred27 存 float32，差 ~1e-7 屬正常"}
    report["tail_max_abs_diff"], report["pass_1e-9"] = worst, worst <= 1e-9
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if worst > 1e-9:
        raise SystemExit(f"唔過：P(X≥線) 最大差 {worst:.3g} > 1e-9；{tmp} 留低，manifest 冇改")
    os.replace(tmp, final)
    path = Path(a.repo) / ".agents/skills/nba/nba_engine/new_base_model.json"
    man = json.loads(path.read_text(encoding="utf-8"))
    man["trees"] = {"file": final.name, "sha256": sha, "source_final_pkl_sha256": src_sha}
    path.write_text(json.dumps(man, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"✅ {final}  sha256={sha}（已寫入 {path}）")


if __name__ == "__main__":
    main()
