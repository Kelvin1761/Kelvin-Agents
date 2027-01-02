"""EXP-20270102-22 判官（入隊前封存；睇結果之前寫低，唔准改）。

  judge.py main     --pack P --main R2021 R2022 R2023 --out OUT
  judge.py describe --pack P --main R2021 R2022 R2023 --drop pfig=R incident=R age=R debut=R --out OUT

主判（main）：A（正式 F2 欄＋四組六欄）對 O（正式 F2 欄），同種子 0、同三折、兩臂共用同一份乾淨表引擎底分
（study.inputs("clean")），只有 TabICL 機率唔同；之後行 EXP-20261229-08 同一個 study.judge＋原裝 v5.2（null 200）。
  過關       ＝ v5.2 dev PASS，而且同市場差距點估計 ≤ 0
  明顯變差   ＝ v5.2 Δlog-loss 95% CI 下界 > 0
  其餘 CI 上界 < 0 但護欄／null／市場差距唔過 ＝ REJECT；CI 跨零 ＝ 樣本分唔到
拆解（describe）：D<組>＝A 減嗰組，同 A 比；正＝拆走之後變差。只係描述，冇判決行，唔准用嚟揀子集。
"""
import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path

import pandas as pd

REPO = Path(os.environ.get("WC_REPO_ROOT") or Path(__file__).resolve().parents[4])
sys.path.insert(0, str(REPO / "docs/experiments/patches/hkjc_tabicl_clean_20261229"))
import study  # noqa: E402

EXP = "EXP-20270102-22"
CLEAN_CONTEXT = "a8bd29bf12c9d1027f9e2f75bda3bbbe454fedfbcbedf61a7ab8a0d6cf7cc624"
KEY = study.KEY
PRED_COLUMNS = ["date", "race", "n", "season", "part", "p", "arm"]
LL = re.compile(r"Δlog-loss（每匹）([+-][\d.]+) \[([+-][\d.]+),([+-][\d.]+)\]")
V52 = re.compile(r"v5\.2 判決：(PASS|REJECT)")
GROUP_NAMES = {"pfig": "表現數字", "incident": "上仗事件報告", "age": "馬齡", "debut": "初出馬練馬師"}


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def decide(ll_lo, ll_hi, v52_pass, gap_mean):
    """預先登記嘅三類判讀（主判同 power.py 共用同一個函數）。"""
    if ll_lo > 0:
        return "REJECT（明顯變差）"
    if v52_pass and gap_mean is not None and gap_mean <= 0:
        return "過關（新季確認後先問 Kelvin）"
    if ll_hi < 0:
        return "REJECT（log-loss 好咗但 v5.2 護欄、null 或同市場差距唔過）"
    return "樣本分唔到"


def collect(pack, folders, arms, synthetic=False):
    """核對 Colab 輸出同封存包：job、腳本雜湊、預測雜湊、模式；每臂要啱啱好覆蓋本機 reference 嘅 OOF／test 名單。"""
    manifest = json.loads((pack / "manifest.json").read_text())
    if manifest["experiment"] != EXP or manifest["synthetic"] is not synthetic or manifest["context_sha256"] != CLEAN_CONTEXT:
        raise ValueError("pack 唔係本實驗、模式唔啱或者 context 唔同")
    if sha(pack / "reference.csv.gz") != manifest["reference"]:
        raise ValueError("本機 reference 改過")
    ref = pd.read_csv(pack / "reference.csv.gz")
    frames = []
    for folder in folders:
        summary = json.loads((folder / "summary.json").read_text())
        job = manifest["jobs"].get(summary.get("job"))
        if (job is None or summary.get("script") != job["script"] or summary.get("pred") != sha(folder / "pred.csv")
                or summary.get("fake") is not synthetic or summary.get("arms") != job["arms"]):
            raise ValueError(f"{folder} 唔係登記咗嘅單或者內容改過")
        pred = pd.read_csv(folder / "pred.csv")
        if list(pred.columns) != PRED_COLUMNS or not pred.p.between(0, 1).all():
            raise ValueError("預測欄或者機率唔啱")
        frames.append(pred)
    pred = pd.concat(frames, ignore_index=True)
    if pred.duplicated([*KEY, "season", "part", "arm"]).any():
        raise ValueError("重覆預測")
    out = {}
    for arm in arms:
        a = pred[pred.arm == arm].drop(columns="arm")
        m = ref.merge(a, on=[*KEY, "season", "part"], how="outer", validate="one_to_one", indicator=True)
        if not m._merge.eq("both").all():
            raise ValueError(f"{arm} 臂預測同本機名單唔齊")
        out[arm] = a
    return manifest, out


def as_inputs(pred, temp, name):
    """交 study.inputs("clean")：stamp 寫明呢批機率係喺乾淨表 context 上訓練（pack manifest 已核 CLEAN_CONTEXT），
    所以兩臂都會配同一份乾淨表 blend_raw、同一份官方名次同獨贏價。"""
    folder = temp / name
    folder.mkdir()
    path = folder / "pred.csv"
    pred[[*KEY, "p", "part", "season"]].to_csv(path, index=False)
    stamp = dict(arm="clean", tabicl="2.2.1", random_state=0, n_estimators=2, pred_sha256=study.digest(path),
                 context_sha256=CLEAN_CONTEXT)
    (folder / "manifest.json").write_text(json.dumps(stamp, sort_keys=True))
    return study.inputs("clean", path)


def moved(left, right):
    m = left[[*KEY, "season", "part", "p"]].merge(right[[*KEY, "season", "part", "p"]], on=[*KEY, "season", "part"],
                                                   validate="one_to_one")
    return float((m.p_x - m.p_y).abs().gt(1e-6).mean())


def fmt(metric, scale=1.0, digits=5):
    d, (lo, hi) = metric["delta"] * scale, (x * scale for x in metric["ci"])
    return f"{d:+.{digits}f} [{lo:+.{digits}f}, {hi:+.{digits}f}]"


def two_sided_p(delta, lo, hi):
    se = (hi - lo) / (2 * 1.959964)
    return 1.0 if se <= 0 else math.erfc(abs(delta / se) / math.sqrt(2))


def holm(ps):
    adjusted, running = {}, 0.0
    for i, k in enumerate(sorted(ps, key=ps.get)):
        running = max(running, min(1.0, (len(ps) - i) * ps[k]))
        adjusted[k] = running
    return adjusted


def main_verdict(a):
    if study.context_digest(study.source("clean")) != CLEAN_CONTEXT:
        raise ValueError("乾淨表 context 變咗")
    _, arms = collect(a.pack, a.main, ["O", "A"], a.synthetic)
    a.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=a.out) as temp:
        left, right = as_inputs(arms["O"], Path(temp), "O"), as_inputs(arms["A"], Path(temp), "A")
    share = moved(left, right)
    if share == 0:
        raise ValueError("A 臂機率同 O 一模一樣：新欄冇接通，唔判")
    contract = a.out / "contract"
    report = study.judge(left, right, contract_dir=contract)
    text = (contract / "v52.txt").read_text()
    v, d = V52.search(text), LL.search(text)
    if not v or not d:
        raise ValueError("v5.2 輸出搵唔到判決或者 log-loss 行")
    ll, lo, hi = map(float, d.groups())
    aa = ""
    if a.aa:   # 描述：O 臂同 EXP-20261229-08 乾淨表封存預測比（同配方，差距＝GPU／重跑雜訊量級）
        old = study.inputs("clean", a.aa)
        m = left.merge(old[[*KEY, "season", "part", "p"]], on=[*KEY, "season", "part"], validate="one_to_one")
        aa = (f"A/A：O 臂對 EXP-20261229-08 封存預測 {len(m)} 匹次，最大 |Δp| {float((m.p_x - m.p_y).abs().max()):.2e}，"
              f"{float((m.p_x - m.p_y).abs().gt(1e-6).mean()):.1%} 匹次有差")
    gap = report["market_gap"]
    gap_mean, gap_ci = gap["delta_ci"]
    verdict = decide(lo, hi, v.group(1) == "PASS", gap_mean)
    (a.out / "report.json").write_text(json.dumps(dict(report=report, moved_share=share, verdict=verdict), indent=2, allow_nan=False))
    # 全部行砌好先印：中途出錯唔會令 v5.2 原文嗰行「v5.2 判決：…」變成最後一行而被當判決。
    lines = [
        f"{EXP}：香港新模型直接睇四樣後置組件（表現數字、上仗事件報告、馬齡、初出馬練馬師，六欄）",
        f"A＝正式輸入＋六欄，O＝正式輸入；同種子 0、同三折、同一份引擎底分。計分 {report['races']} 場（2021/22–2023/24）；"
        f"{share:.1%} 匹次新模型機率有變。負數＝A 較好。",
        *("  " + line for line in text.splitlines() if line.strip()),
        f"同市場差距 {gap['baseline']:.4f} → {gap['candidate']:.4f}（{gap['races']} 場）：Δ {gap_mean:+.4f} "
        f"[{gap_ci[0]:+.4f}, {gap_ci[1]:+.4f}]",
        f"混合頭三 NLL {fmt(report['blend_top3_nll'])}｜頭馬 NLL {fmt(report['win_nll'])}"
        f"｜新模型本身頭三 NLL {fmt(report['F2_top3_nll'])}",
        f"Gold（pp，正＝A 較好）{fmt(report['gold_pp'], digits=2)}｜Good {fmt(report['good_positional_pp'], digits=2)}",
        f"（主判 v5.2 Δlog-loss {ll:+.5f} [{lo:+.5f}, {hi:+.5f}]）",
        *([aa] if aa else []),
        "判決：" + verdict,
    ]
    print("\n".join(lines))


def describe(a):
    drops = dict(item.split("=", 1) for item in a.drop)
    if set(drops) != set(GROUP_NAMES):
        raise ValueError("要齊四組拆解結果")
    manifest, arms = collect(a.pack, [*a.main, *(Path(drops[g]) for g in GROUP_NAMES)],
                             ["A", *("D" + g for g in GROUP_NAMES)], a.synthetic)
    a.out.mkdir(parents=True, exist_ok=True)
    rows, ps = {}, {}
    with tempfile.TemporaryDirectory(dir=a.out) as temp:
        full = as_inputs(arms["A"], Path(temp), "A")
        for g in GROUP_NAMES:
            part = as_inputs(arms["D" + g], Path(temp), "D" + g)
            r = study.judge(full, part)   # 冇 null：只作描述
            m = r["blend_top3_nll"]
            rows[g] = dict(blend_top3_nll=m, market_gap=r["market_gap"]["delta_ci"], moved=moved(full, part))
            ps[g] = two_sided_p(m["delta"], *m["ci"])
    adj = holm(ps)
    (a.out / "describe.json").write_text(json.dumps(dict(rows=rows, p=ps, holm=adj), indent=2, allow_nan=False))
    print(f"{EXP} 拆解（只作描述，唔係判決）：A 減一組再同 A 比，正＝拆走之後變差（即係嗰組有幫手）。")
    print("注意：拆解臂同 A 唔係同一部機計，GPU 數值差會混入；唔准用嚟揀子集或者救主判。")
    for g, r in rows.items():
        m = r["blend_top3_nll"]
        print(f"  減{GROUP_NAMES[g]}：混合頭三 NLL Δ {fmt(m)}｜同市場差距 Δ {r['market_gap'][0]:+.4f}"
              f"｜{r['moved']:.1%} 匹次有變｜p {ps[g]:.3f}，Holm（4 組）{adj[g]:.3f}")
    print("（純描述，冇判決）")


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="mode", required=True)
    for mode in ("main", "describe"):
        s = sub.add_parser(mode)
        s.add_argument("--pack", type=Path, required=True)
        s.add_argument("--main", type=Path, nargs=3, required=True)
        s.add_argument("--out", type=Path, required=True)
        s.add_argument("--synthetic", action="store_true")
        if mode == "describe":
            s.add_argument("--drop", nargs=4, required=True, metavar="GROUP=RESULT")
        else:
            s.add_argument("--aa", type=Path, help="EXP-20261229-08 clean pred.csv（只作 A/A 描述）")
    a = p.parse_args()
    (main_verdict if a.mode == "main" else describe)(a)


if __name__ == "__main__":
    cli()
