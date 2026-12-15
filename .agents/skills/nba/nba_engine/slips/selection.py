"""Policy-driven selection, preserving the separately frozen algorithms."""
from __future__ import annotations

import itertools
from collections import Counter

from .joint import all_hit

def c_selection(legs, phase, config):
    from ..banker import STRICT, FALLBACK, pool, allowed, product, TOLERANCE
    if config["enumeration"] != "top25":
        raise ValueError("unsupported C enumeration")
    for pool_rule, name in ((STRICT, "banker_c"), (FALLBACK, "banker_c_fallback")):
        candidates = pool(legs, pool_rule, phase)[:config["top"]]
        lo, hi = pool_rule["target"]
        best = None
        for n in range(config["legs"][0], config["legs"][1] + 1):
            for combo in itertools.combinations(candidates, n):
                if not allowed(combo) or max(Counter(l.team for l in combo).values()) > 3:
                    continue
                price = product(combo)
                if lo <= price <= hi * TOLERANCE:
                    rank = (all_hit(l.p_final for l in combo), -n, price)
                    if best is None or rank > best[0]:
                        best = (rank, combo)
        if best:
            return list(best[1]), name, candidates
    return [], "none", []

def return_selection(legs, n, phase, frozen, config, pool, allowed):
    from ..banker import STRICT, FALLBACK
    from ..legs import MARKET
    if config["enumeration"] != "first_compatible":
        raise ValueError("unsupported return enumeration")
    frozen = frozen or {}
    for rule in (STRICT, FALLBACK):
        candidates = pool(legs, rule, phase)
        def probability(leg):
            return frozen.get((leg.player, MARKET[leg.stat], leg.line), leg.p_final)
        candidates = [l for l in candidates if probability(l) is not None and 0 <= probability(l) <= 1]
        candidates.sort(key=lambda l: (-probability(l), l.player, l.stat, l.line))
        for combo in itertools.combinations(candidates, n):
            if allowed(combo):
                return list(combo)
    return []

def featured_game(candidates, config):
    pool = [c for c in candidates if c["edge"] >= config["min_edge"] and c["price"] <= config["price_max"]]
    if not pool:
        return None
    return max(pool, key=lambda c: (c["edge"], c["player"], c["market"], -c["ou_line"], c["side"]))

def featured_day(picks, limit):
    return sorted(picks, key=lambda c: (-c["edge"], str(c.get("game_tag")), c["player"]))[:limit]

def return_day(candidates):
    return [max(candidates[n], key=lambda r: r['ev_bonus']) for n in (4, 3) if candidates[n]]
