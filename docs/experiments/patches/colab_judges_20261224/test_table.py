"""合成數據：真訊號要過、冇訊號要 REJECT、缺一半賽日要停、消融方向要啱、平頭同缺名次唔可以改變分母。"""
import subprocess, sys
from pathlib import Path
import numpy as np, pandas as pd

T = Path(__file__).with_name("table.py")


def make(arm, bonus, days=50):
    r = np.random.default_rng(5); ab = r.normal(0, .6, (days * 20, 9)); fin = (-(ab + r.gumbel(size=ab.shape))).argsort(1).argsort(1) + 1.0; out = []
    fin[3, fin[3] == 2] = 1; fin[4, 0] = np.nan
    b = pd.DataFrame({"race_id": np.repeat(np.arange(days * 20), 9), "horse_no": np.tile(np.arange(1, 10), days * 20), "ab": ab.ravel(), "finish_pos": fin.ravel()})
    b["date"] = [f"2026-{10 + d // 28}-{d % 28 + 1:02d}" for d in b.race_id // 20]
    for k in range(3):
        l = b.ab - .8 + np.random.default_rng([k, len(arm), ord(arm[-1])]).normal(0, .02, len(b)) + bonus * (b.finish_pos <= 3)
        out.append(b.drop(columns="ab").assign(p_top3=1 / (1 + np.exp(-l)), p_win=1 / (1 + np.exp(-l + 1.3)), arm=arm, seed=k, fold=b.race_id // 500))
    return pd.concat(out)


def run(tmp, *frames, mode="factor"):
    names = [str(tmp / f"{i}.csv") for i in range(len(frames))]
    for f, n in zip(frames, names): f.to_csv(n, index=False)
    return subprocess.run([sys.executable, "-W", "ignore", str(T), mode, *names], capture_output=True, text=True)


def test_all(tmp_path):
    p = pd.concat([make("O", 0), make("P1", 0), make("P2", 0)]); good = make("A", .1)
    assert "判決：值得再驗" in run(tmp_path, p, good).stdout
    assert "判決：REJECT" in run(tmp_path, p, make("A", 0)).stdout
    half = run(tmp_path, p, good[good.race_id < 500]); assert half.returncode and "判決" not in half.stdout
    out = run(tmp_path, pd.concat([make("O", .1), make("N", 0), make("track", -.1)]), mode="ablation"); assert out.returncode == 0, out.stderr
    line = [l for l in out.stdout.splitlines() if l.startswith("track")][0]; assert float(line.split()[1]) > 0 and "2/2，3/3" in out.stdout
