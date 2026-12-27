"""Minutes model v2 (EXP-20261111-03): the pre-game facts and the fitted adjustment.

The price-free model S projects minutes with a half-life-3 weighted average of the player's
own games. v2 keeps that as its base and corrects it with what is known before the game:

  rest      back-to-back, more than 7 days since the player's last game, missed the team's last game
  spread    the pre-game handicap (starters lose minutes in lopsided games, the bench gains)
  role      started the previous game / share of the last five games started
  absences  minutes of regulars who missed the team's previous game

Every feature uses games strictly before the game's US date. The coefficients were fitted on
the first 60% of the 2025-26 regular season and are frozen in nba_engine/config.json
(`minutes_v2`). It feeds `p_s2`. M2 (`minutes_m2`, EXP-20261202-05/-06) adds continuing
absences and feeds `p_s3`, which is published (Kelvin 2026-12-02); `WC_NBA_MINUTES_MODEL=v2` reverts.
"""
from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from datetime import date
from pathlib import Path

HALF_LIFE = 3.0
MIN_GAMES = 5            # the fitted population: at least five games this season ...
MIN_BASE = 15.0          # ... and a base projection of at least 15 minutes
STARTER, BENCH = 28.0, 22.0
REGULAR_MINUTES, REGULAR_GAMES, REGULAR_DAYS = 15.0, 3, 14
RATIO_CLIP = (0.5, 1.6)
M3_COEF_PATH = Path(__file__).parent / "nba_engine" / "minutes_m3_coef.json"
M3_FEATURES = ("first_game_out_pool", "first_x_bench", "returning_pool", "returning_x_bench")
FEATURE_NAMES = (
    "const", "m_hl", "season_minus_hl", "last_minus_hl", "l10_minus_hl", "over_32",
    "b2b", "b2b_starter", "gap_over_7", "missed_prev",
    "spread_starter", "spread_bench", "spread", "spread_over_8_starter", "favourite_spread_starter",
    "started_prev", "start_share", "role_change",
    "pool_prev", "pool_prev_bench",
)


def _starters_path(event_id: str) -> Path:
    import nba_espn_league
    return nba_espn_league.cache_root() / "starters" / f"{event_id}.json"


class StarterSet(set):
    def __init__(self, started, known):
        super().__init__(started)
        self.known = set(known)


def starters(event_id: str, day: date, *, get=None) -> set[str]:
    """ESPN athlete ids that started one final game; cached for good once read."""
    path = _starters_path(str(event_id))
    legacy = False
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if (isinstance(cached, dict) and isinstance(cached.get("started"), list)
                and isinstance(cached.get("known"), list)
                and all(isinstance(x, str) for x in cached["started"] + cached["known"])):
            return StarterSet(cached["started"], cached["known"])
        legacy = isinstance(cached, list)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    import nba_espn_lineups
    try:
        summary = nba_espn_lineups.fetch_summary(str(event_id), day, get=get)
    except Exception:
        if legacy:
            return StarterSet([], [])
        raise
    found = sorted({str((a.get("athlete") or {}).get("id") or "")
                    for side in (summary.get("boxscore") or {}).get("players") or []
                    for a in ((side.get("statistics") or [{}])[0].get("athletes") or [])
                    if a.get("starter")} - {""})
    known = sorted({str((a.get("athlete") or {}).get("id") or "")
                    for side in (summary.get("boxscore") or {}).get("players") or []
                    for a in ((side.get("statistics") or [{}])[0].get("athletes") or [])
                    if isinstance(a.get("starter"), bool)} - {""})
    if found:                       # a summary with no starters is not a final box score: do not cache it
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".tmp{os.getpid()}")
            tmp.write_text(json.dumps({"version": 2, "started": found, "known": known}), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass
    return StarterSet(found, known)


def team_features(games: list[dict], team: str, game_day: date, starters_of, absent: dict | None = None, m3_history: dict | None = None) -> dict[str, dict]:
    """{espn_id: features} for every player of `team` with enough history before `game_day`.

    If `absent` is a dict, it is filled with {espn_id: team average minutes} of the regulars who
    missed the team's previous game (the `pool_prev` members) —— M2 (EXP-20261202-05) crosses
    these with the 21:00 injury list to tell a continuing absence from a return.

    `games` are `nba_espn_league.season_games` rows of the current season; `starters_of(game)`
    returns the set of ids that started that game.
    """
    past = sorted((g for g in games if date.fromisoformat(g["date"]) < game_day),
                  key=lambda g: (g["date"], str(g.get("event_id"))))
    history = defaultdict(list)                 # id -> [(day, team, minutes, started)], oldest first
    team_games = []                             # [(day, {ids that played})]
    for game in past:
        started = None
        played = set()
        for p in game["players"]:
            if not p.get("espn_id") or p["MIN"] <= 0:
                continue
            if started is None:
                try:
                    started = starters_of(game)
                except Exception:
                    # A malformed or unavailable box score leaves this game's role unknown.
                    started = StarterSet([], [])
            history[p["espn_id"]].append((game["date"], p["team"], p["MIN"], (p["espn_id"] in started if not hasattr(started, "known") or p["espn_id"] in started.known else None)))
            if p["team"] == team:
                played.add(p["espn_id"])
        if team in game["teams"]:
            team_games.append((game["date"], played))
    previous = team_games[-1] if team_games else None

    def team_average(pid):
        mins = [m for _, t, m, _ in history[pid][-10:] if t == team]
        return sum(mins) / len(mins) if len(mins) >= REGULAR_GAMES else 0.0

    pool_prev = 0.0
    if previous is not None:
        prev_day = date.fromisoformat(previous[0])
        for pid, rows in history.items():
            if (rows[-1][1] == team and team_average(pid) >= REGULAR_MINUTES
                    and (prev_day - date.fromisoformat(rows[-1][0])).days <= REGULAR_DAYS
                    and pid not in previous[1]):
                pool_prev += team_average(pid)
                if absent is not None:
                    absent[pid] = team_average(pid)

    if m3_history is not None and previous is not None:
        for pid, rows in history.items():
            mins = [m for _, t, m, _ in rows[-10:] if t == team]
            if rows[-1][1] != team or len(mins) < 5 or sum(mins) / len(mins) < 28:
                continue
            missed = 0
            for _, played in reversed(team_games):
                if pid in played:
                    break
                missed += 1
            m3_history[pid] = {"average": sum(mins) / len(mins), "missed": missed}

    out = {}
    for pid, rows in history.items():
        if rows[-1][1] != team or len(rows) < MIN_GAMES:
            continue
        mins = [r[2] for r in rows][::-1]       # newest first
        weights = [0.5 ** (i / HALF_LIFE) for i in range(len(mins))]
        last_five = [r[3] for r in rows][-5:]
        known_five = [v for v in last_five if v is not None]
        # M3 bench role as trained (fit_m3.minority): this team's last five appearances only,
        # never games for a previous team. M2's start_share above stays cross-team, unchanged.
        team_five = [v for v in [r[3] for r in rows if r[1] == team][-5:] if v is not None]
        out[pid] = {
            "m_hl": sum(w * m for w, m in zip(weights, mins)) / sum(weights),
            "m_season": sum(mins) / len(mins), "m_l10": sum(mins[:10]) / len(mins[:10]), "m_last": mins[0],
            "games": len(mins), "started_prev": rows[-1][3],
            "start_share": sum(known_five) / len(known_five) if known_five else None,
            "m3_start_share": sum(team_five) / len(team_five) if team_five else 1.0,
            "m3_start_known": len(team_five),
            "start_known": len(known_five),
            "starters_unknown": len(last_five) - len(known_five),
            "rest": (game_day - date.fromisoformat(previous[0])).days if previous else 9,
            "gap_last": (game_day - date.fromisoformat(rows[-1][0])).days,
            "missed_prev": previous is not None and pid not in previous[1],
            "pool_prev": pool_prev,
        }
    return out


def feature_vector(f: dict, spread: float, favourite: bool) -> list[float]:
    if f["started_prev"] is None or f["start_share"] is None:
        raise ValueError("starter history unavailable")
    starter = 1.0 if f["m_hl"] >= STARTER else 0.0
    bench = 1.0 if f["m_hl"] < BENCH else 0.0
    sp = min(abs(float(spread)), 16.0)
    b2b = 1.0 if f["rest"] == 1 else 0.0
    started = 1.0 if f["started_prev"] else 0.0
    return [
        1.0, f["m_hl"], f["m_season"] - f["m_hl"], f["m_last"] - f["m_hl"], f["m_l10"] - f["m_hl"],
        max(f["m_hl"] - 32.0, 0.0),
        b2b, b2b * starter, 1.0 if f["gap_last"] > 7 else 0.0, 1.0 if f["missed_prev"] else 0.0,
        sp * starter, sp * bench, sp, max(sp - 8.0, 0.0) * starter, (1.0 if favourite else 0.0) * sp * starter,
        started, f["start_share"], started - f["start_share"],
        f["pool_prev"], f["pool_prev"] * bench,
    ]


def feature_vector_m2(f: dict, spread: float, favourite: bool, pool_persist: float) -> list[float]:
    """M2 (EXP-20261202-05 P1): v2 features plus continuing absences.

    `pool_persist` = minutes of regulars who missed the previous game AND are listed Out at 21:00.
    A return (missed last game, not Out today) only moves `pool_prev`, so the two are told apart.
    """
    started = 1.0 if f["started_prev"] else 0.0
    pp = float(pool_persist or 0.0)
    return feature_vector(f, spread, favourite) + [pp, pp * started, (1.0 if pp > 0 else 0.0) * (f["m_last"] - f["m_hl"])]


def minutes_ratio_m2(f: dict | None, spread, favourite: bool, coefficients: list[float],
                     pool_persist: float) -> float | None:
    """M2 minutes / base minutes (same population and clip as v2)."""
    if not f or spread is None or f.get("games", 0) < MIN_GAMES or f.get("m_hl", 0.0) < MIN_BASE:
        return None
    try:
        vector = feature_vector_m2(f, float(spread), favourite, pool_persist)
    except (KeyError, TypeError, ValueError):
        return None
    if len(vector) != len(coefficients):
        return None
    predicted = sum(c * v for c, v in zip(coefficients, vector))
    return min(max(predicted / f["m_hl"], RATIO_CLIP[0]), RATIO_CLIP[1])


def _reject_constant(name):
    raise ValueError(f"non-finite JSON constant {name}")


def _all_finite(value) -> bool:
    """Every number anywhere in the parsed JSON is finite (`1e999` parses to inf, not an error)."""
    if isinstance(value, dict):
        return all(_all_finite(v) for v in value.values())
    if isinstance(value, list):
        return all(_all_finite(v) for v in value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return math.isfinite(value)
        except OverflowError:       # 10**400 之類超大整數
            return False
    return True


def load_m3_coefficients(coef_path=None) -> tuple[list, list]:
    """Read and validate the frozen M3 coefficient file; ValueError for anything not clean.

    NaN／Infinity anywhere in the file (even in extra fields) are rejected, so a bad file can
    never reach hashing or publishing code downstream.
    """
    path = Path(coef_path) if coef_path is not None else M3_COEF_PATH
    data = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)
    if not isinstance(data, dict):
        raise ValueError("invalid M3 coefficient schema")
    if not _all_finite(data):
        raise ValueError("non-finite number in M3 coefficient file")
    names, coefs = data.get("features"), data.get("coef")
    if (not names or not isinstance(names, list) or not isinstance(coefs, list) or len(names) != len(coefs)
            or len(set(names)) != len(names) or any(n not in M3_FEATURES for n in names)
            or any(isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c) for c in coefs)):
        raise ValueError("invalid M3 coefficient schema")
    return names, coefs


def minutes_ratio_m3(m2_ratio: float | None, base_minutes: float, features: dict, *, coef_path=None) -> float | None:
    """Apply frozen M3 minute corrections to the M2 forecast.

    Malformed coefficients are rejected instead of silently publishing a partial model.
    """
    if m2_ratio is None:
        return None
    names, coefs = load_m3_coefficients(coef_path)
    delta = sum(float(c) * float(features.get(n, 0.0)) for n, c in zip(names, coefs))
    if not math.isfinite(delta) or not math.isfinite(base_minutes) or base_minutes <= 0:
        raise ValueError("invalid M3 minutes or coefficients")
    if delta == 0:
        return m2_ratio
    return m2_ratio + delta / base_minutes


def minutes_ratio(f: dict | None, spread, favourite: bool, coefficients: list[float]) -> float | None:
    """v2 minutes / base minutes, or None when the player is outside the fitted population."""
    if not f or spread is None or f.get("games", 0) < MIN_GAMES or f.get("m_hl", 0.0) < MIN_BASE:
        return None
    try:
        vector = feature_vector(f, float(spread), favourite)
    except (KeyError, TypeError, ValueError):
        return None
    if len(vector) != len(coefficients):
        return None
    predicted = sum(c * v for c, v in zip(coefficients, vector))
    return min(max(predicted / f["m_hl"], RATIO_CLIP[0]), RATIO_CLIP[1])


def game_context(season: str, date_to: str, game_day: date, teams, *, get=None) -> dict:
    """`package["minutes_context"]`: {team: {espn_id: features}} for both sides of one game."""
    import nba_espn_league
    # Regular season + completed postseason games (ESPN types 2 and 3, the same types the S
    # model's opponent context reads): a playoff run must not leave minutes frozen at the last
    # regular-season game. Still only US dates <= date_to. Play-in: nba_team_context says the
    # scoreboard files it under 3, nba_season says 5 — unverified, see audit 2026-12-26 item 2.
    games = nba_espn_league.season_games(
        season, date_to, get=get,
        season_types=(nba_espn_league.REGULAR_SEASON, nba_espn_league.POSTSEASON))
    cache: dict[str, set] = {}

    def starters_of(game):
        key = str(game["event_id"])
        if key not in cache:
            cache[key] = starters(key, date.fromisoformat(game["date"]), get=get)
        return cache[key]

    wanted = set(teams)
    relevant = [g for g in games if wanted & set(g["teams"])]
    # A player's history may include games for another team (a trade); those games are in
    # `games` too, but only games of these two teams need starter flags fetched eagerly.
    absent = {team: {} for team in teams}
    m3_history = {team: {} for team in teams}
    features = {team: team_features(_with_history(games, relevant, team), team, game_day, starters_of, absent[team], m3_history[team])
                for team in teams}
    unknown = sum(f["starters_unknown"] for team in features.values() for f in team.values())
    return {"status": "available", "contract": 1, "season": season, "history_date_to": date_to,
            "starters_unknown": unknown,
            "teams": features, "absent_prev": absent, "m3_history": m3_history}


def _with_history(games, relevant, team):
    """Games of `team`, plus every other game its current players appeared in (trades)."""
    ids = {p["espn_id"] for g in relevant if team in g["teams"] for p in g["players"] if p["team"] == team}
    return [g for g in games if team in g["teams"] or any(p["espn_id"] in ids for p in g["players"])]
