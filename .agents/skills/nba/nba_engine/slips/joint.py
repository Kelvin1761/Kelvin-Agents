"""Independent joint probabilities; preserve the existing operation order."""
import math


def all_hit(ps):
    return math.prod(ps)


def outcomes(ps):
    win = all_hit(ps)
    one = sum((1 - p) * math.prod(ps[:i] + ps[i + 1:]) for i, p in enumerate(ps))
    return win, one, 1 - win - one
