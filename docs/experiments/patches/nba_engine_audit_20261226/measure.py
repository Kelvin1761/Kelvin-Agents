#!/usr/bin/env python3
"""Read-only impact count for the 2026-12-26 NBA engine audit fixes (items 1-6, 10).

What it compares, per dev-day production snapshot game (Sportsbet odds + extractor package):

  item 1  stored package (unknown ESPN values already written as 0) vs the same package with the
          values that are unknown in the cached ESPN game log set to None (the fixed extractor).
  item 2  games whose package says season_phase POSTSEASON (playoff minutes history). The dev
          window has no playoff dates, so this is expected to be 0 and is only counted.
  item 3  minutes context rebuilt from the ESPN box-score cache with vs without valid_game().
          Opponent context (S model) is NOT rebuilt: its league average reads the 2025-26 season
          after Feb 8, which is reserved; only invalid cached games are counted for it.
  item 4  minutes context rebuilt with the fixed same-team M3 start share vs the old cross-team one.
  item 5  same as item 2 (POSTSEASON games) — counted only.
  item 6  C selection with player_name_key identity vs the old raw-name identity.
  item 10 featured v1 candidates whose 4-dp rounded edge and full-precision edge fall on different
          sides of 0.05, and whether the game's v1 pick would change. Code NOT changed (frozen rule).

Rules kept: dev window only (dev_inventory: 2025-10-01..2026-02-08 and 2026-10-01..CUTOFF-1, never
NBA_HOLDOUT_DAYS); a US game day is read only when it and the next (Sydney) day are both eligible —
the conservative boundary of docs/experiments/patches/nba_minutes_variance/inventory.py. Cache only:
every ESPN fetch raises. Writes nothing. Stops at --budget seconds and reports partial=True.

Limitations (say them with the numbers): the ESPN game-log cache holds the latest copy of each
payload, not the copy the extractor saw; recomputed minutes contexts skip reserved days, so they can
differ from the stored ones (both sides of each comparison use the same recomputation); featured
counts are the v1 game pick, not the v2/v3 filtered card.

usage: python3 docs/experiments/patches/nba_engine_audit_20261226/measure.py [--budget 50]
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
import time
import warnings
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / ".agents/skills/nba"), str(ROOT / ".agents/skills/shared_wong_choi"), str(ROOT)]

import dev_inventory  # noqa: E402
import nba_espn_http  # noqa: E402
import nba_espn_league as L  # noqa: E402
import nba_espn_lineups  # noqa: E402
import nba_espn_stats as E  # noqa: E402
import nba_minutes as M  # noqa: E402
from nba_engine import banker, featured  # noqa: E402
from nba_engine.legs import MARKET, build_legs  # noqa: E402
from nba_engine.slips.joint import all_hit  # noqa: E402
from nba_engine.slips.probability import side_probability  # noqa: E402
from wongchoi_paths import NBA_ANALYSIS, PROJECT_ROOT, cold_file, prediction_snapshot_dir  # noqa: E402


# ── offline, read-only plumbing ────────────────────────────────────────────────
def _offline(*_args, **_kwargs):
    raise RuntimeError("measurement is offline: ESPN cache only")


nba_espn_http.get_json = _offline
nba_espn_lineups.fetch_summary = _offline

COUNTS: Counter = Counter()
MISSING_DAYS: set = set()
MISSING_GAMES: set = set()
_JSON: dict = {}


def read_json(path):
    key = str(path)
    if key not in _JSON:
        try:
            _JSON[key] = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _JSON[key] = None
    return _JSON[key]


def eligible(day: date) -> bool:
    in_window = date(2025, 10, 1) <= day <= date(2026, 2, 8) or date(2026, 10, 1) <= day < dev_inventory.CUTOFF
    return in_window and day.isoformat() not in dev_inventory.NBA_HOLDOUT_DAYS


def us_day_ok(day: date) -> bool:
    return eligible(day) and eligible(day + timedelta(days=1))


def _scoreboard(day, get=None):
    if not us_day_ok(day):
        return []
    events = read_json(L.cache_root() / "scoreboard" / f"{day.isoformat()}.json")
    if not isinstance(events, list):
        MISSING_DAYS.add(day)
        return []
    return events


VALIDATE = {"on": True}


def _cached_game(event_id, day, get=None):
    game = read_json(L.cache_root() / "games" / f"{event_id}.json")
    if not isinstance(game, dict):
        MISSING_GAMES.add(str(event_id))
        return None
    if VALIDATE["on"] and not L.valid_game(game):
        return None
    return game


L._scoreboard_events = _scoreboard
L._game = _cached_game

_real_starters = M.starters
_STARTERS: dict = {}


def _starters(event_id, day, *, get=None):
    if event_id not in _STARTERS:
        try:
            _STARTERS[event_id] = _real_starters(event_id, day, get=get)
        except Exception:  # cache miss -> unknown role, exactly what production does on failure
            _STARTERS[event_id] = M.StarterSet([], [])
    return _STARTERS[event_id]


M.starters = _starters


# ── variants ───────────────────────────────────────────────────────────────────
def context(package, *, validate=True):
    ctx = package.get("minutes_context") or {}
    season, date_to = ctx.get("season"), ctx.get("history_date_to")
    meta = package.get("meta") or {}
    teams = ((meta.get("away") or {}).get("abbr"), (meta.get("home") or {}).get("abbr"))
    if ctx.get("status") != "available" or not season or not date_to or not all(teams):
        return None
    game_day = datetime.strptime(date_to, "%m/%d/%Y").date() + timedelta(days=1)
    VALIDATE["on"] = validate
    try:
        return M.game_context(season, date_to, game_day, teams)
    except Exception as exc:  # noqa: BLE001
        COUNTS[f"context_error:{type(exc).__name__}"] += 1
        return None
    finally:
        VALIDATE["on"] = True


def old_m3(ctx):
    """The pre-fix M3 role: cross-team known-only start share of the last five appearances."""
    out = copy.deepcopy(ctx)
    for team in (out.get("teams") or {}).values():
        for f in team.values():
            share = f.get("start_share")
            f["m3_start_share"] = share if share is not None else 1.0
            # The old engine used < 0.5; the current engine uses <= 0.5.
            if share == 0.5:
                f["m3_start_share"] = math.nextafter(0.5, 1.0)
            f.pop("m3_start_known", None)
    return out


SEASON_FIELDS = ("MIN", "PTS", "REB", "AST", "FG3M", "FGA", "FG3A", "FTA", "FGM", "FTM")
L10_FIELDS = ("PTS", "REB", "AST", "STL", "BLK", "TOV", "MIN", "FGM", "FGA", "FG3M", "FG3A", "FTM", "FTA")


def gamelog_payload(player_id, year):
    # Whole-season cache may contain holdout rows; do not open it.
    return None


def item1_package(package, tally):
    """Copy of `package` with ESPN-unknown values set to None (fixed extractor behaviour)."""
    out = copy.deepcopy(package)
    changed = False
    for roster in (out.get("players") or {}).values():
        for player in roster:
            log = player.get("gamelog") or {}
            pid = player.get("player_id")
            if not log or pid in (None, ""):
                continue
            season_log = log.get("season_log") or {}
            seasons = set(log.get("l10_seasons") or []) | set(season_log.get("seasons") or [])
            try:
                cut = datetime.strptime(log.get("history_date_to") or "", "%m/%d/%Y").date()
            except ValueError:
                cut = None
            unknown: dict[str, set] = {}
            for season in sorted(s for s in seasons if s):
                payload = gamelog_payload(pid, E.espn_season_year(season))
                if payload is None:
                    tally["gamelog_payload_missing"] += 1
                    continue
                for kind in ("Regular Season", "Playoffs"):
                    for row in E.gamelog_rows(payload, kind, cut):
                        played = datetime.strptime(row["GAME_DATE"], "%b %d, %Y").date()
                        if not us_day_ok(played):
                            tally["reserved_rows_not_read"] += 1
                            continue
                        missing = {k for k, v in row.items() if v is None and k in SEASON_FIELDS + L10_FIELDS}
                        if missing:
                            unknown.setdefault(row["GAME_DATE"], set()).update(missing)
            if not unknown:
                continue
            tally["players_with_unknown"] += 1
            tally["player_games_with_unknown"] += len(unknown)
            for fields in unknown.values():
                for name in fields:
                    tally[f"unknown_field:{name}"] += 1
            for i, day in enumerate(log.get("l10_dates") or []):
                for name in unknown.get(str(day).upper(), ()):
                    if name in L10_FIELDS and i < len(log.get(name) or []):
                        log[name][i] = None
                        changed = True
            for i, day in enumerate(season_log.get("dates") or []):
                key = datetime.strptime(day, "%Y-%m-%d").strftime("%b %d, %Y").upper()
                for name in unknown.get(key, ()):
                    if name in SEASON_FIELDS and i < len(season_log.get(name) or []):
                        season_log[name][i] = None
                        changed = True
    return out, changed


def legs_of(odds, package):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        legs, skipped = build_legs(odds, package)
    return legs, skipped


def compare(before, after):
    a = {(l.player, l.stat, l.line): l.p_final for l in before}
    b = {(l.player, l.stat, l.line): l.p_final for l in after}
    deltas = [b[k] - a[k] for k in a.keys() & b.keys()
              if a[k] is not None and b[k] is not None and abs(b[k] - a[k]) > 1e-12]
    return deltas, len(a.keys() - b.keys()), len(b.keys() - a.keys())


def selection(odds, legs, phase):
    combo, rule = banker.select_c(legs, phase)
    pick = featured.game_pick(odds, legs)
    return ((rule, tuple(sorted((l.player, l.stat, l.line) for l in combo))),
            None if pick is None else (pick["player"], pick["market"], pick["ou_line"], pick["side"]))


def old_identity(fn):
    saved = banker.same_player_key
    banker.same_player_key = lambda leg: leg.player
    try:
        return fn()
    finally:
        banker.same_player_key = saved


def raw_featured(odds, legs):
    """(candidates whose rounded vs raw edge disagree at 0.05, v1 pick under full precision)."""
    stat_of = {market: stat for stat, market in MARKET.items()}
    by_leg = {(l.player, l.stat, l.line): l for l in legs}
    flips, pool = 0, []
    for c in featured.candidates(odds, legs):
        leg = by_leg.get((c["player"], stat_of.get(c["market"]), c["milestone_line"]))
        if leg is None or leg.p_final is None:
            continue
        over = c["price"] if c["side"] == "over" else c["other_price"]
        under = c["other_price"] if c["side"] == "over" else c["price"]
        fair_over = (1 / over) / (1 / over + 1 / under)
        p = leg.p_final if c["side"] == "over" else side_probability(leg.p_final, "under")
        raw = p - (fair_over if c["side"] == "over" else 1 - fair_over)
        flips += (c["edge"] >= featured.MIN_EDGE) != (raw >= featured.MIN_EDGE)
        if raw >= featured.MIN_EDGE and c["price"] <= featured.MAX_PRICE:
            pool.append({**c, "edge": raw})
    best = max(pool, key=lambda c: (c["edge"], c["player"], c["market"], -c["ou_line"], c["side"]), default=None)
    return flips, None if best is None else (best["player"], best["market"], best["ou_line"], best["side"])


def dist(deltas):
    if not deltas:
        return {"n": 0}
    a = sorted(abs(d) for d in deltas)

    def q(p):
        return round(100 * a[min(len(a) - 1, int(p * (len(a) - 1) + 0.5))], 3)

    bins = Counter()
    for d in a:
        pp = 100 * d
        bins["<0.1pp" if pp < 0.1 else "0.1-0.5pp" if pp < 0.5 else "0.5-1pp" if pp < 1
             else "1-2pp" if pp < 2 else "2-5pp" if pp < 5 else ">=5pp"] += 1
    return {"n": len(a), "mean_signed_pp": round(100 * sum(deltas) / len(deltas), 3),
            "median_abs_pp": q(0.5), "p90_abs_pp": q(0.9), "max_abs_pp": round(100 * a[-1], 3),
            "share_abs_ge_1pp": round(sum(x >= 0.01 for x in a) / len(a), 4), "bins": dict(bins)}


# ── snapshots ──────────────────────────────────────────────────────────────────
def day_folders():
    seen = {}
    for base in (NBA_ANALYSIS, PROJECT_ROOT):
        if not Path(base).is_dir():
            continue
        for folder in sorted(Path(base).glob("20??-??-?? NBA Analysis*")):
            try:
                day = date.fromisoformat(folder.name[:10])
            except ValueError:
                continue
            if eligible(day):
                seen.setdefault(day, []).append(folder)
            else:
                COUNTS["day_folders_outside_dev_or_holdout"] += 1
    return sorted(seen.items())


def production_snapshot(folders):
    best = None
    for folder in folders:
        try:
            root = prediction_snapshot_dir(folder)
        except Exception:  # noqa: BLE001  offloaded, archive disk not mounted
            COUNTS["snapshot_dir_unreachable"] += 1
            continue
        if not root.is_dir():
            continue
        for snap in root.iterdir():
            manifest = read_json(snap / "manifest.json") if snap.is_dir() else None
            if isinstance(manifest, dict) and manifest.get("snapshot_role") == "production":
                key = str(manifest.get("created_at") or "")
                if best is None or key > best[0]:
                    best = (key, snap)
    return best[1] if best else None


def invalid_cached_games():
    """Final type-2/3 games on eligible US days whose cached box score fails valid_game()."""
    out, total = [], 0
    for start, end in ((date(2025, 10, 1), date(2026, 2, 8)), (date(2026, 10, 1), dev_inventory.CUTOFF)):
        day = start
        while day <= end:
            for event in _scoreboard(day):
                if not isinstance(event, dict) or event.get("season_type") not in (L.REGULAR_SEASON, L.POSTSEASON) \
                        or not event.get("final"):
                    continue
                game = read_json(L.cache_root() / "games" / f"{event.get('id')}.json")
                if not isinstance(game, dict):
                    continue
                total += 1
                if not L.valid_game(game):
                    out.append({"event_id": str(event.get("id")), "us_date": day.isoformat(),
                                "teams": sorted((game.get("teams") or {}).keys()),
                                "players": len(game.get("players") or [])})
            day += timedelta(days=1)
    return total, out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--budget", type=float, default=50.0, help="seconds before stopping (partial=True)")
    args = parser.parse_args(argv)
    started = time.monotonic()
    total_box, invalid = invalid_cached_games()
    invalid_ids = {g["event_id"] for g in invalid}
    tally = defaultdict(Counter)
    deltas = defaultdict(list)
    changed_games = defaultdict(set)
    partial = False
    games = 0
    for day, folders in day_folders():
        snap = production_snapshot(folders)
        if snap is None:
            COUNTS["dev_days_without_production_snapshot"] += 1
            continue
        COUNTS["dev_days_read"] += 1
        for odds_path in sorted(snap.glob("Sportsbet_Odds_*.json")):
            if time.monotonic() - started > args.budget:
                partial = True
                break
            tag = odds_path.stem.removeprefix("Sportsbet_Odds_")
            odds, package = read_json(odds_path), read_json(snap / f"nba_game_data_{tag}.json")
            if not isinstance(odds, dict) or not isinstance(package, dict):
                COUNTS["games_unreadable"] += 1
                continue
            games += 1
            game = f"{day}:{tag}"
            phase = (package.get("meta") or {}).get("season_phase")
            if phase == "POSTSEASON":
                tally["item2_item5"]["postseason_games"] += 1

            base_legs, _ = legs_of(odds, package)
            tally["all"]["legs"] += len(base_legs)

            # item 1
            patched, touched = item1_package(package, tally["item1"])
            if touched:
                new_legs, skipped = legs_of(odds, patched)
                d, removed, added = compare(base_legs, new_legs)
                deltas["item1"] += d
                tally["item1"]["legs_removed_incomplete_history"] += removed
                tally["item1"]["legs_added"] += added
                if d or removed or added:
                    changed_games["item1"].add(game)
                if selection(odds, base_legs, phase) != selection(odds, new_legs, phase):
                    tally["item1"]["games_selection_changed"] += 1

            # items 3 and 4: rebuilt minutes context (same recomputation on both sides)
            ctx_new = context(package)
            if ctx_new is not None:
                with_new = dict(package, minutes_context=ctx_new)
                legs_new, _ = legs_of(odds, with_new)
                legs_old4, _ = legs_of(odds, dict(package, minutes_context=old_m3(ctx_new)))
                d, removed, added = compare(legs_old4, legs_new)
                deltas["item4"] += d
                if d or removed or added:
                    changed_games["item4"].add(game)
                if selection(odds, legs_old4, phase) != selection(odds, legs_new, phase):
                    tally["item4"]["games_selection_changed"] += 1
                if invalid_ids:
                    ctx_unchecked = context(package, validate=False)
                    if ctx_unchecked is not None:
                        legs_old3, _ = legs_of(odds, dict(package, minutes_context=ctx_unchecked))
                        d, removed, added = compare(legs_old3, legs_new)
                        deltas["item3"] += d
                        if d or removed or added:
                            changed_games["item3"].add(game)
                        if selection(odds, legs_old3, phase) != selection(odds, legs_new, phase):
                            tally["item3"]["games_selection_changed"] += 1
            else:
                COUNTS["games_without_minutes_context"] += 1

            # item 6
            new_sel = banker.select_c(base_legs, phase)
            old_sel = old_identity(lambda: banker.select_c(base_legs, phase))
            names = defaultdict(set)
            for leg in base_legs:
                names[banker.same_player_key(leg)].add(leg.player)
            if any(len(v) > 1 for v in names.values()):
                tally["item6"]["games_with_two_spellings"] += 1
            if [(l.player, l.stat, l.line) for l in old_sel[0]] != [(l.player, l.stat, l.line) for l in new_sel[0]]:
                tally["item6"]["games_c_combo_changed"] += 1
                if new_sel[0] and old_sel[0]:
                    deltas["item6_joint"].append(all_hit([l.p_final for l in new_sel[0]])
                                                 - all_hit([l.p_final for l in old_sel[0]]))
                else:
                    tally["item6"]["combos_added" if new_sel[0] else "combos_removed"] += 1

            # item 10
            flips, raw_pick = raw_featured(odds, base_legs)
            tally["item10"]["candidates_flipping_at_5pp"] += flips
            current = featured.game_pick(odds, base_legs)
            current = None if current is None else (current["player"], current["market"], current["ou_line"], current["side"])
            if raw_pick != current:
                tally["item10"]["games_v1_pick_changed"] += 1
        if partial:
            break

    print(json.dumps({
        "partial": partial, "elapsed_s": round(time.monotonic() - started, 1), "games": games,
        "counts": dict(COUNTS), "missing_scoreboard_days": len(MISSING_DAYS),
        "missing_box_games": len(MISSING_GAMES),
        "item3_invalid_cached_box_scores": {"checked": total_box, "invalid": len(invalid), "examples": invalid[:10]},
        "tallies": {k: dict(v) for k, v in tally.items()},
        "games_with_p_final_change": {k: len(v) for k, v in changed_games.items()},
        "p_final_delta": {k: dist(v) for k, v in deltas.items()},
    }, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
