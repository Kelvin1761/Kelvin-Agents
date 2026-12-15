"""Engine leaf policy for consumers of scoring diagnostics."""
from . import scoring


def policy_neutral_leaves(provenance_rows=()):
    """Only mark provenance-backed leaves neutral when every observation agrees."""
    rows = list(provenance_rows)
    keys = set.intersection(*(set(row) for row in rows)) if rows else set()
    leaves = {key for key in keys if all(row[key] == "policy_neutral" for row in rows)}
    if scoring.TRACKWORK_SCORING != "on":
        leaves.add("trackwork_trend_score")
    return frozenset(leaves)
