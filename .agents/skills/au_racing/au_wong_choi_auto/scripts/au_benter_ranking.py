"""Pure AU trial ranking arithmetic; not connected to production rendering.

Frozen coefficients: EXP-20261217-02-au-benter-combined-ranking.
The caller must supply a validated, time-eligible and field-matched quote.
"""
from __future__ import annotations

import math

import au_benter_stage2 as stage2
import model_probability

ALPHA = -0.0041170480646040035
BETA = 1.0460254864245733
CALIBRATION_BETA_WIN = 0.08086792221762636


def calculate(abilities: dict[str, float], quote: dict) -> dict:
    """Calculate f, power-devigged π and p, preserving input order for ties."""
    names = list(abilities)
    if len(names) < 2 or any(not isinstance(n, str) or not n for n in names):
        raise ValueError('invalid runners')
    values = [float(abilities[n]) for n in names]
    if not all(math.isfinite(v) for v in values):
        raise ValueError('invalid ability')
    market = stage2.market_probs(quote, names)
    f = dict(zip(names, map(float, model_probability.win_probs(values, CALIBRATION_BETA_WIN))))
    combined = stage2.combine(f, market, ALPHA, BETA)
    return {'f': f, 'pi': market, 'p': combined,
            'ranking': sorted(names, key=lambda n: -combined[n])}
