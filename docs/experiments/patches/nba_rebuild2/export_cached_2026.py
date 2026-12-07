#!/usr/bin/env python3
"""Export only the 2025-26 ESPN cached summaries; no network or holdout access.

ESPN dates are indexed by the local scoreboard US date. This script intentionally
has no season/date arguments: it must never scan current-season game records.
"""
import csv
import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path

CACHE = Path.home() / '.cache/wongchoi'
OUT = Path('/private/tmp/nba-hist')
SITE = 'https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event='
BACKUP = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/claude-nba-espn-primary-20261101/espn_responses')
FIELDS = ['MIN', 'PTS', 'FGM', 'FGA', 'FG3M', 'FG3A', 'FTM', 'FTA', 'OREB', 'DREB', 'AST', 'STL', 'BLK', 'TOV']
TEAM_NAMES = {'fieldGoalsMade-fieldGoalsAttempted': ('FGM', 'FGA'), 'threePointFieldGoalsMade-threePointFieldGoalsAttempted': ('FG3M', 'FG3A'), 'freeThrowsMade-freeThrowsAttempted': ('FTM', 'FTA'), 'offensiveRebounds': ('OREB',), 'defensiveRebounds': ('DREB',), 'assists': ('AST',), 'steals': ('STL',), 'blocks': ('BLK',), 'turnovers': ('TOV',)}

def stats(names, values):
    raw = dict(zip(names, values))
    out = {k: raw.get(k) for k in ('MIN', 'PTS', 'OREB', 'DREB', 'AST', 'STL', 'BLK')}
    out['TOV'] = raw.get('TO')
    for key, a, b in [('FG', 'FGM', 'FGA'), ('3PT', 'FG3M', 'FG3A'), ('FT', 'FTM', 'FTA')]:
        parts = str(raw.get(key, '')).split('-')
        out[a], out[b] = parts if len(parts) == 2 else (None, None)
    return out

def dump(path, rows, cols):
    with gzip.open(path, 'wt', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=cols, extrasaction='ignore')
        writer.writeheader(); writer.writerows(rows)

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    index = {}
    for path in sorted((CACHE/'espn_box/scoreboard').glob('*.json')):
        day = path.stem
        if not ('2025-10-01' <= day < '2026-07-01'): continue
        for event in json.loads(path.read_text()):
            if event.get('final') and event.get('season_type') in (2, 3):
                event_id = str(event['id'])
                if event_id in index and index[event_id][1] != event['season_type']:
                    raise ValueError('conflicting season type')
                index[event_id] = (day, event['season_type'])
    players, teams, missing = [], [], []
    counts, nulls, quality = Counter(), Counter(), Counter()
    for gid, (day, kind) in sorted(index.items(), key=lambda item: (item[1][0], item[0])):
        counts[f'indexed_type_{kind}'] += 1
        url = SITE + gid
        path = CACHE/'espn_http/responses'/f'{hashlib.sha256(url.encode()).hexdigest()}.json'
        if not path.is_file() and Path('/Volumes/Kelvin Hardisk 1').is_mount():
            path = BACKUP / path.name
            if path.is_file(): counts['raw_summary_from_external_backup'] += 1
        if not path.is_file():
            missing.append({'game_id': gid, 'date': day, 'season_type': kind, 'reason': 'raw_summary_missing'})
            continue
        entry = json.loads(path.read_text())
        if entry.get('url') != url: raise ValueError('cache URL mismatch')
        payload = entry['payload']; box = payload.get('boxscore') or {}
        comp = (payload.get('header', {}).get('competitions') or [{}])[0]
        competitors = comp.get('competitors') or []
        if len(competitors) != 2 or len(box.get('players') or []) != 2 or len(box.get('teams') or []) != 2:
            missing.append({'game_id': gid, 'date': day, 'season_type': kind, 'reason': 'incomplete_summary'})
            continue
        sides = {str(c['team']['id']): c for c in competitors}
        if len(sides) != 2: raise ValueError('invalid competitor ids')
        counts[f'exported_type_{kind}'] += 1
        for block in box['players']:
            tid = str(block['team']['id'])
            if tid not in sides: raise ValueError('unknown team')
            rival = next(k for k in sides if k != tid)
            for group in block.get('statistics') or []:
                for a in group.get('athletes') or []:
                    player = {'season': 2026, 'season_type': kind, 'game_id': gid, 'date': day, 'tip_utc': comp.get('date'), 'team_id': tid, 'opponent_team_id': rival, 'home_away': sides[tid].get('homeAway'), 'athlete_id': str(a.get('athlete', {}).get('id') or ''), 'name': a.get('athlete', {}).get('displayName'), 'starter': a.get('starter'), 'did_not_play': a.get('didNotPlay'), 'reason': a.get('reason') if a.get('didNotPlay') else None}
                    player.update(stats(group.get('names') or [], a.get('stats') or [])); players.append(player)
                    if not player['athlete_id']: quality['player_missing_id'] += 1
                    if a.get('didNotPlay') is True:
                        counts['dnp_rows'] += 1
                        if not player['reason']: nulls['dnp_reason'] += 1
                    elif a.get('didNotPlay') is False:
                        counts['played_rows'] += 1
                        for key in FIELDS:
                            if player.get(key) in (None, '', '--'): nulls['played_'+key] += 1
                    else: nulls['did_not_play'] += 1
                    if a.get('starter') is None: nulls['starter'] += 1
        for block in box['teams']:
            tid = str(block['team']['id']); rival = next(k for k in sides if k != tid)
            row = {'season': 2026, 'season_type': kind, 'game_id': gid, 'date': day, 'tip_utc': comp.get('date'), 'team_id': tid, 'opponent_team_id': rival, 'home_away': sides[tid].get('homeAway'), 'PTS': sides[tid].get('score')}
            for s in block.get('statistics') or []:
                keys = TEAM_NAMES.get(s.get('name'))
                if not keys: continue
                val = str(s.get('displayValue') or '')
                parts = val.split('-') if len(keys) == 2 else [val]
                if len(parts) == len(keys): row.update(dict(zip(keys, parts)))
            for key in FIELDS:
                if key != 'MIN' and row.get(key) in (None, '', '--'): nulls['team_'+key] += 1
            teams.append(row)
    counts['player_rows'] = len(players); counts['team_rows'] = len(teams)
    common = ['season','season_type','game_id','date','tip_utc','team_id','opponent_team_id','home_away']
    dump(OUT/'players_2026.csv.gz', players, common+['athlete_id','name','starter','did_not_play','reason']+FIELDS)
    dump(OUT/'teams_2026.csv.gz', teams, common+[x for x in FIELDS if x != 'MIN'])
    dump(OUT/'missing_games_2026.csv.gz', missing, ['game_id','date','season_type','reason'])
    report = {'source': 'ESPN local cache; summary URL keyed by SHA256', 'season': '2025-26', 'date_bounds': ['2025-10-01','2026-06-30'], 'season_types': {'2':'regular', '3':'postseason'}, 'counts': dict(counts), 'missing_fields': dict(nulls), 'quality': dict(quality), 'missing_games': len(missing), 'caveat': 'only scoreboard-indexed finals; completeness versus official schedule not established; DNP list is not a complete injury roster'}
    (OUT/'inventory_2026.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2))

if __name__ == '__main__': main()
