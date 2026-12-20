#!/usr/bin/env python3
"""Dev-only HKJC retrospective dividend study; never used for selection."""

import argparse
import gzip
import hashlib
import itertools
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from bs4 import BeautifulSoup

from leader_gap import classify_gap, scoring
from fixed_q_diagnostic import band

SCRIPTS = Path(__file__).resolve().parents[2] / "hkjc_racing/hkjc_race_extractor/scripts"
sys.path.insert(0, str(SCRIPTS))
from hkjc_exotic_dividends import parse_html
from fast_extract_results import _page_identity, race_conditions

SHA = "2d67a33460f99a9ea4672b59df10e33bc57debf7e887a5483eb68c9952638cdc"


def freeze(path, *, pick_count=5):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA:
        raise ValueError("dev hash mismatch")
    frozen, rejected, seen = [], Counter(), set()
    for line in data.splitlines():
        r = json.loads(line)
        day, number = r["date"], int(r["race"])
        if not "2020-09-01" <= day <= "2024-07-31":
            raise ValueError("outside dev")
        key = (day, number)
        if key in seen:
            raise ValueError("ambiguous date/race")
        seen.add(key)
        horses, picks = r["horses"], r["picks"]
        ids = [h["n"] for h in horses]
        if (
            len(horses) != r["field"]
            or len(horses) < 5
            or len(set(ids)) != len(ids)
            or len(picks) != len(ids)
            or set(picks) != set(ids)
        ):
            rejected["field_or_identity"] += 1
            continue
        positions = [h["pos"] for h in horses]
        if (
            any(type(p) is not int or p < 1 for p in positions)
            or len(set(positions)) != len(positions)
            or any(p not in positions for p in (1, 2, 3))
        ):
            rejected["invalid_positions"] += 1
            continue
        try:
            raw = {h["n"]: float(h["raw"]) for h in horses}
            if any(not math.isfinite(x) for x in raw.values()) or raw[picks[0]] < raw[picks[1]]:
                raise ValueError("invalid scores")
            scores = [round(scoring.to_display_scale(raw[n]), 2) for n in picks[:2]]
            gap = classify_gap(*scores, "hkjc")
        except (KeyError, TypeError, ValueError):
            rejected["invalid_score"] += 1
            continue
        frozen.append(
            {
                "date": day,
                "race": number,
                "picks": picks[:pick_count],
                "venue": r["venue"],
                "gap": gap["category"],
                "band": band(gap["gap"]),
                "positions": dict(zip(ids, positions)),
                "finish": [ids[positions.index(x)] for x in (1, 2, 3)],
            }
        )
    return frozen, rejected


def _performance_rows(table, *, check_withdrawals=False, roster=None):
    """Verify all starters. A blank withdrawal number needs a second full identity source."""
    from urllib.parse import parse_qs, urlparse
    rows, entries, removed = {}, [], []
    if roster is not None and (not check_withdrawals or type(roster) is not dict or not roster
                               or any(type(n) is not int or n <= 0 for n in roster)):
        raise ValueError("invalid identity requirement")
    for tr in table.select("tr"):
        nodes = tr.find_all("td", recursive=False)
        cells = [c.get_text(" ", strip=True) for c in nodes]
        if not cells or cells[:2] == ["名次", "馬號"]:
            continue
        if len(cells) < 3:
            raise ValueError("invalid performance row")
        if cells[0].isdigit() and cells[1].isdigit():
            pos, no = map(int, cells[:2])
            if no in rows:
                raise ValueError("duplicate horse")
            rows[no] = pos
            entries.append((no, nodes[2]))
            continue
        if not check_withdrawals:
            raise ValueError("invalid performance row")
        daily = str(Path(__file__).resolve().parents[2] / "hkjc_racing/hkjc_daily_auto")
        if daily not in sys.path:
            sys.path.insert(0, daily)
        from hkjc_benter_stage2 import result_status
        status = cells[0].upper()
        if status not in {"WV", "WX", "WV-A", "WX-A"} or result_status(status) != "scratched":
            raise ValueError("withdrawal_unsupported_status")
        if re.fullmatch(r"[1-9][0-9]*", cells[1]):
            removed.append(int(cells[1]))
        elif cells[1] == "" and roster is not None:
            removed.append(None)
        else:
            raise ValueError("withdrawal_missing_number")
        entries.append((None, nodes[2]))
    if roster is not None and set(roster) != set(rows):
        raise ValueError("starter_roster_mismatch")
    if removed or roster is not None:
        numbers = [n for n in removed if n is not None]
        if len(set(numbers)) != len(numbers) or set(numbers) & set(rows):
            raise ValueError("withdrawal_number_collision")
        identifiers = set()
        for number, cell in entries:
            links = cell.find_all("a", href=True)
            if len(links) != 1:
                raise ValueError("withdrawal_identity_missing")
            parsed = urlparse(links[0]["href"])
            if (parsed.scheme not in ("", "https") or parsed.netloc not in ("", "racing.hkjc.com")
                    or parsed.path not in ("/zh-hk/local/information/horse", "/horse")
                    or parsed.fragment):
                raise ValueError("withdrawal_identity_invalid")
            ids = parse_qs(parsed.query, keep_blank_values=True).get("horseid", [])
            if len(ids) != 1 or not re.fullmatch(r"HK_[0-9]{4}_[A-Z][0-9]{3}", ids[0]):
                raise ValueError("withdrawal_identity_invalid")
            visible = cell.get_text(" ", strip=True)
            code = ids[0].rsplit("_", 1)[1]
            if not re.search(r"\(" + re.escape(code) + r"\)\s*$", visible):
                raise ValueError("withdrawal_identity_mismatch")
            if code in identifiers:
                raise ValueError("withdrawal_identity_collision")
            identifiers.add(code)
            if roster is not None and number is not None and roster[number] != ids[0]:
                raise ValueError("starter_identity_mismatch")
    return rows, removed


def html_result(html, race, *, withdrawal_audit=None, roster=None):
    match = re.search(r"""<div\b[^>]*class=["'][^"']*\bperformance\b[^"']*["'][^>]*>""", html)
    if not match:
        raise ValueError("missing performance container")
    end = html.find("</table>", match.end())
    if end < 0:
        raise ValueError("truncated performance table")
    soup = BeautifulSoup(html[match.start() : end + len("</table>")], "lxml")
    tables = soup.select(".performance table")
    if len(tables) != 1:
        raise ValueError("missing performance table")
    rows, withdrawal_rows = _performance_rows(
        tables[0], check_withdrawals=withdrawal_audit is not None, roster=roster)
    if rows != race["positions"]:
        raise ValueError("runner and finish mismatch")
    # Navigation links also contain dates and race numbers. Restrict the
    # check to HKJC's own meeting and race headers, including track identity.
    begin = re.search(r"""<div\b[^>]*class=["'][^"']*\braceMeeting_select\b[^"']*["'][^>]*>""", html)
    if not begin or begin.start() >= match.start():
        raise ValueError("missing meeting heading")
    heading = BeautifulSoup(html[begin.start():match.start()], "lxml")
    venue = race["venue"]
    if venue == "沙田AWT":
        card = heading.select_one(".race_tab")
        if not card or race_conditions(card.get_text(" ", strip=True))[1] != "全天候跑道":
            raise ValueError("track surface mismatch")
        venue = "沙田"
    if not _page_identity(heading, race["date"], race["race"], venue):
        raise ValueError("race/date/venue mismatch")
    pools = parse_html(html)
    if withdrawal_rows and withdrawal_audit is not None:
        withdrawal_audit["verified_withdrawal_races"] += 1
        if None in withdrawal_rows:
            withdrawal_audit["verified_blank_number_races"] += 1
    return pools


def payouts(pools, market, finish):
    entries = pools.get(market)
    if not isinstance(entries, list) or not entries:
        raise ValueError("missing pool")
    expected = {
        "WIN": {(finish[0],)},
        "QIN": {tuple(sorted(finish[:2]))},
        "QPL": {tuple(sorted(x)) for x in itertools.combinations(finish, 2)},
        "TCE": {tuple(finish)},
    }[market]
    found = {}
    for e in entries:
        parts = re.fullmatch(r"\s*(\d+)(?:\s*,\s*(\d+))?(?:\s*,\s*(\d+))?\s*", e["combination"])
        if not parts:
            raise ValueError("unsupported payout")
        numbers = tuple(int(x) for x in parts.groups() if x is not None)
        if market in ("QIN", "QPL"):
            numbers = tuple(sorted(numbers))
        price = e["dividend_hkd_per_10"]
        if (
            numbers in found
            or isinstance(price, bool)
            or not isinstance(price, (int, float))
            or not math.isfinite(price)
            or price <= 0
        ):
            raise ValueError("invalid payout")
        found[numbers] = price
    if set(found) != expected:
        raise ValueError("dividend result mismatch")
    return found


def bets(market, picks):
    if market == "WIN":
        return {"leader": [(picks[0],)]}
    if market in ("QIN", "QPL"):
        return {
            "box": [tuple(sorted(x)) for x in itertools.combinations(picks, 2)],
            "banker": [tuple(sorted((picks[0], x))) for x in picks[1:]],
        }
    return {
        "box": list(itertools.permutations(picks, 3)),
        "banker": [(picks[0], a, b) for a, b in itertools.permutations(picks[1:], 2)],
    }


def run(source, raw_dir, additional_raw_dir=None):
    frozen, rejected = freeze(source)
    records, coverage = defaultdict(list), defaultdict(Counter)
    unmatched = Counter()
    for race in frozen:
        path = raw_dir / f"{race['date']}_{race['race']}.html.gz"
        if not path.is_file() and additional_raw_dir is not None:
            path = additional_raw_dir / path.name
        if not path.is_file():
            for market in ("WIN", "QIN", "QPL", "TCE"):
                coverage[market]["missing_html"] += 1
            continue
        try:
            with gzip.open(path, "rt", encoding="utf8") as handle:
                pools = html_result(handle.read(), race)
        except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
            unmatched[str(exc)[:72]] += 1
            for market in ("WIN", "QIN", "QPL", "TCE"):
                coverage[market]["invalid_or_unmatched_html"] += 1
            continue
        for market in ("WIN", "QIN", "QPL", "TCE"):
            try:
                pay = payouts(pools, market, race["finish"])
            except (ValueError, KeyError, TypeError):
                coverage[market]["missing_or_invalid_pool"] += 1
                continue
            coverage[market]["settled"] += 1
            for arm, tickets in bets(market, race["picks"]).items():
                hits = sum(ticket in pay for ticket in tickets)
                ret = sum(pay.get(ticket, 0) / 10 for ticket in tickets) / len(tickets)
                group = race["gap"] if market == "WIN" else arm
                row = (race["date"], len(tickets), hits, ret)
                records[f"{market}/{group}"].append(row)
                if market in ("WIN", "QIN"):
                    strategy = arm if market == "QIN" else "first"
                    records[f"band/{race['band']}/{market}/{strategy}"].append(row)
    rng = np.random.default_rng(20261219)
    summary = {}
    for key, rows in sorted(records.items()):
        byday = defaultdict(lambda: [0, 0.0])
        for day, _, _, ret in rows:
            byday[day][0] += 1
            byday[day][1] += ret
        daily = np.array(list(byday.values()), dtype=float)
        samples = daily[rng.integers(0, len(daily), (2000, len(daily)))].sum(axis=1)
        total = sum(row[3] for row in rows)
        summary[key] = {
            "races": len(rows),
            "days": len(daily),
            "tickets": sum(row[1] for row in rows),
            "hits": sum(row[2] for row in rows),
            "stake_u": len(rows),
            "return_u": total,
            "roi": total / len(rows) - 1,
            "roi_ci": np.quantile(samples[:, 1] / samples[:, 0] - 1, [0.025, 0.975]).tolist(),
        }
    return {"frozen": len(frozen), "rejected": dict(rejected), "coverage": dict(coverage), "unmatched": dict(unmatched), "summary": summary}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--raw-dir", required=True, type=Path)
    parser.add_argument("--additional-raw-dir", type=Path, help="supplement missing files only")
    args = parser.parse_args()
    print(json.dumps(run(args.source, args.raw_dir, args.additional_raw_dir), indent=2))


if __name__ == "__main__":
    main()
