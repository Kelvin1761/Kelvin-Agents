"""EXP-20261228-04. Offline CPU only. Real inputs and output distributions stay on the Mac."""

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from contextlib import contextmanager, ExitStack
import hashlib
import itertools
import os
import tempfile
import json
import math
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np

import forecast
import prepare
from sgm_model import STATS, TOP, joint
from train import sha

sys.path.insert(0, str(prepare.HERE.parent / "nba_mix_20261226"))
import mix_data as D
import mix_sgm as S
from mix_blend import loss, logit, sigmoid
from nba_engine import model
from nba_engine.banker import STRICT, FALLBACK, pool, allowed
from nba_engine.legs import MARKET, build_legs, _apply_official
from nba_daily_auto.nba_market_ledger import SIDECAR_SUFFIX, _aware
from nba_engine.books import bettable
from nba_engine.slips.policies import policy
from nba_engine.slips.selection import c_selection, return_selection
from nba_daily_auto.nba_ou_sgm_ladbrokes import _sealed
from wongchoi_paths import prediction_snapshot_dir

ARMS = ("band", "risk", "joint", "selection")
CONFIRM = ("2026-12-08", "2026-12-31")
FREEZE = datetime(2026, 11, 30, 21, tzinfo=D.SYDNEY).timestamp()
MARKET_FIELDS = (
    "date",
    "game",
    "player",
    "player_id",
    "stat",
    "line",
    "team",
    "price",
    "p_s4",
    "p_ms4",
    "decision_at",
    "inputs_asof",
    "tip_at",
    "settled_at",
    "outcome",
    "why",
)
GRID = np.linspace(0, 1, 11)


def before_quote(rows, decision, tip):
    if not math.isfinite(decision) or not decision < tip or any(r[1] != tip for r in rows):
        raise ValueError("inconsistent quote/tip")
    eligible = [r for r in rows if decision - 5400 <= r[0] < decision]
    if not eligible:
        return None
    latest = max(r[0] for r in eligible)
    found = [(s, p if s == "ok" else None) for t, _, s, p in eligible if t == latest]
    if len(set(found)) != 1:
        raise ValueError("conflicting simultaneous quote")
    status, p = found[0]
    if status == "ok" and (p is None or not math.isfinite(p) or p <= 1):
        raise ValueError("invalid quote")
    return p if status == "ok" and bettable(p) else None


def registered_days(window):
    bounds = {"dev": ("2026-10-21", "2026-11-30"), "confirm": CONFIRM}
    first, last = map(date.fromisoformat, bounds[window])
    days = ((first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1))
    return [day for day in days if day not in D.HOLDOUT]


def in_decision_window(day, at):
    local = at.astimezone(D.SYDNEY)
    return local.hour == 21 and local.date() + timedelta(days=1) == date.fromisoformat(day)


def guard_window(window):
    if window not in ("confirm", "dev"):
        raise ValueError("unregistered window")
    if window == "confirm" and not forecast.CONFIRM_OPEN.get():
        raise D.DecemberLocked("joint opening required")


def restore_dev_m3(rows, archive):
    """Join only pregame probabilities. Published IDs, prices and verified outcomes stay authoritative."""
    def key(r):
        return (r["date"], r["game"], D.stamp(r["decision_at"], "decision"),
                r["team"], r["player"], r["stat"], float(r["line"]))

    issued = {key(r): r for r in rows}
    seen = set()
    for src in archive:
        if not src["p_ms4"]:
            continue
        k = key(src)
        row = issued.get(k)
        if k in seen or row is None:
            raise ValueError("duplicate or unpublished M3 recovery")
        seen.add(k)
        if (float(row["price"]) != float(src["price"])
                or D.stamp(row["inputs_asof"], "single capture") != D.stamp(src["inputs_asof"], "archive capture")
                or (src["player_id"] and src["player_id"] != row["player_id"])
                or any(row[f] and float(row[f]) != float(src[f]) for f in ("p_s4", "p_ms4"))):
            raise ValueError("M3 recovery contradicts published market")
        if row["player_id"] and row["why"] == "no_archived_m3_or_id":
            row.update(p_s4=src["p_s4"], p_ms4=src["p_ms4"], why="")


def markets(path, window, calendar=None, dev_m3=None):
    guard_window(window)
    rows = D.read_csv(path, MARKET_FIELDS, window)
    if dev_m3 is not None:
        if window != "dev":
            raise ValueError("M3 archive is development only")
        fields = ("date", "game", "decision_at", "tip_at", "inputs_asof", "player", "player_id",
                  "team", "stat", "line", "price", "p_s4", "p_ms4")
        restore_dev_m3(rows, D.read_csv(dev_m3, fields, "dev"))
    games = defaultdict(list)
    seen, audit = set(), Counter()
    for r in rows:
        day = r["date"]
        if window == "confirm" and not CONFIRM[0] <= day <= CONFIRM[1]:
            raise ValueError("outside joint registration")
        at = D.stamp(r["decision_at"], "decision")
        if calendar is not None and (day, r["game"]) in calendar and at > calendar[day, r["game"]]:
            audit["later_snapshot"] += 1
            continue
        k = (day, r["game"], r["player"], r["stat"], float(r["line"]))
        if k in seen:
            raise ValueError("duplicate milestone")
        seen.add(k)
        # Preserve the game and all leg rows, even when every line falls back or is unscorable.
        game = games[day, r["game"], r["decision_at"], r["tip_at"]]
        at, tip = (D.stamp(r[c], c) for c in ("decision_at", "tip_at"))
        if not in_decision_window(day, at) or at >= tip:
            raise ValueError("not production decision")
        if not r["p_ms4"]:
            audit["no_current/" + (r["why"] or "missing")] += 1
            game.append({**r, "unavailable": True})
            continue
        if r["why"]:
            raise ValueError("scored leg with exclusion reason")
        p, old, price = (float(r[c]) for c in ("p_s4", "p_ms4", "price"))
        t = D.stamp(r["inputs_asof"], "inputs_asof")
        if not t < at:
            raise ValueError("single quote not strictly before decision")
        if not (
            r["player_id"].isdigit()
            and r["stat"] in STATS
            and k[-1].is_integer()
            and k[-1] >= 1
            and 0 < p < 1
            and 0 < old < 1
            and math.isfinite(price)
            and price > 1
            and abs(old - model.ms2_prob(r["stat"], price, p)) <= 0.001
        ):
            raise ValueError("invalid legacy line or p_ms4")
        state = r["outcome"]
        if state not in ("hit", "miss", "void", "", "bad", "pending"):
            raise ValueError("unknown result")
        settled = D.stamp(r["settled_at"], "settled_at").timestamp() if r["settled_at"] else None
        if state in ("hit", "miss", "void") and (settled is None or settled <= tip.timestamp()):
            raise ValueError("impossible settlement time")
        game.append(
            dict(
                r,
                line=int(k[-1]),
                price=price,
                old=old,
                settled=settled,
                state=state if state in ("hit", "miss", "void") else "pending",
            )
        )
    if len({k[:2] for k in games}) != len(games):
        raise ValueError("ambiguous decision or tip")
    return games, audit


def confirmation_ready(now):
    if now < datetime(2027, 1, 3, tzinfo=D.SYDNEY):
        raise D.DecemberLocked("registered calendar plus 48 hours has not elapsed")


def check_offered(rows, sidecar):
    """Require the complete published milestone sheet, including explicit unscorable entries."""
    issued = {
        (l["player"], l["team"], l["market"], float(l["line"]), float(l["price"])): l
        for l in sidecar["legs"]
        if l.get("side", "over") == "over"
    }
    if len(issued) != len(sidecar["legs"]):
        raise ValueError("ambiguous published milestone sheet")
    for r in rows:
        k = (r["player"], r["team"], MARKET[r["stat"]], float(r["line"]), float(r["price"]))
        l = issued.pop(k, None)
        if l is None:
            raise ValueError("published milestone sheet mismatch")
        if l.get("player_id") and str(l["player_id"]) != str(r.get("player_id")):
            raise ValueError("published player identity mismatch")
        for field in ("p_s4", "p_ms4"):
            if l.get(field) is not None and (
                r.get(field) in ("", None) or abs(float(r[field]) - l[field]) > 0.001
            ):
                raise ValueError("archived M3 score mismatch")
    if issued:
        raise ValueError("missing published milestones")


def game_input(identity, rows, sheet):
    day, tag, at, tip = identity
    path, manifest, _ = sheet
    entries = {e["name"]: e for e in manifest["files"]}
    if len(entries) != len(manifest["files"]) or tag not in manifest["game_tags"]:
        raise ValueError("ambiguous production snapshot")
    book = _sealed(path, entries, f"Sportsbet_Odds_{tag}.json")
    pkg = _sealed(path, entries, f"nba_game_data_{tag}.json")
    if (
        D.stamp(book["event_start_time"], "tip") != D.stamp(tip, "tip")
        or tag != book["away_team"] + "_" + book["home_team"]
    ):
        raise ValueError("snapshot game mismatch")
    sidecar = _sealed(path, entries, f"Game_{tag}_Full_Analysis.md{SIDECAR_SUFFIX}")
    check_offered(rows, sidecar)
    source_at = _aware(sidecar.get("odds_extraction_time"), naive_tz=D.SYDNEY)
    rows = [r for r in rows if not r.get("unavailable")]
    if rows and (
        source_at is None or any(D.stamp(r["inputs_asof"], "single capture") != source_at for r in rows)
    ):
        raise ValueError("single price capture disagrees with published sheet")
    us = forecast.history_cutoff_day(tip)
    cutoff = (us - timedelta(days=1)).strftime("%m/%d/%Y")
    meta = pkg["meta"]
    if (
        D.stamp(at, "decision") >= D.stamp(meta["date"], "official tip")
        or meta["history_date_to"] != cutoff
        or meta["roster_season"] != "2026-27"
        or forecast.history_cutoff_day(meta["date"]) != us
    ):
        raise ValueError("snapshot feature cutoff")
    phase = meta["season_phase"]
    if phase not in ("EARLY_REGULAR", "REGULAR_SEASON"):
        raise ValueError("outside registered regular season")
    legs, _ = build_legs(book, pkg)
    idx = {(l.team, l.player, l.stat, int(l.line)): l for l in legs}
    if len(idx) != len(legs):
        raise ValueError("duplicate production leg")
    for r in rows:
        l = idx[r["team"], r["player"], r["stat"], r["line"]]
        if str(l.player_id) != r["player_id"] or l.price != r["price"]:
            raise ValueError("market identity or quote mismatch")
        r["leg"] = l
    qualified = [r["leg"] for r in rows]
    required = {str(l.player_id): l.team for l in legs}
    eligible = {id(l) for rule in (STRICT, FALLBACK) for l in pool(qualified, rule, phase)}
    return dict(
        day=day,
        game=tag,
        decision_at=at,
        tip_at=tip,
        kind=2,
        phase=phase,
        package=pkg,
        rows=[r for r in rows if id(r["leg"]) in eligible],
        required=required,
        all_legs=legs,
        all_count=len(rows),
    )


def overlay(game, dist, teams, confirm):
    forecast.validate_dist(dist)
    if (dist["day"], dist["game"], dist["decision_at"]) != (game["day"], game["game"], game["decision_at"]):
        raise ValueError("forecast identity")
    rows = game["rows"]
    missing = any(pid in dist["missing"] or pid not in dist["players"] for pid in game.get("required", {}))
    missing = missing or any(
        r["player_id"] in dist["missing"]
        or r["player_id"] not in dist["players"]
        or r["line"] > TOP[r["stat"]]
        for r in rows
    )
    for r in rows:
        player = dist["players"].get(r["player_id"])
        if player and player["team"] != teams[r["team"]]:
            raise ValueError("forecast team mismatch")
        r["fallback"] = missing
        r["model"] = {
            a: r["old"] if missing else player["stats"][r["stat"]][a][r["line"]]
            for a in ("base", "band", "risk")
        }
        r["minutes"] = r["leg"].minutes_l10 if missing else player["minutes"]
        r["games"], r["mins"] = ([], []) if missing else (player["games"], player["mins"])
    if confirm:
        i493_overlay(game, teams)


def i493_overlay(game, teams):
    # Reproduce -03's market x new-base banker, using its own frozen model/formula and full-game fallback.
    F = forecast.F
    pkg = game["package"]
    day = forecast.history_cutoff_day(game["tip_at"])
    away, home = game["game"].split("_")
    sides = {
        "away": {"id": teams[away], "abbreviation": away},
        "home": {"id": teams[home], "abbreviation": home},
        "season": {"type": 2},
    }
    market_players = defaultdict(list)
    for pid, team in game["required"].items():
        market_players[team].append({"player_id": pid})
    with forecast.history_window(day):
        context = F.game_context(
            "2026-27", pkg["meta"]["history_date_to"], day, sides, market_players, offline=True
        )
    # build_legs may have populated these from the snapshot. Use only this reconstruction.
    for leg in game["all_legs"]:
        leg.p_new_base = None
    _apply_official(game["all_legs"], {"new_base": context})
    for row in game["rows"]:
        q = row["leg"].p_new_base
        row["i493"] = row["old"] if q is None else model.ms2_prob(row["stat"], row["price"], q)
    return any(leg.p_new_base is not None for leg in game["all_legs"])


def blend(r, arm, w):
    if r["fallback"]:
        return r["old"]
    k = arm if arm in ("band", "risk") else "base"
    return float(sigmoid(w * logit(r["model"][k]) + (1 - w) * logit(1 / r["price"])))


def fit(rows, arm, before):
    target = (datetime.fromtimestamp(before, D.SYDNEY).date() + timedelta(days=1)).isoformat()
    pool = [
        r
        for r in rows
        if r["date"] < target
        and r["state"] in ("hit", "miss")
        and r["settled"] < before
        and not r["fallback"]
    ]
    if len({r["date"] for r in pool}) < 5:
        return None
    k = arm if arm in ("band", "risk") else "base"
    a = logit(np.array([r["model"][k] for r in pool]))
    b = logit(1 / np.array([r["price"] for r in pool]))
    y = np.array([r["state"] == "hit" for r in pool])
    return float(min(GRID, key=lambda w: loss(sigmoid(w * a + (1 - w) * b), y).mean()))


def slips(game, arm, weight, factors):
    rows = game["rows"]
    views = [
        SimpleNamespace(
            **{
                **vars(r["leg"]),
                "p_final": blend(r, arm, weight)
                if arm in ARMS
                else 1 / r["price"]
                if arm == "market"
                else r["i493"]
                if arm == "i493"
                else r["old"],
            },
            row=r,
        )
        for r in rows
    ]
    if arm == "i493" or arm == "banker_old":
        return c_selection(views, game["phase"], policy("banker_c_sb"))[0]
    # Match the candidate to the actual p_ms4 triple on this sheet.
    baseline = (
        {(l.player, MARKET[l.stat], l.line): l.row["old"] for l in views} if arm == "selection" else None
    )
    ref = return_selection(views, 3, game["phase"], baseline, policy("return_sb3"), pool, allowed)
    if arm != "selection" or not ref or any(r["fallback"] for r in rows):
        return ref
    # Same feasible pool as the first compatible triple. Match difficulty in full-range model units.
    for rule in (STRICT, FALLBACK):
        candidates = pool(views, rule, game["phase"])
        if all(l in candidates for l in ref):
            break
    diff = sorted(l.row["model"]["base"] for l in ref)

    def matches(c):
        p = sorted(l.row["model"]["base"] for l in c)
        return (
            allowed(c)
            and 0 <= math.prod(diff) - math.prod(p) <= 0.005
            and max(abs(x - y) for x, y in zip(p, diff)) <= 0.01
        )

    return list(
        max(
            (c for c in itertools.combinations(candidates, 3) if matches(c)),
            key=lambda c: prediction(c, arm, factors)[0],
        )
    )


def prediction(combo, arm, factors):
    from nba_engine.slips.joint import outcomes

    if arm not in ("selection", "joint") or any(l.row["fallback"] for l in combo):
        return outcomes([l.p_final for l in combo])
    c = [
        SimpleNamespace(
            team=l.team, p=l.p_final, minutes=l.row["minutes"], games=l.row["games"], mins=l.row["mins"]
        )
        for l in combo
    ]
    return joint(c, factors)


def ticket(game, combo, arm, factors, book):
    if not combo:
        return None
    name = S.ticket_id((l.player, l.stat, l.line) for l in combo)
    at, tip = [D.stamp(game[k], k).timestamp() for k in ("decision_at", "tip_at")]
    price = before_quote(book.get((game["day"], game["game"], name), []), at, tip)
    states = [l.row["state"] for l in combo]
    state = (
        "void"
        if "void" in states
        else "pending"
        if "pending" in states
        else "win"
        if states.count("miss") == 0
        else "one_miss"
        if states.count("miss") == 1
        else "loss"
    )
    win, one, _ = prediction(combo, arm, factors)
    return dict(
        id=name,
        state=state,
        price=price,
        p=win,
        one=one,
        ratio=None if price is None else price / math.prod(l.price for l in combo),
        money=None if price is None or state == "pending" else S._money(state, price),
    )


def evaluation(games, arms, factors, book, frozen=None):
    prior, fits, legrows, observations = [], {}, defaultdict(list), []
    audits = Counter()
    selectors = ["current", "market", *arms] if arms else []
    if frozen is not None:
        selectors += ["i493", "banker_old"]
    for day, items in itertools.groupby(sorted(games, key=lambda g: g["day"]), lambda g: g["day"]):
        today = list(items)
        cutoff = min(D.stamp(g["decision_at"], "decision").timestamp() for g in today)
        weights = frozen if frozen is not None else {a: fit(prior, a, cutoff) for a in arms}
        fits[day] = weights
        for g in today:
            rows = g["rows"]
            audits["eligible"] += len(rows)
            audits["fallback"] += sum(r["fallback"] for r in rows)
            audits["pending"] += sum(r["state"] == "pending" for r in rows)
            audits["void"] += sum(r["state"] == "void" for r in rows)
            if day >= "2026-11-01" and all(w is not None for w in weights.values()):
                cards = {}
                for a in selectors:
                    w = weights.get(a)
                    cards[a] = ticket(g, slips(g, a, w, factors), a, factors, book)
                observations.append((day, cards))
                for r in rows:
                    if r["state"] not in ("hit", "miss"):
                        continue
                    y = r["state"] == "hit"
                    for a in arms:
                        ll = float(loss(blend(r, a, weights[a]), y))
                        legrows[a].append([day, ll, float(loss(r["old"], y)), float(loss(1 / r["price"], y))])
        prior.extend(r for g in today for r in g["rows"])
    family = 2 if frozen is not None else 4

    def scored(rows):
        return D.boot([r[0] for r in rows], np.array([r[1] for r in rows]), family=family) if rows else None

    report = {}
    for a in list(arms) + (["i493"] if frozen is not None else []):
        leg = legrows[a]
        ll = {k: scored([(r[0], r[i] - r[1]) for r in leg]) for i, k in [(2, "current"), (3, "market")]}
        refs = ("banker_old",) if a == "i493" else ("current", "market")
        comparisons = {}
        for ref in refs:
            nums, counts = defaultdict(list), Counter()
            for d, cards in observations:
                c, b = cards[a], cards[ref]
                counts["games"] += 1
                for k, x in [("candidate", c), ("reference", b)]:
                    counts[k + "/" + (x["state"] if x else "no_ticket")] += 1
                    if x and x["price"] is None:
                        counts[k + "/unquoted"] += 1
                if not c or not b:
                    continue
                counts["pairs"] += 1
                if a == "i493":
                    counts["changed"] += c["id"] != b["id"]
                if "pending" not in (c["state"], b["state"]):
                    nums["hit"].append((d, int(c["state"] == "win") - int(b["state"] == "win")))
                    if "void" not in (c["state"], b["state"]):
                        nums["joint_ll"].append(
                            (d, float(loss(b["p"], b["state"] == "win") - loss(c["p"], c["state"] == "win")))
                        )
                if any(x["money"] is None for x in (c, b)):
                    counts["unpriced_or_pending"] += 1
                    continue
                for k in S.FORMULAS:
                    nums[k].append((d, c["money"][k] - b["money"][k]))
                    nums[k + "_candidate"].append((d, c["money"][k]))
                    nums[k + "_reference"].append((d, b["money"][k]))
                for k, x in [("candidate", c), ("reference", b)]:
                    nums["quote_over_product_" + k].append((d, x["ratio"]))
                    nums["implied_margin_" + k].append((d, 1 / x["price"] - x["p"]))
                    nums["model_hold_" + k].append((d, 1 - x["p"] * x["price"]))
            comparison = {k: scored(r) for k, r in nums.items()}
            for formula in S.FORMULAS:
                for suffix in ("", "_candidate", "_reference"):
                    key = formula + suffix
                    if key in comparison:
                        summary = comparison[key]
                        summary["total_u"] = sum(v for _, v in nums[key])
                        summary["pct_of_issued_face"] = 100 * summary["delta"]
            comparisons[ref] = dict(counts=dict(counts), **comparison)
        c = comparisons[refs[0]]
        enough = bool(
            c.get("plain")
            and c["plain"]["days"] >= 15
            and c["plain"]["n"] >= max(100, 0.8 * c["counts"]["pairs"])
        )
        if a == "i493":
            passed = enough and c["hit"]["ci_family"][0] > 0 and c["plain"]["ci_family"][0] >= 0
        else:
            passed = (
                enough
                and all(v and v["days"] >= 15 and v["ci_family"][0] > 0 for v in ll.values())
                and c.get("hit")
                and c["hit"]["delta"] >= 0
                and c["plain"]["delta"] >= 0
                and (
                    a not in ("joint", "selection")
                    or (c.get("joint_ll") and c["joint_ll"]["ci_family"][0] > 0)
                )
            )
            if frozen is not None:
                passed = passed and c["plain"]["ci_family"][0] > 0
        report[a] = dict(leg_gain=ll, vs=comparisons, passed=bool(passed and not audits["pending"]))
    winners = [a for a in arms if report[a]["passed"]]
    chosen = max(winners, key=lambda a: report[a]["leg_gain"]["current"]["delta"]) if winners else None
    weights = {a: fit(prior, a, FREEZE) for a in arms} if frozen is None else frozen
    if chosen and weights[chosen] is None:
        chosen = None
    return dict(arms=report, chosen=chosen, weights=weights, daily_weights=fits, coverage=dict(audits))


def published_sheets(analysis, window):
    """Enumerate only the registered Sydney dates, before opening a dated snapshot directory."""
    guard_window(window)
    expected = {}
    for text in registered_days(window):
        folder = prediction_snapshot_dir(analysis / f"{text} NBA Analysis")
        for p in sorted(folder.glob("*/manifest.json")):
            manifest = json.loads(p.read_bytes())
            if manifest.get("snapshot_role") != "production" or manifest.get("target_date") != text:
                continue
            at = D.stamp(manifest["created_at"], "decision").astimezone(D.SYDNEY)
            if not in_decision_window(text, at):
                continue
            for tag in manifest["game_tags"]:
                key = (text, tag)
                if key in expected and expected[key][2] == at:
                    raise ValueError("ambiguous first production timestamp")
                if key not in expected or at < expected[key][2]:
                    expected[key] = (p.parent, manifest, at)
    return expected


def published_calendar(analysis, window):
    return {key: value[2] for key, value in published_sheets(analysis, window).items()}


def check_calendar(groups, calendar, window):
    got = {(day, tag): D.stamp(at, "decision") for day, tag, at, tip in groups}
    if got != calendar:
        raise ValueError(
            f"published/market calendar mismatch: missing={len(calendar.keys() - got.keys())}, "
            f"extra={len(got.keys() - calendar.keys())}, or decision time changed"
        )
    if not got:
        raise ValueError("empty published calendar")
    if window == "dev" and (
        len({day for day, _ in got if day < "2026-11-01"}) < 5 or max(d for d, _ in got) != "2026-11-30"
    ):
        raise ValueError("incomplete Oct warmup / Nov endpoint")


def market_inputs(analysis, legs, quotes, window, dev_m3=None):
    guard_window(window)
    sheets = published_sheets(analysis, window)
    calendar = {k: v[2] for k, v in sheets.items()}
    groups, audit = markets(legs, window, calendar, dev_m3)
    check_calendar(groups, calendar, window)
    # Only the compatible schema is consumed. A header-only quote file means zero available quotes.
    with quotes.open() as f:
        import csv

        reader = csv.reader(f)
        header = next(reader)
        if not set(D.QUOTES) <= set(header) or len(header) != len(set(header)):
            raise ValueError("quote header")
        has_quotes = next(reader, None) is not None
    book = S.load_quotes([(quotes, window)]) if has_quotes else {}
    if window == "confirm" and any(not CONFIRM[0] <= d <= CONFIRM[1] for d, _, _ in book):
        raise ValueError("quotes outside registered dates")
    return sheets, groups, audit, book


def analyze(args, window, arms, frozen=None):
    guard_window(window)
    sheets, groups, audit, book = market_inputs(args.analysis, args.legs, args.quotes, window)
    prior = forecast.F.load_prior()
    teams = prior[2]
    import gzip

    with ExitStack() as stack:
        bundle = stack.enter_context(forecast.load_bundle(args.bundle))
        cached = None
        if getattr(args, "forecasts", None):
            if window != "dev" or sha(args.forecasts) != args.forecasts_sha:
                raise ValueError("unregistered precomputed forecast file")
            stream = stack.enter_context(gzip.open(args.forecasts, "rt"))
            cached = (json.loads(line) for line in stream)
        games = []
        with gzip_output(args.distributions) as out:
            for _, chunk in itertools.groupby(
                sorted(groups, key=lambda k: (k[0], forecast.history_cutoff_day(k[3]), k[1])),
                lambda k: (k[0], forecast.history_cutoff_day(k[3])),
            ):
                same = [game_input(k, groups[k], sheets[k[:2]]) for k in chunk]
                if cached is None:
                    predictions = forecast.slate(same[0]["day"], same, prior, bundle)
                else:
                    predictions = []
                    for g in same:
                        dist = next(cached, None)
                        through = (forecast.history_cutoff_day(g["tip_at"]) - timedelta(days=1)).strftime(
                            "%m/%d/%Y"
                        )
                        if (
                            not dist
                            or dist.get("bundle_sha") != bundle[1]["bundle_sha"]
                            or dist.get("history_through") != through
                        ):
                            raise ValueError("missing/stale precomputed game")
                        forecast.include_market_players(dist, g["required"], teams, bundle[1])
                        predictions.append(dist)
                predictions = list(predictions)
                if len(same) != len(predictions):
                    raise ValueError("incomplete forecast slate")
                for g, dist in zip(same, predictions):
                    out.write(json.dumps(dist, allow_nan=False) + "\n")
                    overlay(g, dist, teams, window == "confirm")
                    del g["all_legs"], g["package"]
                    games.append(g)
            if cached is not None and next(cached, None) is not None:
                raise ValueError("extra cached game")
        report = evaluation(games, arms, bundle[2]["joint"], book, frozen)
    report["source_exclusions"] = dict(audit)
    return report


@contextmanager
def gzip_output(path):
    import gzip

    fd, tmp = tempfile.mkstemp(dir=path.parent)
    os.close(fd)
    try:
        with gzip.open(tmp, "wt") as f:
            yield f
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def code_hash():
    paths = [
        prepare.HERE / f
        for f in (
            "EXP-20261228-04.md",
            "native_b.py",
            "local_b.py",
            "forecast.py",
            "prepare.py",
            "repair_bulls.py",
            "espn_bulls_sha256.json",
            "sgm_model.py",
            "judge.py",
            "train.py",
        )
    ]
    paths += [
        prepare.HERE.parents[3] / "wongchoi_paths.py",
        prepare.HERE.parents[3] / "Horse_Racing_Dashboard/backend/services/nba_tracking.py",
        *(
            prepare.NBA / f
            for f in (
                "nba_espn_league.py",
                "nba_espn_http.py",
                "nba_schedule.py",
                "nba_sgm_quote.py",
                "nba_daily_auto/nba_ou_sgm_ladbrokes.py",
            )
        ),
        prepare.NBA / "nba_new_base_features.py",
        prepare.NBA / "nba_engine/new_base.py",
        prepare.NBA / "nba_engine/new_base_model.json",
        prepare.HERE.parent / "nba_new_base_live_20261228/parity.py",
        prepare.OLD / "train.py",
    ]
    return hashlib.sha256((D.code_sha() + "".join(sha(p) for p in paths)).encode()).hexdigest()


def eligible(report, bundle):
    if (
        report.get("experiment") != "EXP-20261228-04"
        or report.get("bundle_sha") != sha(bundle)
        or set(report.get("arms", {})) != set(ARMS)
    ):
        raise ValueError("A verdict/bundle mismatch")
    arms = [a for a in ARMS if report["arms"][a]["passed"] is True]
    if not arms:
        raise ValueError("no candidate passed A")
    return arms


# The same frozen, development-only M3 reconstruction used in EXP-20261228-03.
DEV_M3_SHA = "059160b5cdd87773c55cf9af7d66431297d05fb147b7dc5a86401a9308d910f0"


def i493_report(files, analysis, window, directory, dev_m3=None):
    guard_window(window)
    import native_b
    from nba_engine import new_base

    legs, quotes = directory / "legs.csv", directory / "quotes.csv"
    native_audit = native_b.project(files, analysis, window, legs, quotes)
    sheets, groups, audit, book = market_inputs(analysis, legs, quotes, window, dev_m3)
    teams = forecast.F.load_prior()[2]
    new_base.load_model()  # Check the registered trees even if every game falls back.
    games, counts = [], Counter()
    for day, keys in itertools.groupby(sorted(groups), key=lambda k: k[0]):
        for key in keys:
            g = game_input(key, groups.pop(key), sheets[key[:2]])
            if g["rows"]:
                mixed = i493_overlay(g, teams)
                counts["mixed" if mixed else "full_game_fallback"] += 1
                for r in g["rows"]:
                    r["fallback"] = not mixed
            else:
                counts["no_eligible_legs"] += 1
            del g["all_legs"], g["package"]
            games.append(g)
        print(f"I493 {window} {day}: {len(games)} games", file=sys.stderr, flush=True)
    res = evaluation(games, [], {}, book, frozen={})
    arm = res["arms"]["i493"]
    comparison = arm["vs"]["banker_old"]
    for formula in S.FORMULAS:
        for suffix in ("", "_candidate", "_reference"):
            comparison.setdefault(formula + suffix, None)
    manifests = {(day + "/" + path.name): manifest for (day, _), (path, manifest, _) in sheets.items()}
    manifest_sha = hashlib.sha256(json.dumps(manifests, sort_keys=True).encode()).hexdigest()
    verdict = "pass" if arm["passed"] else "not_confirmed"
    return dict(
        window=window,
        verdict="rehearsal" if window == "dev" else verdict,
        comparison=comparison,
        games=dict(counts),
        coverage=res["coverage"],
        source_exclusions=dict(audit),
        quote_audit=native_audit,
        snapshots_sha=manifest_sha,
        legs_sha=sha(legs),
        quotes_sha=sha(quotes),
    )


def i493_main(argv):
    import native_b
    from nba_daily_auto.nba_market_ledger import read_root
    from wongchoi_paths import NBA_ANALYSIS

    confirm = argv[0] == "i493-confirm"
    ap = argparse.ArgumentParser(prog="local_b.py " + argv[0], allow_abbrev=False)
    ap.add_argument("--dev-m3", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    if confirm:
        ap.add_argument("--open-december-once", required=True, action="store_true")
        ap.add_argument("--approval", required=True)
        ap.add_argument("--registration", type=Path, required=True)
        ap.add_argument("--registration-sha", required=True)
    args = ap.parse_args(argv[1:])
    ledger = read_root() / "ledger"
    artifacts = [args.dev_m3, args.out]
    if confirm:
        artifacts.append(args.registration)
    for path in artifacts:
        if any(path.resolve().is_relative_to(root.resolve()) for root in (ledger, NBA_ANALYSIS)):
            raise ValueError("research artifacts must be outside the ledger and published analysis")
    if confirm:
        confirmation_ready(datetime.now(D.SYDNEY))
        if not args.approval.strip():
            raise D.DecemberLocked("Kelvin approval text required")
        if D.record_path().exists():
            raise D.DecemberLocked("shared December opening already used")
        if sha(args.registration) != args.registration_sha:
            raise D.DecemberLocked("registration digest mismatch")
    if args.out.exists() or args.out.is_symlink():
        raise FileExistsError(args.out)
    stamp = dict(hypotheses=["I493"], dates=list(CONFIRM), code=code_hash(),
                 protocol=sha(prepare.HERE / "I493-preregistration.md"), dev_m3=DEV_M3_SHA)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        work = Path(tmp)
        # Score only the verified bytes, including when the source is replaced during a replay.
        m3 = work / "dev-m3.csv"
        m3.write_bytes(args.dev_m3.read_bytes())
        if sha(m3) != DEV_M3_SHA:
            raise ValueError("unregistered development M3 source")
        report = dict(stamp, **i493_report(native_b.paths(ledger, "dev"), NBA_ANALYSIS, "dev", work, m3))
        if confirm:
            if report != json.loads(args.registration.read_bytes()):
                raise D.DecemberLocked("frozen I493 rehearsal could not be reproduced")
            files = native_b.paths(ledger, "confirm")  # names only, including days without published games
            copies = {p: work / p.name for p in files.values()}
            copies[args.registration] = work / "registration.json"
            D.open_december(args.approval, list(copies), snapshots=copies, optional_errors=dict.fromkeys(files.values()))
            if sha(copies[args.registration]) != args.registration_sha:
                raise D.DecemberLocked("registration changed during opening")
            sealed = {d: copies[p] for d, p in files.items()}
            confirm_dir = work / "confirmation"
            confirm_dir.mkdir()
            token = forecast.CONFIRM_OPEN.set(True)
            try:
                report = dict(stamp, registration_sha=args.registration_sha,
                              **i493_report(sealed, NBA_ANALYSIS, "confirm", confirm_dir))
            finally:
                forecast.CONFIRM_OPEN.reset(token)
        # Publish a complete report without replacing an existing result.
        ready = work / "report.json"
        ready.write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n")
        os.link(ready, args.out)


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("i493-dev", "i493-confirm"):
        return i493_main(sys.argv[1:])
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["dev", "confirm"])
    for name in ("legs", "quotes", "ledger"):
        ap.add_argument("--" + name, type=Path)
    for name in ("analysis", "bundle", "a-report", "distributions", "out"):
        ap.add_argument("--" + name, type=Path, required=True)
    ap.add_argument("--forecasts", type=Path, help="optional pinned development distributions")
    ap.add_argument("--forecasts-sha")
    ap.add_argument("--registration", type=Path)
    ap.add_argument("--registration-sha", help="hash recorded before opening")
    ap.add_argument("--dev-legs", type=Path)
    ap.add_argument("--dev-quotes", type=Path)
    ap.add_argument("--approval")
    args, _ = ap.parse_known_args()
    if args.mode == "dev" and (not args.legs or not args.quotes or args.ledger):
        ap.error("development requires --legs and --quotes")
    if args.mode == "confirm" and (not args.ledger or args.legs or args.quotes):
        ap.error("confirmation reads the native registered days inside the shared opening; supply --ledger")
    inputs = [
        p
        for p in (
            args.a_report,
            args.bundle,
            args.legs,
            args.quotes,
            args.registration,
            args.dev_legs,
            args.dev_quotes,
            args.forecasts,
        )
        if p is not None
    ]
    if len({p.resolve() for p in [*inputs, args.out, args.distributions]}) != len(inputs) + 2:
        raise ValueError("overlapping artifact paths")
    if args.mode == "confirm":
        confirmation_ready(datetime.now(D.SYDNEY))
    if bool(args.forecasts) != bool(args.forecasts_sha) or (
        args.forecasts and sha(args.forecasts) != args.forecasts_sha
    ):
        ap.error("development distributions must match their registered digest")
    a = json.loads(args.a_report.read_text().splitlines()[0])
    arms = eligible(a, args.bundle)
    stamp = dict(code=code_hash(), bundle=sha(args.bundle), a_report=sha(args.a_report))
    if args.mode == "dev":
        report = analyze(args, "dev", arms)
        report.update(
            stamp,
            dev_legs=sha(args.legs),
            dev_quotes=sha(args.quotes),
            forecast_sha=args.forecasts_sha,
            register=dict(dates=CONFIRM, hypotheses=["EXP-20261228-04", "I493"]),
        )
    else:
        if (
            not args.registration
            or not args.dev_legs
            or not args.dev_quotes
            or sha(args.registration) != args.registration_sha
        ):
            ap.error("joint preregistration digest and development inputs required")
        reg = json.loads(args.registration.read_text())
        winner = reg["chosen"]
        if (
            reg.get("forecast_sha") != args.forecasts_sha
            or winner not in arms
            or not reg["arms"][winner]["passed"]
            or not reg["weights"][winner] in GRID
            or any(reg[k] != v for k, v in stamp.items())
            or reg["dev_legs"] != sha(args.dev_legs)
            or reg["dev_quotes"] != sha(args.dev_quotes)
            or reg["register"] != {"dates": list(CONFIRM), "hypotheses": ["EXP-20261228-04", "I493"]}
        ):
            raise ValueError("dev gate or joint registration mismatch")
        # Atomic shared ledger BEFORE touching confirmation files. One read feeds both hypotheses.
        import native_b

        ledger_days = native_b.paths(args.ledger, "confirm")
        sources = [*ledger_days.values(), args.registration, args.a_report, args.bundle]
        if len({p.resolve() for p in sources}) != len(sources):
            raise ValueError("overlapping inputs")

        with tempfile.TemporaryDirectory(dir=args.distributions.parent) as tmp:
            dev_args = argparse.Namespace(
                **{
                    **vars(args),
                    "legs": args.dev_legs,
                    "quotes": args.dev_quotes,
                    "distributions": Path(tmp) / "verify-dev.gz",
                }
            )
            repeat = analyze(dev_args, "dev", arms)
            if any(
                repeat[k] != reg[k]
                for k in ("chosen", "weights", "daily_weights", "arms", "coverage", "source_exclusions")
            ):
                raise D.DecemberLocked("development approval could not be reproduced")
            copies = {p: Path(tmp) / str(i) for i, p in enumerate(sources)}
            errors = dict.fromkeys(ledger_days.values())
            D.open_december(args.approval, sources, snapshots=copies, optional_errors=errors)
            if (
                sha(copies[args.registration]) != args.registration_sha
                or sha(copies[args.bundle]) != stamp["bundle"]
                or sha(copies[args.a_report]) != stamp["a_report"]
            ):
                raise ValueError("changed registration or bundle")
            args.forecasts = None
            args.bundle = copies[args.bundle]
            args.legs, args.quotes = Path(tmp) / "legs.csv", Path(tmp) / "quotes.csv"
            token = forecast.CONFIRM_OPEN.set(True)
            try:
                native_audit = native_b.project(
                    {day: copies[p] for day, p in ledger_days.items()},
                    args.analysis,
                    "confirm",
                    args.legs,
                    args.quotes,
                )
                report = analyze(args, "confirm", [winner], {winner: reg["weights"][winner]})
                report.update(
                    native_quote_audit=native_audit, registration_sha=args.registration_sha, **stamp
                )
            finally:
                forecast.CONFIRM_OPEN.reset(token)

    with tempfile.NamedTemporaryFile(mode="w", dir=args.out.parent, delete=False) as f:
        f.write(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    os.replace(f.name, args.out)


if __name__ == "__main__":
    main()
