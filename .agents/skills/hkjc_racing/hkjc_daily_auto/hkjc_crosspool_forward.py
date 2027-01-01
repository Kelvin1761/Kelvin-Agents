"""Read-only cross-pool paper experiment, EXP-20270101-06.

Eligibility is independent of scoring. Only the two registered whole-day looks
may call the outcome calculations; the exploratory dates are permanently barred.
"""
from __future__ import annotations

import math
import re
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from itertools import combinations, groupby
from pathlib import Path

import numpy as np

from hkjc_benter_stage2 import official_result_file, timestamp, validate_history
from hkjc_exotic_shadow import _add_dividends, _dividends, _official_dividend_table, capture_upper_bound, matching_field
from hkjc_result_position import (
    is_confirmed_race, is_dead_heat, is_numbered_withdrawal, is_unsealed_withdrawal, result_position,
)

HERE = Path(__file__).resolve().parent
for directory in (HERE.parents[1], HERE.parent / "hkjc_race_extractor/scripts",
                  HERE.parent / "hkjc_wong_choi_auto/scripts"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import hkjc_odds_capture as source
from hkjc_exotic_dividends import read_retained_html
from extract_trackwork import parse_racecard_horse_list
from hkjc_racing_engine.career import classify_finish_status
from hkjc_racing_engine.live_priors import hk_today
from shared_wong_choi.immutable_snapshot import bounded_regular_read
from shared_wong_choi.learning_racing_time import parse_hkjc_card

EXPONENTS = (1., 1.05, 1.10, 1.15)
LOOKS = {150: .005, 1200: .02}
POOLS = ("QIN", "QPL")


class Excluded(ValueError):
    """One race lacks qualifying evidence. File and schema errors propagate."""


def _history(folder, filename):
    day, venue = folder.name.split("_")
    code = {"ShaTin": "ST", "HappyValley": "HV"}[venue]
    try:
        _, data = source.read_observation(folder / filename)
    except FileNotFoundError:
        return {}
    identity = source.exotic_identity(day, venue, code)
    if filename == source.ODDS_HISTORY:
        validate_history(data, day, venue)
        identity["source"] = source.SOURCE
    source.check_exotic_history(data, identity)
    races = defaultdict(list)
    for snap in data["snapshots"]:
        raw = snap["captured_at"]
        at = timestamp(raw)
        latest = capture_upper_bound(raw, at)
        for number, market in snap["races"].items():
            if not re.fullmatch(r"[1-9]\d*", number) or not isinstance(market, dict):
                raise ValueError(f"invalid race in {folder.name}/{filename}")
            races[number].append((at, latest, market))
    return races


def _candidates(samples, post, kind):
    if not samples:
        raise Excluded(f"missing_{kind}_history")
    cutoff = post - timedelta(minutes=10)
    candidates = []
    reasons = set()
    for at, latest, race in samples:
        if not cutoff <= at < post:
            reasons.add("stale_snapshot" if at < cutoff else "at_or_after_post")
            continue
        if kind == "win":
            states = [race.get("win_status")]
            clocks = [race.get("win_updated")]
        else:
            states = [race.get(k, {}).get("status") for k in POOLS]
            clocks = [race.get(k, {}).get("oddsLastUpdateTime") for k in POOLS]
        if any(status != source.SELLING for status in states):
            reasons.add("not_selling")
            continue
        if not all(clocks):
            reasons.add("missing_update")
            continue
        updates = [timestamp(v) for v in clocks]
        if max(updates) >= post or max(updates) > latest:
            reasons.add("future_update")
        else:
            candidates.append((at, updates, race))
    if not candidates:
        for reason in ("future_update", "missing_update", "not_selling",
                       "stale_snapshot", "at_or_after_post"):
            if reason in reasons:
                raise Excluded(reason)
    return candidates


def _snapshot(win, exotic, post):
    ordinary = _candidates(win, post, "win")
    pools = _candidates(exotic, post, "exotic")
    # Latest time at which both captures were available, then the fresher other leg.
    # Never consult the result or presence of the winning price to choose a snapshot.
    best = selected = None
    ambiguous = False
    for at, clocks, ex in pools:
        for observed, win_clock, market in ordinary:
            stamps = clocks + win_clock
            if (max(stamps) - min(stamps)).total_seconds() > 45:
                continue
            key = (max(at, observed), min(at, observed))
            if best is None or key > best:
                best, selected, ambiguous = key, (market, ex), False
            elif key == best and selected != (market, ex):
                ambiguous = True
    if selected is None:
        raise Excluded("update_gap")
    if ambiguous:
        raise Excluded("ambiguous_snapshot")
    return selected


def _priced(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 1


def _race(folder, number, cards, win_samples, ex_samples, result, dividends):
    day, venue = folder.name.split("_")
    if result is None:
        raise Excluded("missing_result")
    if len(cards) != 1:
        raise Excluded("missing_post_time" if not cards else "ambiguous_post_time")
    raw = bounded_regular_read(cards[0])
    try:
        post = parse_hkjc_card(raw, folder.name, int(number))
    except UnicodeError:
        raise
    except ValueError as exc:
        raise Excluded("missing_post_time") from exc
    market, exotic = _snapshot(win_samples, ex_samples, post)
    if any(not re.fullmatch(r"[1-9]\d*", n) for n in market["runners"]):
        raise Excluded("field_mismatch")
    win = {int(n): row["win"] for n, row in market["runners"].items() if _priced(row.get("win"))}
    if set(map(str, win)) & set(market.get("scratched", [])):
        raise Excluded("field_mismatch")

    if not is_confirmed_race(result, day, venue, number):
        raise Excluded("unconfirmed_result")
    horses = parse_racecard_horse_list(folder, int(number))
    if bounded_regular_read(cards[0]) != raw:
        raise ValueError("racecard changed during read")
    if len({h["horse_no"] for h in horses}) != len(horses):
        raise Excluded("field_mismatch")
    names = {str(h["horse_no"]): h["horse_name"] for h in horses if h["horse_no"] in win}
    starters, podium = [], defaultdict(list)
    for row in result["results"]:
        pos = result_position(row.get("pos"))
        status = classify_finish_status(pos, row.get("pos"))
        if (status == "withdrawn" or is_numbered_withdrawal(row)
                or is_unsealed_withdrawal(row, names.values())):
            continue
        if status not in ("finished", "started_no_finish"):
            raise Excluded("unknown_finish")
        starters.append((row["horse_no"], row))
        if pos in (1, 2) and is_dead_heat(row["pos"]):
            raise Excluded("top_two_dead_heat")
        if pos in (1, 2, 3):
            podium[pos].append(int(row["horse_no"]))
    if not matching_field({"horse_numbers": list(win), "horse_names": names}, starters):
        raise Excluded("field_mismatch")
    if len(win) < 7:
        raise Excluded("small_field")
    if not all(podium[p] for p in (1, 2, 3)):
        raise Excluded("incomplete_podium")
    prices = {}
    for pool in POOLS:
        book = {}
        for combo, price in exotic[pool]["odds"].items():
            if _priced(price):
                pair = tuple(sorted(map(int, combo.split(","))))
                if len(pair) != 2 or pair[0] == pair[1] or pair in book:
                    raise Excluded("invalid_pair")
                book[pair] = price
        if {n for pair in book for n in pair} != set(win):
            raise Excluded("field_mismatch")
        prices[pool] = book
    winner = tuple(sorted((podium[1][0], podium[2][0])))
    if winner not in prices["QIN"]:
        raise Excluded("winning_pair_unpriced")
    place_pairs = {winner} | {tuple(sorted((n, third))) for n in winner for third in podium[3]}
    pools = (("QIN", "Q", {winner}), ("QPL", "QP", place_pairs))
    # Third-place ties, for example, may have only WIN in the structured result.
    # Re-read the official original only when the required combination is missing.
    if result.get("result_page_sha256") and any((int(number), label, pair) not in dividends
                                                for _, label, expected in pools for pair in expected):
        try:
            html = read_retained_html(folder, result["result_page_sha256"])
        except FileNotFoundError:
            pass
        else:
            _add_dividends(dividends, number, _official_dividend_table(html, day, venue, number), strict=True)
    payouts = {}
    for pool, label, expected in pools:
        payouts[pool] = {pair: value for (race, kind, pair), value in dividends.items()
                         if race == int(number) and kind == label}
        if payouts[pool].keys() - expected:
            raise Excluded("dividend_mismatch")
        if payouts[pool].keys() != expected:
            raise Excluded("missing_dividend")
    return win, prices, winner, payouts


def _meeting(folder):
    day, venue = folder.name.split("_")
    win = _history(folder, source.ODDS_HISTORY)
    exotic = _history(folder, source.EXOTIC_HISTORY)
    results, payouts = {}, {}
    paths = list(folder.iterdir())
    if any(p.name.endswith("全日賽果.json") for p in paths):
        path = official_result_file(folder.parent, day, venue)
        _, results = source.read_observation(path)
        if not isinstance(results, dict) or not results or any(
                not re.fullmatch(r"[1-9]\d*", n) or not isinstance(r, dict) or not isinstance(r.get("results"), list)
                for n, r in results.items()):
            raise ValueError(f"invalid official result file: {path.name}")
        payouts = _dividends(folder, day, path, strict=True, records=results)
    cards = defaultdict(list)
    for p in paths:
        match = re.search(r" Race ([1-9]\d*) 排位表\.md$", p.name)
        if match:
            cards[match[1]].append(p)
    rows, rejected = [], {}
    for n in sorted(set(cards) | win.keys() | exotic.keys() | results.keys(), key=int):
        try:
            rows.append(_race(folder, n, cards[n], win.get(n), exotic.get(n), results.get(n), payouts))
        except Excluded as exc:
            rejected[f"{folder.name}/R{n}"] = str(exc)
    return rows, rejected


def _days(root, since, until):
    date.fromisoformat(since)
    # iterdir raises if the data root is unavailable.
    folders = sorted(p for p in Path(root).iterdir() if since <= p.name[:10] <= until
                     and re.fullmatch(r"\d{4}-\d{2}-\d{2}_(ShaTin|HappyValley)", p.name))
    for day, meetings in groupby(folders, key=lambda p: p.name[:10]):
        rows, rejected = [], {}
        for meeting in meetings:
            included, skipped = _meeting(meeting)
            rows.extend(included)
            rejected.update(skipped)
        yield day, rows, rejected


def eligibility(root, since, until):
    """Blind smoke check: count eligible races and one exclusion reason per race."""
    count, rejected = 0, Counter()
    for _, rows, reasons in _days(root, since, until):
        count += len(rows)
        rejected.update(reasons.values())
    return {"count": count, "rejected": dict(rejected)}


def _probabilities(win):
    from exotic_probability import joint
    field = sorted(win)
    if len(set(win.values())) == 1:
        # Equal runners give equal ordered triples. Keep exact symmetry at the EV cutoff.
        pairs = list(combinations(field, 2))
        return dict.fromkeys(pairs, 1 / len(pairs)), dict.fromkeys(pairs, 3 / len(pairs))
    p = np.array([win[n] for n in field], dtype=float) ** -1.085
    order, mass = joint(p / p.sum(), .81, .65)
    qin, qpl = defaultdict(float), defaultdict(float)
    for (i, j, k), value in zip(order, mass):
        first, second, third = field[i], field[j], field[k]
        qin[tuple(sorted((first, second)))] += value
        for pair in combinations(sorted((first, second, third)), 2):
            qpl[pair] += value
    return qin, qpl


def _score(race):
    win, prices, winner, payouts = race
    qin, qpl = _probabilities(win)
    keys = list(prices["QIN"])
    odds = np.array([prices["QIN"][k] for k in keys], dtype=float)
    predicted = np.array([qin[k] for k in keys])
    hit = keys.index(winner)
    deltas = []
    for exponent in EXPONENTS:
        q = odds ** -exponent
        # m_hit/q_hit = sum(q) / sum(q_i * sqrt((p_i/q_i)/(p_hit/q_hit))).
        # Identical distributions therefore give exactly zero even on a partial book.
        relative = np.sqrt((predicted / predicted[hit]) * (q[hit] / q))
        deltas.append(math.log(math.fsum(q) / math.fsum(q * relative)))
    bets = {}
    for pool, probabilities, threshold in (("QIN", qin, .02), ("QPL", qpl, .05)):
        bets[pool] = [(pair in payouts[pool], payouts[pool].get(pair, 0.) / 10, float(probabilities[pair] * price - 1))
                      for pair, price in prices[pool].items()
                      if probabilities[pair] >= threshold and price > 1.2 / probabilities[pair]]
    return deltas, bets


def _paper(by_day):
    # Sample whole eligible days, including no-bet days. A zero-stake draw has no ROI.
    counts = np.array([len(bets) for bets in by_day])
    profits = np.array([sum(b[1] - 1 for b in bets) for bets in by_day])
    count = int(counts.sum())
    ci = None
    if count and len(counts) >= 2:
        idx = np.random.default_rng(0).integers(len(counts), size=(2000, len(counts)))
        stakes = counts[idx].sum(axis=1)
        valid = stakes > 0
        ci = np.percentile(profits[idx].sum(axis=1)[valid] / stakes[valid], [2.5, 97.5]).tolist()
    return {"bets": count, "hits": sum(b[0] for bets in by_day for b in bets),
            "profit_u": float(profits.sum()), "roi": float(profits.sum() / count) if count else None, "ci95": ci,
            "mean_ev": sum(b[2] for bets in by_day for b in bets) / count if count else None}


def _judge(days, minimum):
    from scipy.stats import t
    sums = []
    bets = {pool: [] for pool in POOLS}
    for races in days.values():
        values, tickets = zip(*(_score(row) for row in races))
        sums.append(np.sum(values, axis=0))
        for pool in POOLS:
            bets[pool].append([b for race in tickets for b in race[pool]])
    n = len(sums)
    if n < 2:
        raise ValueError("need two race days for t bound")
    lower = np.mean(sums, axis=0) - t.isf(LOOKS[minimum], n - 1) * np.std(sums, axis=0, ddof=1) / math.sqrt(n)
    if not np.isfinite(lower).all():
        raise ValueError("non-finite t bound")
    passed = bool(np.all(lower > 0))
    count = sum(map(len, days.values()))
    verdict = "獨贏池有額外資訊" if passed else ("未過，續收" if minimum == 150 else "未證實，停收")
    line = (f"{minimum} 場判決，截至 {max(days)} 共 {count} 場／{n} 賽日，"
            f"單尾 α {LOOKS[minimum]} 下界（e {'／'.join(f'{e:.2f}' for e in EXPONENTS)}）"
            f"{'／'.join(f'{x:+.5g}' for x in lower)} → {verdict}")
    paper = {pool: _paper(bets[pool]) for pool in POOLS}
    for pool, item in paper.items():
        line += f"；{pool} 紙上 {item['bets']} 注、中 {item['hits']}"
        if item["roi"] is not None:
            low, high = item["ci95"]
            line += f"，盈虧 {item['profit_u']:+.2f}u，ROI {item['roi']:+.1%}，按日 95% CI [{low:+.1%}, {high:+.1%}]，快照期望 {item['mean_ev']:+.1%}"
    return {"count": count, "days": n, "until": max(days), "alpha": LOOKS[minimum], "lower": lower.tolist(),
            "passed": passed, "verdict": verdict, "paper": paper, "line": line}


def evaluate(root, since, *, frozen=(), first_new_look=False):
    """Rebuild progress; judge each unfrozen look only at its first crossing day."""
    if not since or date.fromisoformat(since).isoformat() != since or since <= "2027-01-01":
        raise ValueError("cross-pool forward requires activation after 2027-01-01")
    count, days, excluded, decisions = 0, {}, {}, {}
    today = hk_today().isoformat()
    waiting = False
    settling = (hk_today() - timedelta(days=2)).isoformat()
    for day, rows, reasons in _days(root, since, today):
        excluded.update(reasons)
        waiting = waiting or (day >= settling and bool(
            {"missing_result", "unconfirmed_result", "missing_dividend"}.intersection(reasons.values())))
        if not rows:
            continue
        days[day] = rows
        count += len(rows)
        if waiting:
            continue  # Late results or dividends can still add races to an earlier day; never freeze around them.
        for minimum in LOOKS:
            key = str(minimum)
            if count >= minimum and key not in frozen and key not in decisions:
                decisions[key] = _judge(days, minimum)
                if first_new_look:
                    break
        if count >= 1200 or (first_new_look and decisions):
            break
    return {"count": count, "rejected": dict(Counter(excluded.values())), "excluded_races": excluded, "decisions": decisions}
