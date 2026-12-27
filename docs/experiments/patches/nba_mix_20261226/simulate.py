"""多個種子量誤報率同捉到率（全合成）。用法：simulate.py blend|sgm <種子數> [工序數]"""
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mix_blend as blend  # noqa: E402
import mix_sgm as sgm  # noqa: E402
import mix_synth as synth  # noqa: E402
from run import verdict  # noqa: E402

BLEND = {"冇信號": {}, "冇信號但正式機率未校準好": {"shift": .35}, "信號 0.3": {"signal": .3},
         "信號 0.5": {"signal": .5}, "信號 0.8": {"signal": .8}}
SGM = {"冇信號": {}, "中信號": {"signal": .5, "spread": .5}, "大信號": {"signal": 1.0, "spread": 1.0}}


def one_blend(job):
    seed, kw = job
    r, _ = blend.judge(synth.legs(seed, days=30, games=5, players=10, lines=(.8, -.8), **kw))
    c = r["candidates"].values()
    return [verdict(r, "blend")["chosen"] is not None, any(x["vs_p_ms4"]["ci_family"][1] < 0 for x in c)]


def one_sgm(job):
    seed, kw = job
    d = synth.legs(seed, days=40, games=6, players=10, lines=(0.0,), **kw)
    p = blend.walk(d, ["market_s4_new"])[0]["market_s4_new"]
    r = sgm.compare(d, p, synth.quotes(d, [d["p_ms4"], p]))
    return [verdict(r, "sgm")["verdict"].startswith("有"), r["every_game"]["new_minus_current"]["plain"]["delta"]]


if __name__ == "__main__":
    kind, seeds = sys.argv[1], int(sys.argv[2])
    names, work, labels = ((BLEND, one_blend, "過關 | 有候選贏 p_ms4") if kind == "blend" else (SGM, one_sgm, "報有改善 | 平均每注差"))
    print(labels)
    with Pool(int(sys.argv[3]) if len(sys.argv) > 3 else 1) as pool:
        for name, kw in names.items():
            print(name, seeds, np.mean(pool.map(work, [(s, kw) for s in range(seeds)]), 0).round(3).tolist(), flush=True)
