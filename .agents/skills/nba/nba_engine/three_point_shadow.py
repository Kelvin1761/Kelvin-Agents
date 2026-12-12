"""Pure 3PM shadow distribution primitives; never used for live pricing.

The caller must supply point-in-time, role-matched historical inputs. No fitting
or implicit fallback is performed here.
"""
from __future__ import annotations

import math
from datetime import date

ROLE_PRIOR_MINUTES = 300.0  # fixed before outcome evaluation


def history_totals(log, cutoff):
    """Return (attempts, minutes, games) strictly before the US game day.

    Reject malformed or missing data rather than silently treating it as zero.
    """
    try:
        day = date.fromisoformat(str(cutoff))
        dates, attempts, minutes = (log[k] for k in ("dates", "FG3A", "MIN"))
        if not (len(dates) == len(attempts) == len(minutes)):
            return None
        # ESPN 空白欄會被上游轉成 0：有分鐘但 FGA／3PA／得分全 0 嘅場當資料不明剔走（Sol 12-12）
        fga = log.get("FGA") or [None] * len(dates)
        pts = log.get("PTS") or [None] * len(dates)
        rows = []
        for d, a, m, fa, pt in zip(dates, attempts, minutes, fga, pts):
            played = date.fromisoformat(str(d))
            if played >= day:
                continue
            if m is None or str(m).strip().upper() in ("", "DNP"):
                continue
            m = float(m)
            if m == 0:
                continue
            if a is None or str(a).strip().upper() in ("", "DNP"):
                continue
            a = float(a)
            if a == 0 and fa is not None and pt is not None and float(fa) == 0 and float(pt) == 0:
                continue
            if not math.isfinite(a) or not math.isfinite(m) or a < 0 or m < 0 or not a.is_integer():
                return None
            if played < day and m > 0:
                rows.append((a, m))
        return (sum(a for a, _ in rows), sum(m for _, m in rows), len(rows)) if rows else None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def role_shrunk_rate(attempts, minutes, role_attempts, role_minutes):
    """Shrink to a point-in-time peer aggregate; caller excludes the player."""
    try:
        a, m, ra, rm = map(float, (attempts, minutes, role_attempts, role_minutes))
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(map(math.isfinite, (a, m, ra, rm))) or min(a, ra) < 0 or m <= 0 or rm <= 0:
        return None
    return (a + ROLE_PRIOR_MINUTES * ra / rm) / (m + ROLE_PRIOR_MINUTES)


def probabilities(mu, expected_attempts, concentration=20.0, max_attempts=100):
    """Poisson attempts and conditional beta-binomial makes; return PMF and reason.

    Poisson mass beyond max_attempts is not discarded: fail closed if it is
    material. The beta-binomial mean is exactly A * mu / expected_attempts.
    """
    try:
        mu, lam, concentration = map(float, (mu, expected_attempts, concentration))
    except (TypeError, ValueError):
        return None, "invalid_input"
    if not all(map(math.isfinite, (mu, lam, concentration))) or mu < 0 or lam <= 0 or concentration <= 0:
        return None, "invalid_input"
    p = mu / lam
    if not 0 < p < 1:
        return None, "infeasible_make_probability"
    if lam > 50:
        return None, "attempts_out_of_range"
    alpha, beta = p * concentration, (1 - p) * concentration
    pmf = [0.0] * (max_attempts + 1)
    pa = math.exp(-lam)
    total = 0.0
    for a in range(max_attempts + 1):
        if a:
            pa *= lam / a
        total += pa
        for made in range(a + 1):
            log_prob = (math.lgamma(a + 1) - math.lgamma(made + 1) - math.lgamma(a - made + 1)
                        + math.lgamma(made + alpha) + math.lgamma(a - made + beta)
                        - math.lgamma(a + alpha + beta)
                        - math.lgamma(alpha) - math.lgamma(beta) + math.lgamma(alpha + beta))
            pmf[made] += pa * math.exp(log_prob)
    if 1 - total > 1e-10:
        return None, "attempts_tail_truncated"
    return [v / total for v in pmf], None
