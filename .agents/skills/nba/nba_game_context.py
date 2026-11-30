"""Pre-game game-context signals for the NBA engine: SHADOW only (Kelvin 2026-11-30, phase 1).

Three things, none of which feeds ``p_final`` or any published pick:

1. **Game total and implied team totals** from ESPN's scoreboard ``odds`` block. The first
   pre-game capture of an event is stored once and never overwritten (earliest snapshot wins;
   a later, closer line is a different, later piece of information).
2. **Expected pace** = mean of the two teams' as-of ``PACE`` (ESPN box scores).
3. **Position-based defence (DvP)**: what an opponent allowed per game to each position
   (G/F/C) in PTS/REB/AST/FG3M, from box scores strictly before the game day, shrunk toward
   the team-level allowed rate with a fixed prior weight ``DVP_PRIOR_GAMES``.

Sign convention (checked on live ESPN data 2026-11-30): ESPN's ``spread`` is the HOME team's
handicap -- ``"CHA -3.5"`` with CHA at home is ``spread = -3.5``; an away favourite
``"OKC -8.5"`` is ``spread = +8.5``. Home implied total = (total - spread) / 2, away = (total +
spread) / 2. We read the side flagged ``favorite`` first and fall back to the ``spread`` field.

Leakage: a total is a pre-game market price (only stored while ESPN says the event is ``pre``
and before its start time). Pace and DvP use games on days strictly before the event's US day.
Positions are the athlete's position in the box score (static per player, not an outcome).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from nba_schedule import canonical_team_abbr

CONTRACT = "nba-game-context/v1"
SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
ENV_ROOT = "WONGCHOI_NBA_MARKET_LEDGER_ROOT"
STATS = ("PTS", "REB", "AST", "FG3M")
POSITIONS = ("G", "F", "C")
DVP_PRIOR_GAMES = 10     # empirical-Bayes prior weight: an opponent's positional edge counts n/(n+10)
FACTOR_CLIP = (0.8, 1.25)  # a context factor is never allowed to move mu by more than this
MIN_LEAGUE_GAMES = 20    # fewer completed games than this: no league baseline, no factors


# ── odds ────────────────────────────────────────────────────────────────────

def _num(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None


def implied_totals(total, home_spread) -> tuple[float, float] | None:
    """(home, away) implied team totals; ``home_spread`` is the home handicap (negative = home favoured)."""
    total, home_spread = _num(total), _num(home_spread)
    if total is None or home_spread is None or total <= 0:
        return None
    return (total - home_spread) / 2.0, (total + home_spread) / 2.0


def parse_odds_block(block: dict) -> dict | None:
    """One ESPN ``odds`` entry -> {total, home_spread, home_total, away_total, provider, details}."""
    if not isinstance(block, dict):
        return None
    total, spread = _num(block.get("overUnder")), _num(block.get("spread"))
    if total is None or spread is None:
        return None
    home_fav = (block.get("homeTeamOdds") or {}).get("favorite")
    away_fav = (block.get("awayTeamOdds") or {}).get("favorite")
    if home_fav is True and away_fav is not True:
        spread = -abs(spread)
    elif away_fav is True and home_fav is not True:
        spread = abs(spread)
    implied = implied_totals(total, spread)
    if implied is None:
        return None
    return {"total": total, "home_spread": spread, "home_total": implied[0], "away_total": implied[1],
            "provider": (block.get("provider") or {}).get("name"), "details": block.get("details")}


def store_root(root: Path | None = None) -> Path:
    if root is not None:
        return Path(root)
    override = os.environ.get(ENV_ROOT, "").strip()
    if override:
        return Path(override).expanduser() / "game_context"
    if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
        raise RuntimeError(f"{ENV_ROOT} must be set under tests")
    return Path.home() / "WongChoiData" / "NBA_Market_Eval" / "game_context"


def _key(day, away, home) -> str:
    return f"{day}_{canonical_team_abbr(away)}_{canonical_team_abbr(home)}"


def record_first(path: Path, record: dict) -> dict:
    """Write ``record`` only if no capture exists; return the capture that stands (earliest wins)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return record   # unreadable earlier file: report this one, never overwrite
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, sort_keys=True)
    return record


def capture_odds(day: date, away: str, home: str, *, get_json=None, now: datetime | None = None,
                 root: Path | None = None) -> dict:
    """Earliest pre-game total for one game. A stored capture is returned without any request."""
    away, home = canonical_team_abbr(away), canonical_team_abbr(home)
    path = store_root(root) / "odds" / f"{_key(day.isoformat(), away, home)}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    now = now or datetime.now(timezone.utc)
    if get_json is None:
        import nba_espn_http
        get_json = nba_espn_http.get_json
    url = f"{SITE}/scoreboard?dates={day:%Y%m%d}&limit=50"
    for event in (get_json(url) or {}).get("events") or []:
        competition = (event.get("competitions") or [{}])[0]
        sides = {c.get("homeAway"): canonical_team_abbr(((c.get("team") or {}).get("abbreviation")) or "")
                 for c in competition.get("competitors") or []}
        if sides.get("home") != home or sides.get("away") != away:
            continue
        state = (((event.get("status") or {}).get("type")) or {}).get("state")
        try:
            start = datetime.fromisoformat(str(event.get("date")).replace("Z", "+00:00"))
        except ValueError:
            start = None
        if state != "pre" or start is None or now >= start:
            return {"status": "not_pregame", "event_id": str(event.get("id"))}
        parsed = next((p for p in map(parse_odds_block, competition.get("odds") or []) if p), None)
        if parsed is None:
            return {"status": "no_odds", "event_id": str(event.get("id"))}
        return record_first(path, {"contract": CONTRACT, "status": "ok", "event_id": str(event.get("id")),
                                   "day": day.isoformat(), "away": away, "home": home, **parsed,
                                   "captured_at": now.isoformat(), "source": "espn_scoreboard"})
    return {"status": "event_not_found"}


# ── positions, pace, DvP ────────────────────────────────────────────────────

def positions_for_game(event_id: str, day: date, *, get=None, allow_network: bool = True) -> dict:
    """ESPN athlete id -> G/F/C for one game, from the raw summary (cached for good once final)."""
    import nba_espn_league
    from nba_espn_lineups import espn_position
    path = nba_espn_league.cache_root() / "positions" / f"{event_id}.json"
    cached = nba_espn_league._read(path)
    if cached is not None:
        return cached
    import nba_espn_http
    import nba_espn_lineups
    payload = None
    entry = nba_espn_league._read(nba_espn_http._cache_path(f"{nba_espn_lineups.SITE}/summary?event={event_id}"))
    if isinstance(entry, dict):
        payload = entry.get("payload")
    if payload is None and allow_network:
        try:
            payload = nba_espn_lineups.fetch_summary(event_id, day, get=get)
        except Exception:
            payload = None
    if not payload:
        return {}
    out = {}
    for side in (payload.get("boxscore") or {}).get("players") or []:
        for block in side.get("statistics") or []:
            for athlete in block.get("athletes") or []:
                person = athlete.get("athlete") or {}
                pos = espn_position((person.get("position") or {}).get("abbreviation"))
                if person.get("id") and pos:
                    out[str(person["id"])] = pos
    if out:
        nba_espn_league._write(path, out)
    return out


def _team_game_rows(games, cutoff_day: date, positions):
    """[(allowing_team, {stat: team total}, {pos: {stat: total}})] for games strictly before cutoff_day."""
    rows = []
    for game in games:
        if str(game["date"]) >= cutoff_day.isoformat():
            continue
        pos_map = positions(game) or {}
        teams = list(game["teams"])
        for scorer in teams:
            allowing = next(t for t in teams if t != scorer)
            by_pos = {p: dict.fromkeys(STATS, 0.0) for p in POSITIONS}
            for line in game["players"]:
                pos = pos_map.get(line["espn_id"])
                if line["team"] == scorer and pos in by_pos:
                    for s in STATS:
                        by_pos[pos][s] += float(line[s])
            rows.append((allowing, {s: float(game["teams"][scorer][s]) for s in STATS}, by_pos,
                         bool(pos_map)))
    return rows


def dvp_table(games, cutoff_day: date, positions, prior_games: int = DVP_PRIOR_GAMES) -> dict:
    """{opponent: {pos: {stat: factor}}} plus league baselines, from games strictly before ``cutoff_day``.

    ``factor`` is the opponent's positional allowance relative to the league, divided by its
    team-level allowance relative to the league (what S's opponent factor already carries), with
    the positional part shrunk toward the team level: factor = (n * rel_pos / rel_team + K) / (n + K).
    1.0 = no positional effect beyond the team-level one. Needs a position for the game's players;
    a game without positions still counts toward the team level, not the positional one.
    """
    rows = _team_game_rows(games, cutoff_day, positions)
    if len(rows) < MIN_LEAGUE_GAMES * 2:
        return {"status": "too_few_games", "games": len(rows) // 2}
    n_all = len(rows)
    league_team = {s: sum(r[1][s] for r in rows) / n_all for s in STATS}
    pos_rows = [r for r in rows if r[3]]
    league_pos = {p: {s: sum(r[2][p][s] for r in pos_rows) / len(pos_rows) if pos_rows else 0.0 for s in STATS}
                  for p in POSITIONS}
    per_team: dict[str, list] = {}
    for r in rows:
        per_team.setdefault(r[0], []).append(r)
    out = {}
    for team, trows in per_team.items():
        prows = [r for r in trows if r[3]]
        entry = {p: {} for p in POSITIONS}
        for s in STATS:
            rel_team = (sum(r[1][s] for r in trows) / len(trows)) / league_team[s] if league_team[s] > 0 else 0.0
            for p in POSITIONS:
                factor = 1.0
                if prows and rel_team > 0 and league_pos[p][s] > 0:
                    rel_pos = (sum(r[2][p][s] for r in prows) / len(prows)) / league_pos[p][s]
                    n = len(prows)
                    factor = (n * rel_pos / rel_team + prior_games) / (n + prior_games)
                entry[p][s] = round(factor, 4)
        out[team] = {"games": len(trows), "factor": entry}
    return {"status": "ok", "league_team_per_game": league_team, "teams": out}


def league_pace(games, cutoff_day: date) -> float | None:
    import nba_espn_league
    before = [g for g in games if str(g["date"]) < cutoff_day.isoformat()]
    table = nba_espn_league.team_advanced(before)
    paces = [r["PACE"] for r in table.values() if r.get("PACE")]
    return sum(paces) / len(paces) if paces else None


def expected_pace(team_stats: dict, away: str, home: str) -> float | None:
    values = [_num((team_stats.get(t) or {}).get("PACE")) for t in (away, home)]
    return sum(values) / 2 if all(v is not None and v > 0 for v in values) else None


def build_package_context(*, season: str, event_day: date, away: str, home: str, team_stats: dict,
                          get=None, get_json=None, games=None, positions=None, root=None, now=None) -> dict:
    """The ``package['game_context']`` block. Never raises; each part reports its own status."""
    import nba_espn_league
    away, home = canonical_team_abbr(away), canonical_team_abbr(home)
    ctx = {"contract": CONTRACT, "as_of_before": event_day.isoformat(), "dvp_prior_games": DVP_PRIOR_GAMES}
    try:
        ctx["odds"] = capture_odds(event_day, away, home, get_json=get_json, now=now, root=root)
    except Exception as exc:
        ctx["odds"] = {"status": f"error:{type(exc).__name__}"}
    try:
        if games is None:
            games = nba_espn_league.season_games(season, event_day.fromordinal(event_day.toordinal() - 1)
                                                 .strftime("%m/%d/%Y"), get=get)
        if positions is None:
            def positions(game):
                return positions_for_game(game["event_id"], date.fromisoformat(game["date"]), get=get,
                                          allow_network=False)
        dvp = dvp_table(games, event_day, positions)
        ctx["dvp"] = {"status": dvp["status"], **({"teams": {t: dvp["teams"][t] for t in (away, home) if t in dvp["teams"]},
                                                   "league_team_per_game": dvp["league_team_per_game"]}
                                                  if dvp["status"] == "ok" else {"games": dvp.get("games")})}
        ctx["league_pace"] = league_pace(games, event_day)
        ctx["pace"] = expected_pace(team_stats or {}, away, home)
    except Exception as exc:
        ctx["dvp"] = {"status": f"error:{type(exc).__name__}"}
    return ctx


# ── per-leg factors ─────────────────────────────────────────────────────────

def _clip(x: float) -> float:
    return min(max(x, FACTOR_CLIP[0]), FACTOR_CLIP[1])


def leg_context(ctx: dict | None, team: str, opponent: str, stat: str, position: str,
                league_team_points: float | None = None) -> dict | None:
    """Shadow context numbers for one leg; None when there is no usable context at all.

    PTS and FG3M scale with the team-total ratio and the positional DvP factor; REB with the pace
    ratio and DvP; AST with team-total ratio, pace ratio and DvP (as specified by Kelvin
    2026-11-30; pace is partly inside the total, so AST double counts it -- the backtest decides).
    The product is clipped to ``FACTOR_CLIP``.
    """
    if not isinstance(ctx, dict):
        return None
    team, opponent = canonical_team_abbr(team), canonical_team_abbr(opponent)
    odds = ctx.get("odds") or {}
    out = {"ctx_game_total": None, "ctx_team_total": None, "ctx_pace": ctx.get("pace"),
           "ctx_total_ratio": None, "ctx_pace_ratio": None, "ctx_dvp_factor": None, "ctx_factor": None,
           "ctx_odds_captured_at": odds.get("captured_at")}
    if odds.get("status") == "ok":
        out["ctx_game_total"] = odds["total"]
        out["ctx_team_total"] = odds["home_total"] if team == odds.get("home") else odds["away_total"]
        league = league_team_points or ((ctx.get("dvp") or {}).get("league_team_per_game") or {}).get("PTS")
        if league and league > 0:
            out["ctx_total_ratio"] = out["ctx_team_total"] / league
    if ctx.get("pace") and ctx.get("league_pace"):
        out["ctx_pace_ratio"] = ctx["pace"] / ctx["league_pace"]
    dvp = (((ctx.get("dvp") or {}).get("teams") or {}).get(opponent) or {}).get("factor") or {}
    if position in POSITIONS and stat in dvp.get(position, {}):
        out["ctx_dvp_factor"] = dvp[position][stat]
    parts = {"PTS": ("ctx_total_ratio", "ctx_dvp_factor"), "FG3M": ("ctx_total_ratio", "ctx_dvp_factor"),
             "REB": ("ctx_pace_ratio", "ctx_dvp_factor"),
             "AST": ("ctx_total_ratio", "ctx_pace_ratio", "ctx_dvp_factor")}.get(stat, ())
    values = [out[p] for p in parts]
    if values and all(v is not None for v in values):
        factor = 1.0
        for v in values:
            factor *= v
        out["ctx_factor"] = round(_clip(factor), 4)
    return out if any(v is not None for k, v in out.items() if k != "ctx_odds_captured_at") else None
