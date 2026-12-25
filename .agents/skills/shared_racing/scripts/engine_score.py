"""純引擎分（扣返新模型混合分）嘅唯一定義，畀紙上／前向測試同訓練表用。

AU 混合排名試上線之後（D11），`ability_score`／`final_rank_score`／`rank_score` 係「引擎＋新模型」嘅分。
預先登記嘅測試量緊「引擎加一樣嘢」，唔扣返就會變咗量另一個模型。冇 `model_blend_delta`（舊快照、冇開混合）= 原數照回。
"""
from __future__ import annotations

DELTA_KEY = "model_blend_delta"


def engine_score(row, key: str = "ability_score") -> float:
    """`row` = Logic 嘅 `python_auto`、評分 CSV 一行，或者 `load_prediction_rows` 一匹。"""
    score, delta = float(row[key]), row.get(DELTA_KEY)
    return score if delta in (None, "", 0) else round(score - float(delta), 4)   # 分數同 delta 都係四位小數，扣返係精確值


def engine_races(races: list[dict]) -> list[dict]:
    """`model_probability.collect*` 嘅場次 → 每匹 `ability` 換返純引擎分（冇混合嘅場次原封不動）。"""
    return [race if not any(DELTA_KEY in x for x in race.get("rows") or ()) else
            {**race, "rows": [{**{k: v for k, v in x.items() if k != DELTA_KEY}, "ability": engine_score(x, "ability")}
                              for x in race["rows"]]} for race in races]
