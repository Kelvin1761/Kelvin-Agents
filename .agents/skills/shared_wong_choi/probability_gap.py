"""Shared threshold comparison for probability gaps."""

def at_least(value: float, threshold: float) -> bool:
    return value >= threshold - 1e-9
