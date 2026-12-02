"""Read-only replay of EXP-20261201-22. Output JSON to stdout; no production writes."""
from __future__ import annotations
import json
import math
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / '.agents/skills/nba'), str(ROOT / 'docs/experiments/patches/nba_s2_forward'), str(ROOT / '.agents/skills/nba/nba_daily_auto')]
from nba_engine import featured  # noqa: E402
import evaluate as s2  # noqa: E402
import nba_featured_clv as clv  # noqa: E402

DATA = Path.home() / 'WongChoiData'
LEDGER = DATA / 'NBA_Market_Eval/ledger'
ANALYSIS = DATA / 'Wong Choi NBA Analysis'
STAT = s2.STAT


def run():
    all_rows = {'ms': [], 'ms2': []}
    day_stats, diagnostics = {}, Counter()
    eligible_days, eligible_count = 0, 0
    for file in sorted(LEDGER.glob('*.jsonl')):
        day = file.stem
        if not s2.START <= day <= s2.END:
            continue
        models, results = {}, {}
        with file.open(encoding='utf-8') as handle:
            for line in handle:
                if '"model_obs"' not in line and '"settlement"' not in line:
                    continue
                row = json.loads(line)
                if row.get('line') is None or row.get('market') not in STAT:
                    continue
                key = (row.get('game_tag'), row.get('player'), row['market'], float(row['line']))
                if row.get('row_type') == 'model_obs' and row.get('snapshot_role') == 'production' and not row.get('post_tip'):
                    if key not in models or str(row.get('recorded_at')) < str(models[key].get('recorded_at')):
                        models[key] = row
                elif row.get('row_type') == 'settlement' and row.get('y') is not None and row.get('outcome') != 'void':
                    results.setdefault(key, int(row['y']))
        flagged = sum(k in results and all(r.get(x) is not None for x in ('p_final', 'p_s', 'p_s2', 'price_at_model')) and float(r['price_at_model']) > 1 for k, r in models.items())
        if not flagged:
            continue
        eligible_days += 1
        eligible_count += flagged
        day_stats[day] = {'s2_forward_legs': flagged}
        by_game = defaultdict(list)
        for k, row in models.items():
            by_game[k[0]].append((k, row))
        picks = {'ms': [], 'ms2': []}
        folder = ANALYSIS / f'{day} NBA Analysis'
        for tag, entries in sorted(by_game.items()):
            ids = {r.get('snapshot_id') for _, r in entries}
            if len(ids) != 1 or None in ids:
                diagnostics['mixed_snapshot_games'] += 1
                continue
            snap = folder / '_prediction_snapshots' / next(iter(ids))
            sidepath = snap / f'Game_{tag}_Full_Analysis.md.market_legs.json'
            oddspath = snap / f'Sportsbet_Odds_{tag}.json'
            if not sidepath.is_file() or not oddspath.is_file():
                diagnostics['missing_snapshot_game'] += 1
                continue
            side, odds = json.loads(sidepath.read_text()), json.loads(oddspath.read_text())
            sidelegs = {(l['player'], l['market'], float(l['line'])): l for l in side['legs']}
            arms = {'ms': [], 'ms2': []}
            for k, r in entries:
                if r.get('p_final') is None or r.get('price_at_model') is None:
                    diagnostics['missing_probability_or_price'] += 1
                    continue
                l = sidelegs.get(k[1:])
                if l is None or l.get('p_final') != r['p_final']:
                    diagnostics['ledger_sidecar_mismatch'] += 1
                    continue
                p = float(r['p_final'])
                q = r.get('p_s2')
                price = float(r['price_at_model'])
                diagnostics['legs_total'] += 1
                diagnostics['legs_fallback'] += int(q is None or price <= 1)
                p2 = s2.blend('MS2', STAT[k[2]], price, float(q)) if q is not None and price > 1 else p
                for name, prob in [('ms', p), ('ms2', p2)]:
                    arms[name].append(SimpleNamespace(player=k[1], stat=STAT[k[2]], line=k[3], p_final=prob,
                                                       availability=l.get('availability'), team=l.get('team')))
            for name in arms:
                pick = featured.game_pick(odds, arms[name])
                if pick:
                    pick['game_tag'] = tag
                    pick['published_at'] = entries[0][1]['recorded_at']
                    pick['start_time_utc'] = entries[0][1]['tip_off']
                    picks[name].append(pick)
            original = (side.get('featured') or [None])[0]
            actual = next((x for x in picks['ms'] if x['game_tag'] == tag), None)
            identity = lambda p: None if p is None else (p['player'], p['market'], p['ou_line'], p['side'])
            diagnostics['baseline_games_checked'] += 1
            diagnostics['baseline_games_mismatch'] += identity(original) != identity(actual)
        availability = folder / 'Featured_Availability.json'
        withdrawn = json.loads(availability.read_text()) if availability.is_file() else {}
        day_quotes = clv.day_quotes(file)
        for name in picks:
            for pick in featured.daily_top(picks[name]):
                k = (pick['game_tag'], pick['player'], pick['market'], float(pick['milestone_line']))
                if k not in results:
                    diagnostics[f'{name}_unsettled_or_void'] += 1
                    continue
                state = withdrawn.get(pick['game_tag'], {})
                ident = [pick['player'], pick['market'], float(pick['ou_line']), pick['side']]
                if state.get('withdrawn_at') and state.get('pick') == ident:
                    diagnostics[f'{name}_withdrawn'] += 1
                    continue
                y = results[k] if pick['side'] == 'over' else 1 - results[k]
                p = min(max(pick['p_model'], 0.0001), 0.9999)
                pick['clv'] = clv.clv_for(pick, day_quotes, '2100-01-01T00:00:00+00:00')
                pick.update(day=day, win=y, pnl=pick['price'] - 1 if y else -1,
                            loss=-(math.log(p) if y else math.log(1-p)))
                all_rows[name].append(pick)
        if eligible_days >= s2.CHECKPOINT['days'] and eligible_count >= s2.CHECKPOINT['flagged_legs']:
            break
    def summary(rows):
        n = len(rows)
        return {'n': n, 'wins': sum(r['win'] for r in rows), 'hit_rate': sum(r['win'] for r in rows)/n if n else None,
                'roi': sum(r['pnl'] for r in rows)/n if n else None,
                'logloss': sum(r['loss'] for r in rows)/n if n else None,
                'stat': dict(Counter(r['market'] for r in rows)),
                'clv': clv.summary([{'clv': r['clv']} for r in rows])}
    def identity(r):
        return (r['day'], r['game_tag'], r['player'], r['market'], r['ou_line'], r['side'])
    a, b = (set(map(identity, all_rows[name])) for name in ('ms', 'ms2'))
    days = sorted(day_stats)

    def scenario(rows):
        rng, boot = random.Random(20261201), []
        for _ in range(2000):
            chosen = [rng.choice(days) for _ in days]
            sample = {arm: [r for day in chosen for r in arm_rows if r['day'] == day]
                      for arm, arm_rows in rows.items()}
            if sample['ms'] and sample['ms2']:
                boot.append(summary(sample['ms2'])['roi'] - summary(sample['ms'])['roi'])
        boot.sort()
        ms, ms2 = summary(rows['ms']), summary(rows['ms2'])
        return {'ms': ms, 'ms2': ms2,
                'roi_difference': ms2['roi'] - ms['roi'] if ms['n'] and ms2['n'] else None,
                'roi_difference_ci95': [boot[50], boot[1949]] if len(boot) == 2000 else None,
                'bootstrap_valid': len(boot)}

    return {'days': day_stats, 's2_forward_legs': eligible_count, 'diagnostics': dict(diagnostics),
            'shared': len(a & b), 'only_ms': len(a - b), 'only_ms2': len(b - a),
            'scenarios': {
                'only_ms2_valid': scenario(all_rows),
                'only_ms2_void': scenario({'ms': all_rows['ms'],
                                           'ms2': [r for r in all_rows['ms2'] if identity(r) in a]}),
            }, 'picks': all_rows}



if __name__ == '__main__':
    print(json.dumps(run(), ensure_ascii=False, indent=2))
