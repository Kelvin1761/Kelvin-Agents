"""診斷：D1 差咗係因為少咗重複更新，定係因為改用實際日期（基準用賽事開始日，會提早見到未打嘅輪次）。"""
import numpy as np

import run as R

rows, names = R.load()
tw = R.twins(rows)
actual, _ = R.dedupe(rows)
drop = {(i if rows[i]["src"] == R.TE else k) if R.TE in (rows[i]["src"], rows[k]["src"]) else i for i, k in tw.items()}
start_day = [r for i, r in enumerate(rows) if i not in drop]                       # 去重但留賽事開始日
shift = {i: rows[k]["d"] for i, k in tw.items() if rows[k]["src"] == R.TE}
both_actual = sorted(({**r, "d": shift.get(i, r["d"])} for i, r in enumerate(rows)), key=lambda r: r["d"])   # 照計兩次，但兩次都用實際日
P = {}
targets = [r for r in rows if R.START <= r["day"] <= R.END and r["src"] != R.TE]
for k, data in dict(現行=rows, 去重用實際日=actual, 去重用開始日=start_day, 計兩次用實際日=both_actual).items():
    P[k] = R.predict(R.ratings(data), targets, {})[:, 0]
ok = np.all([np.isfinite(p) for p in P.values()], axis=0)
week = np.array([r["d"] // 7 for r in targets])
for a, b in (("現行", "去重用實際日"), ("現行", "去重用開始日"), ("現行", "計兩次用實際日"), ("計兩次用實際日", "去重用實際日")):
    print(b, "對", a, {k: round(v, 5) for k, v in R.compare(P[a][ok], P[b][ok], week[ok]).items()})
