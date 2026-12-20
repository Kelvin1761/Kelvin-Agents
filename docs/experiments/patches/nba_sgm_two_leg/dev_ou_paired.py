"""EXP-229: retrospective paired dev-only probabilities; no tickets or returns."""
from collections import Counter
from datetime import date
import json
import math
from pathlib import Path
from types import SimpleNamespace

import dev_ou_calibration as dev
import dev_ou_decomposition as decomposition
from nba_engine import model

WINDOW = (date(2026, 11, 12), date(2026, 11, 30))


def pairer(cfg):
    registry = decomposition.versions()
    def pair(day, side, odds, entries, counts):
        if not WINDOW[0] <= day <= WINDOW[1]:
            raise ValueError('outside paired window')
        legs = {(r['player'], r['market'], r['line']): r for r in side['legs']
                if r.get('side') == 'over'}
        paired, all_legs = [], {'ms': [], 'ms2': []}
        for entry in entries:
            leg = legs[entry['key']]
            check = decomposition.decompose(entry, leg, registry, cfg)
            if isinstance(check, str):
                counts['pair_excluded_' + check] += 1
                continue
            if any(type(leg.get(key)) not in (int, float) or not math.isfinite(leg[key])
                   or not 0 <= leg[key] <= 1 for key in ('p_s', 'p_s2')):
                counts['pair_excluded_missing_s_or_s2'] += 1
                continue
            stat = dev.MARKET_STAT[leg['market']]
            for key, fn, signal in [('ms', model.ms_prob, 'p_s'), ('ms2', model.ms2_prob, 'p_s2')]:
                p = round(fn(stat, leg['price'], leg[signal], cfg), 4)
                all_legs[key].append(SimpleNamespace(player=leg['player'], team=leg['team'], line=leg['line'],
                                      stat=stat, p_final=p, availability=leg['availability']))
            paired.append(dict(entry))
        counts['unpaired_lines'] += len(entries) - len(paired)
        if not paired:
            counts['pair_no_lines_games'] += 1
            return []
        complete = len(paired) == len(entries)
        counts['selection_complete_games' if complete else 'selection_incomplete_games'] += 1
        candidates = {k: dev.featured.candidates(odds, v) for k, v in all_legs.items()}
        picks = {k: dev.featured_game(v, dev.policy('featured_ou')) if complete else None
                 for k, v in candidates.items()}
        if complete:
            for k, choice in picks.items():
                counts['selected_before_outcome_' + k + '_' + (choice['side'] if choice else 'none')] += 1
            if picks['ms'] and picks['ms2']:
                counts['both_selected_before_outcome'] += 1
                if all(picks['ms'][key] == picks['ms2'][key] for key in ('player', 'market', 'ou_line', 'side')):
                    counts['same_selection_before_outcome'] += 1
        maps = {k: {(r['player'], r['market'], r['milestone_line'], r['side']): r for r in v}
                for k, v in candidates.items()}
        for row in paired:
            key = row['key']
            under = {k: maps[k][(*key, 'under')] for k in maps}
            if any(r['p_fair'] != row['market'] or r['other_price'] != row['price_over'] for r in under.values()):
                raise ValueError('direction or quote mismatch')
            comp = {k: under[k]['p_model'] for k in under}
            for k in maps:
                chosen = picks[k]
                comp['selected_' + k] = chosen['side'] if chosen and (chosen['player'], chosen['market'], chosen['milestone_line']) == key else None
            row['selected'] = None
            row['comparison'] = comp
        return paired
    return pair


def evaluate(cohort, calendars, detail, trials=20000):
    # Reuse the original synchronized three-day bootstrap and its nine-way adjustment.
    groups = {}
    for group in ('all', 'selected_ms', 'selected_ms2'):
        games = []
        for game in cohort:
            rows = [r for r in game['rows'] if group == 'all' or r[group] is not None]
            if rows:
                games.append(dict(day=game['day'], rows=[dict(r, model=r['ms'], cal=r['ms2']) for r in rows]))
        groups[group] = dev.game_stats(games, lambda r: True)
    summaries = {k: dev.summary(v) for k, v in groups.items()}
    for k in ('selected_ms', 'selected_ms2'):
        picked = [r for g in cohort for r in g['rows'] if r[k] is not None]
        summaries[k]['hits'] = sum(r['y'] if r[k] == 'under' else 1-r['y'] for r in picked)
        summaries[k]['under'] = sum(r[k] == 'under' for r in picked)
        summaries[k]['over'] = sum(r[k] == 'over' for r in picked)
    both = [(next((r for r in g['rows'] if r['selected_ms']), None),
             next((r for r in g['rows'] if r['selected_ms2']), None)) for g in cohort]
    return {'window_sydney': [d.isoformat() for d in WINDOW], 'coverage': detail,
            'groups': summaries, 'intervals_order': ['ms_minus_market', 'ms2_minus_ms', 'ms2_minus_market'],
            'simultaneous_95_bonferroni': dev.intervals(calendars, groups, trials),
            'selection_both_settled_games': sum(bool(a and b) for a, b in both),
            'bootstrap_trials': trials, 'eligible_for_promotion': False, 'verified_execution_prices': False}


def main():
    home = Path.home()
    base = home / 'WongChoiData'
    data = dev.collect(home / '.cache/wongchoi', base / 'Wong Choi NBA Analysis',
                       base / 'NBA_Market_Eval', pair=pairer(model.config()), windows=(WINDOW,))
    result = evaluate(*data)
    output = Path(__file__).with_name('paired_results.json')
    output.write_text(json.dumps(result, sort_keys=True, indent=2, allow_nan=False) + '\n')
    print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == '__main__':
    main()
