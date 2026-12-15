"""Engine leaf policy for consumers of scoring diagnostics."""
from . import scoring

POLICY_NEUTRAL_LEAVES = frozenset({"track_going_score"})


def policy_neutral_leaves():
    """Report the current policy, including replay arm switch overrides."""
    leaves = set(POLICY_NEUTRAL_LEAVES)
    if scoring.TRACKWORK_SCORING != "on":
        leaves.add("trackwork_trend_score")
    return frozenset(leaves)
