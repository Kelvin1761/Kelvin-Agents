"""過往賠率實力（EXP-20270102-17）試上線撤回監察。上線前寫死（Kelvin D38、D39 批），唔准中途改：

- 同一場、同一份賽前預測（預測時間早過開波同賽果）：混合（`past_odds.probability`，即正式勝率）減 A 本身
  （`ml_alone.probability`）每場 log-loss。
- 揀場、去重、按賽日 bootstrap 95% CI 同 `elo_forward.comparison` 同一份 code；只計混合真係用咗（used）而且
  就係正式勝率嘅場次，照用 A 嗰啲唔入。
- 首次夠 600 場兼 ≥20 個比賽日判一次，1,500 場再判一次：下界 > 0（混合確定差過 A）→ 建議撤回；跨零 → 維持試上線。
- 另印混合減市場，只供參考：仍然輸市場。
"""
from __future__ import annotations

from tennis_wc.select import elo_forward

EXPERIMENT = "EXP-20270102-17"
SINCE = "2027-01-02"
MILESTONES = (600, 1500)


def past_odds_pair(model):
    """(混合, A 本身)；混合冇用、或者唔係正式勝率（例如舊影子紀錄）就 None。"""
    po, ml = model.get("past_odds") or {}, model.get("ml_alone") or {}
    if not (po.get("used") and ml.get("used")):
        return None
    mixed = float(po["probability"])
    if float(model["player_a_probability"]) != mixed:
        return None
    return mixed, float(ml["probability"])


def comparison(conn, limit=None):
    return elo_forward.comparison(conn, SINCE, limit=limit, pick=past_odds_pair)


def verdict(result) -> str | None:
    if result.get("days", 0) < elo_forward.MIN_DAYS:
        return None
    return "建議撤回" if result["rollback"]["ci"][0] > 0 else "維持試上線"
