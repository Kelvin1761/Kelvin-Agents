"""覆核預先登記嗰句「評分只用開賽日之前嘅紀錄」有冇真係做到：目標賽事自己或者同一賽事之後輪次，喺另一來源嘅日期會唔會早過開賽日。"""
from collections import Counter

import numpy as np

import run as R

rows, names = R.load()
tw = R.twins(rows)                                               # TML 行 → TE 行
own = {i: rows[k]["d"] - rows[i]["d"] for i, k in tw.items() if rows[k]["src"] == R.TE}
targets = [(i, r) for i, r in enumerate(rows) if R.START <= r["day"] <= R.END and r["src"] != R.TE]
print("自己賽果早過開賽日", sum(own.get(i, 0) < 0 for i, _ in targets), "／", len(targets), Counter(own.get(i) for i, _ in targets).most_common(16))
clean, _ = R.dedupe(rows)
B0, D1 = R.ratings(rows), R.ratings(clean)
base, cand = (R.predict(x, [r for _, r in targets], {})[:, 0] for x in (B0, D1))
ok = np.isfinite(base) & np.isfinite(cand)
week = np.array([r["d"] // 7 for _, r in targets])
lag = np.array([own.get(i, 99) for i, _ in targets])
for label, q in (("全部", ok), ("剔走自己賽果早過開賽日", ok & (lag >= 0)), ("只有自己賽果早過開賽日", ok & (lag < 0)), ("冇重複紀錄", ok & (lag == 99)), ("有重複紀錄而日期正常", ok & (lag >= 0) & (lag < 99))):
    if q.sum() > 50:
        print(label, R.compare(base[q], cand[q], week[q]))
# 同一賽事後面輪次：開賽日之前七日內，基準用咗幾多「開始日」紀錄其實係之後先打
late = Counter()
for i, k in tw.items():
    if rows[k]["src"] == R.TE:
        late[min(13, max(-1, rows[k]["d"] - rows[i]["d"]))] += 1
print("實際日減開始日", sorted(late.items()))
