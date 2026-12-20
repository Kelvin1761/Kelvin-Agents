"""EXP-20261220-112. Aggregate comparisons, not an imputation rule."""
from collections import Counter, defaultdict
from datetime import datetime
from math import isfinite
from statistics import median

from rq_card_preview import TODAY, intervals, norm
from rq_split_quality import safe_seconds
from sectional_pit import segments
from au_lpos_common import valid_prerace_snapshot


def compare_seconds(run, parts, finish):
    """Errors refer to measured seconds. The residual needs the entire measured tail."""
    value = run.get("time")
    if (type(value) not in (int, float) or not isfinite(value) or value <= 0
            or not parts or type(finish) not in (int, float) or not isfinite(finish) or finish <= 0
            or not isinstance(run.get("kmh"), dict) or not isinstance(run.get("split"), dict)
            or type(run.get("distance")) is not int or run["distance"] != parts[-1]["end_m"]
            or parts[0]["start_m"] != 0 or parts[0]['end_m'] <= 0
            or any(q["start_m"] != p["end_m"] for p, q in zip(parts, parts[1:]))
            or any(q["seconds"] <= 0 or not isfinite(q["seconds"]) for q in parts)):
        raise ValueError("incomplete verification")
    d = run["distance"]
    mobile = {(d-start, d-end): run['split'][label] for label, (start, end) in segments(run).items()}
    aligned = [mobile.get((p["start_m"], p["end_m"])) for p in parts]
    out = {"finish": [value-finish],
           "cells": [v-p["seconds"] for v, p in zip(aligned, parts) if v is not None],
           "measured_first": [] if aligned[0] is None else [aligned[0]-parts[0]["seconds"]]}
    if len(parts) > 1 and all(v is not None for v in aligned[1:]):
        out["residual"] = [value - sum(aligned[1:]) - parts[0]["seconds"]]
    return out


def differences(xs):
    if not xs:
        return {"n": 0}
    values = [abs(q) for q in xs]
    return {"n": len(xs), "median_absolute": round(median(values), 5),
            "mean_absolute": round(sum(values)/len(xs), 5), "max_absolute": round(max(values), 5),
            "lower": sum(q < -.000001 for q in xs), "higher": sum(q > .000001 for q in xs),
            "within_002": sum(q <= .0200001 for q in values), "within_050": sum(q <= .5000001 for q in values)}


def _one(rows, predicate):
    result = [x for x in rows if predicate(x)]
    if len(result) != 1:
        raise ValueError("not unique")
    return result[0]


def audit(cards, verified, linked, pages, targets, now, *, compare_prior=None):
    if (not isinstance(now, datetime) or now.utcoffset() is None or not cards
            or not all(c['observed'] <= now < c['start'] and c['day'] == TODAY for c in cards)):
        raise ValueError("not pre-race")
    counts, errors = Counter(), defaultdict(list)
    for key, candidates in linked.items():
        race, number = key
        counts["links"] += len(candidates)
        try:
            card = _one(cards, lambda c: c["race"] == race)
            if key not in verified or not candidates:
                raise ValueError
            name = card['entries'][number]['name']
            event_id, jump = targets[race]
            page = _one(pages, lambda p: p['venue'] == 'Cairns' and p['race'] == race)
            if (type(event_id) is not int or event_id <= 0 or jump <= now
                    or not valid_prerace_snapshot(page, event_id=event_id, race_day=TODAY,
                                                  scored_at=now, jump_at=min(card['start'], jump))):
                raise ValueError
            listing = page["runners"]
            runner = _one(listing, lambda h: type(h['number']) is int and h['number'] == number)
            if not name or _one(listing, lambda h: norm(h["name"]) == name) is not runner:
                raise ValueError
        except (KeyError, ValueError, AttributeError, TypeError):
            counts["unverified_runner"] += len(candidates)
            continue
        for candidate in candidates:
            try:
                day = candidate["day"]
                obs = _one(runner["runs"], lambda r: r["date"] == day)
            except (KeyError, ValueError, TypeError):
                counts["ambiguous_or_missing_date"] += 1
                continue
            try:
                xml = candidate['source_row']
                if (not day < TODAY or name != candidate['name'] or obs.get("track") != 'Cairns'
                        or obs['distance'] != candidate['distance'] or xml.get('IsFinishTimeOfficial') != 'true'
                        or not str(obs.get('pos')).isdigit() or int(obs['pos']) < 1
                        or int(obs["pos"]) != int(xml.attrib["FinalRank"])):
                    raise ValueError
                parts = intervals(xml)
                finish = safe_seconds(xml.find("FinishTime").attrib["Time"])
                deltas = compare_seconds(obs, parts, finish)
            except (KeyError, ValueError, AttributeError, TypeError, OverflowError):
                counts['unverified_prior'] += 1
                continue
            if compare_prior is not None:
                compare_prior(candidate, obs, parts)
            group = "winner" if int(obs["pos"]) == 1 else "other"
            counts["compared"] += 1
            counts["official_first_"+str(int(parts[0]['length_m']))] += 1
            for label, values in deltas.items():
                errors[label].extend(values)
                errors[group+"_"+label].extend(values)
    if counts['links'] != sum(counts[k] for k in ('unverified_runner', 'ambiguous_or_missing_date',
                                                   'unverified_prior', 'compared')):
        raise ValueError("missing denominator")
    return {"coverage": dict(counts), "errors": {k: differences(v) for k, v in sorted(errors.items())},
            "may_impute": False}
