"""Replay the frozen cumulative-tier calibration from verified pre-forward data.

Uses the same sealed snapshot, duplicate-leg, settlement and median gates as explore.py.
Read only: never writes snapshots, settlements, model state or a holdout.
"""
import importlib.util
import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location('nba_featured_v2_backtest', ROOT / 'docs/experiments/patches/nba_featured_v2/backtest.py')
v2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v2)
from services.nba_tracking import _key, _verified_settlement

START, END = date(2026, 11, 11), date(2026, 12, 20)
STATS = {'pts': 'PTS', 'reb': 'REB', 'ast': 'AST', 'fg3m': 'FG3M'}


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def before_cutoff(row):
    try:
        stamp = datetime.fromisoformat(row['settled_at'].replace('Z', '+00:00'))
        return stamp.utcoffset() is not None and stamp < datetime(2026, 12, 22, tzinfo=ZoneInfo('Australia/Sydney'))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def main():
    totals = {tier: [0, 0, 0.0] for tier in (1, 2, 3)}
    missing = []
    for offset in range((END - START).days + 1):
        day = (START + timedelta(days=offset)).isoformat()
        snapshot = v2.snapshot(day)
        if not snapshot:
            missing.append(day)
            continue
        folder, manifest = snapshot
        entries = {entry['name']: entry for entry in manifest['files']}
        settlements, excluded = {}, set()
        path = v2.LEDGER / (day + '.jsonl')
        if path.exists():
            for line in path.open():
                if '"settlement"' not in line and '"no_prediction"' not in line:
                    continue
                row = json.loads(line)
                if row.get('target_date') != day:
                    continue
                if row.get('row_type') == 'no_prediction':
                    excluded.add(row.get('game_tag'))
                elif row.get('row_type') == 'settlement' and row.get('outcome') in ('hit', 'miss', 'void') and before_cutoff(row) and _verified_settlement(row):
                    settlements.setdefault(_key(row.get('game_tag'), row), row)
        if None in excluded:
            continue
        for tag in manifest.get('game_tags', []):
            if tag in excluded or tag in manifest.get('blocked_game_tags', []):
                continue
            names = [f'Game_{tag}_Full_Analysis.md', f'Game_{tag}_Full_Analysis.md.market_legs.json', f'Sportsbet_Odds_{tag}.json']
            for name in names:
                path = folder / name
                entry = entries[name]
                if not path.is_file() or path.stat().st_size != entry['bytes'] or v2.sha(path) != entry['sha256']:
                    raise ValueError(f'seal failure {day} {tag} {name}')
            side = json.loads((folder / names[1]).read_text())
            odds = json.loads((folder / names[2]).read_text())
            if datetime.fromisoformat(manifest['created_at']) >= datetime.fromisoformat(odds['event_start_time'].replace('Z', '+00:00')):
                continue
            grouped = defaultdict(list)
            for leg in side.get('legs', []):
                grouped[_key(tag, leg)].append(leg)
            for key, legs in grouped.items():
                if len(legs) != 1:
                    continue
                leg = legs[0]
                line, price, probability, market = (leg.get(k) for k in ('line', 'price', 'p_final', 'market'))
                if (market not in STATS or leg.get('side', 'over') != 'over' or not number(line)
                        or not float(line).is_integer() or not number(price) or price <= 1
                        or not number(probability) or not 0 <= probability <= 1):
                    continue
                buffer = v2.signed_buffer({'player': leg.get('player'), 'market': market,
                                           'ou_line': line, 'side': 'over'}, side['legs'])
                if buffer is None or v2.nb_median(line + buffer, STATS[market]) <= line:
                    continue
                outcome = settlements.get(key)
                if not outcome or outcome.get('outcome') == 'void':
                    continue
                hit = int(outcome['actual'] >= line)
                if (outcome['outcome'] == 'hit') != bool(hit):
                    continue
                for tier in totals:
                    if buffer >= tier:
                        totals[tier][0] += 1
                        totals[tier][1] += hit
                        totals[tier][2] += probability
    for tier, (n, hits, p_sum) in totals.items():
        print(f'>={tier}: n={n}, hits={hits}, p_sum={p_sum:.4f}, adjustment={(hits-p_sum)/n:.15f}')
    print('missing:', ', '.join(missing))


if __name__ == '__main__':
    main()
