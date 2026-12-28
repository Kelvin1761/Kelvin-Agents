"""Measure a specific untrusted mobile value against an already sealed input.

No result joins, new scores, writes or alterations to the frozen live estimator.
Callers provide a verified pre-seal page and an unambiguous active roster.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
import math

from au_lpos_common import _norm, formguide_runs, lpos_avg4
from au_sectional_sentinel import tail_placeholder

FIELDS = ("placeholder_runs", "placeholder_horses", "placeholder_impact",
          "placeholder_unchanged", "placeholder_unverified", "placeholder_unused")


def _same(a, b):
    if a is None or b is None:
        return a is b
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in (a, b)):
        raise ValueError("invalid input")
    return math.isclose(a, b, rel_tol=0., abs_tol=1e-8)


def _guide(race):
    suffix = f" Race {race['race']} Formguide.md"
    seal = race["seal"]
    name, = [path for path in seal.files if path.endswith(suffix)]
    return formguide_runs(seal.verified(name).decode("utf-8"))


def _effect(runs, guide, day, stored):
    if stored is None:
        raise ValueError("not an active input")
    dates = [r["date"] for r in runs]
    if (len(set(dates)) != len(dates)
            or any(date.fromisoformat(d).isoformat() != d or d >= day for d in dates)):
        raise ValueError("ambiguous history")
    original = lpos_avg4(runs, guide, day)
    if not _same(original, stored):
        raise ValueError("unreproduced input")
    clean = [r for r in runs if not tail_placeholder(r)]
    replay = lpos_avg4(clean, guide, day)
    return "placeholder_unchanged" if _same(original, replay) else "placeholder_impact"


def audit_inputs(race, mobile):
    """At most one outcome per exposed active runner. Only aggregates leave this function."""
    counts = Counter()
    guide = None
    try:
        rows = race["rows"]
        by_number = {r["n"]: r for r in rows if type(r["n"]) is int and r["n"] > 0}
        if len(by_number) != len(rows):
            by_number.clear()
    except (KeyError, TypeError, ValueError):
        by_number = {}
    for runner in mobile:
        runs = runner.get("runs")
        if not isinstance(runs, list):
            continue
        matches = sum(tail_placeholder(r) for r in runs)
        if not matches:
            continue
        counts["placeholder_horses"] += 1
        counts["placeholder_runs"] += matches
        try:
            number = runner["number"]
            if type(number) is not int or number < 1:
                raise ValueError("ambiguous runner number")
            row = by_number[number]
            name = _norm(runner["name"])
            if not name or _norm(row["name"]) != name:
                raise ValueError("misaligned runner")
            if row["status"] in ("no_prerace_page", "no_history", "input_error") and row.get("lpos") is None:
                outcome = "placeholder_unused"
            elif row["status"] == "ok":
                if guide is None:
                    guide = _guide(race)
                outcome = _effect(runs, guide[name], race["date"], row["lpos"])
            else:
                raise ValueError("unverified status")
        except (KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError,
                ZeroDivisionError, AttributeError, IndexError):
            outcome = "placeholder_unverified"
        counts[outcome] += 1
    return counts


def input_summary(stats):
    affected = stats.get("placeholder_impact", 0)
    unclear = stats.get("placeholder_unverified", 0)
    items = []
    if affected:
        items.append(f"{affected} 匹末段計算受 999 秒異常值影響")
    if unclear:
        items.append(f"{unclear} 匹有 999 秒異常值，未能核實有冇影響")
    return "，".join(items)
