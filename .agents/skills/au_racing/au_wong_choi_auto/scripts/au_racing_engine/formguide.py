"""Shared readers for Sportsbet Formguide text."""
from __future__ import annotations

import logging
import math
import re

from .source_alignment import normalize_horse_name


# A missing Sportsbet purse is rendered as "$-"; "$0" has legacy trial semantics.
RACE_HEADER = re.compile(
    r"^(\S.+?)\s+R(\d+)\s+(\d{4}-\d{2}-\d{2})\s+(\d+m)\s+cond:(\S+)\s+\$([0-9,]+|-(?=\s|$))", re.M)
TRIAL_CLASS_RE = re.compile(r"trial|jump out|-bt", re.I)
MARGIN_RE = re.compile(r"\bmargin:\s*(-?[\d.]+)\s*L?\b")
FINISH_RE = re.compile(r"\bfinish:(\d+)\s*/\s*(\d+)\b", re.I)
_WINNER = re.compile(r"^1-([^,(]+?)\s*\(")


def lines_with_result(block: str):
    """Pair each source line only with its own adjacent podium, if present."""
    lines = block.splitlines()
    for i, line in enumerate(lines):
        following = lines[i + 1] if i + 1 < len(lines) else ""
        yield line, following if following.startswith("1-") else ""


def formguide_beaten_margin(line: str, horse_name: str, result: str) -> float | None:
    """A winner lost zero lengths. A missing loser's margin is unknown."""
    margin = MARGIN_RE.search(line)
    value = float(margin[1]) if margin else None
    finish = FINISH_RE.search(line)
    if finish:
        won = int(finish[1]) == 1 and int(finish[2]) >= 2
    else:
        winner = _WINNER.match(result)
        name = normalize_horse_name(winner[1]) if winner else ""
        won = bool(name) and name == normalize_horse_name(horse_name)
    return 0.0 if won else value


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
