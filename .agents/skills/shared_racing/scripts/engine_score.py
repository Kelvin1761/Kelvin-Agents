"""純引擎分（扣返新模型混合分）嘅唯一定義，畀紙上／前向測試同訓練表用。

AU 混合排名試上線之後（D11），`ability_score`／`final_rank_score`／`rank_score` 係「引擎＋新模型」嘅分。
預先登記嘅測試量緊「引擎加一樣嘢」，唔扣返就會變咗量另一個模型。冇 `model_blend_delta`（舊快照、冇開混合）= 原數照回。
"""
from __future__ import annotations

import math

DELTA_KEY = "model_blend_delta"


def engine_score(row, key: str = "ability_score") -> float:
    """`row` = Logic 嘅 `python_auto`、評分 CSV 一行，或者 `load_prediction_rows` 一匹。"""
    score, delta = float(row[key]), row.get(DELTA_KEY)
    if delta in (None, "", 0):
        return score
    if not math.isfinite(float(delta)):      # 有混合但混合分壞咗：唔可以靜靜當混合分係純引擎分
        raise ValueError("model_blend_delta 唔係有效數字")
    return round(score - float(delta), 4)    # 分數同 delta 都係四位小數，扣返係精確值


def is_blended(rows) -> bool:
    """呢場有冇用新模型混合（有任何一匹帶住 delta 就係）。"""
    return any(x.get(DELTA_KEY) not in (None, "") for x in rows)


def engine_ranks(rows: dict, key: str = "ability_score") -> dict:
    """{馬號: 純引擎排名}；同引擎 `ensure_verdict` 一樣，同分細馬號行先。"""
    require_complete_delta(rows.values())
    return {n: i for i, n in enumerate(sorted(rows, key=lambda n: (-engine_score(rows[n], key), int(n))), 1)}


def require_complete_delta(rows) -> None:
    rows = list(rows)
    if is_blended(rows) and any(row.get(DELTA_KEY) in (None, "") for row in rows):
        raise ValueError("混合場次 model_blend_delta 不完整")
    for row in rows:
        delta = row.get(DELTA_KEY)
        if delta not in (None, "") and not math.isfinite(float(delta)):
            raise ValueError("model_blend_delta 唔係有效數字")


def engine_races(races: list[dict]) -> list[dict]:
    """`model_probability.collect*` 嘅場次 → 每匹 `ability` 換返純引擎分（冇混合嘅場次原封不動）。"""
    for race in races:
        require_complete_delta(race.get("rows") or ())
    return [race if not any(DELTA_KEY in x for x in race.get("rows") or ()) else
            {**race, "rows": [{**{k: v for k, v in x.items() if k != DELTA_KEY}, "ability": engine_score(x, "ability")}
                              for x in race["rows"]]} for race in races]
