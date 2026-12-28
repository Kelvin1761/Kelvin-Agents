"""Frozen Lpos feature and race-level candidate scoring (EXP-20261116-20)."""
from __future__ import annotations

import logging
import math
import re
import statistics
from datetime import datetime

import au_mobile_sectionals as ams

WEIGHT = 0.10
LPOS_A, LPOS_B = -1.1008497873571432, -0.10976351609298357
LAST_N = 4
LPOS_STATUSES = frozenset(("ok", "no_history", "identity_mismatch", "no_prerace_page", "input_error"))


def valid_prerace_snapshot(record: dict, *, event_id: int | None, race_day: str,
                           scored_at: datetime, jump_at: datetime) -> bool:
    """Accept only an identified snapshot captured before scoring and the jump.

    All timestamps must carry an offset. Ambiguous local times and incomplete or
    malformed records fail closed; callers can then leave the old score intact.
    """
    if not isinstance(record, dict) or scored_at.tzinfo is None or jump_at.tzinfo is None:
        return False
    try:
        fetched_at = datetime.fromisoformat(record["fetched_at"])
        if fetched_at.tzinfo is None or fetched_at.utcoffset() is None:
            return False
        if scored_at.utcoffset() is None or jump_at.utcoffset() is None:
            return False
        return (type(record.get("event_id")) is int and (event_id is None or record["event_id"] == event_id)
                and record.get("day") == race_day and isinstance(record.get("runners"), list)
                and fetched_at < scored_at <= jump_at)
    except (KeyError, TypeError, ValueError, OverflowError):
        return False

_HDR = re.compile(r"^\[(\d+)\]\s+(.+?)\s+\((\d+)\)\s*$", re.M)


def _norm(name: str) -> str:
    from au_archive_calibrator import normalize_horse_name
    return normalize_horse_name(name or "")


def venue_key(name: str) -> str:
    return re.sub(r"[^a-z]", "", (name or "").lower())


def formguide_race_l600(line: str) -> float | None:
    """Read the whole seconds token so a damaged value cannot become a partial time."""
    match = re.search(r"\bRaceL600:(\S*)", line)
    if not match:
        return None
    raw = match.group(1)
    if re.fullmatch(r"[\d.]+", raw):
        seconds = ams._f(raw)
        if seconds is not None and math.isfinite(seconds):
            return seconds
    logging.warning("Invalid RaceL600 %r in Formguide run %s", raw, line.partition(" cond:")[0])
    return None


def formguide_runs(text: str) -> dict:
    """→ {馬名(normalised): {日期: {race_l600, pos800, starters}}}；試閘唔要。"""
    heads = list(_HDR.finditer(text or ""))
    out = {}
    for i, h in enumerate(heads):
        body = text[h.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        runs = {}
        for line in body.splitlines():
            d = re.search(r"\bR\d+\s+(\d{4}-\d{2}-\d{2})\s+\d{3,4}m\s+cond:", line)
            if not d or "(TRIAL)" in line:
                continue
            p8 = re.search(r"(\d+)(?:st|nd|rd|th)@800m", line)
            st = re.search(r"starters:(\d+)", line)
            runs[d.group(1)] = {"race_l600": formguide_race_l600(line),
                                "pos800": int(p8.group(1)) if p8 else None,
                                "starters": int(st.group(1)) if st else None}
        out[_norm(h.group(2))] = runs
    return out


def run_lpos(mob_run: dict, fg_run: dict | None) -> float | None:
    if not fg_run or fg_run.get("race_l600") is None:
        return None
    own = ams.own_l600(mob_run)
    if own is None or not fg_run.get("pos800") or not fg_run.get("starters") or fg_run["starters"] < 2:
        return None
    p800 = (fg_run["pos800"] - 1) / (fg_run["starters"] - 1)
    return -(own - fg_run["race_l600"]) - (LPOS_A + LPOS_B * p800)


def lpos_avg4(mob_runs: list[dict], fg: dict, race_day: str, *, excluded: list | None = None) -> float | None:
    vals = []
    for run in sorted((r for r in mob_runs if r.get("date") and r["date"] < race_day),
                      key=lambda r: r["date"], reverse=True):
        guide = fg.get(run["date"])
        speeds = run.get("kmh") or {}
        if (excluded is not None and guide and guide.get("race_l600") is not None
                and guide.get("pos800") and guide.get("starters") and guide["starters"] >= 2
                and all(speeds.get(c) for c in ("400m", "200m", "Fnsh"))):
            from au_sectional_sentinel import tail_placeholder
            if tail_placeholder(run):
                excluded.append(run["date"])
        v = run_lpos(run, fg.get(run["date"]))
        if v is not None:
            vals.append(v)
        if len(vals) == LAST_N:
            break
    return statistics.mean(vals) if vals else None


def zscores(vals: list) -> list[float]:
    have = [v for v in vals if v is not None]
    if len(have) < 2 or statistics.pstdev(have) == 0:
        return [0.0] * len(vals)
    m, s = statistics.mean(have), statistics.pstdev(have)
    return [0.0 if v is None else (v - m) / s for v in vals]


def candidate_scores(bases: list[float], feats: list) -> list[float]:
    sd = statistics.pstdev(bases) if len(bases) >= 2 else 0.0
    return [b + WEIGHT * sd * z for b, z in zip(bases, zscores(feats))]
