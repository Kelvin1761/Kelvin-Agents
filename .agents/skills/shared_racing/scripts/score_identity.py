"""一場評分嘅版本身份：馬號＋未四捨五入嘅綜合分（四位小數）。

賽卡（dashboard parser）同試驗資料（AU 封存、HKJC 評分檔）各自由自己實際讀到嘅分數計，
一樣先當同一版。唔用檔案摘要：重寫檔案但分數冇變係同一版，唔同檔拼埋嘅賽卡唔係。
"""
from __future__ import annotations

import hashlib
import json
import math


def score_key(scores) -> str | None:
    """`{馬號: 原始分}` → 摘要；有一匹冇分或者唔係有限數就 None（證明唔到版本）。"""
    try:
        rows = []
        for no, raw in dict(scores).items():
            if isinstance(raw, bool) or not math.isfinite(value := float(raw)):
                return None
            rows.append([int(no), f"{value:.4f}"])
    except (TypeError, ValueError):
        return None
    if not rows or len({n for n, _ in rows}) != len(rows):
        return None
    return hashlib.sha256(json.dumps(sorted(rows)).encode()).hexdigest()
