"""Exact paired missing-value marker in a runner's last three 200 m splits."""

TAIL = ("400m", "200m", "Fnsh")


def missing_split(seconds, kmh):
    return seconds == 999 and kmh == .7


def tail_placeholder(run):
    """Known paired missing-value encoding only. Do not censor merely slow splits."""
    if not isinstance(run, dict):
        return False
    split, speed = run.get("split"), run.get("kmh")
    return (isinstance(split, dict) and isinstance(speed, dict)
            and any(missing_split(split.get(c), speed.get(c)) for c in TAIL))
