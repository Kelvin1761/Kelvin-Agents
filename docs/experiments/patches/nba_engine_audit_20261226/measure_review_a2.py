#!/usr/bin/env python3
"""Offline dev-only estimate of review A2; excludes all non-dev history rows."""
import copy
import inspect
import json
import time
from datetime import date

import measure
from nba_engine import model

source = inspect.getsource(model._games)
start = source.index('            and (stat != "FG3M" or all(')
end = source.index('            and (stat not in (None, "PTS")', start)
source = source[:start] + '''            and (stat != "FG3M" or not math.isfinite(cols["FGM"][i])
                 or cols["FG3M"][i] <= cols["FGM"][i])
''' + source[end:]
namespace = dict(model.__dict__)
exec("from __future__ import annotations\n" + source, namespace)
old_games, new_games = namespace['_games'], model._games
started = time.monotonic()
counts = dict(games=0, affected_games=0, affected_players=0, changed_legs=0, removed_legs=0, added_legs=0)
deltas = []
partial = False
for day, folders in measure.day_folders():
    snap = measure.production_snapshot(folders)
    if snap is None:
        continue
    for path in sorted(snap.glob('Sportsbet_Odds_*.json')):
        if time.monotonic() - started > 45:
            partial = True
            break
        tag = path.stem.removeprefix('Sportsbet_Odds_')
        odds = measure.read_json(path)
        raw = measure.read_json(snap / f'nba_game_data_{tag}.json')
        if not isinstance(odds, dict) or not isinstance(raw, dict):
            continue
        package = copy.deepcopy(raw)
        affected = 0
        for roster in (package.get('players') or {}).values():
            for player in roster:
                log = (player.get('gamelog') or {}).get('season_log') or {}
                dates = log.get('dates') or []
                indices = []
                for i, d in enumerate(dates):
                    try:
                        if measure.us_day_ok(date.fromisoformat(d[:10])):
                            indices.append(i)
                    except (ValueError, TypeError):
                        pass
                for key, values in list(log.items()):
                    if isinstance(values, list) and len(values) == len(dates):
                        log[key] = [values[i] for i in indices]
                before, after = old_games(log, 'FG3M'), new_games(log, 'FG3M')
                if before is not None and after is not None and len(before) != len(after):
                    affected += 1
        counts['games'] += 1
        if not affected:
            continue
        counts['affected_games'] += 1
        counts['affected_players'] += affected
        try:
            model._games = old_games
            before, _ = measure.legs_of(odds, package)
            model._games = new_games
            after, _ = measure.legs_of(odds, package)
        finally:
            model._games = new_games
        diff, removed, added = measure.compare(before, after)
        deltas.extend(diff)
        counts['removed_legs'] += removed
        counts['added_legs'] += added
counts['changed_legs'] = len(deltas)
print(json.dumps({'counts': counts, 'delta_p_final': {'min': min(deltas) if deltas else None,
    'max': max(deltas) if deltas else None, 'values': sorted(deltas)},
    'partial': partial, 'seconds': round(time.monotonic() - started, 2),
    'scope': 'production snapshots; dev-only history rows, not full live histories'}, ensure_ascii=False))
