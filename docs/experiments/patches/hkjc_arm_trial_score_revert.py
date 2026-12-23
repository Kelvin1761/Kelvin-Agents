"""forward 退回 arm（`trial_score_post_live`，EXP-20261223-10 R2）：關掉試閘名次＋時間 = 上線前嘅模型。
Δ = 候選（退回）− live；建議退回與否由 Kelvin 決定。
"""
ARM_NAME = "trial_score_revert"


def apply():
    from hkjc_racing_engine import barrier_trial
    barrier_trial.ENABLED = False
