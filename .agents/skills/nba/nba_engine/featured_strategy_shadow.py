"""Pure, pre-tip selection helpers for EXP-20261214-05; no persistence or publishing."""
from __future__ import annotations

import math


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def signed_buffer(pick, legs, *, require_ratio=False):
    """Signed model projection minus line, positive in the selected direction.

    A missing or ambiguous matching milestone, projection or side is unknown, not zero.
    """
    line = pick.get("ou_line")
    side = pick.get("side")
    if not _number(line) or side not in ("over", "under"):
        return None
    matches = [leg for leg in legs if leg.get("player") == pick.get("player")
               and leg.get("market") == pick.get("market") and _number(leg.get("line"))
               and leg["line"] == math.ceil(line)]
    if len(matches) != 1:
        return None
    leg = matches[0]
    mu = ((leg.get("explain") or {}).get("expect") or {}).get("mu")
    if not _number(mu):
        return None
    identity = str(leg.get("probability_model_id") or "")
    keys = (("minutes_ratio_m3",) if identity.startswith("nba_engine:ms2m3:")
            else ("minutes_ratio_m2",) if identity.startswith("nba_engine:ms2m2:")
            else ("minutes_ratio",) if identity.startswith("nba_engine:ms2:") else ())
    ratio = next((leg[k] for k in keys if _number(leg.get(k)) and leg[k] > 0), 1.0)
    if (require_ratio or keys) and (not keys or not any(_number(leg.get(k)) and leg[k] > 0 for k in keys)):
        return None
    gap = mu * ratio - line
    return gap if side == "over" else -gap


def select_buffer(featured, sidecars):
    """Return retained picks and unknowns separately so missing inputs cannot silently disappear."""
    retained, unknown = [], []
    for pick in featured:
        value = signed_buffer(pick, sidecars.get(pick.get("game_tag"), {}).get("legs") or [])
        if value is None:
            unknown.append(pick)
        elif value >= 0.5:
            retained.append({**pick, "signed_buffer": value})
    return retained, unknown


def select_balanced(sidecars, target_n):
    """Rank recorded two-way sides by edge, retaining at most one per game."""
    if not isinstance(target_n, int) or isinstance(target_n, bool) or target_n < 0:
        raise ValueError("target_n must be a nonnegative integer")
    pool = []
    for tag, sidecar in sorted(sidecars.items()):
        indexed = {}
        for row in sidecar.get("two_way_legs") or []:
            key = (row.get("player"), row.get("market"), row.get("line"), row.get("side"))
            indexed.setdefault(key, []).append(row)
        for (player, market, line, side), rows in indexed.items():
            if (len(rows) != 1 or not player or not market or side not in ("over", "under")
                    or not _number(line) or float(line).is_integer()):
                continue
            other = indexed.get((player, market, line, "under" if side == "over" else "over"), [])
            if len(other) != 1:
                continue
            row = rows[0]
            price, opposite, p = row.get("price"), other[0].get("price"), row.get("p_final")
            if not all(_number(x) for x in (price, opposite, p)) or price < 1.01 or opposite < 1.01 or not 0 <= p <= 1:
                continue
            fair = (1 / price) / (1 / price + 1 / opposite)
            edge = p - fair
            if edge >= 0.05 and p >= 0.55 and 1.7 <= price <= 2.3:
                pool.append({**row, "game_tag": tag, "ou_line": line, "p_model": p,
                             "p_fair": fair, "edge": edge})
    pool.sort(key=lambda r: (-r["edge"], -r["p_model"], r["game_tag"], r["player"], r["market"], r["ou_line"], r["side"]))
    picks, seen = [], set()
    for pick in pool:
        if len(picks) >= target_n:
            break
        if pick["game_tag"] not in seen:
            seen.add(pick["game_tag"])
            picks.append(pick)
    return picks
