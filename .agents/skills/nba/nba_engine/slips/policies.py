"""Selector configuration assembled from the existing module constants."""


def policy(name):
    # Lazy imports avoid cycles with the modules whose selectors consume these values.
    from ..banker import C_TOP, MIN_LEGS, MAX_LEGS
    from ..featured import MIN_EDGE, MAX_PRICE, DAILY_LIMIT
    from nba_daily_auto.nba_bonus_sgm import REFUND

    configs = {
        "banker_c_sb": {"enumeration": "top25", "top": C_TOP, "legs": (MIN_LEGS, MAX_LEGS)},
        "banker_c_lb": {"enumeration": "top25", "top": C_TOP, "legs": (MIN_LEGS, MAX_LEGS)},
        "featured_ou": {"min_edge": MIN_EDGE, "price_max": MAX_PRICE, "daily_cap": DAILY_LIMIT},
        "return_sb3": {"enumeration": "first_compatible", "refund": REFUND},
        "return_lb4": {"enumeration": "first_compatible", "refund": REFUND},
    }
    return configs[name]
