"""Per-unit expected and realised slip returns."""


def expected_value(p_win, price, p_one_miss=0, refund=0):
    if price is None or p_win is None:
        return None
    base = p_win * price - 1
    return base if refund == 0 else base + refund * p_one_miss


def profit(state, price, refund=0):
    """None for void/pending/unpriced or a win without a price; losses need no price."""
    if state not in ("won", "win", "lost", "loss", "one_miss"):
        return None
    if state in ("won", "win"):
        if price is None:
            return None
        base = price - 1
    else:
        base = -1
    return base if refund == 0 else base + refund * (state == "one_miss")
