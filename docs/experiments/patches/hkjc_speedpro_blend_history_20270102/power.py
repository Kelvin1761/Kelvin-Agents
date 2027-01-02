#!/usr/bin/env python3
"""EXP-20270102-24 功效預估：只用 EXP-20270102-11 已公開嘅數字，唔讀任何新結果。

同 power_precheck 一樣問「理想情況下把尺量唔量到」，但呢度冇真語料可以注入（新結果未准睇），
所以用已公開 CI 反推每場標準誤，再模擬主判 158 場嘅 CI 上界 < 0 機率。係近似上限：
0.0558 喺 79 場擬合、39 場已睇過 → 點估計偏樂觀（贏家詛咒）。

    python3 power.py [--races 158] [--sims 20000]
"""
import argparse
import math

import numpy as np

# EXP-20270102-11 結果表（已公開）
BLEND39 = (-0.01231, -0.03027, 0.00308)       # 混合排名，w=0.0558，39 場
ENGINE158 = (-0.05204, -0.08554, -0.01799)    # 引擎＋能量差，w=0.2227，158 場
W, W_ENGINE = 0.0558, 0.2227


def se(ci, n_from, n_to):
    return (ci[2] - ci[1]) / 2 / 1.96 * math.sqrt(n_from / n_to)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--races', type=int, default=158)
    ap.add_argument('--sims', type=int, default=20000)
    a = ap.parse_args(argv)
    s39 = se(BLEND39, 39, a.races)
    s_eng = se(ENGINE158, 158, a.races) * W / W_ENGINE   # 差異大致隨幅度線性縮
    sd = max(s39, s_eng)                                  # 保守：用大嗰個
    rng = np.random.default_rng(0)
    print(f'每場標準誤（{a.races} 場）：由 39 場 CI {s39:.5f}、由引擎層縮放 {s_eng:.5f}；用 {sd:.5f}')
    for name, effect in (('39 場點估計', BLEND39[0]), ('一半', BLEND39[0] / 2),
                         ('引擎層線性縮到 0.0558', ENGINE158[0] * W / W_ENGINE), ('零效應', 0.0)):
        est = rng.normal(effect, sd, a.sims)
        p_pass = float(np.mean(est + 1.96 * sd < 0))
        p_reject = float(np.mean(est - 1.96 * sd > 0))
        advice = '照常' if p_pass >= .8 else '邊緣：要寫明點解仲做' if p_pass >= .5 else '預設唔開（要寫明理由）'
        print(f'  真效應 {effect:+.5f}（{name}）：值得再驗 {p_pass:.0%}、REJECT {p_reject:.1%} → {advice}')
    print('注意：常態近似、冇計賽日群集以外嘅結構；真功效通常更低。')


if __name__ == '__main__':
    main()
