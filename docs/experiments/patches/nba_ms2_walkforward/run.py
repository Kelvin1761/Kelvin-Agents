"""Research-only ledger evaluation. Reads production files; writes no production data."""
import json
import importlib.util
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np

import evaluate as ev

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/nba'))
from nba_engine import featured
from nba_engine.legs import MARKET


def replay(rows, days, ledger):
    """Replay verified publications; fail closed if reconstruction is incomplete."""
    path = REPO / 'docs/experiments/patches/nba_ms2_profit/evaluate.py'
    spec = importlib.util.spec_from_file_location('profit_replay', path)
    profit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(profit)
    folders = profit.day_folders()
    stat_key = {v: k for k, v in MARKET.items()}
    cards, issues = {}, []
    for day in sorted(days):
        training = [r for r in rows if r['day'] < day]
        target = [r for r in rows if r['day'] == day]
        probabilities = {}
        for arm in ev.ARMS:
            try:
                probabilities[arm] = dict(zip((r['key'] for r in target), ev.predict(training, target, arm)))
            except (ValueError, RuntimeError) as exc:
                issues.append(f'{day} {arm}: {exc}')
        games = profit.production_games(folders.get(day, []), day, ledger)
        if not games:
            issues.append(f'{day}: no verified production games')
            continue
        settled = profit.settlements(ledger, day)
        picks = {arm: [] for arm in ('base', 'live', *ev.ARMS)}
        for tag, report, odds_path, _ in games:
            sidepath = Path(str(report) + '.market_legs.json')
            if not sidepath.exists() or not odds_path.exists():
                issues.append(f'{day} {tag}: missing sidecar or odds')
                continue
            sc, odds = json.loads(sidepath.read_text()), json.loads(odds_path.read_text())
            legs = []
            for leg in sc.get('legs', []):
                try:
                    stat, line = stat_key[leg['market']], float(leg['line'])
                    base = leg['p_final'] if day < ev.MS2_START else leg.get('p_legacy')
                    if base is None:
                        raise ValueError('missing baseline')
                    key = (tag, leg['player'], leg['market'], line)
                    data = dict(player=leg['player'], stat=stat, line=line, team=leg.get('team'),
                                availability=leg.get('availability'), base=base, live=leg.get('p_final'))
                    data.update({a: probabilities.get(a, {}).get(key, base) for a in ev.ARMS})
                    legs.append(SimpleNamespace(**data))
                except (KeyError, TypeError, ValueError) as exc:
                    issues.append(f'{day} {tag}: invalid leg {exc}')
            for arm in picks:
                pick = featured.game_pick(odds, legs, arm)
                if pick:
                    picks[arm].append(dict(pick, game_tag=tag))
            expected = sc.get('featured', [])
            actual = [picks['live'][-1]] if picks['live'] and picks['live'][-1]['game_tag'] == tag else []
            def ident(p):
                return (p['player'], p['market'], float(p['ou_line']), p['side'])
            if sorted(map(ident, actual)) != sorted(map(ident, expected)):
                issues.append(f'{day} {tag}: live pick does not reproduce sidecar')
        cards[day] = {}
        availability = {False: profit.availability_for(profit.ROOT, day),
                        True: profit.availability_for(profit.ROOT, day, legacy=True)}
        for arm, pool in picks.items():
            cards[day][arm] = {}
            withdrawn, pulled = availability[arm == 'base' and day >= ev.MS2_START]
            for pick in featured.daily_top(pool):
                if withdrawn.matches(pulled.get(pick['game_tag']), pick):
                    continue
                key = (pick['game_tag'], pick['player'], pick['market'], float(pick['milestone_line']))
                settlement = settled.get(key, {})
                if settlement.get('outcome') == 'void':
                    continue
                if settlement.get('y') not in (0, 1):
                    issues.append(f'{day} {arm}: unsettled pick {key}')
                    continue
                identity = (pick['game_tag'], pick['player'], pick['market'], pick['ou_line'], pick['side'])
                won = settlement['y'] == (1 if pick['side'] == 'over' else 0)
                cards[day][arm][identity] = pick['price'] - 1 if won else -1.
    if issues:
        return {'status': 'unreliable', 'issues': issues, 'days_replayed': sorted(cards)}
    rng = np.random.default_rng(20261201)
    names = sorted(cards)
    def roi(ds, arm):
        values = [pnl for d in ds for pnl in cards[d][arm].values()]
        return sum(values) / len(values) if values else None
    result = {}
    for arm in ev.ARMS:
        base = { (d, k): v for d in names for k, v in cards[d]['base'].items() }
        alt = { (d, k): v for d in names for k, v in cards[d][arm].items() }
        draws = []
        for _ in range(2000):
            sample = rng.choice(names, len(names))
            a, b = roi(sample, arm), roi(sample, 'base')
            if a is not None and b is not None:
                draws.append(a - b)
        result[arm] = {'n': len(alt), 'wins': sum(v >= 0 for v in alt.values()), 'roi': roi(names, arm),
                       'base_n': len(base), 'base_roi': roi(names, 'base'),
                       'shared': len(base.keys() & alt.keys()), 'base_only': len(base.keys() - alt.keys()),
                       'candidate_only': len(alt.keys() - base.keys()),
                       'roi_delta_ci95': np.quantile(draws, [.025, .975]).tolist() if draws else None}
    return {'status': 'replayed', 'arms': result}


def main():
    ledger = Path.home() / 'WongChoiData/NBA_Market_Eval/ledger'
    rows, counts = [], {}
    for path in sorted(ledger.glob('????-??-??.jsonl')):
        day = path.stem
        if day < '2026-11-03':
            continue
        with path.open() as stream:
            records = [json.loads(line) for line in stream if line.strip()]
        paired, excluded = ev.paired_legs(records, day)
        rows.extend(paired)
        counts[day] = excluded
    paired, failures = ev.walk_forward(rows)
    days = Counter(row['day'] for row in paired)
    result = {'evaluation_start': '2026-11-27', 'paired_by_day': dict(sorted(days.items())),
              'exclusions_by_day': counts, 'fit_failures': failures,
              'small_sample': len(days) < 14}
    try:
        result['logloss'] = ev.bootstrap_holm(paired)
    except ValueError as exc:
        result['logloss_error'] = str(exc)
    try:
        result['featured_replay'] = replay(rows, days, ledger)
    except (OSError, ValueError, KeyError, ImportError) as exc:
        result['featured_replay'] = {'status': 'unreliable', 'reason': str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
