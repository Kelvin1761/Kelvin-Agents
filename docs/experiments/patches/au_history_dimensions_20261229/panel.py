"""Build lagged numerical inputs locally; keep all outcomes, identities and prices out of X."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
import gzip
import json
from pathlib import Path
from statistics import mean, pstdev

from history import (
    AFTER,
    CLEAN_SINCE,
    END,
    EXTRA_LABELS,
    Key,
    require_frozen,
    load_sources,
    normalize_horse_name,
    normalize_venue_name,
    report,
)
from au_racing_engine.data_prep import _form_quality_digest, exact_race_class_level
from au_racing_engine import overseas
from remote import COLUMNS, FEATURES, INVENTORY


VENUE_NAMES = {normalize_venue_name(v): v for v in overseas.OVERSEAS_VENUES | overseas.AMBIGUOUS_VENUES}


def rate(rows):
    placed = [r["finish"] <= 3 for r in rows if r.get("finish")]
    return mean(placed) if placed else None


def fraction(row):
    n, pos = row.get("starters"), row.get("finish")
    return (pos - 1) / (n - 1) if n and n > 1 and pos and pos <= n else None


class HistoryIndex:
    def __init__(self, census):
        self.census = census
        self.horses = defaultdict(list)
        self.events = defaultdict(list)
        self.domestic_since = {}
        for key in sorted(census.rows, reverse=True):
            if "raw" in census.sources[key]:
                self.domestic_since[key.venue] = key.day  # reverse chronological, earliest wins
            self.horses[key.horse].append(key)
            self.events[key[:4]].append(key)

    def features(self, target):
        day, horse = target.day, target.horse
        prior = [
            (k, r) for k in self.horses.get(horse, ()) if k.day < day and (r := self.census.prior(k, day))
        ]
        formal = [(k, r) for k, r in prior if not k.trial]
        last = formal[0][1] if formal else {}
        recent = [r for _, r in formal[:6]]
        fracs = [f for r in recent if (f := fraction(r)) is not None]
        trial = next(((k, r) for k, r in prior if k.trial and (not formal or k.day > formal[0][0].day)), None)
        trial_day, t = (trial[0].day, trial[1]) if trial else (None, {})
        venues = [VENUE_NAMES.get(k.venue, k.venue) for k, _ in formal]
        abroad = overseas.horse_has_overseas(venues)

        def domestic(k):
            return self.domestic_since.get(k.venue, AFTER) < day and not overseas.is_overseas(
                VENUE_NAMES.get(k.venue, k.venue), abroad
            )

        last_local = bool(formal and domestic(formal[0][0]))
        entries = [
            dict(
                date=k.day,
                distance=r.get("distance"),
                finish_pos=r.get("finish"),
                starters=r.get("starters"),
                prize=r.get("prize"),
                margin=r.get("margin"),
                margin_source="header",
            )
            for k, r in formal
            if domestic(k) and r.get("margin") is not None and r.get("header_margin") is not None
        ]
        digest = _form_quality_digest(entries, meeting_date=day)
        opponents = []
        # First subsequent known finish of each distinct opponent from the last three starts.
        seen = set()
        for k, _ in formal[:3]:
            for peer in self.events[k[:4]]:
                if peer.horse == horse or peer.horse in seen or not self.census.prior(peer, day):
                    continue
                seen.add(peer.horse)
                for nxt in reversed(self.horses[peer.horse]):
                    if not nxt.trial and k.day < nxt.day < day:
                        run = self.census.prior(nxt, day)
                        if run.get("finish"):
                            opponents.append(run)
                            break
        longest = [r["distance"] for _, r in formal if r.get("finish", 99) <= 3 and r.get("distance")]
        data = dict(
            prior_finish_fraction=next(iter(fracs), None),
            prior_finish_sd=pstdev(fracs) if len(fracs) > 1 else None,
            prior_top3_rate=rate(recent),
            prior_margin=last.get("margin"),
            prior_quality_raw=digest.get("raw"),
            prior_trial_days=(date.fromisoformat(day) - date.fromisoformat(trial_day)).days
            if trial_day
            else None,
            prior_trial_fraction=fraction(t),
            prior_trial_margin=t.get("margin"),
            prior_class=exact_race_class_level(last.get("race_class")) if last_local else None,
            prior_weight=last.get("weight"),
            prior_purse=last.get("prize") if last_local else None,
            prior_hc=last.get("hc"),
            prior_last_venue_rate=rate(r for k, r in formal if k.venue == formal[0][0].venue),
            prior_wet_rate=rate(r for _, r in formal if r.get("going") in ("Heavy", "Soft")),
            prior_opponent_next_rate=rate(opponents),
            prior_draw=last.get("barrier"),
            prior_settled=last.get("pos_settled"),
            prior_at400=last.get("pos_400"),
            prior_trip_m=last.get("distance"),
            prior_longest_placed_m=max(longest, default=None),
            prior_winner_mps=(
                last["distance"] / last["winning_time"]
                if last.get("winning_time") and last.get("distance")
                else None
            ),
            prior_race_l600=last.get("race_l600"),
            prior_runner_l600=next((r["runner_l600"] for _, r in formal if "runner_l600" in r), None),
        )
        for entity, col in [("jockey", "prior_same_rider_rate"), ("trainer", "prior_same_trainer_rate")]:
            data[col] = rate(r for _, r in formal if last.get(entity) and r.get(entity) == last[entity])
        runs = digest.get("runs") or []
        return data, dict(
            quality_runs=len(runs),
            quality_trip=runs[0]["distance"] if runs else None,
            overseas_proxy=overseas.mostly_europe(venues[:6]),
        )


def read_frozen(path):
    require_frozen(path, "features")
    with gzip.open(path, "rt") as f:
        seen = set()
        for row in csv.DictReader(f):
            day, meeting, rn = row["race_id"].split("|")
            key = Key(day, normalize_venue_name(meeting), int(rn), False, normalize_horse_name(row["horse"]))
            if not CLEAN_SINCE <= day <= END or day != row["date"] or meeting[:10] != day or key in seen:
                raise ValueError("ambiguous or non-dev frozen runner")
            seen.add(key)
            yield key, row


def attach_dev_labels(census, frozen_rows, path):
    runner_keys = {(r["race_id"], int(r["horse_no"])): k for k, r in frozen_rows.items()}
    labelled = set()
    seen = set()
    with gzip.open(path, "rt") as f:
        for r in csv.DictReader(f):
            rid = r["race_id"]
            if not CLEAN_SINCE <= rid.split("|")[0] <= END:
                raise ValueError("non-dev label")
            runner = rid, int(r["horse_no"])
            if runner in seen:
                raise ValueError("duplicate official label")
            seen.add(runner)
            k = runner_keys.get(runner)
            if k is None:
                continue
            if r["finish_pos"]:
                value = float(r["finish_pos"])
                if not value.is_integer() or value <= 0:
                    raise ValueError("invalid frozen finish")
                census.add(k, k.day, {"finish": int(value)}, "dev_label")
                labelled.add(k)
    if seen - runner_keys.keys() != EXTRA_LABELS:
        raise ValueError("unexpected surplus labels")
    if runner_keys.keys() - seen:
        raise ValueError("incomplete official label roster")
    census.check_fields()
    return labelled


def build(census, frozen, labels, out):
    periods = defaultdict(lambda: defaultdict(set))
    monthly = defaultdict(Counter)
    raw_counts = Counter()
    qc = Counter()
    require_frozen(labels, "labels")
    frozen_rows = dict(read_frozen(frozen))
    official_labels = attach_dev_labels(census, frozen_rows, labels)
    idx = HistoryIndex(census)
    from au_racing_engine.matrix_mapper import map_features_to_matrix_scores
    from au_racing_engine.dimensions import MATRIX_FORMULAS

    for k, row in frozen_rows.items():
        leaves = {leaf: float(row["f_" + leaf]) for terms in MATRIX_FORMULAS.values() for leaf, _ in terms}
        for dim, score in map_features_to_matrix_scores(leaves).items():
            qc[dim + "_exact"] += score == float(row["m_" + dim])
    # Local ordinal only. No horse name or feed ID leaves the census.
    historic = defaultdict(list)
    for k in census.rows:
        if k.day < CLEAN_SINCE and not k.trial:
            historic[k[:4]].append(k)
    targets = [
        (k, f"{k.day}|{k.venue}|{k.race}", n)
        for field in historic.values()
        for n, k in enumerate(sorted(field), 1)
    ]
    targets.extend((k, r["race_id"], r["horse_no"]) for k, r in frozen_rows.items())
    with (
        gzip.open(out / "panel.csv.gz", "wt", newline="") as f,
        gzip.open(out / "quality_inputs.csv.gz", "wt", newline="") as q,
    ):
        qw = csv.DictWriter(
            q, fieldnames=["race_id", "horse_no", "quality_runs", "quality_trip", "overseas_proxy"]
        )
        qw.writeheader()
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for k, rid, no in sorted(targets):
            x, quality = idx.features(k)
            if k.day >= CLEAN_SINCE:
                qw.writerow(dict(race_id=rid, horse_no=no, **quality))
            evidence = census.rows.get(k)
            label = evidence.fields.get("finish") if evidence else None
            bad = census.bad_day(k) if evidence else AFTER
            if k.day >= CLEAN_SINCE and k not in official_labels or label and label[0] >= bad:
                label = None
            w.writerow(
                dict(
                    date=k.day,
                    race_id=rid,
                    horse_no=no,
                    finish_pos=label[1] if label else None,
                    label_from=label[0] if label else None,
                    label_until=bad if bad < AFTER else None,
                    **x,
                )
            )
            group = "historical" if k.day < CLEAN_SINCE else "dev"
            clean_label = label and bad == AFTER
            for d, cols in INVENTORY.items():
                if any(x[c] is not None for c in cols):
                    periods[group, d]["available"].add(k[:3])
                    if clean_label:
                        periods[group, d]["also_labelled"].add(k[:3])
            m = monthly[k.day[:7]]
            m["rows"] += 1
            m.update(c for c, v in x.items() if v is not None)
            raw_counts[group + "_targets"] += 1
            raw_counts[group + "_labels"] += int(bool(clean_label))
    with (out / "monthly_features.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["month", "rows", *FEATURES])
        for month, m in sorted(monthly.items()):
            w.writerow([month, m["rows"], *(round(m[c] / m["rows"], 6) for c in FEATURES)])
    groups = {}
    for period in ("historical", "dev"):
        groups[period] = {}
        for d in INVENTORY:
            sets = periods[period, d]
            groups[period][d] = dict(
                races=len(sets["available"]),
                labelled=len(sets["also_labelled"]),
                earliest=min((k[0] for k in sets["available"]), default=None),
            )
    result = dict(
        targets=raw_counts, frozen_runners=len(frozen_rows), frozen_leaf_matrix_exact=qc, groups=groups
    )
    (out / "panel_audit.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root", type=Path)
    ap.add_argument("features", type=Path)
    ap.add_argument("labels", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args()
    census = load_sources(a.root)
    report(census, a.out)
    print(json.dumps(build(census, a.features, a.labels, a.out), indent=2))
