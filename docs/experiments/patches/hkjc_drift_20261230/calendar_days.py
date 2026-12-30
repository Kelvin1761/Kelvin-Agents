"""Predeclared Hong Kong calendar cutoffs used by the power ruler and the replay."""
from bisect import bisect_left
from datetime import date


def stale_cutoff(day):
    current = date.fromisoformat(day)
    try:
        return current.replace(year=current.year - 2).isoformat()
    except ValueError:  # 29 February
        return current.replace(year=current.year - 2, day=28).isoformat()


def comparison_days(days):
    days = sorted(set(days))
    return [day for day in days if bisect_left(days, stale_cutoff(day)) >= 20]
