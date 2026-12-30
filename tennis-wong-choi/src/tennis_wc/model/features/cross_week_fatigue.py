"""I516. Cross-week public history, evaluated at the instant a forecast is made."""
from __future__ import annotations

import json
import math
from datetime import date, timedelta

from tennis_wc.model.history import clean_history_row
from tennis_wc.store.history_observations import PUBLIC

COLUMNS = ('z_fatigue_days_gap', 'z_fatigue_m30', 'z_fatigue_svg30', 'z_fatigue_deciding30')


def facts(rows, day):
    """Single-player research definition. Dates refer to the public feed's date."""
    today = date.fromisoformat(day)
    last = max((r['match_date'] for r in rows), default=None)
    recent = [r for r in rows if r['match_date'] >= (today - timedelta(days=30)).isoformat()]
    games = [r['service_games_played'] for r in recent if r.get('service_games_played') is not None]
    return dict(zip(COLUMNS, (
        math.log1p(min(90, (today - date.fromisoformat(last)).days)) if last else None,
        math.log1p(len(recent)),
        math.log1p(sum(games)) if games or not recent else None,
        math.log1p(sum(r.get('deciding_set_won') is not None for r in recent)),
    )))


def difference(a, b):
    return {k: a[k] - b[k] if None not in (a[k], b[k]) else None for k in COLUMNS}


def generations(conn, player, day, cut):
    """Read immutable first observations. A later correction has its own interval.

    Legacy captures lack first-visibility evidence. An unlogged status or identity
    change cannot attest an interval either. Never borrow the current row's stats.
    """
    from tennis_wc.select.featured import _utc

    since = (date.fromisoformat(day) - timedelta(days=364)).isoformat()
    rows = conn.execute("""
        SELECT h.id,h.opponent_id,h.match_date,h.tournament_external_id,h.source_provider,
               h.created_at,h.history_status,c.payload_json,c.observed_at,
               (SELECT min(julianday(e.observed_at)) FROM history_observations e
                WHERE e.history_id=h.id AND e.observation_kind='SUPERSEDED') AS retired,
               julianday(c.observed_at) AS seen
        FROM player_match_history h JOIN history_observations c ON c.history_id=h.id
        WHERE h.player_id=? AND h.player_id<>h.opponent_id AND h.match_date>=? AND h.match_date<?
          AND h.source_provider IN (?,?) AND h.history_status IN ('ACTIVE','SUPERSEDED')
          AND c.observation_kind='CREATED' AND julianday(c.observed_at)=julianday(h.created_at)
          AND julianday(c.observed_at) < ? AND julianday(h.match_date)<=julianday(c.observed_at)
          AND NOT EXISTS (SELECT 1 FROM history_observations d WHERE d.history_id=h.id
              AND d.observation_kind='CREATED' AND d.id<>c.id AND julianday(d.observed_at) < ?)
        ORDER BY h.id,c.id
    """, (player, since, day, *sorted(PUBLIC), cut, cut))
    result = []
    for row in rows:
        payload = json.loads(row['payload_json'])
        if not isinstance(payload, dict):
            raise ValueError('invalid public history receipt')
        if (payload['player_id'] != player or payload.get('history_status') != 'ACTIVE'
                or any(payload.get(k) != row[k] for k in
                       ('id', 'opponent_id', 'match_date', 'source_provider', 'tournament_external_id', 'created_at'))
                or not _utc(row['observed_at']) or not payload.get('tournament_external_id')
                or (row['history_status'] == 'SUPERSEDED') != (row['retired'] is not None)):
            continue
        result.append(dict(clean_history_row(payload), seen=row['seen'], retired=row['retired']))
    return result


def station_relation(row, day, station, tier):
    """True for a different edition, False for the current one, None if ambiguous."""
    from tennis_wc.pricing.props import tier_of
    from tennis_wc.sources.ingest_tennismylife import _in_tournament_window

    if station:
        provider, edition = station
        if row['tournament_external_id'] == edition:
            return False
        if row['source_provider'] == provider:
            return True
    if not _in_tournament_window(row['match_date'], {day}):
        return True
    level = row.get('tournament_level')
    if level and level != 'UNKNOWN' and tier in ('TOUR', 'CHALLENGER', 'ITF', 'UTR'):
        if tier_of(None, level) != tier:
            return True
    return None


def public_station(conn, tournament_id, decision):
    """Only public-feed edition IDs use the history table's namespace."""
    row = conn.execute("""
        SELECT source_provider,external_id FROM tournaments WHERE id=? AND source_provider IN (?,?)
        AND julianday(created_at)<julianday(?)
    """, (tournament_id, *sorted(PUBLIC), decision)).fetchone()
    return tuple(row) if row and row[1] else None


def for_fixture(conn, a, b, day, decision, start_time, *, station=None, tier=None):
    """Production/replay entry. Incomparable near-event IDs leave the quartet missing."""
    from tennis_wc.select.featured import _utc

    missing = dict.fromkeys(COLUMNS)
    cut_time, start = _utc(decision), _utc(start_time)
    if not a or not b or a == b or cut_time is None or start is None or cut_time >= start:
        return missing
    cut = conn.execute("SELECT julianday(?)", (decision,)).fetchone()[0]
    if cut is None:
        return missing
    sides = []
    for player in (a, b):
        other = []
        for row in generations(conn, player, day, cut):
            if row['retired'] is not None and row['retired'] < cut:
                continue
            relation = station_relation(row, day, station, tier)
            if relation is None:
                return missing
            if relation:
                other.append(row)
        sides.append(facts(other, day))
    return difference(*sides)


def fixture_tier(name, level):
    # A generic competition name defaults to TOUR for reporting. It does not
    # prove that two editions belong to different circuits.
    from tennis_wc.pricing.props import tier_of

    tier = tier_of(name, level)
    name_tier = tier_of(name)
    if name_tier in ('ITF', 'UTR', 'CHALLENGER') and name_tier != tier:
        return None
    return tier if tier != 'TOUR' or level not in (None, '', 'UNKNOWN', '未確認') else None


def forecast_fields(conn, match, name, level, day, decision, start):
    station = public_station(conn, match.get('tournament_id'), decision)
    return for_fixture(conn, match['player_a_id'], match['player_b_id'], day, decision, start,
                       station=station, tier=fixture_tier(name, level))
