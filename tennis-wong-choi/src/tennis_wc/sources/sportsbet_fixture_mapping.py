from __future__ import annotations

import re
from dataclasses import dataclass

from tennis_wc.sources.confirmed_metadata import confirmed_competition_meta


@dataclass(frozen=True)
class SportsbetCompetitionMeta:
    tour: str
    tournament_name: str
    level: str
    surface: str | None
    indoor_outdoor: str | None
    is_mvp_supported: bool
    reason: str | None = None


CONFIRMED_COMPETITIONS = {
    "ATP Rome": SportsbetCompetitionMeta("ATP", "ATP Rome Masters", "ATP_1000", "clay", "outdoor", True),
    "WTA Rome": SportsbetCompetitionMeta("WTA", "WTA 1000 Rome", "WTA_1000", "clay", "outdoor", True),
}

# Ordered: qualifying labels must win over the generic final/round patterns.
ROUND_PATTERNS = tuple((re.compile(pattern, re.IGNORECASE), label) for pattern, label in (
    (r"(?:qualifying (?:round 1|1st round)|q1|qr1)", "Q1"),
    (r"(?:qualifying (?:round 2|2nd round)|q2|qr2)", "Q2"),
    (r"(?:qualifying (?:round 3|3rd round)|q3|qr3)", "Q3"),
    (r"(?:qualifying finals?|qual(?:ifying|ifier|ifiers)?|qualifying semi[ -]?final)", "QUALIFYING"),
    *[(rf"(?:round of\s*{n}|r\s*{n})", f"R{n}") for n in (128, 64, 32, 16)],
    (r"(?:quarter[ -]?finals?|qf)", "QF"),
    (r"(?:semi[ -]?finals?|sf)", "SF"),
    (r"(?:finals?|f)", "F"),
    *[(rf"round {n}", f"ROUND {n}") for n in range(1, 5)],
    (r"group stage", "GROUP STAGE"),
))


def sportsbet_competition_meta(competition: str | None, match_date: str | None = None) -> SportsbetCompetitionMeta:
    if not competition:
        return SportsbetCompetitionMeta("UNKNOWN", "UNKNOWN", "UNKNOWN", None, None, False, "missing_competition")
    if competition in CONFIRMED_COMPETITIONS:
        return CONFIRMED_COMPETITIONS[competition]
    confirmed = confirmed_competition_meta(competition, match_date=match_date)
    if confirmed is not None:
        return SportsbetCompetitionMeta(
            confirmed.tour,
            confirmed.tournament_name,
            confirmed.level,
            confirmed.surface,
            confirmed.indoor_outdoor,
            True,
            None,
        )

    lowered = competition.lower()
    if "doubles" in lowered:
        reason = "doubles_outside_mvp_scope"
    elif "challenger" in lowered:
        reason = "challenger_outside_mvp_scope"
    elif "itf" in lowered or "futures" in lowered:
        reason = "itf_outside_mvp_scope"
    elif "utr" in lowered:
        reason = "utr_outside_mvp_scope"
    else:
        reason = "competition_metadata_not_confirmed"

    tour = "WTA" if lowered.startswith(("wta", "ladies")) else "ATP" if lowered.startswith(("atp", "mens")) else "UNKNOWN"
    level = "UNKNOWN"
    surface = None
    if "challenger" in lowered:
        level = "Challenger"
    elif "itf" in lowered:
        level = "ITF"

    return SportsbetCompetitionMeta(tour, competition, level, surface, None, False, reason)


def sportsbet_slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def sportsbet_round_label(*values: str | None) -> str:
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        suffix = re.split(r"\s+-\s+", text)[-1].strip()
        for pattern, label in ROUND_PATTERNS:
            if pattern.fullmatch(suffix):
                return label
        # Without a separator only accept explicit multiword round names or
        # qualifying.  Bare "Finals" may be part of a tournament title.
        for pattern, label in ROUND_PATTERNS:
            match = pattern.search(suffix)
            if (match and match.end() == len(suffix) and match.start() > 0
                    and suffix[match.start() - 1].isspace()
                    and (label in {"QUALIFYING", "Q1", "Q2", "Q3"}
                         and match.group().lower().startswith("qualifying")
                         or match.group().lower().startswith(("round ", "quarter", "semi")))):
                return label
    return ""
