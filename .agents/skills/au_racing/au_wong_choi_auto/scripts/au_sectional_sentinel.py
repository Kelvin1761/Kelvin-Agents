"""Exact paired missing-value marker in a runner's last three 200 m splits."""

TAIL = ("400m", "200m", "Fnsh")


def tail_placeholder(run):
    """Known paired missing-value encoding only. Do not censor merely slow splits."""
    if not isinstance(run, dict):
        return False
    split, speed = run.get("split"), run.get("kmh")
    return (isinstance(split, dict) and isinstance(speed, dict)
            and any(split.get(c) == 999 and speed.get(c) == .7 for c in TAIL))
