"""EXP-20261220-45. Build anonymous race-day sums for paired diagnostics.

The largest gap is selected before any result eligibility or page check.
No daily identities or per-race decisions leave this process. Never writes to
a source directory, sends a message, or runs a production model.
"""

from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".agents/skills/shared_racing/scripts"))
import leader_payoff_diagnostic as historic  # noqa: E402

POOLS = ("QIN", "QPL", "TCE")
MARKETS = ("WIN", *POOLS)


def declared_gap(row):
    """Read card features only. Inconsistent displayed ranking disqualifies a day."""
    picks, horses = row["picks"], row["horses"]
    scores = {r["n"]: float(r["raw"]) for r in horses}
    if (
        len(horses) != row["field"]
        or len(scores) != len(horses)
        or len(picks) != len(horses)
        or len(picks) < 5
        or set(picks) != set(scores)
        or any(type(n) is not int or n < 1 for n in [*picks, *scores])
    ):
        raise ValueError("incomplete runners")
    scaled = [round(historic.scoring.to_display_scale(scores[n]), 2) for n in picks]
    if not all(math.isfinite(x) for x in [*scaled, *scores.values()]) or any(a < b for a, b in zip(scaled, scaled[1:])):
        raise ValueError("inconsistent order")
    return historic.classify_gap(scaled[0], scaled[1], "hkjc")["gap"]


def rank_days(cards):
    by_day = defaultdict(list)
    for row in cards:
        by_day[row["date"]].append(row)
    selected = {}
    for day, rows in sorted(by_day.items()):
        try:
            if (
                {r["race"] for r in rows} != set(range(1, len(rows) + 1))
                or len({r["venue"] for r in rows}) != 1
                or any(type(r["race"]) is not int or not r["venue"] for r in rows)
            ):
                raise ValueError("incomplete schedule")
            # Sort by decreasing gap, then smaller official race number.
            selected[day] = min(rows, key=lambda r: (-declared_gap(r), r["race"]))["race"]
        except (KeyError, ValueError, TypeError, OverflowError):
            selected[day] = None
    return by_day, selected


def payout_tables(race, raw, supplemental, counts, *, roster=None):
    name = f"{race['date']}_{race['race']}.html.gz"
    path = raw / name
    if not path.is_file():
        path = supplemental / name
    try:
        if path.is_symlink() or path.stat().st_size > 8_000_000:
            raise ValueError("untrusted size")
        with gzip.open(path, "rt", encoding="utf-8") as f:
            html = f.read(8_000_001)
        if len(html) > 8_000_000:
            raise ValueError("oversize")
        pools = (historic.html_result(html, race) if roster is None else
                 historic.html_result(html, race, withdrawal_audit=counts, roster=roster))
    except (OSError, EOFError, UnicodeError, ValueError, TypeError, KeyError):
        counts["unmatched"] += 1
        return {}
    out = {}
    for market in MARKETS:
        try:
            table = historic.payouts(pools, market, race["finish"])
        except (ValueError, KeyError, TypeError):
            counts["unpriced_" + market] += 1
            continue
        out[market] = table
    return out


def settle(race, raw, supplemental, counts):
    out = {}
    for market, table in payout_tables(race, raw, supplemental, counts).items():
        arms = historic.bets(market, race["picks"])
        out[market] = {
            key: math.fsum(table.get(x, 0) / 10 for x in tickets) / len(tickets) for key, tickets in arms.items()
        }
    return out


def aggregate(cards, selected, settled, counts):
    matrix = []
    for day in sorted(cards):
        # 8 triples (number of opportunities, alternative return, control return).
        row = [[0, 0.0, 0.0] for _ in range(8)]
        wins = {}
        for number, (band, markets) in settled.get(day, {}).items():
            for index, market in enumerate(POOLS):
                if market not in markets:
                    continue
                pair = markets[market]
                for k in [index, index + 3] if band in ("S", "A") else [index]:
                    row[k][0] += 1
                    row[k][1] += pair["banker"]
                    row[k][2] += pair["box"]
            if "WIN" in markets:
                wins[number] = markets["WIN"]["leader"]
        leader = selected[day]
        if leader is None:
            counts["ambiguous_day"] += 1
        elif leader not in wins:
            counts["largest_unsettled"] += 1
        elif len(wins) != len(cards[day]):
            counts["largest_only_days"] += 1
            counts["largest_only_return"] += wins[leader]
            counts["largest_only_hits"] += int(wins[leader] > 0)
        else:
            counts["complete_dates"] += 1
            row[6] = [1, wins[leader], math.fsum(wins.values()) / len(wins)]
            row[7] = [1, float(wins[leader] > 0), sum(v > 0 for v in wins.values()) / len(wins)]
        matrix.append([x for group in row for x in group])
    return matrix


def run(source, raw_dir, supplement):
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != historic.SHA:
        raise ValueError("wrong development sample")
    cards, selected = rank_days(json.loads(line) for line in data.splitlines())
    frozen, rejected = historic.freeze(source)
    if len(frozen) != 3156 or len(cards) != 352 or sum(rejected.values()) != 167:
        raise ValueError("unmatched development totals")
    settled = defaultdict(dict)
    counts = Counter()
    for race in frozen:
        results = settle(race, raw_dir, supplement, counts)
        settled[race["date"]][race["race"]] = race["band"], results
    matrix = aggregate(cards, selected, settled, counts)
    totals = [math.fsum(col) for col in zip(*matrix)]
    print(json.dumps({"counts": counts, "totals": totals}), file=sys.stderr, flush=True)
    if counts["unmatched"] != 523 or totals[0] != 2633 or totals[6] != 2633:
        raise ValueError("different verified coverage")
    return matrix


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("raw", type=Path)
    p.add_argument("supplement", type=Path)
    args = p.parse_args()
    print(json.dumps(run(args.source, args.raw, args.supplement), allow_nan=False))
