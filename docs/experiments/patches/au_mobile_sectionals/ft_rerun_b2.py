"""EXP-20261219-12. Blind diagnostic only, never imports current results.

The target population uses completion-stamped snapshots. The historical finish
anchor is restricted to a named dev roster and dates, separate from the live
forward evaluation. No inference of race outcomes or promotion.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import statistics as st
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
SCRIPTS = REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
for folder in (REPO, SCRIPTS):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from au_archive_calibrator import normalize_condition_bucket as going  # noqa: E402
from au_lpos_common import (_HDR, _norm, candidate_scores, formguide_runs, lpos_avg4,
                            valid_prerace_snapshot, venue_key, zscores)  # noqa: E402
from au_racing_engine.full_time_speed import seconds  # noqa: E402
import au_mobile_sectionals as mobile  # noqa: E402
import au_sectional_audit as audit  # noqa: E402

DEV_SHA = "344bffdee2cae4e7bd0c633507356efb3f6c64ee5d1d226fa8b8b7d9c44aee90"
FROM, THROUGH = "2026-08-05", "2026-11-23"
PRIOR = re.compile(r"^(.+?)\s+R(\d+)\s+(\d{4}-\d\d-\d\d)\s+(\d{3,4})m\s+cond:([^ ]+)")
COLS = dict(zip(mobile.COLS, range(1000, -1, -200)))
MIN_HISTORY, MAX_HISTORY, DECAY = 2, 6, .8
ARMS = ("early_600", "opening_800", "first_200", "kick", "fin", "fin_unflagged") + tuple(COLS)


def band(distance):
    # Same strata as EXP-20261116-21 rq_deep.dband, without its scratch imports.
    return "s" if distance <= 1200 else "m" if distance <= 1700 else "l"


def valid_time(raw):
    if not re.fullmatch(r"\d{1,2}:[0-5]\d(?:\.\d+)?", raw):
        raise ValueError("invalid clock")
    return seconds(raw)


def dev_rows(path):
    # Screen dates before parsing fields. Intentional absence of target-day outcomes.
    with path.open(encoding="utf-8-sig") as f:
        yield next(f)
        for line in f:
            if FROM <= line[:10] <= THROUGH and line[10:11] == ",":
                yield line


def dev_roster(path):
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != DEV_SHA:
        raise ValueError("wrong dev roster")
    roster = {}
    for race in json.loads(payload)["races"]:
        day = race["date"]
        m = re.fullmatch(r"(\d{4}-\d\d-\d\d) (.+) Race 1-\d+", race["meeting"])
        if not m or not FROM <= day <= THROUGH or day != m[1]:
            raise ValueError("unapproved race")
        key = day, venue_key(m[2]), int(race["race"])
        names = {_norm(h["name"]) for h in race["rows"]}
        if key in roster or len(names) != len(race["rows"]) or "" in names:
            raise ValueError("ambiguous roster")
        roster[key] = names
    return roster


def accepted_fields(path, roster, counts, sources):
    """Full roster and clock checks shared by isolated dev diagnostics."""
    events = defaultdict(list)
    for r in csv.DictReader(dev_rows(path)):
        try:
            key = r["Date"], venue_key(r["Track"]), int(r["Race"])
        except (TypeError, ValueError):
            counts["bad_race_id"] += 1
            continue
        if key not in roster:
            continue
        events[key].append(r)
    for key, field in events.items():
        try:
            names = [_norm(r["Horse"]) for r in field]
            times = [valid_time(r["Time"]) for r in field]
            pos = [int(r["Pos"]) for r in field]
            (dist,) = {int(r["Distance"]) for r in field}
            (surface,) = {going(r["Condition"]) for r in field}
            if (len(field) < 4 or set(names) != roster[key] or len(set(names)) != len(field)
                    or sorted(pos) != list(range(1, len(field)+1)) or not all(8 < dist/t < 23 for t in times)):
                raise ValueError("incomplete race")
        except (TypeError, ValueError, ZeroDivisionError):
            counts["excluded_fields"] += 1
            continue
        source = {r["Time_Source"] or "unlabelled" for r in field}
        sources.update(r["Time_Source"] or "unlabelled" for r in field)
        counts["accepted_fields"] += 1
        yield key, field, dist, surface, times, names, pos, source == {"unlabelled"}


def build_fin(path, roster):
    """Full-field median within one unique dev race, never across heats."""
    counts, sources = Counter(), Counter()
    rows, cells = {}, defaultdict(list)
    for key, field, dist, surface, times, names, pos, unflagged in accepted_fields(path, roster, counts, sources):
        median = st.median(times)
        cell = (band(dist), surface)
        for name, t, p in zip(names, times, pos):
            raw = 1 - t / median
            rows[(*key, name, dist, p, len(field))] = (cell, raw, unflagged)
            cells[("fin", cell)].append(raw)
            if unflagged:
                cells[("fin_unflagged", cell)].append(raw)
    centers = {k: st.fmean(v) for k, v in cells.items()}
    out = {key: {label: val - centers[label, cell]
                 for label in ("fin", "fin_unflagged") if label == "fin" or clear}
           for key, (cell, val, clear) in rows.items()}
    return out, {**counts, "rows": len(out), "sources": dict(sources), "roster_fields": len(roster)}


def form_records(text):
    """Strict previous-start identity. No trials, no ambiguous date fallback."""
    heads = list(_HDR.finditer(text))
    result = defaultdict(list)
    for i, match in enumerate(heads):
        body = text[match.end():heads[i+1].start() if i+1 < len(heads) else len(text)]
        records = defaultdict(list)
        for line in body.splitlines():
            m = PRIOR.match(line)
            if not m or "(TRIAL)" in line:
                continue
            finishing = re.search(r"\bfinish:(\d+)/(\d+)", line)
            n = re.search(r"\bstarters:(\d+)", line)
            if not finishing or not n or n[1] != finishing[2] or not 1 <= int(finishing[1]) <= int(n[1]):
                continue
            win = re.search(r"\bWinningTime:([\d.:]+)", line)
            l600 = re.search(r"\bRaceL600:([\d.]+)", line)
            records[m[3]].append((venue_key(m[1]), int(m[2]), int(m[4]), int(finishing[1]), int(n[1]),
                                   going(m[5]), win[1] if win else None, l600[1] if l600 else None))
        result[(_norm(match[2]), int(match[1]))].append(records)
    return {k: v[0] for k, v in result.items() if len(v) == 1}


def _split(run, label):
    k, t = run["kmh"].get(label), run["split"].get(label)
    if (run["distance"] - COLS[label] < 200 or type(k) not in (int, float)
            or type(t) not in (int, float) or not (30 <= k <= 85) or not math.isfinite(t)):
        return None
    inferred = 720 / k
    return inferred if abs(t - inferred) <= .07 else None


def features(run, win_time, race_l600):
    """Each channel is isolated. No sum of overlapping last sectionals."""
    d, t = run["distance"], run["time"]
    if not isinstance(d, int) or not 800 <= d <= 4000 or type(t) not in (int, float) or not d/23 < t < d/8:
        return {}
    parts = {c: _split(run, c) for c in COLS}
    stats = {c: 200*t/d - v for c, v in parts.items() if v is not None}
    if parts["Fnsh"] is not None and parts["200m"] is not None:
        stats["kick"] = parts["200m"] - parts["Fnsh"]

    def opening(last):
        if last < 200 or last > 1200 or last % 200 or d - last < 200:
            return None
        tail = [parts[k] for k, end in COLS.items() if end < last]
        if len(tail) != last // 200 or any(v is None for v in tail):
            return None
        head = t - sum(tail)
        return head if (d-last)/23 < head < (d-last)/8 else None

    first = opening(d - 200)
    if first is not None:
        stats["first_200"] = 200*t/d - first
    head = opening(800)
    if head is not None:
        stats["opening_800"] = 3.6 * (d-800)/head
    early = opening(600)
    if early is not None and win_time and race_l600:
        try:
            last = float(race_l600)
            ref = valid_time(win_time)-last
            if 600/23 < last < 600/8 and (d-600)/23 < ref < (d-600)/8:
                stats["early_600"] = (ref-early)*400/(d-600)
        except ValueError:
            pass
    return stats


def prior_features(runner, records, day, fin, stats):
    """Only unique, completed, earlier identities. Never supply a zero for no history."""
    earlier = []
    dates = Counter(r.get("date") for r in runner["runs"])
    for r in runner["runs"]:
        when = r.get("date")
        stats["mobile_rows"] += 1
        if not when or when >= day or dates[when] != 1 or len(records.get(when, [])) != 1:
            stats["ambiguous_or_absent"] += 1
            continue
        track, race, dist, pos, n, cond, win, l600 = records[when][0]
        if (not track or venue_key(r.get("track")) != track or r.get("distance") != dist
                or str(r.get("pos")) != str(pos) or r.get("starters") != n):
            stats["identity_mismatch"] += 1
            continue
        if (cond in ("Soft", "Heavy", "Good/Firm", "Synthetic") and
                going(r.get("condition")) in ("Soft", "Heavy", "Good/Firm", "Synthetic")
                and cond != going(r.get("condition"))):
            stats["surface_conflict"] += 1
            continue
        values = features(r, win, l600)
        key = (when, track, race, _norm(runner["name"]), dist, pos, n)
        if key in fin:
            values.update(fin[key])
            stats["with_dev_fin"] += 1
        stats["unique_prior"] += 1
        earlier.append((when, values))
    recent = sorted(earlier, key=lambda item: item[0], reverse=True)[:MAX_HISTORY]
    output = {}
    for arm in ARMS:
        eligible = [(DECAY**i, values[arm]) for i, (_, values) in enumerate(recent) if arm in values]
        if len(eligible) >= MIN_HISTORY:
            output[arm] = sum(w*v for w, v in eligible) / sum(w for w, _ in eligible)
    return output


def build_rows(root, day, fin):
    if day <= THROUGH:
        raise ValueError("finish baseline must predate target")
    races, info = audit.collect(root, day)
    issues = Counter()
    pages = defaultdict(list)
    for page in mobile.load_prerace(day, datetime.now(timezone.utc), root):
        pages[venue_key(page["venue"]), str(page["race"])].append(page)
    data = []
    for race in races:
        seal = race["seal"]
        if seal.completed is None:
            issues["creation_only"] += 1
            continue
        candidates = pages[venue_key(race["venue"]), str(race["race"])]
        if len(candidates) != 1 or not valid_prerace_snapshot(
                candidates[0], event_id=None, race_day=day, scored_at=seal.created, jump_at=race["jump"]):
            issues["missing_timely_page"] += 1
            continue
        if not any(h["status"] == "ok" for h in race["rows"]):
            issues["no_matching_score"] += 1
            continue
        guides = [f for f in seal.files if f.endswith(f" Race {race['race']} Formguide.md")]
        if len(guides) != 1:
            issues["missing_guide"] += 1
            continue
        text = seal.verified(guides[0]).decode("utf-8-sig")
        header = re.match(r"RACE\s+(\d+)\s+—\s+(\d+)m\b", text)
        if not header or int(header[1]) != race["race"] or str(header[2])+"m" != str(race["distance"]):
            issues["guide_identity"] += 1
            continue
        forms, legacy = form_records(text), formguide_runs(text)
        by_number = defaultdict(list)
        for runner in candidates[0]["runners"]:
            by_number[runner.get("number")].append(runner)
        rows = []
        verified, compare = 0, Counter()
        for h in race["rows"]:
            key = _norm(h["name"]), h["n"]
            page = by_number[h["n"]]
            fields = {}
            if not key[0] or len(page) != 1 or _norm(page[0]["name"]) != key[0] or key not in forms:
                compare["runner_not_matched"] += 1
            elif h["status"] in ("ok", "no_history"):
                replay = lpos_avg4(page[0]["runs"], legacy.get(key[0], {}), day)
                if h["status"] == "ok" and (replay is None or h["lpos"] is None or
                                             not math.isclose(replay, h["lpos"], abs_tol=1e-8)):
                    compare["lpos_disagrees"] += 1
                else:
                    verified += h["status"] == "ok"
                    fields = prior_features(page[0], forms[key], day, fin, compare)
            rows.append({"base": h["cand"], "n": h["n"], **fields})
        if not verified or compare["lpos_disagrees"] or verified != sum(h["status"] == "ok" for h in race["rows"]):
            issues["replay_disagrees"] += 1
            continue
        issues.update(compare)
        data.append({"date": day, "venue": race["venue"], "race": race["race"],
                     "distance": int(header[2]), "rows": rows})
    return data, {**info, **issues}


def orthogonal(base, inputs):
    mask = [i for i, v in enumerate(inputs) if v is not None]
    if len(mask) < 3:
        return [None]*len(base)
    x = zscores([v if i in mask else None for i, v in enumerate(base)])
    z = zscores(inputs)
    ss = sum(v*v for v in x)
    slope = sum(a*b for a, b in zip(x, z))/ss if ss else 0.
    residual = [z[i] - slope*x[i] if i in mask else None for i in range(len(x))]
    if st.pstdev(residual[i] for i in mask) < 1e-5:
        return [None]*len(base)
    return residual


def describe(races):
    counts = defaultdict(Counter)
    for race in races:
        rows = race["rows"]
        base = [h["base"] for h in rows]
        def order(scores):
            return sorted(range(len(scores)), key=lambda i: (-round(scores[i], 4), rows[i]["n"]))
        initial = order(base)
        for arm in ARMS:
            inputs = [h.get(arm) for h in rows]
            entry = counts[arm]
            entry["available"] += sum(v is not None for v in inputs)
            for label, channel in (("raw", inputs), ("resid", orthogonal(base, inputs))):
                if len({v for v in channel if v is not None}) < 2:
                    continue
                scores = candidate_scores(base, channel)
                if any(b != v and feat is None for b, v, feat in zip(base, scores, channel)):
                    raise ValueError("score changed with no input")
                new = order(scores)
                entry[label + "_races"] += 1
                entry[label + "_rank"] += initial != new
                entry[label + "_leader"] += initial[0] != new[0]
                entry[label + "_top3"] += set(initial[:3]) != set(new[:3])
    return {"races": len(races), "runners": sum(len(r["rows"]) for r in races), "channels": dict(counts)}


def trial(root, day, dev):
    roster = dev_roster(dev)
    finished, source = build_fin(root/"AU_Historical_Raw_Race_Results.csv", roster)
    raw, inventory = build_rows(root, day, finished)
    all_rows = describe(raw)
    groups = {key: describe([r for r in raw if band(r["distance"]) == key]) for key in ("s", "m", "l")}
    venue = {key: describe([r for r in raw if r["venue"] == key]) for key in sorted({r["venue"] for r in raw})}
    return {"day": day, "dev": DEV_SHA, "history": source, "inventory": inventory, "all": all_rows,
            "distance": groups, "venue": venue, "outcome_test": False, "promotion_allowed": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    parser.add_argument("--dev", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(trial(args.root, args.day.isoformat(), args.dev), allow_nan=False, ensure_ascii=False))
