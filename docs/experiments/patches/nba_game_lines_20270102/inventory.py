"""I561 local, outcome-blind inventory and design power. Reads only when called."""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
from datetime import date, timedelta
import json
import math
from pathlib import Path
from statistics import NormalDist
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
NBA = ROOT / ".agents/skills/nba"
sys.path[:0] = list(map(str, (ROOT, HERE.parent, NBA, NBA / "nba_daily_auto")))
from nba_absence_share_20261231 import judge as baseline
from nba_minutes_variance.inventory import eligible
from nba_daily_auto.nba_market_ledger import _aware, _float, SYDNEY, no_prediction_exclusions, _excluded, read_root
from nba_schedule import canonical_game_tag
from wongchoi_paths import DATA_ROOT, NBA_ANALYSIS, prediction_snapshot_dir

ONE = timedelta(days=1)
PROFIT = Path.home() / "wt/logs/nbaabs/profit3"
L_LINES_SHA = "cfb94372f383fc9bf0308bee9ffe608858c03466d76bc795d599dcaed314b57f"


def us_eligible(day):
    return eligible(day) and eligible(day + ONE)


def meetings(roots):
    for root in roots:
        for folder in sorted(root.glob("????-??-?? NBA Analysis")):
            day = folder.name[:10]
            if baseline.dev_day(day):
                yield day, folder


def market_sides(markets, names):
    matches = [m for m in markets if m.get("market") in names]
    if len(matches) != 1:
        return {}
    outcomes = matches[0].get("selections") or []
    if len(outcomes) != 2:
        return {}
    sides = {}
    for side in outcomes:
        price, line = _float(side.get("price")), _float(side.get("line"))
        if price is None or price <= 1 or line is None or isinstance(side.get("line"), bool):
            return {}
        sides[side.get("name")] = line
    return sides


def lines(book, day, tag, decision=None):
    tip = _aware(book.get("event_start_time"))
    cap = _aware(book.get("extraction_time"), naive_tz=SYDNEY)
    utc = _aware(book.get("captured_at_utc"))
    if ("captured_at_utc" in book and
            (not utc or (cap and abs((cap - utc).total_seconds()) >= 1))):
        return None, None
    if utc and cap:
        cap = max(utc, cap)
    else:
        cap = utc or cap
    tag = canonical_game_tag(tag)
    identity = canonical_game_tag(f"{book.get('away_team')}_{book.get('home_team')}")
    if (not tip or not cap or cap >= tip or (decision and not cap <= decision < tip)
            or tip.astimezone(SYDNEY).date().isoformat() != day
            or book.get("source") != "Sportsbet_Extractor" or not book.get("sportsbet_event_id")
            or book.get("target_analysis_date") != day or book.get("event_local_date") != day
            or identity != tag or canonical_game_tag(book.get("matchup")) != tag):
        return None, None
    raw = (book.get("game_lines") or {}).get("spread_away")
    spread = None if isinstance(raw, bool) else _float(raw)
    total = None
    research = book.get("research_markets") or {}
    stamp = _aware(research.get("captured_at"))
    if stamp and stamp < tip and (decision is None or stamp <= decision):
        sides = market_sides(research.get("game_totals") or [], {"Total Points"})
        if "Over" in sides and sides["Over"] == sides.get("Under") and sides["Over"] > 0:
            total = sides["Over"]
        if research.get("game_spreads"):
            from nba_daily_auto.nba_ladbrokes import _team_abbr
            sides = market_sides(research["game_spreads"], {"Line", "Line Betting", "Handicap Betting"})
            teams = {_team_abbr(team): v for team, v in sides.items()}
            away, home = tag.split("_")
            signed = teams.get(away)
            if signed is None or teams.get(home) != -signed or (raw is not None and spread != signed):
                spread = None
            else:
                spread = signed
    return abs(spread) if spread is not None else None, total


def first_publication(rows):
    if rows:
        earliest = min(row[0] for row in rows)
        choices = {row for row in rows if row[0] == earliest}
        if len(choices) == 1:
            return choices.pop()
    return None


def ledger_day(folder, day):
    """Bind the earliest decision per game before inspecting market availability."""
    if not baseline.dev_day(day):
        raise ValueError("outside dev")
    pubs, skips, markets = defaultdict(set), [], set()
    with (folder / f"{day}.jsonl").open("rb") as f:
        for line in f:
            if not any(t in line for t in (b'"model_obs"', b'"no_prediction"', b'"price_obs"')):
                continue
            r = json.loads(line)
            if r["target_date"] != day:
                raise ValueError("ledger date mismatch")
            if r["row_type"] == "no_prediction":
                skips.append(r)
                continue
            if r["row_type"] == "price_obs":
                markets.add(r["market"])
                continue
            if r["row_type"] != "model_obs" or r.get("snapshot_role") != "production":
                continue
            at = _aware(r.get("snapshot_created_at"))
            if not at:
                continue
            syd = at.astimezone(SYDNEY)
            if syd.hour != 21 or syd.date() + ONE != date.fromisoformat(day):
                continue
            tip, written, cap = [_aware(r.get(k)) for k in ("tip_off", "recorded_at", "odds_captured_at")]
            valid = (r.get("tip_source") == "official_schedule" and cap and written and tip and cap <= at <= written < tip
                     and tip.astimezone(SYDNEY).date().isoformat() == day
                     and all(r.get(k) is False for k in ("tip_unknown", "late_write", "post_tip")))
            pubs[r["game_tag"]].add((at, r["snapshot_id"], (cap, tip) if valid else None))
    exclusions = no_prediction_exclusions(skips)
    return {g: first_publication(rows) for g, rows in pubs.items()
            if not _excluded(dict(target_date=day, game_tag=g), exclusions)}, markets


def sportsbet(roots, ledger):
    from nba_daily_auto.nba_ou_sgm_ladbrokes import _sealed
    folders = defaultdict(list)
    for day, folder in meetings(roots):
        folders[day].append(folder)
    stages, decisions, fields, counts = defaultdict(set), {}, set(), Counter()
    ids = {}

    def observe(key, book, stage, at=None):
        s, t = lines(book, *key, decision=at)
        if (s, t) != (None, None):
            event = str(book["sportsbet_event_id"])
            if ids.setdefault(key, event) != event:
                raise ValueError(f"conflicting Sportsbet event identity: {key}")
        if s is not None:
            stages[stage + "_spread"].add(key)
        if t is not None:
            stages[stage + "_total"].add(key)
        return s, t

    for day, found in sorted(folders.items()):
        pub, markets = ledger_day(ledger, day) if (ledger / f"{day}.jsonl").is_file() else ({}, set())
        fields.update(markets)
        snapshots = {}
        for folder in found:
            for p in folder.glob("Sportsbet_Odds_*.json"):
                raw_tag = p.stem.removeprefix("Sportsbet_Odds_")
                key = (day, canonical_game_tag(raw_tag))
                stages["raw_games"].add(key)
                observe(key, json.loads(p.read_bytes()), "raw")
            for p in prediction_snapshot_dir(folder).glob("*/manifest.json"):
                sid = p.parent.name
                raw = p.read_bytes()
                if sid in snapshots and snapshots[sid][0] != raw:
                    raise ValueError(f"snapshot copies disagree: {day} {sid}")
                snapshots.setdefault(sid, (raw, []))[1].append(p.parent)
        for sid, (raw, copies) in snapshots.items():
            m = json.loads(raw)
            if m.get("target_date") != day:
                raise ValueError("snapshot date mismatch")
            at = _aware(m.get("created_at"))
            entries = {e["name"]: e for e in m["files"]}
            if not at or len(entries) != len(m["files"]):
                raise ValueError("ambiguous snapshot")
            for name in entries:
                if not name.startswith("Sportsbet_Odds_") or not name.endswith(".json"):
                    continue
                raw_tag = Path(name).stem.removeprefix("Sportsbet_Odds_")
                key = day, canonical_game_tag(raw_tag)
                folder = next((p for p in copies if (p / name).is_file()), None)
                if not folder:
                    counts["missing_sealed_file"] += 1
                    continue
                book = _sealed(folder, entries, name)
                s, t = observe(key, book, "snapshot", at)
                decision = pub.get(raw_tag)
                if not decision or decision[:2] != (at, sid) or not decision[2]:
                    continue
                cap, tip = decision[2]
                if (m.get("snapshot_role") != "production" or raw_tag not in m.get("game_tags", [])
                        or raw_tag in (m.get("blocked_game_tags") or [])
                        or at >= tip or cap != _aware(book.get("extraction_time"), naive_tz=SYDNEY)):
                    continue
                if key in decisions and decisions[key] != (s, t):
                    raise ValueError("different quotes for the same published game")
                decisions[key] = s, t
        counts["ledger_first_publications"] += len(pub)
    for field in ("spread", "total"):
        stages["any_pretip_" + field] = stages["raw_" + field] | stages["snapshot_" + field]
    stats = {k: len(v) for k, v in sorted(stages.items())}
    return decisions, dict(stats, **counts, price_obs_market_names=sorted(fields))


def espn_fields(providers):
    flags, fields = set(), set()
    for pc in providers:
        for phase in ("open", "close"):
            present = set()
            for section, sides in (("pointSpread", ("home", "away")), ("total", ("over", "under"))):
                offers = [(pc.get(section) or {}).get(side, {}).get(phase) or {} for side in sides]
                for offer in offers:
                    fields.update(offer)
                a, b = (str(o.get("line", "")).lower() for o in offers)
                if section == "total":
                    if a.startswith("u") or b.startswith("o"):
                        continue
                    a, b = a.removeprefix("o"), b.removeprefix("u")
                a, b = _float(a), _float(b)
                if a is not None and b is not None and (
                        (section == "pointSpread" and a == -b) or (section == "total" and a == b and a > 0)):
                    present.add(section)
            flags.update(phase + "_" + s for s in present)
            if len(present) == 2:
                flags.add(phase + "_both")
    return flags, fields


def clock_fields(node, prefix=""):
    found = set()
    if isinstance(node, dict):
        for key, value in node.items():
            name = prefix + key
            if any(token in key.lower() for token in ("date", "time", "modified", "effective", "asof")):
                found.add(name)
            found.update(clock_fields(value, name + "."))
    elif isinstance(node, list):
        for item in node:
            found.update(clock_fields(item, prefix))
    return found


def daily_espn(root):
    counts = Counter()
    for day in root.iterdir():
        if day.is_dir() and baseline.dev_day(day.name):
            counts["days"] += 1
            counts.update("depthchart" if p.name.startswith("depthchart_") else p.name
                          for p in day.iterdir() if p.is_file())
    return dict(counts)


def espn_inventory():
    import nba_espn_http as http
    import nba_espn_league as league
    import nba_espn_lineups as lineups
    from wongchoi_paths import cold_file

    counts, offer_keys, clocks, seen = Counter(), set(), set(), set()
    for index in sorted((league.cache_root() / "scoreboard").glob("*.json")):
        day = date.fromisoformat(index.stem)
        if not us_eligible(day):
            continue
        for ev in json.loads(index.read_bytes()):
            eid = ev["id"]
            if ev.get("season_type") != league.REGULAR_SEASON or eid in seen:
                continue
            seen.add(eid)
            url = f"{lineups.SITE}/summary?event={eid}"
            path = cold_file(http._cache_path(url), "espn_http")
            if not path.is_file():
                counts["missing"] += 1
                continue
            entry = json.loads(path.read_bytes())
            payload = entry["payload"]
            header = payload["header"]
            if entry["url"] != url or str(header["id"]) != eid:
                raise ValueError("wrong cached event")
            tip = _aware(header["competitions"][0]["date"])
            if not tip or not eligible(tip.astimezone(SYDNEY).date()):
                raise ValueError("cache disagrees with allowed scoreboard date")
            fetched = _aware(entry["fetched_at"])
            pcs = payload.get("pickcenter") or []
            clocks.update(clock_fields(pcs))
            flags, fields = espn_fields(pcs)
            offer_keys.update(fields)
            counts.update(flags)
            if fetched and fetched < tip:
                counts["captured_pretip_both"] += "open_both" in flags or "close_both" in flags
            counts["with_pickcenter"] += bool(pcs)
            counts["summaries"] += 1
            counts["summary_bytes"] += path.stat().st_size
            counts["fetched_before_tip"] += bool(fetched and fetched < tip)
            counts["other_odds_nonempty"] += bool(payload.get("odds"))
    return dict(counts, indexed=len(seen), offer_fields=sorted(offer_keys), clock_fields=sorted(clocks))


def hoopr_inventory(folder):
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    from dev_inventory import CUTOFF, NBA_HOLDOUT_DAYS

    # No score, play, wallclock, or player outcome column is requested.
    until = date(2026, 2, 8)
    blocked = {date.fromisoformat(s) for s in NBA_HOLDOUT_DAYS}
    skip_us = blocked | {d - ONE for d in blocked}
    periods = [[("game_date", "<", until)],
               [("game_date", ">=", date(2026, 10, 1)), ("game_date", "<", CUTOFF - ONE),
                ("game_date", "not in", list(skip_us))]]
    all_ids, spread_ids, sizes, schemas = set(), set(), {}, {}
    for kind in ("schedule", "player", "team", "pbp"):
        files = sorted((folder / kind).glob("*.parquet"))
        if not files:
            raise FileNotFoundError(folder / kind)
        sizes[kind] = len(files)
        fields = set()
        for f in files:
            names = pq.read_schema(f).names
            fields.update(n for n in names if any(token in n for token in
                          ("spread", "over_under", "overunder", "odds", "favorite", "handicap")))
            if kind != "pbp":
                continue
            rows = pq.read_table(f, columns=["game_id", "game_spread", "game_spread_available"],
                                 filters=[p + [("season_type", "=", 2)] for p in periods])
            ok = pc.and_(pc.is_finite(rows["game_spread"]), rows["game_spread_available"])
            all_ids.update(rows["game_id"].unique().to_pylist())
            spread_ids.update(rows["game_id"].filter(ok).unique().to_pylist())
        schemas[kind] = sorted(fields)
    return dict(files=sizes, fields=schemas, regular_games=len(all_ids), spread_flag_and_value=len(spread_ids))


def power(decisions, profit):
    from nba_tipmoney_20270101.power import sensitivity
    from nba_opp_adv_20261231.profit_pair import sydney_ok

    path = profit / "lines_L.csv"
    if baseline.file_sha(path) != L_LINES_SHA:
        raise ValueError("not the frozen development-only L line table")
    arms = defaultdict(list)
    seen = set()
    with path.open() as f:
        for r in csv.DictReader(f):
            day = r["date"]
            if not baseline.dev_day(day):
                raise ValueError("unexpected date in development-only table")
            if not sydney_ok(day):
                continue
            key = day, canonical_game_tag(r["game"]), r["player"], r["stat"], r["line"]
            if key in seen:
                raise ValueError("duplicate L line")
            seen.add(key)
            s, t = decisions.get(key[:2], (None, None))
            # Only design inputs. Neither the outcome y nor the old p_final is used.
            line = dict(day=day, over=float(r["over"]), under=float(r["under"]), L=float(r["m"]))
            for arm, present in (("spread", s is not None), ("total", t is not None),
                                 ("both", s is not None and t is not None)):
                if present:
                    arms[arm].append(line)
    results = {}
    normal = NormalDist()
    for arm in ("spread", "total", "both"):
        rows = arms[arm]
        days = sorted({r["day"] for r in rows})
        test_days = set(days[baseline.WARM:])
        evaluation = [r for r in rows if r["day"] in test_days]
        summary = dict(paired_line_keys=len(rows), days=len(days), evaluation_lines=len(evaluation),
                       evaluation_days=len(test_days), opened=False)
        if evaluation:
            if any(not r["day"].startswith("2026-11-") for r in evaluation):
                raise ValueError("prior sensitivity function covers November evaluation only")
            planning = sensitivity(evaluation)
            se = planning["se"]["L"]
            z = normal.inv_cdf(1 - .05 / 3)
            primary = normal.cdf(.0015 / se - z)
            summary.update(se=se, effective_days=planning["effective_days"], power=primary,
                           smaller_effect=normal.cdf(.0002 / se - z), detectable_50=z * se,
                           single_arm=normal.cdf(.0015 / se - normal.inv_cdf(.95)), opened=primary >= .5)
        results[arm] = summary
    return results


if __name__ == "__main__":
    inputs = [NBA_ANALYSIS, Path.home() / "wongchoi-scheduler"]
    decisions, coverage = sportsbet(inputs, read_root() / "ledger")
    print("Sportsbet", json.dumps(coverage, sort_keys=True), flush=True)
    print("21:00", Counter((s is not None, t is not None) for s, t in decisions.values()), flush=True)
    print("L power", json.dumps(power(decisions, PROFIT), sort_keys=True), flush=True)
    print("ESPN daily", daily_espn(DATA_ROOT / "NBA_ESPN_Snapshots"), flush=True)
    print("ESPN", json.dumps(espn_inventory(), sort_keys=True), flush=True)
    archive = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/nba-hoopr-20261224")
    print("hoopR", json.dumps(hoopr_inventory(archive), sort_keys=True), flush=True)
