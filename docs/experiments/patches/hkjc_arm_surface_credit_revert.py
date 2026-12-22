"""forward 退回 arm（`surface_credit_post_live`，EXP-20261222-02 F50）：關掉異場穩定分折扣 = 上線前嘅模型。
Δ = 候選（退回）− live；建議退回與否由 Kelvin 決定。
"""
ARM_NAME = "surface_credit_revert"


def apply():
    from hkjc_racing_engine import surface_credit
    surface_credit.ENABLED = False
