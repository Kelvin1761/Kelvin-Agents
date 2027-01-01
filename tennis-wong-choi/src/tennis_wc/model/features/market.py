from __future__ import annotations

import math


def decimal_price(value) -> float | None:
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value > 1 else None


def implied_probability(decimal_odds: float) -> float:
    return 1 / decimal_odds


def remove_vig_two_way(prob_a: float, prob_b: float) -> tuple[float, float]:
    total = prob_a + prob_b
    return prob_a / total, prob_b / total
