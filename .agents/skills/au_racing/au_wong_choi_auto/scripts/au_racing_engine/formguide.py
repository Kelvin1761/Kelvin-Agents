"""Shared readers for Sportsbet Formguide text."""
from __future__ import annotations

import logging
import math
import re


def formguide_race_l600(line: str) -> float | None:
    """Read the whole seconds token so a damaged value cannot become a partial time."""
    match = re.search(r"\bRaceL600:(\S*)", line)
    if not match:
        return None
    raw = match.group(1)
    if re.fullmatch(r"(?:\d+(?:\.\d*)?|\.\d+)", raw):
        seconds = float(raw)
        if math.isfinite(seconds):
            return seconds
    logging.warning("Invalid RaceL600 %r in Formguide run %s", raw, line.partition(" cond:")[0])
    return None
