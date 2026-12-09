"""Shared Holm step-down calculation."""

def holm(pvals: dict[str, float], alpha: float = 0.05) -> dict[str, dict]:
    """Holm step-down。→ {id: {"p", "p_holm", "reject"}}；m = len(pvals)。"""
    m = len(pvals)
    order = sorted(pvals, key=lambda k: (pvals[k], k))
    out, run = {}, 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, (m - i) * pvals[k]))
        out[k] = {"p": pvals[k], "p_holm": run, "reject": run <= alpha}
    return out

