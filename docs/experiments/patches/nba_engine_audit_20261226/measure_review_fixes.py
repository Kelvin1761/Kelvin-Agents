#!/usr/bin/env python3
"""Read-only dev snapshots: compare FG3M contradiction filtering, budget 50 seconds.

Uses the audit inventory's dev/holdout gate. Results describe available production
snapshots, not betting outcomes. A network timeout cannot be measured from snapshots.
"""
import json
import time

import measure as m
from nba_engine import model

start = time.monotonic()
original = model._games

def old_games(log, stat=None):
    if stat == 'FG3M':
        log = dict(log, FGM=[None] * len(log['FGM']))
    return original(log, stat)

counts = {'snapshots': 0, 'contradictory_games': 0, 'changed_games': 0,
          'changed_players': 0, 'changed_legs': 0, 'partial': False}
deltas = []
players = set()
for day, folders in m.day_folders():
    snap = m.production_snapshot(folders)
    if snap is None:
        continue
    for path in sorted(snap.glob('Sportsbet_Odds_*.json')):
        if time.monotonic() - start >= 50:
            counts['partial'] = True
            break
        tag = path.stem.removeprefix('Sportsbet_Odds_')
        odds = m.read_json(path)
        package = m.read_json(snap / f'nba_game_data_{tag}.json')
        if not isinstance(odds, dict) or not isinstance(package, dict):
            continue
        counts['snapshots'] += 1
        contradictory = False
        for roster in (package.get('players') or {}).values():
            for player in roster:
                log = ((player.get('gamelog') or {}).get('season_log') or {})
                for a, b in zip(log.get('FG3M') or [], log.get('FGM') or []):
                    try:
                        contradictory |= float(a) > float(b) >= 0
                    except (TypeError, ValueError):
                        pass
        if not contradictory:
            continue
        counts['contradictory_games'] += 1
        fixed, _ = m.legs_of(odds, package)
        model._games = old_games
        try:
            old, _ = m.legs_of(odds, package)
        finally:
            model._games = original
        old_by = {(leg.player, leg.team, leg.stat, leg.line): leg.p_final for leg in old}
        changed = False
        for leg in fixed:
            key = (leg.player, leg.team, leg.stat, leg.line)
            before = old_by.get(key)
            after = leg.p_final
            if before is not None and after is not None and abs(after - before) > 1e-12:
                changed = True
                players.add((leg.team, leg.player))
                deltas.append(after - before)
        counts['changed_games'] += changed
    if counts['partial']:
        break
counts['changed_players'] = len(players)
counts['changed_legs'] = len(deltas)
counts['probability_delta'] = m.dist(deltas)
counts['seconds'] = round(time.monotonic() - start, 2)
print(json.dumps(counts, ensure_ascii=False, indent=2))
