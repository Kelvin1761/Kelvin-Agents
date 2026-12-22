#!/usr/bin/env python3
"""只用已公開樣本數作前置功效參考；不讀取任何賽果。"""
import math
from statistics import NormalDist

n = 3832  # EXP-20261222-06 已公開完整窗口線數，未作新篩選
variance = 0.25
shift = 0.02
alpha = 0.05
normal = NormalDist()
z = normal.inv_cdf(1 - alpha / 2)
se = math.sqrt(variance / n)
noncentrality = shift / se
power = 1 - normal.cdf(z - noncentrality) + normal.cdf(-z - noncentrality)
required = math.ceil(variance * (z + normal.inv_cdf(0.8)) ** 2 / shift**2)
print('前置功效估算（normal approximation；唔讀賽果）')
print(f'公開樣本上限 n={n} 線；44 日（舊研究，未核實去重及配對）')
print(f'假設獨立、方差={variance:.2f}、雙側 alpha={alpha:.2f}、差距={shift:.2%}')
print(f'理想獨立近似功效={power:.1%}；80% 近似所需 n={required} 線')
print('數字係條件模型計算，唔係估計量；冇 bootstrap CI。')
print('同日相關及實際樣本構成未知；唔可視為嚴格功效上界。')
