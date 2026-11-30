"""Phase-2 prep (Kelvin 2026-11-30): does game context (total / pace / positional DvP) improve S and MS?

Shadow replay, nothing here feeds a published pick. For every settled ledger leg (model_obs rows
with p_s, 2026-11-10 onward) it recomputes p_ctx = S with mu x ctx_factor and compares, on the SAME
legs, log loss and Brier of

    A  p_s   vs  p_ctx        (price-free season-rate model)
    B  p_ms  vs  p_ms_ctx     (market + S through the frozen MS layer, price = price_at_model)

with a day-cluster bootstrap 95% CI of the paired difference (cand - base; negative = better).
Ablation arms isolate total / pace / DvP. Constants are the pre-registered ones in nba_game_context
(exponent 1, DvP prior 10 games, clip 0.8-1.25); nothing is fitted here.

Inputs (all existing local files; ESPN is hit only for a missing cached summary, via the polite
shared client): ledger  ~/WongChoiData/NBA_Market_Eval/ledger/*.jsonl ; packages
~/WongChoiData/Wong Choi NBA Analysis/<day> NBA Analysis/nba_game_data_<TAG>.json ; ESPN box cache.

LEAKAGE NOTES
* Pace / DvP / league baselines: games on days strictly before the game's US day.
* Totals: ESPN keeps the odds block on the finished game summary (pickcenter). That is the LAST
  pre-game line ESPN stored (close-ish), NOT the earliest snapshot the live capture will use, and the
  scoreboard drops odds once the day has passed. It can embed late news the Sportsbet price at
  extraction time did not have, so the backtest is, if anything, optimistic for ctx. Treat it as a
  feasibility check; the forward `game_context/odds/*.json` captures are the clean evidence.
* p_s is recomputed from each package's season_log and must equal the ledger p_s (|diff| <= 0.001);
  other legs are dropped and counted.

usage: python3 backtest.py [--since 2026-11-10] [--until 2026-11-30] [--draws 2000] [--out out.json]
"""
import argparse
import json
import math
import random
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HOME = Path.home() / "WongChoiData"
NBA = Path(__file__).resolve().parents[4] / ".agents/skills/nba"
sys.path[:0] = [str(NBA), str(NBA / "nba_daily_auto")]
import nba_game_context as gc  # noqa: E402
import nba_espn_league  # noqa: E402
import nba_market_ledger as ledger  # noqa: E402
from nba_engine import model  # noqa: E402
from nba_schedule import canonical_team_abbr  # noqa: E402

STAT = {"pts": "PTS", "reb": "REB", "ast": "AST", "fg3m": "FG3M"}
ET = ZoneInfo("America/New_York")
SEED = 20261130


def logloss(p, y):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def boot(diffs_by_day, draws):
    days = sorted(diffs_by_day)
    rng = random.Random(SEED)
    total_n = sum(len(v) for v in diffs_by_day.values())
    sums = {d: (sum(v), len(v)) for d, v in diffs_by_day.items()}
    means = []
    for _ in range(draws):
        s = n = 0
        for d in (rng.choice(days) for _ in days):
            s += sums[d][0]
            n += sums[d][1]
        means.append(s / n)
    means.sort()
    point = sum(sum(v) for v in diffs_by_day.values()) / total_n
    return point, means[int(0.025 * draws)], means[int(0.975 * draws) - 1]


def event_odds(event_id, day):
    """Last pre-game odds ESPN stored on the finished game summary (see LEAKAGE NOTES)."""
    import nba_espn_http
    import nba_espn_lineups
    url = f"{nba_espn_lineups.SITE}/summary?event={event_id}"
    entry = nba_espn_league._read(nba_espn_http._cache_path(url))
    payload = entry.get("payload") if isinstance(entry, dict) else None
    if payload is None:
        payload = nba_espn_lineups.fetch_summary(event_id, day)
    return next((p for p in map(gc.parse_odds_block, payload.get("pickcenter") or []) if p), None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-11-10")
    ap.add_argument("--until", default="2026-11-30")
    ap.add_argument("--draws", type=int, default=2000)
    ap.add_argument("--ledger", default=str(HOME / "NBA_Market_Eval"))
    ap.add_argument("--analysis", default=str(HOME / "Wong Choi NBA Analysis"))
    ap.add_argument("--out")
    args = ap.parse_args()
    root, analysis = Path(args.ledger), Path(args.analysis)

    # --- ledger: chosen pre-tip snapshot per leg, settlement outcome ---------------------------
    models, settle = defaultdict(list), {}
    for day in ledger._iter_dates(args.since, args.until, root):
        for r in ledger.read_rows(root, day):
            if r.get("row_type") == "model_obs" and r.get("side", "over") == "over":
                models[ledger._leg_key(r)].append(r)
            elif r.get("row_type") == "settlement":
                settle.setdefault(ledger._leg_key(r), r)
    legs = []
    for key, rows in models.items():
        sid = ledger._choose_snapshot(rows)
        s = settle.get(key)
        if sid is None or s is None or s.get("y") is None:
            continue
        row = next(r for r in rows if r["snapshot_id"] == sid)
        if row.get("p_s") is not None and row.get("p_ms") is not None and row.get("market") in STAT:
            legs.append((key, row, int(s["y"])))
    print(f"settled legs with p_s: {len(legs)}")

    # --- ESPN season (cache) ---------------------------------------------------------------------
    games = nba_espn_league.season_games("2026-27", datetime.strptime(args.until, "%Y-%m-%d").strftime("%m/%d/%Y"))
    by_event = {(g["date"], frozenset(g["teams"])): g for g in games}
    pos_cache = {}

    def positions(g):
        if g["event_id"] not in pos_cache:
            pos_cache[g["event_id"]] = gc.positions_for_game(g["event_id"], date.fromisoformat(g["date"]),
                                                             allow_network=False)
        return pos_cache[g["event_id"]]
    day_ctx = {}

    def day_context(day):
        if day not in day_ctx:
            cutoff = date.fromisoformat(day)
            dvp = gc.dvp_table(games, cutoff, positions)
            day_ctx[day] = (dvp, gc.league_pace(games, cutoff),
                            nba_espn_league.team_advanced([g for g in games if g["date"] < day]))
        return day_ctx[day]

    pkg_cache, odds_cache = {}, {}
    drop = defaultdict(int)
    arms = ("full", "total", "pace", "dvp")
    out_rows = []
    for key, row, y in sorted(legs, key=lambda t: t[0]):
        target, tag, player, market, line, _ = key
        stat = STAT[market]
        pk = (target, tag)
        if pk not in pkg_cache:
            f = analysis / f"{target} NBA Analysis" / f"nba_game_data_{tag}.json"
            try:
                pkg_cache[pk] = json.loads(f.read_text())
            except (OSError, ValueError):
                pkg_cache[pk] = None
        pkg = pkg_cache[pk]
        if pkg is None:
            drop["no_package"] += 1
            continue
        meta = pkg["meta"]
        away, home = canonical_team_abbr(meta["away"]["abbr"]), canonical_team_abbr(meta["home"]["abbr"])
        start = datetime.fromisoformat(str(meta["date"]).replace("Z", "+00:00"))
        day = start.astimezone(ET).date().isoformat()
        game = by_event.get((day, frozenset({away, home})))
        if game is None:
            drop["no_espn_game"] += 1
            continue
        team = canonical_team_abbr(row["team"])
        pl = next((p for p in pkg["players"].get(row["team"], []) if p["name"] == player), None)
        if pl is None:
            drop["no_player"] += 1
            continue
        gamelog = pl.get("gamelog") or {}
        opp = canonical_team_abbr(home if team == away else away)
        opp_ctx = (pkg.get("opponent_context") or {}).get(row["team"])
        season = (pkg.get("meta") or {}).get("roster_season")
        p_s = model.s_prob(gamelog.get("season_log"), stat, line, opp_ctx, season, row["team"])
        if p_s is None or abs(p_s - row["p_s"]) > 1e-3:
            drop["p_s_not_reproduced"] += 1
            continue
        if game["event_id"] not in odds_cache:
            odds_cache[game["event_id"]] = event_odds(game["event_id"], date.fromisoformat(day))
        od = odds_cache[game["event_id"]]
        dvp, lpace, table = day_context(day)
        if od is None or dvp.get("status") != "ok" or not lpace:
            drop["no_context_inputs"] += 1
            continue
        ctx = {"odds": {"status": "ok", "home": home, "away": away, **od, "captured_at": "espn_summary_last_pregame"},
               "pace": gc.expected_pace(table, away, home), "league_pace": lpace,
               "dvp": {"status": "ok", "league_team_per_game": dvp["league_team_per_game"],
                       "teams": {t: dvp["teams"][t] for t in (away, home) if t in dvp["teams"]}}}
        leg_ctx = gc.leg_context(ctx, team, opp, stat, str(pl.get("position") or "")[:1].upper())
        if not leg_ctx or leg_ctx["ctx_factor"] is None:
            drop["no_factor"] += 1
            continue
        factors = {"full": leg_ctx["ctx_factor"]}
        use = {"total": ("ctx_total_ratio",), "pace": ("ctx_pace_ratio",), "dvp": ("ctx_dvp_factor",)}
        for arm, names in use.items():
            applies = {"ctx_total_ratio": stat in ("PTS", "FG3M", "AST"),
                       "ctx_pace_ratio": stat in ("REB", "AST"), "ctx_dvp_factor": True}
            vals = [leg_ctx[n] for n in names if applies[n]]
            factors[arm] = gc._clip(math.prod(vals)) if vals and all(v is not None for v in vals) else None
        rec = {"day": target, "stat": stat, "y": y, "p_s": p_s, "p_ms": row["p_ms"], "price": row["price_at_model"],
               "factor": factors["full"]}
        for arm in arms:
            f = factors[arm]
            pc = None if f is None else model.ctx_prob(gamelog.get("season_log"), stat, line, opp_ctx, season,
                                                        row["team"], f)
            rec[f"p_{arm}"] = pc
            rec[f"pms_{arm}"] = None if pc is None else model.ms_prob(stat, rec["price"], pc)
        out_rows.append(rec)
    print(f"usable legs: {len(out_rows)}  dropped: {dict(drop)}")

    report = {"since": args.since, "until": args.until, "legs_settled_with_p_s": len(legs),
              "usable_legs": len(out_rows), "dropped": dict(drop), "seed": SEED, "draws": args.draws,
              "closing_odds_caveat": "totals = ESPN summary pickcenter (last pre-game line, not earliest)",
              "arms": {}}

    def compare(subset, base_key, cand_key):
        sub = [r for r in subset if r.get(cand_key) is not None and r.get(base_key) is not None]
        if len(sub) < 50 or len({r["day"] for r in sub}) < 5:
            return {"n": len(sub), "note": "insufficient"}
        res = {"n": len(sub), "days": len({r["day"] for r in sub}), "hit_rate": sum(r["y"] for r in sub) / len(sub)}
        for name, fn in (("logloss", logloss),
                         ("brier", lambda p, y: (p - y) ** 2)):
            base = sum(fn(r[base_key], r["y"]) for r in sub) / len(sub)
            by_day = defaultdict(list)
            for r in sub:
                by_day[r["day"]].append(fn(r[cand_key], r["y"]) - fn(r[base_key], r["y"]))
            point, lo, hi = boot(by_day, args.draws)
            res[name] = {"base": round(base, 5), "cand": round(base + point, 5), "diff": round(point, 6),
                         "ci95": [round(lo, 6), round(hi, 6)], "ci_excludes_0": lo > 0 or hi < 0}
        return res

    for arm in arms:
        report["arms"][arm] = {
            "S": compare(out_rows, "p_s", f"p_{arm}"),
            "MS": compare(out_rows, "p_ms", f"pms_{arm}"),
            "by_stat": {st: {"S": compare([r for r in out_rows if r["stat"] == st], "p_s", f"p_{arm}"),
                             "MS": compare([r for r in out_rows if r["stat"] == st], "p_ms", f"pms_{arm}")}
                        for st in ("PTS", "REB", "AST", "FG3M")}}
    fac = [r["factor"] for r in out_rows]
    report["ctx_factor"] = {"mean": sum(fac) / len(fac), "min": min(fac), "max": max(fac)} if fac else None
    text = json.dumps(report, indent=1)
    print(text)
    if args.out:
        Path(args.out).write_text(text)


if __name__ == "__main__":
    main()
