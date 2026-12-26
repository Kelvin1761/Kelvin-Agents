"""EXP-20261129-10: frozen production C versus quoted B2 forward."""
import argparse
import importlib.util
import json
import math
import random
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'Horse_Racing_Dashboard/backend'))
from services.nba_tracking import _key, _verified_settlement, settle_sgm
from services.nba_latest_analysis import _review_price

spec = importlib.util.spec_from_file_location('ms2_profit_helpers', REPO / 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)
RULE = 'banker-c-ms2-v1'
EXPERIMENT = 'EXP-20261129-10'
CHECKPOINT = {'days': 60, 'bets': 150}
GRACE = 3
REPORTS = Path.home() / 'WongChoiData/NBA_Market_Eval/reports'
LEDGER = Path.home() / 'WongChoiData/NBA_Market_Eval/ledger'


def load(ledger=None, analysis=None, *, diagnostics=None, start=None):
    diagnostics = diagnostics if diagnostics is not None else {}
    diagnostics.update(skipped=[], pending=[], anomalies=[], start=None)
    ledger = Path(ledger or LEDGER)
    folders = helpers.day_folders(analysis)
    days = []
    for day, dirs in sorted(folders.items()):
        if start and day < start:   # 只供 dashboard 對照收窄；判決唔傳 start
            continue
        games = helpers.production_games(dirs, day, ledger)
        sidecars = []
        for tag, report, odds_path, published in games:
            try:
                sc = json.loads(Path(str(report) + '.market_legs.json').read_text())
                if sc.get('sgm_rule') == RULE:
                    sidecars.append((tag, sc, odds_path, datetime.fromisoformat(published.replace('Z', '+00:00'))))
            except (OSError, ValueError, TypeError):
                continue
        if not sidecars:
            continue
        if not diagnostics['start']:
            diagnostics['start'] = day
        outcomes = {}
        path = ledger / f'{day}.jsonl'
        if path.exists():
            with path.open() as f:
                for line in f:
                    try:
                        row = json.loads(line)
                        if row.get('target_date') == day and row.get('row_type') == 'settlement' and row.get('outcome') in ('hit', 'miss', 'void') and _verified_settlement(row):
                            outcomes.setdefault(_key(row.get('game_tag'), row), row)
                    except (ValueError, TypeError):
                        continue
        arms = {'live': [], 'shadow': []}
        attempts = {'live': [], 'shadow': []}
        versions = set()
        waiting = False
        for tag, sc, odds_path, published in sidecars:
            try:
                odds = json.loads(odds_path.read_text())
            except (OSError, ValueError):
                diagnostics['skipped'].append({'day': day, 'reason': f'missing odds: {tag}'})
                continue
            candidates = sc.get('review_candidates') or []
            ids = {_key(tag, leg): leg.get('probability_model_id') for leg in sc.get('legs') or []}
            versions |= helpers.model_versions(ids.values())
            for arm, candidate in (('live', candidates[0] if candidates else None),
                                   ('shadow', (sc.get('selection_diagnostics') or {}).get('research_shadow'))):
                if not isinstance(candidate, dict):
                    attempts[arm].append({'quoted': False, 'version': helpers.ticket_version(ids.values(), ids.values())})
                    continue
                price, _ = _review_price(candidate, odds)
                try:
                    captured = datetime.fromisoformat(candidate['sgm_quote']['captured_at'].replace('Z', '+00:00'))
                    if captured > published:
                        price = None
                except (TypeError, ValueError, KeyError):
                    price = None
                legs = candidate.get('legs') or []
                keys = [_key(tag, {**leg, 'stat': leg.get('category') or leg.get('market')}) for leg in legs]
                version = helpers.ticket_version([ids.get(key) for key in keys], ids.values())
                eligible = price is not None and price >= 2 and 2 <= len(legs) <= 4
                product = math.prod(l.get('price', 0) for l in legs)
                attempts[arm].append({'version': version, 'quoted': eligible, 'price': price, 'ratio': price / product if price and product else None})
                if not eligible:
                    continue
                rows = [outcomes.get(key, {}) for key in keys]
                timely_rows = [row if helpers.grace_state(row, day, GRACE) == 'timely' else {} for row in rows]
                states = [{'hit': 'won', 'miss': 'lost', 'void': 'void'}.get(row.get('outcome'), 'pending') for row in timely_rows]
                state, profit = ('pending', None) if 'pending' in states else settle_sgm(price, states)
                if state == 'pending':
                    if any(helpers.grace_state(row, day, GRACE) == 'late' for row in rows):
                        diagnostics['skipped'].append({'day': day, 'reason': 'unsettled slip dropped after grace'})
                    else:
                        waiting = True
                    continue
                if state in ('won', 'lost'):
                    if version is None:   # 混合版本或者冇 ID：報異常，唔計入任何一個版本
                        diagnostics['anomalies'].append({'day': day, 'game_tag': tag, 'arm': arm, 'reason': '一張注混合模型版本或者冇模型 ID',
                                                         'model_ids': sorted({str(ids.get(key)) for key in keys})})
                    arms[arm].append({'pnl': profit, 'win': state == 'won', 'leg_hits': states.count('won'), 'leg_n': len(states),
                                      'version': version, 'tag': tag, 'legs': legs})   # tag/legs: additive keys for EXP-20261202-03 SGM_AV
        if waiting and helpers.grace_state({}, day, GRACE) == 'pending':
            diagnostics['pending'].append(day)
            break
        if waiting:
            diagnostics['skipped'].append({'day': day, 'reason': 'unsettled slips dropped after grace'})
        days.append({'day': day, **arms, 'attempts': attempts, 'versions': versions})
    return days


def progress(days):
    used = []
    bets = 0
    for day in days:
        used.append(day)
        bets += len(day['live'])
        if len(used) >= CHECKPOINT['days'] and bets >= CHECKPOINT['bets']:
            break
    return {'days': len(used), 'bets': bets, 'available_days': len(days),
            'available_bets': sum(len(d['live']) for d in days), 'checkpoint': CHECKPOINT.copy(),
            'ready': len(used) >= CHECKPOINT['days'] and bets >= CHECKPOINT['bets']}


def roi(days, arm):
    rows = [r['pnl'] for d in days for r in d[arm]]
    return sum(rows) / len(rows) if rows else None


def judge(days):
    used = days[:progress(days)['days']]
    rng = random.Random(20261129)
    draws = defaultdict(list)
    for _ in range(2000):
        sample = [rng.choice(used) for _ in used]
        a, b = roi(sample, 'live'), roi(sample, 'shadow')
        if a is not None: draws['live'].append(a)
        if b is not None: draws['shadow'].append(b)
        if a is not None and b is not None: draws['delta'].append(a - b)
    def ci(key):
        values = sorted(draws[key])
        return [values[int(.025 * len(values))], values[int(.975 * len(values))-1]] if values else [None, None]
    a, b = roi(used, 'live'), roi(used, 'shadow')
    bounds = ci('delta')
    verdict = ('insufficient' if a is None or b is None or bounds[0] is None else
               'improved' if bounds[0] > 0 else 'worse' if bounds[1] < 0 else 'no_difference')
    secondary = {}
    for arm in ('live', 'shadow'):
        rows = [r for d in used for r in d[arm]]
        attempts = [r for d in used for r in d['attempts'][arm]]
        quoted = [r for r in attempts if r.get('quoted')]
        ratios = [r['ratio'] for r in quoted if r.get('ratio') is not None]
        legs = sum(r['leg_n'] for r in rows)
        secondary[arm] = {'bets': len(rows), 'roi': roi(used, arm), 'ci95': ci(arm),
                          'quote_rate': len(quoted)/len(attempts) if attempts else None,
                          'mean_quote': sum(r['price'] for r in quoted)/len(quoted) if quoted else None,
                          'hit_rate': sum(r['win'] for r in rows)/len(rows) if rows else None,
                          'leg_hit_rate': sum(r['leg_hits'] for r in rows)/legs if legs else None,
                          'quote_to_product': sum(ratios)/len(ratios) if ratios else None}
    return {'days': len(used), 'n_bets': sum(len(d['live']) for d in used),
            'primary_delta': a-b if a is not None and b is not None else None,
            'ci95': bounds, 'verdict': verdict, 'secondary': secondary}


def split(days):
    """模型版本 → 嗰個版本嘅日子（SC 判決同計數都只可以用呢個，唔可以用未分段嘅 days）。"""
    return [(v, [{**d, 'attempts': {arm: [r for r in rows if r.get('version') == v] for arm, rows in d['attempts'].items()}}
                 for d in part]) for v, part in helpers.segments(days, ('live', 'shadow'))]


def status(ledger=None, analysis=None, *, days=None):
    details = {}
    loaded = load(ledger, analysis, diagnostics=details) if days is None else days
    return {'SC': helpers.segment_status(split(loaded), progress, details)}


def evaluate(ledger=None, analysis=None, out_dir=None, *, force=False, only=None, days=None, version=None):
    """version 冇畀 = 現役模型版本。舊嘅唔分版本凍結檔如果存在就照讀，唔會重判。"""
    if only and only != 'SC': return {}
    path = Path(out_dir or REPORTS) / f'{EXPERIMENT}-SC-result.json'
    if path.is_file() and not force: return {'SC': json.loads(path.read_text())}
    parts = None
    if version is None:
        parts = split(load(ledger, analysis) if days is None else days)
        version = parts[-1][0] if parts else None
    if version:
        path = helpers.segment_path(path.parent, EXPERIMENT, 'SC', version)
        if path.is_file() and not force: return {'SC': json.loads(path.read_text())}
    if parts is None:
        parts = split(load(ledger, analysis) if days is None else days)
    days = dict(parts).get(version, [])
    state = progress(days)
    if not state['ready']: return {'SC': {'status': 'not_ready', 'progress': state}}
    result = {'experiment': EXPERIMENT, 'test': 'SC', 'probability_model_id': version, 'evaluated_at': datetime.now(timezone.utc).isoformat(),
              'start': days[0]['day'], 'progress': state, **judge(days)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    return {'SC': result}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('status', 'evaluate'))
    parser.add_argument('--out', type=Path)
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    print(json.dumps(status() if args.mode == 'status' else evaluate(out_dir=args.out, force=args.force), indent=1))

if __name__ == '__main__': main()
