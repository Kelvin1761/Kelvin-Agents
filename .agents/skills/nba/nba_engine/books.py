"""一套揀注、唔同莊家（Kelvin 2026-12-03：「升級一邊，兩邊都跟」）。

Sportsbet 穩膽（`run.analyse`）同 Ladbrokes 穩膽（`nba_daily_auto/nba_ladbrokes.paper_arm`）共用：
  * 同一個模型機率（`legs.build_legs` 嘅 p_final，永遠用 Sportsbet 市場砌，唔因莊家改）；
  * 同一個揀腿規則（`banker.select_c`）；
  * 呢度嘅 ≥2.0 組合價門檻、按莊家重新定價、項目對照。
改門檻或者規則就改呢度／banker.py，兩間莊家一齊變。只係換價，唔郁模型。
"""
from __future__ import annotations

from dataclasses import replace

from .legs import CATEGORY

MIN_SGM_PRICE = 2.0
ODDS_KEY = {stat: key for key, stat in CATEGORY.items()}   # "PTS" -> "points"（odds 檔嘅項目名）


def bettable(price) -> bool:
    """真實組合報價夠唔夠穩膽最低門檻。"""
    return isinstance(price, (int, float)) and not isinstance(price, bool) and price >= MIN_SGM_PRICE


def reprice(legs, prices):
    """將腿換做另一間莊家嘅價：prices(leg) 回傳嗰間莊家同一級嘅價或者 None；冇價嘅腿剔走。"""
    out = []
    for leg in legs:
        price = prices(leg)
        if price is not None:
            out.append(replace(leg, price=price))
    return out
