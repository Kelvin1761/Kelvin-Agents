"""EXP-224. Descriptive NBA player-total calibration on explicitly allowed dev dates.

Old local clocks are self-reported. Never emit player records, returns or actual tickets.
"""
from collections import Counter, defaultdict
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace

import numpy as np

SKILLS = Path(__file__).resolve().parents[4] / ".agents" / "skills"
sys.path.insert(0, str(SKILLS / "shared_wong_choi"))
sys.path.insert(0, str(SKILLS / "nba"))
sys.path.insert(0, str(SKILLS.parents[1]))
import research_nba_schedule as schedule
import nba_start_time
from nba_daily_auto import nba_market_ledger as ledger
from nba_engine import featured
from nba_engine.slips.selection import featured_game
from nba_engine.slips.policies import policy
from nba_identity import player_name_key

MARKET_STAT = {m: s for s, m in featured.MARKET.items()}
GROUPS = ("all", "under", "over")
PROBS = ("model", "market", "cal")
SEED = 20261220


def integer(x):
    return (isinstance(x, (int, float)) and not isinstance(x, bool)
            and math.isfinite(x) and x >= 0 and int(x) == x)


def available_inputs(tag, day, seal, tip, gid, counts):
    at, folder = seal
    if not schedule._dev(day) or at >= tip or tip.date() != day:
        raise ValueError("day outside schedule")
    def get(name):
        f = schedule.evidence.snapshot_file(folder, name, at.isoformat())
        if not f or f.is_symlink() or f.stat().st_size > 4_000_000:
            raise ValueError("missing sealed file")
        return f.read_bytes()
    side = json.loads(get(f"Game_{tag}_Full_Analysis.md.market_legs.json"))
    odds_raw = get(f"Sportsbet_Odds_{tag}.json")
    package = get(f"nba_game_data_{tag}.json")
    verified = nba_start_time.trusted_game(package, odds_raw, tag, day.isoformat())
    odds = json.loads(odds_raw)
    if (schedule.evidence._time(verified["start"]) != tip or
            schedule.evidence._time(verified["book_start"]) != schedule.evidence._time(side["event_start_time"]) or
            verified["event_id"] != str(side["sportsbet_event_id"]) or odds.get("source") != "Sportsbet_Extractor" or
            at >= schedule.evidence._time(verified["book_start"]) or
            verified["espn_event_id"] and verified["espn_event_id"] != gid):
        raise ValueError("different fixture or start")
    if not verified["espn_event_id"]:
        counts["schedule_id_exact_teams_and_time_only"] += 1
    side_at = side.get("captured_at_utc") or side.get("odds_extraction_time")
    book_at = odds.get("captured_at_utc") or odds.get("extraction_time")
    if not side_at or side_at != book_at:
        raise ValueError("unmatched quote time")
    stamp = schedule.evidence._odds_time(book_at)
    if stamp is None or stamp > at or stamp.astimezone(schedule.nba_schedule.SYDNEY).date() != day - schedule.ONE_DAY:
        raise ValueError("wrong quote day")
    if not schedule.evidence._time(book_at):
        counts["local_clock_only"] += 1
    return side, odds


def predictions(side, odds):
    legs, versions = [], {}
    if any("availability" not in r for r in side["legs"] if r.get("side") == "over"):
        raise ValueError("missing availability")
    for leg in side["legs"]:
        market = leg["market"]
        if leg["side"] != "over" or market not in MARKET_STAT or not integer(leg["line"]):
            continue
        player, team, p = leg["player"], leg["team"], leg["p_final"]
        if not player or team not in (side["away"], side["home"]) or p is None:
            continue
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1:
            raise ValueError("invalid probability")
        key = (player, market, leg["line"])
        if key in versions:
            raise ValueError("duplicate player line")
        versions[key] = leg.get("probability_model_id") or "missing"
        legs.append(SimpleNamespace(player=player, team=team, line=leg["line"], stat=MARKET_STAT[market],
                                    p_final=p, availability=leg["availability"]))
    candidates = [r for r in featured.candidates(odds, legs) if r["ou_line"] % 1 == .5]
    pick = featured_game(candidates, policy("featured_ou"))
    unique = defaultdict(dict)
    for r in candidates:
        key = (r["player"], r["market"], r["milestone_line"])
        if r["side"] in unique[key]:
            raise ValueError("duplicate candidate")
        unique[key][r["side"]] = r
    result = []
    for key, pair in unique.items():
        if set(pair) != {"over", "under"}:
            raise ValueError("missing complement")
        under, over = pair["under"], pair["over"]
        if (under["price"] != over["other_price"] or over["price"] != under["other_price"]
                or abs(under["p_model"] + over["p_model"] - 1) > .00011):
            raise ValueError("unpaired line")
        chosen = "under" if pick is under else ("over" if pick is over else None)
        result.append(dict(key=key, team=under["team"], version=versions[key], price_over=over["price"], model=under["p_model"],
                           market=under["p_fair"], selected=chosen))
    if sum(row["selected"] is not None for row in result) != int(bool(pick)):
        raise ValueError("unidentified choice")
    return result


def strict_ledger(root, day):
    path = ledger.ledger_path(root, day)
    if path.is_symlink():
        raise OSError("unexpected ledger symlink")
    if not path.exists():
        return
    with path.open(encoding="utf-8") as handle:
        before = os.fstat(handle.fileno())
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("row_type"), str) or not row["row_type"].strip():
                raise ValueError("invalid ledger row")
            yield row
        after = path.lstat()
        if (not os.path.samestat(before, after) or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns):
            raise OSError("ledger changed during scan")


def settlements(root, day, cutoff):
    if not schedule._dev(day):
        raise ValueError("non-dev day")
    finals = defaultdict(list)
    blocked = set()
    for r in strict_ledger(root, day.isoformat()):
        if r["target_date"] != day.isoformat():
            raise ValueError("wrong daily file")
        if r["row_type"] == "no_prediction":
            blocked.add(r.get("game_tag"))
        elif (r["row_type"] == "settlement" and r.get("side", "over") == "over"
              and integer(r.get("line"))):
            at = schedule.evidence._time(r.get("settled_at"))
            if at and at < cutoff:
                finals[r["game_tag"], r["player"], r["market"], r["line"]].append((r, at))
    return finals, blocked


def outcome(row, tag, box, results, tip):
    name, market, line = row["key"]
    candidates = results.get((tag, name, market, line), [])
    if len(candidates) != 1:
        return ("missing" if not candidates else "duplicate"), None
    result, done = candidates[0]
    if done <= tip or not re.fullmatch(r"[a-f0-9]{64}", str(result.get("results_sha256", ""))):
        return "unverified", None
    if result.get("outcome") == "void":
        return "void", None
    players = [p for p in box["players"] if p.get("team") == row["team"]
               and player_name_key(p.get("name")) == player_name_key(name)]
    if len(players) != 1:
        return "no_unique_box_match", None
    player = players[0]
    minutes, actual = player.get("MIN"), player.get(MARKET_STAT[market])
    if (isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or
            not math.isfinite(minutes) or minutes <= 0):
        return "no_minutes", None
    if (not integer(actual) or not integer(result.get("actual")) or result["actual"] != actual
            or not integer(result.get("y")) or result["y"] != int(actual >= line)
            or result.get("outcome") != ("hit" if actual >= line else "miss")):
        return "stat_conflict", None
    return "closed", (int(actual < line), done)


def collect(cache, analysis, root, *, before_results=None, pair=None, windows=None):
    if pair is not None and before_results is not None:
        raise ValueError('two pregame paths')
    cohort, calendars, detail = [], {}, {}
    for start, end in (schedule.WINDOWS if windows is None else windows):
        checks, counts, hashes = Counter(), Counter(), []
        games = schedule._inventory(cache, (start, end), checks, hashes)
        games = {k: v for k, v in games.items() if start <= k[0] <= end}
        event_days = sorted({d for d, k in games})
        calendars[start.year] = event_days
        cutoff = datetime.combine(end + schedule.ONE_DAY, datetime.min.time(), tzinfo=schedule.nba_schedule.SYDNEY)
        for d in event_days:
            seals = dict(schedule._snapshots(analysis, d, checks, hashes))
            closed = None
            for (day, tag), (gid, kind, tip) in sorted(games.items()):
                if day != d or kind != 2:
                    continue
                counts["regular"] += 1
                if tag not in seals:
                    counts["no_seal"] += 1
                    continue
                seal = seals[tag]
                status = schedule._inspect(seal, tag, tip, hashes)
                if status not in ("sealed_local_time", "sealed_zoned"):
                    counts["bad_seal"] += 1
                    continue
                counts["eligible_seal"] += 1
                try:
                    side, odds = available_inputs(tag, d, seal, tip, gid, counts)
                    projected = predictions(side, odds)
                except (KeyError, ValueError, TypeError, OSError, AttributeError) as exc:
                    label = str(exc) if str(exc) in ("unmatched quote time", "wrong quote day",
                        "different fixture or start", "missing sealed file", "no_trusted_start",
                        "duplicate candidate", "duplicate player line", "missing availability") else type(exc).__name__
                    counts["excluded_" + label] += 1
                    continue
                if not projected:
                    counts["without_two_way_model"] += 1
                    continue
                counts["games_with_lines"] += 1
                counts["lines_before_outcome"] += len(projected)
                if before_results is not None:
                    before_results(side, projected)
                    continue
                if pair is not None:
                    projected = pair(d, side, odds, projected, counts)
                    if not projected:
                        continue
                if closed is None:
                    closed = settlements(root, d, cutoff)
                results, excluded = closed
                if None in excluded or tag in excluded:
                    counts["no_prediction_lines"] += len(projected)
                    continue
                try:
                    box = schedule._json(cache / "espn_box/games" / (gid + ".json"), hashes)
                    if (box["date"] != tip.astimezone(schedule.US).date().isoformat() or
                            set(box["teams"]) != set(tag.split("_")) or not isinstance(box["players"], list)):
                        raise ValueError("mismatched box")
                except (OSError, KeyError, TypeError, ValueError):
                    counts["missing_box_lines"] += len(projected)
                    continue
                rows = []
                for entry in projected:
                    reason, label = outcome(entry, tag, box, results, tip)
                    counts["line_" + reason] += 1
                    if entry["selected"]:
                        counts["picked_" + entry["selected"] + "_" + reason] += 1
                    if label:
                        rows.append(dict(model=entry["model"], market=entry["market"], version=entry["version"],
                                         stat=entry["key"][1], selected=entry["selected"], y=label[0], done=label[1],
                                         **entry.get("comparison", {})))
                if rows:
                    cohort.append(dict(day=d, at=seal[0], rows=rows))
        if before_results is None and counts["lines_before_outcome"] - counts["unpaired_lines"] != sum(
                v for k, v in counts.items()
                if k.startswith("line_") or k in ("missing_box_lines", "no_prediction_lines")):
            raise ValueError("unreconciled denominators")
        detail[start.year] = dict(counts=counts, index=checks, inventory=schedule._hash("".join(hashes).encode()))
    return cohort, calendars, detail


def factor(history, day, at):
    """One half prior, sum of game-average Brier losses plus .25 * (w - .5)^2."""
    numerator, denominator = .125, .25
    for game in history:
        if game["day"] >= day or game["at"] >= at:
            continue
        observed = [r for r in game["rows"] if r["done"] < at]
        if observed:
            numerator += math.fsum((r["model"] - r["market"]) * (r["y"] - r["market"])
                                   for r in observed) / len(observed)
            denominator += math.fsum((r["model"] - r["market"])**2 for r in observed) / len(observed)
    return min(1., max(0., numerator / denominator))


def scored(cohort):
    output = []
    for game in sorted(cohort, key=lambda g: (g["day"], g["at"])):
        at, day = game["at"], game["day"]
        if not schedule._dev(day) or at.tzinfo is None or at.astimezone(schedule.nba_schedule.SYDNEY).date() != day - schedule.ONE_DAY:
            raise ValueError("untrusted prediction time")
        if not game["rows"] or any(r["done"] <= at for r in game["rows"]):
            raise ValueError("invalid outcome time")
        w = factor(output, day, at)
        rows = []
        for r in game["rows"]:
            p = r["market"] + w * (r["model"] - r["market"])
            if not 0 <= p <= 1 or r["y"] not in (0, 1):
                raise ValueError("invalid score")
            rows.append(dict(r, cal=p))
        output.append(dict(day=day, at=at, rows=rows, weight=w))
    return output


def game_stats(games, include):
    values = []
    for game in games:
        lines = [r for r in game["rows"] if include(r)]
        if not lines:
            continue
        n = len(lines)
        loss = {key: math.fsum((r[key] - r["y"])**2 for r in lines) / n for key in PROBS}
        mean = {key: math.fsum(r[key] for r in lines) / n for key in (*PROBS, "y")}
        values.append(dict(day=game["day"], n=n, y=sum(r["y"] for r in lines), loss=loss, mean=mean))
    return values


def summary(values):
    n = len(values)
    def averages(which):
        return {k: math.fsum(row[which][k] for row in values)/n for k in values[0][which]} if n else {}
    return dict(days=len({x["day"] for x in values}), games=n, lines=sum(x["n"] for x in values),
                actual_under=sum(x["y"] for x in values), brier=averages("loss"), mean=averages("mean"))


def intervals(calendars, stats, trials=20000):
    keys = tuple(stats)
    blocks = []
    for days in calendars.values():
        if not days:
            continue
        ix = {d:i for i,d in enumerate(days)}
        table = np.zeros((len(days), len(keys), 4))
        for col, key in enumerate(keys):
            for item in stats[key]:
                if item["day"] in ix:
                    loss = item["loss"]
                    table[ix[item["day"]], col] += [1., loss["model"] - loss["market"],
                        loss["cal"] - loss["model"], loss["cal"] - loss["market"]]
        blocks.append(table)
    if not blocks:
        return {}
    rng = np.random.default_rng(SEED)
    samples = []
    for i in range(0, trials, 256):
        chunk = min(256, trials - i)
        total = np.zeros((chunk, len(keys), 4))
        for table in blocks:
            n = len(table)
            starts = rng.integers(n, size=(chunk, math.ceil(n / 3), 1))
            take = ((starts + np.arange(3)) % n).reshape(chunk, -1)[:, :n]
            total += table[take].sum(axis=1)
        samples.append(total)
    values = np.concatenate(samples)
    out = {}
    for i, key in enumerate(keys):
        n = values[:, i, 0]
        if len({r["day"] for r in stats[key]}) < 10 or np.any(n == 0):
            out[key] = None
        else:
            out[key] = np.quantile(values[:, i, 1:] / n[:, None], [.025 / 9, 1 - .025 / 9], axis=0).T.tolist()
    return out


def evaluate(cohort, calendars, counts):
    games = scored(cohort)
    if any(g["day"] not in calendars[g["day"].year] for g in games):
        raise ValueError("game missing from calendar")
    groups = {k: game_stats(games, lambda r: k == "all" or r["selected"] == k) for k in GROUPS}
    result = {k: summary(v) for k, v in groups.items()}
    split = {}
    for label in ("stat", "version"):
        split[label] = {}
        for val in sorted({row[label] for g in games for row in g["rows"]}):
            if not re.fullmatch("[A-Za-z0-9_:./+-]{1,100}", val):
                raise ValueError("unexpected model or stat")
            split[label][val] = {k: summary(game_stats(games, lambda r: r[label] == val
                                 and (k == "all" or r["selected"] == k))) for k in GROUPS}
    return dict(eligible_for_promotion=False, verified_execution_prices=False, coverage=counts,
                overall=result, split=split, simultaneous=intervals(calendars, groups),
                mean_weight=math.fsum(g["weight"] for g in games)/len(games) if games else None)


if __name__ == "__main__":
    home = Path.home()
    base = home / "WongChoiData"
    data = collect(home/".cache/wongchoi", base/"Wong Choi NBA Analysis", base/"NBA_Market_Eval")
    print(json.dumps(evaluate(*data), sort_keys=True, allow_nan=False))
