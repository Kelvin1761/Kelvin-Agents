#!/usr/bin/env python3
"""Descriptive pre-tip replay; reads production snapshots, never changes model."""
import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.special import expit, logit
import study
from nba_engine.featured import candidates, v2_day
from nba_engine.legs import MARKET
from nba_engine.slips.selection import featured_game
from nba_engine.slips.policies import policy

OUT = Path(__file__).with_name('impact.json')

def key(p):
    return (p['game_tag'], p['player'], p['market'], p['ou_line'], p['side'])

def main():
    result = json.loads(study.OUT.read_text())
    coeff = result['coefficients']
    summary = Counter()
    changes = Counter()
    pair_values = defaultdict(list)
    for offset in range(20):
        day = (date(2026, 12, 1) + timedelta(days=offset)).isoformat()
        snap = study.snapshot(day)
        if not snap:
            continue
        folder, manifest = snap
        entries = {e['name']: e for e in manifest['files']}
        excluded = set()
        ledger = study.LEDGER / (day + '.jsonl')
        if ledger.exists():
            for line in ledger.open():
                if '"no_prediction"' in line:
                    row = json.loads(line)
                    if row.get('target_date') == day and row.get('row_type') == 'no_prediction':
                        excluded.add(row.get('game_tag'))
        if None in excluded:
            continue
        game_picks = defaultdict(list)
        sidecars = {}
        for tag in manifest.get('game_tags', []):
            if tag in excluded or tag in manifest.get('blocked_game_tags', []):
                continue
            names = [f'Game_{tag}_Full_Analysis.md', f'Game_{tag}_Full_Analysis.md.market_legs.json', f'Sportsbet_Odds_{tag}.json']
            for name in names:
                path, entry = folder / name, entries[name]
                if not path.is_file() or path.stat().st_size != entry['bytes'] or study.sha(path) != entry['sha256']:
                    raise ValueError(f'seal failure {day} {tag} {name}')
            side = json.loads((folder / names[1]).read_text())
            odds = json.loads((folder / names[2]).read_text())
            if datetime.fromisoformat(manifest['created_at']) >= datetime.fromisoformat(odds['event_start_time'].replace('Z','+00:00')):
                continue
            sidecars[tag] = side
            available = defaultdict(list)
            for leg in side.get('legs', []):
                available[study._key(tag, leg)].append(leg)
            model_legs = defaultdict(list)
            for legs in available.values():
                if len(legs) != 1:
                    summary['duplicate_milestones'] += 1
                    continue
                leg = legs[0]; p = leg.get('p_final'); line = leg.get('line'); market = leg.get('market')
                if not study.number(p) or not 0 <= p <= 1 or not study.number(line) or market not in study.STATS:
                    continue
                buffer = study.signed_buffer({'player': leg.get('player'), 'market': market, 'ou_line': line, 'side': 'over'}, side.get('legs', []))
                if buffer is None:
                    summary['unknown_buffer_milestones_excluded_all_versions'] += 1
                    continue
                pclip = float(np.clip(p, 1e-6, 1-1e-6))
                ps = {'reference': p, 'C1': float(expit(coeff['C1'][0]+coeff['C1'][1]*logit(pclip))), 'C2': float(expit(coeff['C2'][0]+coeff['C2'][1]*logit(pclip)+coeff['C2'][2]*min(buffer,4)))}
                stat = next((k for k,v in MARKET.items() if v == market), None)
                for name, prob in ps.items():
                    model_legs[name].append(SimpleNamespace(player=leg.get('player'), stat=stat, line=line, team=leg.get('team'), p_final=prob, availability=leg.get('availability')))
            for name, legs in model_legs.items():
                pool = candidates(odds, legs)
                pick = featured_game(pool, policy('featured_ou'))
                if pick:
                    game_picks[name].append({**pick, 'game_tag': tag})
        cards = {}
        for name in ('reference', 'C1', 'C2'):
            cards[name] = v2_day(game_picks[name], sidecars)[0]
            summary[name+'_picks'] += len(cards[name])
        base = {key(p) for p in cards['reference']}
        for name in ('C1','C2'):
            alt = {key(p) for p in cards[name]}
            changes[name+'_removed'] += len(base-alt)
            changes[name+'_added'] += len(alt-base)
            changes[name+'_changed_days'] += int(base != alt)
        summary['replayed_days'] += 1
    result = {'scope': 'pre-tip available matching snapshot legs, excludes missing buffer for every version, no independent publication firewall; actual historical v2 cards not reconciled', 'summary': dict(summary), 'changes': dict(changes)}
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
