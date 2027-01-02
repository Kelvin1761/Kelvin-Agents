"""EXP-20270102-17 過關後：擬合正式版係數 a、b 一次（z = a·z_A + b·x，冇截距），印 JSON 俾總指揮填
tennis-wong-choi/src/tennis_wc/model/resources/past_odds_coef.json。只讀；唔計任何評估指標。

  fit_live.py --walk 封存A.csv --mask 封存表.csv --db 副本.db --books 書價根

行同 confirm.build（final2024 窗，即去到 2024-12-31）一樣；只用 2023-04-01 至 2024-12-31、雙方各 ≥3 場嘅行。
擬合用研究版 run.fit（牛頓法）。唔會開 2025。
stdout 只有係數 JSON（可以直接導去係數檔）；confirm.build 嘅配對統計同其他訊息一律轉去 stderr。"""
import argparse
import contextlib
import json
import subprocess
import sys

import numpy as np

import confirm

FIT_FROM, FIT_TO = "2023-04-01", "2024-12-31"


def main():
    ap = argparse.ArgumentParser()
    for k in ("--walk", "--mask", "--db", "--books"):
        ap.add_argument(k, required=True)
    args = ap.parse_args()
    args.mode = "final2024"
    with contextlib.redirect_stdout(sys.stderr):
        rows, run = confirm.build(args)
        use = [r for r in rows if FIT_FROM <= r["date"] <= FIT_TO and r["n"] >= confirm.MIN_PRIOR]
        X = np.array([[float(r["a"]), float(r["x"])] for r in use])
        y = np.array([float(r["y"]) for r in use])
        if not (len(use) and np.isfinite(X).all() and np.isin(y, (0, 1)).all()):
            raise SystemExit("輸入有非有限值、賽果唔係 0/1，或者冇行")
        a, b = map(float, run.fit(X, y))
    head = subprocess.run(["git", "-C", str(confirm.ROOT), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    print(json.dumps({"a": a, "b": b, "k": confirm.K, "min_prior": confirm.MIN_PRIOR, "fit_from": FIT_FROM,
                      "fit_to": FIT_TO, "rows": len(use), "source_commit": head,
                      "experiment": "EXP-20270102-17"}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
