"""Read-only checks for EXP-20261219-09. No live scoring, picks or staking."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
from hashlib import sha256
import json
import math
import re
from pathlib import Path
import statistics

import devig
import leader_gap


def band(gap):
    if not math.isfinite(gap) or gap < 0:
        raise ValueError("invalid gap")
    return "S" if gap >= 15 else "A" if gap >= 10 else "B" if gap >= 4 else "C"


def describe(rows):
    import numpy as np
    if not rows:
        return {"races": 0}
    days = defaultdict(list)
    for date, positions in rows:
        top_two = positions[0] in (1, 2)
        # A pair needs BOTH top-two finishers, not just either horse in the top two.
        covered = top_two and 3 - positions[0] in positions[1:5]
        days[date].append((positions[0] == 1, top_two, covered))
    daily = np.array([[len(v), *np.sum(v, axis=0)] for _, v in sorted(days.items())])
    total = daily.sum(axis=0)
    out = dict(days=len(days), races=int(total[0]), wins=int(total[1]),
               top2=int(total[2]), with_next_four=int(total[3]),
               min_field=min(len(pos) for _, pos in rows))
    if len(days) > 1:
        index = np.random.default_rng(20261219).integers(0, len(days), size=(2000, len(days)))
        draws = daily[index].sum(axis=1)
        out["top2_ci"] = np.quantile(draws[:, 2] / draws[:, 0], [0.025, 0.975]).tolist()
    return out


def gap_report(pack, platform):
    groups = defaultdict(list)
    strata = defaultdict(list)
    missing = Counter()

    def collect(day, gap, positions):
        level = band(gap)
        if not {1, 2}.issubset(positions):
            missing[level] += 1
            return
        field = "4-7" if len(positions) < 8 else "8-11" if len(positions) < 12 else "12+"
        groups[level].append((day, positions))
        strata[(field, level)].append((day, positions))

    load = {"au": leader_gap.run_au, "hkjc": leader_gap.run}[platform]
    cohort = load(pack, collect=collect)
    if sum(map(len, groups.values())) + sum(missing.values()) != sum(row["races"] for row in cohort["groups"].values()):
        raise ValueError("different dev denominator")
    return dict(missing_top_two=dict(missing), rejected=cohort["rejected"],
                groups={k: describe(groups[k]) for k in ("S", "A", "B", "C")},
                by_field={field: {k: describe(strata[field, k]) for k in ("S", "A", "B", "C")}
                          for field in ("4-7", "8-11", "12+")})

def quote_math(odds, price, pair):
    """Validate a full win book and compare ONE Q price. No result, selection or stars."""
    import numpy as np
    from exotic_probability import joint

    def valid(x):
        return type(x) in (float, int) and math.isfinite(x) and x > 1

    if len(odds) < 3 or not all(map(valid, odds.values())) or not valid(price):
        raise ValueError("bad price")
    if len(pair) != 2 or len(set(pair)) != 2 or not set(pair).issubset(odds):
        raise ValueError("unidentified combination")
    keys = list(odds)
    f = np.array(devig.power(list(odds.values())).probabilities)
    order, prob = joint(f, 1.0)
    if (not np.isfinite(prob).all() or (prob <= 0).any()
            or not math.isclose(float(prob.sum()), 1.0, rel_tol=1e-10)):
        raise ValueError("invalid quinella distribution")
    q = float(sum(p for (i, j), p in zip(order, prob) if {keys[i], keys[j]} == set(pair)))
    value = q * price
    return dict(harville=q, fair=1 / q, relative_gap=1 - value, cash=value - 1,
                stress5=0.95 * value - 1, stress8=0.92 * value - 1, snr=q * (price - 1))


def _at(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.utcoffset() is None:
        raise ValueError("missing timezone")
    return t


def audit_quote(race, row):
    """Return a time difference, never a post-scratching payout."""
    field = race["runners"]
    ids = {str(r["no"]) for r in field}
    names = {str(r.get("name") or "").strip().casefold() for r in field}
    if (race.get("status") != "ok" or not row.get("quotation_id")
            or len(ids) != len(field) or len(names) != len(field) or "" in names):
        raise ValueError("missing identity")
    if not race.get("odds_sha256") or not race.get("code_sha256"):
        raise ValueError("unsealed input")
    win, created = _at(race["quote_captured_at"]), _at(race["sealed_at"])
    quoted, off = _at(row["price_captured_at"]), _at(race["race_start"])
    if not win <= created <= quoted < off:
        raise ValueError("invalid chronology")
    scratch = set(map(str, race.get("scratched") or []))
    if ids & scratch or set(race["quote"]) - scratch != ids:
        raise ValueError("incomplete book")
    odds = {n: race["quote"][n]["Sportsbet-FixedWin"] for n in sorted(ids)}
    pair = tuple(str(n) for n in row["combo"])
    quote_math(odds, row["price"], pair)
    return (quoted - win).total_seconds()


def audit_adjacent_quote(race, row, *, day, venue, race_number):
    """Evaluate one bound adjacent win book, solely as a diagnostic."""
    from fixed_q_evidence import bound_row, validate
    evidence = race['fixed_q_evidence']
    bound = bound_row(race, evidence['combo'], evidence['quote_id'])
    if row != bound:
        raise ValueError('quote row does not match unique binding')
    inputs = validate(evidence, race, bound, day=day, venue=venue,
                      race_number=race_number)
    return {**quote_math(inputs['odds'], inputs['price'], inputs['pair']),
            'elapsed_seconds': inputs['elapsed_seconds'], 'diagnostic_only': True}


def price_coverage(root, *, day="2026-12-19"):
    """One explicit AU race date. Reproduce EXP-20261219-09 by default."""
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("expected a single ISO race date")
    folders = [d for base in (root, root / "Archive") for d in base.glob(day + " *")
               if d.is_dir() and (d / "AU_Exotic_Shadow.json").is_file()]
    if any(d.is_symlink() or (d / "AU_Exotic_Shadow.json").is_symlink() for d in folders):
        raise ValueError("ambiguous board location")
    if len({d.name for d in folders}) != len(folders):
        raise ValueError("ambiguous meeting")
    counts, failures, gaps, fingerprint = Counter(), Counter(), [], {}
    adjacent_failures, adjacent_count, adjacent_verified = Counter(), 0, 0
    for d in sorted(folders):
        board = (d / "AU_Exotic_Shadow.json").read_bytes()
        fingerprint[d.name] = sha256(board).hexdigest()
        for race_number, race in json.loads(board)["races"].items():
            counts["board_entries"] += 1
            counts["ok"] += race.get("status") == "ok"
            rows = [row for row in (race.get("Q") or []) if row.get("price") is not None]
            counts["priced_races"] += bool(rows)
            counts["quoted_Q"] += len(rows)
            evidence = race.get('fixed_q_evidence')
            if evidence:
                from fixed_q_evidence import bound_row, validate
                try:
                    venue = re.sub(r'\s+Race\s+\d+.*$', '', d.name[11:], flags=re.I)
                    row = bound_row(race, evidence['combo'], evidence['quote_id'])
                    inputs = validate(evidence, race, row, day=day, venue=venue,
                                      race_number=race_number)
                except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
                    adjacent_failures["invalid_binding_or_evidence"] += 1
                else:
                    adjacent_verified += 1
                    try:
                        quote_math(inputs["odds"], inputs["price"], inputs["pair"])
                    except devig.UnderroundError:
                        adjacent_failures["underround"] += 1
                    except (ValueError, ArithmeticError, RuntimeError):
                        adjacent_failures["invalid_math"] += 1
                    else:
                        adjacent_count += 1
            # Original day-wide early comparison requires one priced row.
            # A v2 quote above uses its own independent, pair-level binding.
            if len(rows) != 1:
                if rows:
                    failures["ambiguous"] += 1
                continue
            try:
                gaps.append(audit_quote(race, rows[0]))
            except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as exc:
                failures[str(exc)] += 1
    return dict(meetings=len(folders), counts=dict(counts), excluded=dict(failures),
                adjacent_valid=adjacent_count, adjacent_verified=adjacent_verified, adjacent_excluded=dict(adjacent_failures),
                valid_chronology=len(gaps), same_second=sum(x < 1 for x in gaps),
                within_60s=sum(x <= 60 for x in gaps),
                within_5min=sum(x <= 300 for x in gaps),
                elapsed_s=[min(gaps), statistics.median(gaps), max(gaps)] if gaps else [],
                manifest=sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--au-dev", type=Path)
    parser.add_argument("--hk-dev", type=Path)
    parser.add_argument("--au-root", type=Path)
    parser.add_argument("--quote-day", help="AU race day YYYY-MM-DD. Default reproduces EXP-20261219-09.")
    args = parser.parse_args()
    if args.quote_day is not None and not args.au_root:
        parser.error("--quote-day requires --au-root")
    results = {}
    if args.au_dev:
        results["au"] = gap_report(args.au_dev, "au")
    if args.hk_dev:
        results["hkjc"] = gap_report(args.hk_dev, "hkjc")
    if args.au_root:
        if args.quote_day is None:
            results["coverage"] = price_coverage(args.au_root)
        else:
            results["quote_day"] = args.quote_day
            results["coverage"] = price_coverage(args.au_root, day=args.quote_day)
    if not results:
        parser.error("specify a dev input or quote folder")
    print(json.dumps(results, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
