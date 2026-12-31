"""EXP-20261231-01 接正式（預設開，WC_NBA_ABSENCE_BASE=0 退回）：final_L.pkl（xgboost）→ 純數字樹檔（numpy 計），再同 predict.py 原模型逐行對。

寫法跟 docs/experiments/patches/nba_new_base_live_20261228/export_trees.py（booster／arrays／max_finite_difference 直接用佢嗰份）。
用法（隔離 Python，要有 xgboost／scipy／pandas）：
  python -I export_absence_base.py <final_L.pkl> <repo> <輸出資料夾> <真名單版 feat.2027.csv> [--rows N] [--force]
  輸出資料夾 = <WongChoiControl>/models/nba-new-base-absence-20261231（new_base.absence_data_dir() 預設）
  feat = build.py --real-list --merge 出嘅 <w2>/s27real/table/feat.2027.csv（有 102 欄＋L 25 欄）

規矩：
  1. pkl 只准係自己 Colab 單 nba-absence-final-20261231 嘅輸出：路徑要係 …/nba-absence-final-20261231/attempt-*/final_L.pkl，
     同一資料夾 summary.json 要寫 part = final、arms 有 L；pkl 入面 exp = EXP-20261231-01、arm = L、欄 = 102 + L 25（L 喺最尾、次序同 build.py）。
  2. 寫 <輸出>/new_base_absence_trees.npz.tmp，用 repo 嘅 nba_engine/new_base.py（生產同一份 code）計；同 predict.py 原算法
     （xgboost＋scipy，唔做最後 float32）逐行比：樹 margin、分鐘分格、每 stat 每條線 P(X≥線)。
  3. 全部 P(X≥線) 差 ≤1e-9 先改名做 new_base_absence_trees.npz，同寫 repo nba_engine/new_base_absence_model.json 嘅 sha256；
     唔過就留 .tmp、exit 1、manifest 唔改。現行 new_base_model.json 永遠唔掂。
  4. （覆核甲 6）--rows N = 試跑：只驗算抽樣行，寫 <輸出>/new_base_absence_trees.npz.rows<N>.tmp，**永遠唔改名、唔寫 manifest**。
     只有冇 --rows、而且全部合資格行逐行核對（核對行數 = 全部行數）先准發佈。
  5. （覆核丙／第二輪甲 5）完成紀錄只由正式 control root（wongchoi_paths.control_state_root()）嘅
     colab_queue/done/nba-absence-final-20261231.json 攞，outcome 要係 "ok"；pkl 要喺同一 control root 嘅
     colab_queue/results/<JOB>/attempt-*/；pkl 同 summary.json 要喺 outputs 入面、sha256 對得上；任何一樣唔啱即停。
     完成紀錄本身嘅 sha256 寫入 manifest。
  6. 樹檔先改名、manifest 後寫，兩步之間中斷 = SHA 對唔上 = new_base.load_absence_model 讀唔到 = 退返現行新底；
     重跑一次（加 --force）就補返，唔另設交易機制。
只用 2026-11-30 或之前、剔走 10-29／11-01／11-02／11-03 嘅特徵行（dev_inputs.allowed）；唔讀任何賽果。
"""
import argparse
import hashlib
import importlib.util
import json
import os
import pickle
import sys
from pathlib import Path

import numpy as np

LIVE = Path(__file__).resolve().parents[1] / "nba_new_base_live_20261228"
sys.path.insert(0, str(LIVE))
from dev_inputs import feature_rows  # noqa: E402

_spec = importlib.util.spec_from_file_location("_export_trees_ref", LIVE / "export_trees.py")
_ref = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ref)
booster, arrays, max_finite_difference, sha256 = _ref.booster, _ref.arrays, _ref.max_finite_difference, _ref.sha256
STATS, EDGES, YMAX = _ref.STATS, _ref.EDGES, _ref.YMAX
EXP, JOB, ARM = "EXP-20261231-01", "nba-absence-final-20261231", "L"
TREES, MANIFEST = "new_base_absence_trees.npz", ".agents/skills/nba/nba_engine/new_base_absence_model.json"


# 特徵表用美國日；留底日按悉尼日定，所以要連美國前一日都剔（同 realcheck.py 一樣）
US_HOLD = {'2026-10-28', '2026-10-29', '2026-10-31', '2026-11-01', '2026-11-02', '2026-11-03'}


def check_source(pkl: Path):
    """只收自己 Colab 單嘅結果檔（唔准本機或者第二張單嘅 pkl）。"""
    pkl = Path(pkl).resolve()
    if pkl.name != f"final_{ARM}.pkl" or not pkl.parent.name.startswith("attempt-") or pkl.parent.parent.name != JOB:
        raise SystemExit(f"pkl 唔係 {JOB}/attempt-*/final_{ARM}.pkl：{pkl}")
    try:
        summary = json.loads((pkl.parent / "summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"同一 attempt 冇可讀 summary.json：{exc}")
    if summary.get("part") != "final" or ARM not in (summary.get("arms") or []):
        raise SystemExit(f"summary.json 唔係 final 單或者冇 {ARM} 臂：{summary.get('part')} {summary.get('arms')}")
    return pkl


def control_root(repo) -> Path:
    """覆核甲 5：正式 control root 只由 wongchoi_paths.control_state_root() 攞（同 new_base.absence_data_dir 一樣），
    唔再由 pkl 所在目錄反推。"""
    repo = str(Path(repo).resolve())
    if repo not in sys.path:
        sys.path.insert(0, repo)
    from wongchoi_paths import control_state_root
    return Path(control_state_root()).resolve()


def check_done(pkl: Path, control: Path) -> dict:
    """Colab 完成紀錄（colab_queue.py 寫）：<control>/colab_queue/done/<JOB>.json，id = JOB，outcome = "ok"（冇 outcome 都唔收），
    outputs 有呢個 pkl 同同 attempt 嘅 summary.json，而且 sha256 同而家磁碟上嘅檔一樣。pkl 一定要喺
    <control>/colab_queue/results/<JOB>/attempt-*/。冇紀錄、未成功、對唔上 → 停。回傳要寫入 manifest 嘅來源 sha。"""
    pkl = Path(pkl).resolve()
    summary = pkl.parent / "summary.json"
    queue = Path(control).resolve() / "colab_queue"
    if pkl.parent.parent != queue / "results" / JOB:
        raise SystemExit(f"pkl 唔喺正式 {queue}/results/{JOB}/attempt-*/：{pkl}")
    path = queue / "done" / f"{JOB}.json"
    try:
        raw = path.read_bytes()
        record = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"冇 Colab 完成紀錄 {path}：{exc}")
    if not isinstance(record, dict) or record.get("id") != JOB or record.get("outcome") != "ok":
        raise SystemExit(f"Colab 完成紀錄唔係 {JOB} 或者未成功：{record.get('id') if isinstance(record, dict) else None} "
                         f"outcome={record.get('outcome') if isinstance(record, dict) else None}")
    listed = {}
    for item in record.get("outputs") or []:
        if isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("sha256"), str):
            listed[str(Path(item["path"]).expanduser().resolve())] = item["sha256"]
    digests = {}
    for f in (pkl, summary):
        digest = sha256(f)
        if listed.get(str(f.resolve())) != digest:
            raise SystemExit(f"{f.name} 唔喺 Colab 完成紀錄 outputs，或者 sha256 對唔上")
        digests[f.name] = digest
    return {"colab_done_record": str(path), "colab_done_record_sha256": hashlib.sha256(raw).hexdigest(),
            "source_final_pkl_sha256": digests[pkl.name], "source_summary_sha256": digests["summary.json"]}


def publish(tmp: Path, final: Path, manifest: Path, provenance: dict, *, smoke: bool, checked: int, total: int,
            worst: float) -> bool:
    """唯一發佈出口。試跑永遠 False（唔改名、唔寫 manifest）；完整驗收要全部行核對兼 ≤1e-9。"""
    if smoke:
        print(f"試跑（--rows）：核對 {checked}/{total} 行，{tmp} 留低；唔改名、唔寫 manifest")
        return False
    if total <= 0 or checked != total:
        raise SystemExit(f"未核對全部行（{checked}/{total}）；{tmp} 留低，manifest 冇改")
    if not worst <= 1e-9:
        raise SystemExit(f"唔過：P(X≥線) 最大差 {worst:.3g} > 1e-9；{tmp} 留低，manifest 冇改")
    sha = sha256(tmp)
    if sha != provenance.get("trees_sha256"):
        raise SystemExit("樹檔驗算之後有變；manifest 冇改")
    os.replace(tmp, final)
    man = json.loads(manifest.read_text(encoding="utf-8"))
    man["trees"] = {"file": final.name, "sha256": sha, "rows_checked": checked,
                    **{k: provenance[k] for k in ("source_final_pkl_sha256", "source_summary_sha256",
                                                  "colab_done_record_sha256")}}
    manifest.write_text(json.dumps(man, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return True


def check_model(m, l_cols):
    cols = list(m["columns"])
    if m.get("exp") != EXP or m.get("arm") != ARM:
        raise SystemExit(f"pkl exp／arm 唔啱：{m.get('exp')} {m.get('arm')}")
    if len(cols) != 102 + len(l_cols) or cols[-len(l_cols):] != list(l_cols) or len(set(cols)) != len(cols):
        raise SystemExit("pkl 欄唔係 102 + L 25（L 喺最尾、次序同 build.py）")
    if list(m["edges"]) != EDGES or dict(m["ymax"]) != YMAX or len(m["mids"]) != 12:
        raise SystemExit("final_L.pkl 結構唔同")
    if not all(set(m[s]) >= {"two", "direct", "q", "q3", "rounds"} for s in STATS):
        raise SystemExit("final_L.pkl 缺 two／direct／q／q3／rounds")
    return cols


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pkl"), ap.add_argument("repo"), ap.add_argument("out"), ap.add_argument("feat")
    ap.add_argument("--rows", type=int, default=None), ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    smoke = a.rows is not None                          # 有 --rows（任何值）= 試跑，永遠唔發佈
    if smoke and a.rows <= 0:
        raise SystemExit("--rows 要係正整數")
    import pandas as pd
    import xgboost as xgb
    from scipy.stats import nbinom
    sys.path.insert(0, str(Path(a.repo) / ".agents/skills/nba"))
    from nba_engine import new_base
    from nba_new_base_features import L_COLS

    pkl = check_source(a.pkl)
    provenance = check_done(pkl, control_root(a.repo))
    src_sha = provenance["source_final_pkl_sha256"]
    with open(pkl, "rb") as fh:
        m = pickle.load(fh)
    cols = check_model(m, L_COLS)

    _, records = feature_rows(a.feat)
    records = [r for r in records if r['date'] not in US_HOLD]
    if not records:
        raise SystemExit("冇合資格特徵行")
    t = pd.DataFrame.from_records(records)
    missing = sorted(set(cols) - set(t))
    if missing:
        raise SystemExit(f"特徵表缺欄（要真名單版 feat.2027.csv）：{missing[:5]}")
    for c in ("player_id", *cols):
        t[c] = pd.to_numeric(t[c])
    total = len(t)
    if smoke:
        t = t.sample(n=min(a.rows, len(t)), random_state=0).sort_index()
    for c in t.select_dtypes("float"):                                    # predict.py 原句
        t[c] = t[c].map(("%.5g" if c.startswith(("z_rate_s_", "z_rate_k_")) or c == "z_minutes_s" else "%.3g").__mod__).astype(float)
    X = t[cols].astype("float32")
    Xn = X.to_numpy()

    store, report = {}, {"source_final_pkl": str(pkl), **provenance, "rows": len(t), "rows_total": total, "smoke": smoke,
                         "xgboost": xgb.__version__, "numpy": np.__version__}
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
            store[f"{name}__bias"] = np.zeros(1, np.float32)
        report[f"{name}_trees"], report[f"{name}_depth"] = len(group), depth
    meta = dict(exp=EXP, arm=ARM, columns=cols, mids=[float(x) for x in m["mids"]], ymax=YMAX, edges=EDGES,
                cal={s: {"q": [float(v) for v in m[s]["q"]], "q3": [float(v) for v in m[s]["q3"]], "rounds": list(m[s]["rounds"])} for s in STATS},
                source_final_pkl_sha256=src_sha, colab_done_record_sha256=provenance["colab_done_record_sha256"],
                xgboost=xgb.__version__)
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    final = out_dir / TREES
    tmp = out_dir / (f"{TREES}.rows{a.rows}.tmp" if smoke else f"{TREES}.tmp")
    if not smoke and final.exists() and not a.force:
        raise SystemExit(f"{final} 已存在（要覆蓋先加 --force）")
    with open(tmp, "wb") as fh:
        np.savez_compressed(fh, meta=np.array(json.dumps(meta, sort_keys=True)), **store)
    sha = sha256(tmp)
    provenance["trees_sha256"] = sha
    model = new_base.Model(tmp, sha)
    if not model.model_id.startswith(EXP + ":"):
        raise SystemExit(f"model_id 唔啱：{model.model_id}")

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
    report["tail_max_abs_diff"], report["pass_1e-9"] = worst, worst <= 1e-9
    print(json.dumps(report, ensure_ascii=False, indent=1))
    path = Path(a.repo) / MANIFEST
    checked = len(ours) if len(ours) == len(t) else -1
    if worst > 1e-9:
        raise SystemExit(f"唔過：P(X≥線) 最大差 {worst:.3g} > 1e-9；{tmp} 留低，manifest 冇改")
    if publish(tmp, final, path, provenance, smoke=smoke, checked=checked, total=total, worst=worst):
        print(f"✅ {final}  sha256={sha}（已寫入 {path}）")


if __name__ == "__main__":
    main()
