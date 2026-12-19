"""Historical coverage only. No prices, betting decisions, or live changes."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gzip
import json
import math
from pathlib import Path
import re

from bs4 import BeautifulSoup
from jackpot_simulation import STRATEGIES, combinations
from leader_payoff_diagnostic import freeze, html_result


def covered(picks, finish, field, bankers):
    selected, required, podium = set(picks[:field]), set(picks[:bankers]), set(finish)
    if (len(selected) != field or len(podium) != 3 or len(finish) != 3
            or len(required) != bankers or bankers not in (0, 1, 2)):
        raise ValueError("incomplete ticket or finish")
    return required <= podium <= selected


def combo(value, lengths):
    groups = value.split("/")
    if len(groups) != len(lengths):
        raise ValueError("wrong leg count")
    result = []
    for leg, length in zip(groups, lengths):
        if length == 0 and leg == "任何組合":
            result.append(None)
            continue
        if not length or not re.fullmatch(r"[1-9]\d*(?:,[1-9]\d*)*", leg):
            raise ValueError("invalid leg")
        group = tuple(sorted(map(int, leg.split(","))))
        if len(set(group)) != length or len(group) != length:
            raise ValueError("wrong finish size")
        result.append(group)
    return result


def _valid(row, expected):
    value = row["dividend_hkd_per_10"]
    sizes = [len(g) if g is not None else 0 for g in expected]
    return (type(value) in (float, int) and math.isfinite(value) and value > 0
            and combo(row["combination"], sizes) == expected)


def check_triple(legs, pools):
    if len(legs) != 3 or len({r["date"] for r in legs}) != 1:
        raise ValueError("wrong triple")
    if len({r["venue"].replace("沙田AWT", "沙田") for r in legs}) != 1:
        raise ValueError("multiple tracks")
    if [r["race"] for r in legs] != list(range(legs[0]["race"], legs[0]["race"]+3)):
        raise ValueError("wrong leg order")
    expected = [tuple(sorted(r["finish"])) for r in legs]
    first = pools.get("TT_CONSOLATION", [])
    full = pools.get("TT", [])
    if len(first) != 1 or not _valid(first[0], expected[:2]+[None]):
        raise ValueError("unverified consolation")
    if full and (len(full) != 1 or not _valid(full[0], expected)):
        raise ValueError("unverified jackpot")
    return "full_and_consolation" if full else "only_consolation_observed"


def other_pools(html):
    # Supplement the canonical TT parser only for pools outside its scope.
    mark = re.search(r"""<div\b[^>]*class=["'][^"']*\bdividend_tab\b""", html)
    if not mark:
        raise ValueError("missing header")
    end = html.index("</table>", mark.end())
    table = BeautifulSoup(html[mark.start():end+8], "html.parser")
    out = defaultdict(list)
    name = None
    for tr in table.select("tbody tr"):
        items = [x.get_text(" ", strip=True) for x in tr.find_all("td", recursive=False)]
        if len(items) == 3:
            name = items.pop(0)
        if len(items) != 2 or not name or not (name.endswith("孖T") or name == "六環彩"):
            continue
        text, raw = items
        amount = float(raw.replace(",", "")) if re.fullmatch(r"[\d,]+(?:\.\d+)?", raw) else None
        out[name].append({"combination": text, "dividend_hkd_per_10": amount})
    return out


def read_meeting(day, card, source, extra, errors):
    accepted, pools = {}, {}
    for no, race in card.items():
        filename = f"{day}_{no}.html.gz"
        path = source/filename
        if not path.is_file():
            path = extra/filename
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 4_000_000:
                raise ValueError("bad file")
            with gzip.open(path, "rt", encoding="utf-8") as f:
                html = f.read(8_000_001)
            if len(html) > 8_000_000 or set(race["positions"].values()) != set(range(1, len(race["positions"])+1)):
                raise ValueError("invalid race")
            parsed = html_result(html, race)
            parsed.update(other_pools(html))
            accepted[no] = race
            pools[no] = parsed
        except (ValueError, OSError, KeyError, TypeError, EOFError):
            errors["race_not_verified"] += 1
    return accepted, pools


def consecutive(accepted, final, length):
    legs = [accepted[n] for n in range(final-length+1, final+1)]
    if len({r["date"] for r in legs}) != 1 or len({r["venue"].replace("沙田AWT", "沙田") for r in legs}) != 1:
        raise ValueError("inconsistent legs")
    return legs


def line_costs(lines, pool):
    """Comparable fixed-unit costs, excluding payouts and other Flexi levels."""
    if type(lines) is not int or lines < 1 or pool not in ("triple_trio", "double_trio", "six_up"):
        raise ValueError("invalid line count or pool")
    rate = 1 if pool == "double_trio" else 2
    flexi = lines * rate
    return {"full_cost_per_ticket_hkd": lines * 10,
            "flexi_cost_per_ticket_hkd": flexi if flexi >= 100 else None,
            "flexi_unit_hkd": rate if flexi >= 100 else None}


def six_up_covered_lines(legs, size):
    """Count top-two covered lines and winner-only lines for six complete legs."""
    if len(legs) != 6 or type(size) is not int or size < 1:
        raise ValueError("invalid six-up ticket")
    hits = []
    winners = []
    for race in legs:
        picks, finish = race["picks"][:size], race["finish"][:2]
        if (len(picks) != size or len(set(picks)) != size or len(finish) != 2
                or len(set(finish)) != 2):
            raise ValueError("incomplete six-up leg")
        hits.append(len(set(picks) & set(finish)))
        winners.append(int(finish[0] in picks))
    return math.prod(hits), math.prod(winners)


def record_trios(out, legs):
    if min(len(r["picks"]) for r in legs) < 6:
        raise ValueError("common field incomplete")
    for size, bankers in STRATEGIES:
        hits = [covered(r["picks"], r["finish"], size, bankers) for r in legs]
        row = out[f"{size}_{bankers}"]
        per_leg = combinations(size, bankers)
        row["lines"] = per_leg**len(legs)
        for key, value in line_costs(row["lines"], "triple_trio" if len(legs) == 3 else "double_trio").items():
            row[key] = value
        row["eligible"] += 1
        row["first"] += int(hits[0])
        row["two"] += int(all(hits[:2]))
        row["all"] += int(all(hits))
        row["full_covered_lines_total"] += int(all(hits))
        if len(legs) == 3:
            row["consolation_covered_lines_total"] += int(all(hits[:2])) * per_leg


def run(path, source, extra):
    frozen, rejected = freeze(path, pick_count=6)
    grouped = defaultdict(dict)
    for race in frozen:
        grouped[race["date"]][race["race"]] = race
    issues = Counter()
    result = defaultdict(lambda: defaultdict(Counter))
    for day, card in sorted(grouped.items()):
        accepted, events = read_meeting(day, card, source, extra, issues)
        issues["race_verified"] += len(accepted)
        triple = [n for n, e in events.items() if "TT" in e or "TT_CONSOLATION" in e]
        if len(triple) == 1:
            end = triple[0]
            try:
                legs = consecutive(accepted, end, 3)
                group = check_triple(legs, events[end])
                record_trios(result[group], legs)
                record_trios(result["all_verified_consolation"], legs)
                issues["triple_complete"] += 1
            except (KeyError, ValueError):
                issues["unverified_legs_or_payout"] += 1
        else:
            issues["no_unique_announcement"] += 1
        for n, pools in events.items():
            for key, field in pools.items():
                if key.endswith("孖T"):
                    try:
                        legs = consecutive(accepted, n, 2)
                        exp = [tuple(sorted(r["finish"])) for r in legs]
                        if len(field) != 1 or not _valid(field[0], exp):
                            raise ValueError("double")
                        record_trios(result["double_trio"], legs)
                    except (KeyError, ValueError):
                        issues["unverified_double"] += 1
                if key == "六環彩":
                    try:
                        legs = consecutive(accepted, n, 6)
                        pairs = [tuple(sorted(r["finish"][:2])) for r in legs]
                        winners = [(r["finish"][0],) for r in legs]
                        if (len(field) not in (1, 2) or not _valid(field[0], pairs)
                                or (len(field) == 2 and not _valid(field[1], winners))):
                            raise ValueError("six")
                        coverage = {size: six_up_covered_lines(legs, size) for size in (1, 2, 3)}
                        for size in (1, 2, 3):
                            block = result["six"][str(size)]
                            block["lines"] = size**6
                            for key, value in line_costs(block["lines"], "six_up").items():
                                block[key] = value
                            block["eligible"] += 1
                            top_two, winners = coverage[size]
                            block["all"] += int(top_two > 0)
                            block["top_two_covered_lines_total"] += top_two
                            block["winners"] += winners
                    except (KeyError, ValueError):
                        issues["unverified_six"] += 1
    if sum(issues[k] for k in ("triple_complete", "unverified_legs_or_payout", "no_unique_announcement")) != len(grouped):
        raise ValueError("inconsistent accounting")
    return {"dev_days_with_valid_races": len(grouped), "excluded": rejected, "coverage": issues,
            "historical_only": True, "pre_race_jackpot_amount_verified": False,
            "name_identity_verified": False, "promotion_allowed": False, "observed": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("extra", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.path, args.source, args.extra), sort_keys=True))
