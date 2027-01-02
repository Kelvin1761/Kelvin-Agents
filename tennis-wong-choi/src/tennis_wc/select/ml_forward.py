"""網球機器學習勝率（EXP-20261227-02 A）試上線撤回監察。上線前寫死（Kelvin 2026-12-28 批），唔准中途改：

- 同一場、同一份賽前預測（預測時間早過開波同賽果）：A 本身（`ml_alone.probability`；未加過往賠率混合）減舊公式（`ml_alone.formula_probability`）每場 log-loss。
- 揀場、去重、按賽日 bootstrap 95% CI 同 `elo_forward.comparison` 同一份 code；只計 A 真係用咗嘅場次（退返舊公式嗰啲唔入）。
- 3,000 場（最少 20 個賽日）判一次：下界 > 0（A 確定差過舊公式）→ 建議撤回；否則維持試上線。夠數推 Telegram。
- 另印 A 減市場，只供參考：未證明贏莊家。
"""
from __future__ import annotations

from tennis_wc.select import elo_forward

EXPERIMENT = "EXP-20261227-02"
SINCE = "2026-12-28"
MILESTONES = (3000,)


def ml_pair(model):
    ml = model.get("ml_alone") or {}
    if not ml.get("used"):
        return None
    # 讀 A 本身（ml_alone.probability）：過往賠率混合做咗正式勝率之後，呢個監察照樣係 A 對舊公式
    return float(ml["probability"]), float(ml["formula_probability"])


def comparison(conn, limit=None):
    return elo_forward.comparison(conn, SINCE, limit=limit, pick=ml_pair)


def verdict(result) -> str | None:
    if result.get("days", 0) < elo_forward.MIN_DAYS:
        return None
    return "建議撤回" if result["rollback"]["ci"][0] > 0 else "維持試上線"
