"""forward 退回 arm（`group_rating_post_live`，EXP-20261124-09 NRGo 實驗性上線）：級際賽唔計淨評分 = 上線前嘅模型。
Δ = 候選（退回）− live；退回版喺 forward Gold、Good、NDCG@5 全部 ≥ 0 → 建議退回（Kelvin 決定）。
"""
ARM_NAME = "group_rating_revert"


def apply():
    from hkjc_racing_engine import group_rating
    group_rating.ENABLED = False
