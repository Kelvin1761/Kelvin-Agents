"""HKJC Benter place shadow primitives; not yet connected to production."""
from __future__ import annotations

import math
import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

import hkjc_benter_stage2 as win
from hkjc_result_position import result_position, is_unsealed_withdrawal, settlement_conflict

_SHARED = Path(__file__).resolve().parents[2] / 'shared_racing' / 'scripts'
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))
import devig

PROTOCOL = 'hkjc-benter-place-v1'
CODE_VERSION = 'hkjc-place-code-v2'  # v2（I199）：收 1.0 位置賠率
PLACE_V2_SWITCH_DAY = '2026-12-26'  # 早過呢日嘅場次唔補封、唔擬合、唔判決


def places(field_size: int) -> int:
    if isinstance(field_size, bool) or not isinstance(field_size, int) or field_size < 4:
        raise ValueError('place market requires at least four runners')
    return 2 if field_size <= 6 else 3


def select_quote(history: dict, race: int, start, *, cutoff=None):
    # Select the same latest eligible snapshot as WIN, then demand both pools sell.
    quote = win.select_quote(history, race, start, cutoff=cutoff)
    if quote is None or quote['pool'].get('place_status') != 'START_SELL':
        return None
    return quote


def market_probs(pool: dict, runners: list[str]) -> dict[str, float]:
    k = places(len(runners))
    quotes = pool.get('runners')
    if len(set(runners)) != len(runners) or not isinstance(quotes, dict) or set(quotes) != set(runners):
        raise ValueError('missing_or_invalid_pla_price')
    prices = [quotes[n].get('place') if isinstance(quotes[n], dict) else None for n in runners]
    # 馬會位置賠率最低就係 1.0（保本），係真價唔係壞數據；v1 見到就成場剔走，偏走有大熱門嘅場次（I199）。
    # 去水工具只收大過 1 嘅數，用緊貼 1 嘅值代入，比例唔變。
    prices = [math.nextafter(1.0, 2.0) if type(p) in (int, float) and p == 1 else p for p in prices]
    if any(not win.valid_price(p) for p in prices):
        raise ValueError('missing_or_invalid_pla_price')
    result = devig.proportional(prices, target_sum=k, allow_underround=True)
    if any(not 0 < p < 1 for p in result.probabilities):
        raise ValueError('market probabilities outside open interval')
    return dict(zip(runners, result.probabilities))


def model_probabilities(model, races, target_day, model_id, abilities):
    current = model.current_model_races(races, 'hkjc', model_id, None)
    k = places(len(abilities))
    params = (model.top2_params_before(current, target_day, 'hkjc') if k == 2
              else model.params_before(current, target_day, 'hkjc'))
    if (params.get('status') != 'ok' or params.get('n_days', 0) < 20 or
            not params.get('fit_until') or params['fit_until'] >= target_day):
        raise ValueError('insufficient strictly prior same-model training')
    values = list(abilities.values())
    if any(not math.isfinite(float(x)) for x in values):
        raise ValueError('invalid ability')
    probs = (model.top2_probs(values, params) if k == 2
             else model.top3_probs(values, params, 'hkjc'))
    return dict(zip(abilities, map(float, probs)))


def combine(f, pi, alpha, beta, k):
    if (set(f) != set(pi) or places(len(f)) != k or
            not all(math.isfinite(x) for x in (alpha, beta)) or
            any(not math.isfinite(v) or not 0 < v < 1 for d in (f, pi) for v in d.values()) or
            abs(sum(pi.values()) - k) > 1e-6):
        raise ValueError('invalid probabilities or coefficients')
    if alpha == 0 and beta == 1:
        return dict(pi)
    names = list(pi)
    z = [alpha * math.log(f[n] / (1-f[n])) + beta * math.log(pi[n] / (1-pi[n])) for n in names]
    def sigmoid(x):
        return 1 / (1 + math.exp(-max(-700, min(700, x))))
    lo, hi = -max(z) - 100, -min(z) + 100
    for _ in range(100):
        mid = (lo + hi) / 2
        if sum(sigmoid(x + mid) for x in z) < k:
            lo = mid
        else:
            hi = mid
    return {n: sigmoid(x + (lo + hi) / 2) for n, x in zip(names, z)}


def match_result(runners, results, k):
    if places(len(runners)) != k:
        raise ValueError('incorrect places')
    if any(not str(n).isdigit() or not isinstance(name, str) or not name.strip()
           for n, name in runners.items()):
        raise ValueError('invalid runner identities')
    matched = {}
    for row in results:
        number, name, status = str(row.get('number', '')), row.get('name'), row.get('status')
        if status not in ('finished', 'scratched'):
            raise ValueError('unknown runner status')
        if (number in matched or number not in runners or not isinstance(name, str)
                or win.normalize_horse_name(name) != win.normalize_horse_name(runners[number])):
            raise ValueError('runner identity mismatch')
        matched[number] = row
    if set(matched) != set(runners):
        raise ValueError('runner field changed')
    if any(row['status'] == 'scratched' for row in matched.values()):
        return None
    if not any(row.get('placing') == 1 for row in results):
        raise win.UnsettledRace('missing winner')
    placed = [str(row['number']) for row in results
              if isinstance(row.get('placing'), int) and not isinstance(row['placing'], bool)
              and 0 < row['placing'] <= k]
    if len(set(placed)) < k:
        raise ValueError('missing placed runners')
    return placed


def official_placed(root, seal):
    """Recompute the placed identities from this meeting's official results."""
    day, venue = seal['date'], seal['venue']
    if date.fromisoformat(day).isoformat() != day or not isinstance(venue, str) or not venue or '/' in venue or '\\' in venue or '..' in venue:
        raise ValueError('invalid meeting identity')
    meeting = Path(root) / f'{day}_{venue}'
    files = sorted(meeting.glob('*全日賽果.json'))
    if len(files) != 1:
        raise ValueError('missing or ambiguous official results')
    race = json.loads(files[0].read_text(encoding='utf-8')).get(str(seal['race']))
    if not win.is_confirmed_race(race, day, venue, seal['race']):
        raise ValueError('unconfirmed official race')
    normalized = []
    for row in race.get('results', []):
        if is_unsealed_withdrawal(row, [x['name'] for x in seal['runners']]):
            continue
        pos = str(row.get('pos', '')).strip()
        placing = result_position(pos)
        normalized.append({'number': str(row.get('horse_no', '')).strip(), 'name': row.get('horse_name'),
                           'status': 'finished' if placing is not None else win.result_status(pos), 'placing': placing})
    names = {str(x['no']): x['name'] for x in seal['runners']}
    if len(names) != len(seal['runners']):
        raise ValueError('duplicate sealed runners')
    placed = match_result(names, normalized, seal['k'])
    if placed is None:
        raise ValueError('official scratch')
    return {n: win.normalize_horse_name(names[n]) for n in placed}


def verify_settlement(root, seal, result):
    if seal.get('arm') != 'hkjc_pla_t10' or result.get('arm') != 'hkjc_pla_t10':
        raise ValueError('place_settle_error: wrong arm')
    actual = official_placed(root, seal)
    rows = result['placed']
    recorded = {str(x['no']): win.normalize_horse_name(x['name']) for x in rows}
    if len(recorded) != len(rows) or actual != recorded:
        raise ValueError('place_settle_error: official placed set mismatch')
    return set(actual)


def fit_records(records, target_day, model_version, root):
    """Fit only unconflicted, same-contract settled place races."""
    key = lambda r: (r.get('date'), r.get('venue'), str(r.get('race')))
    grouped = defaultdict(list)
    for record in records:
        if record.get('arm') == 'hkjc_pla_t10' and record.get('kind') in ('place_seal', 'place_result', 'place_void', 'place_settle_error'):
            grouped[key(record)].append(record)
    history = []
    for row in records:
        if (row.get('kind') != 'place_seal' or row.get('arm') != 'hkjc_pla_t10'
                or row.get('protocol') != PROTOCOL or row.get('code_version') != CODE_VERSION
                or row.get('model_version') != model_version or row.get('date', '') >= target_day
                or row.get('date', '') < PLACE_V2_SWITCH_DAY
                or len([r for r in grouped[key(row)] if r.get('kind') == 'place_seal']) != 1):
            continue
        try:
            events = grouped[key(row)]
            results = [r for r in events if r.get('kind') == 'place_result']
            if len(results) != 1 or settlement_conflict(events, 'place_'):
                continue
            runners = row['runners']
            placed = verify_settlement(root, row, results[0])
            history.append({'day': row['date'], 'k': row['k'],
                            'f': {str(x['no']): x['f'] for x in runners},
                            'pi': {str(x['no']): x['pi'] for x in runners},
                            'placed': sorted(placed)})
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            continue
    return coefficients(history, [x['day'] for x in history], target_day)


def compute_stage2(arm, meeting, race, cutoff):
    """Compute PLA from supplied evidence; never write or discover files."""
    if arm != 'hkjc_pla_t10':
        raise ValueError('invalid arm')
    scored = race['scored']
    model_version = meeting['model_version']
    if any(x['model_id'] != model_version or not x['name'] for x in scored.values()):
        raise ValueError('invalid model field or version')
    names = {str(n): x['name'] for n, x in scored.items()}
    k = places(len(names))
    if len(set(names.values())) != len(names):
        raise ValueError('duplicate names')
    try:
        f = model_probabilities(meeting['model'], meeting['prior'], meeting['day'], model_version,
                                {str(n): x['ability'] for n, x in scored.items()})
    except ValueError as exc:
        if not meeting.get('allow_uncalibrated') or str(exc) != 'insufficient strictly prior same-model training':
            raise
        f = None
    quote = select_quote(meeting['history'], int(race['number']), race['post'], cutoff=cutoff)
    if quote is None or race['created'] > win.timestamp(quote['captured_at']):
        raise ValueError('no quote after snapshot and before cutoff')
    pi = market_probs(quote['pool'], list(names))
    coef = meeting['coef']
    p = (combine(f, pi, coef['alpha'], coef['beta'], k) if f is not None else
         dict(pi) if coef['alpha'] == 0 and coef['beta'] == 1 else None)
    delta = None
    if f is not None:
        n = next(iter(names))
        logit = lambda x: math.log(x / (1 - x))
        delta = logit(p[n]) - coef['alpha'] * logit(f[n]) - coef['beta'] * logit(pi[n])
    return {'names': names, 'f': f, 'pi': pi, 'p': p, 'quote': quote, 'k': k, 'delta': delta}


def run_for_meeting(meeting, day, venue, output, races, model, data_root, *, report=None):
    """Seal and settle independently of WIN."""
    from wongchoi_paths import SnapshotArchiveOffline
    records = win._read_records(output)
    existing = {(r.get('date'), r.get('venue'), str(r.get('race'))) for r in records
                if r.get('kind') == 'place_seal'}
    todo = [(n, x) for n, x in races.items() if (day, venue, n) not in existing and day >= PLACE_V2_SWITCH_DAY]
    if todo:
        try:
            history = __import__('json').loads((meeting / 'HKJC_Odds_History.json').read_text(encoding='utf-8'))
            win.validate_history(history, day, venue)
            model_version = model.model_id('hkjc')
            prior, _ = model.collect('hkjc', model.default_root('hkjc') if data_root is None else Path(data_root), until=day, fail_offline=True, legacy_snapshot=True)
            prior = [r for r in prior if r['date'] < day]
            coef = fit_records(records, day, model_version, data_root if data_root is not None else model.default_root('hkjc'))
        except (OSError, ValueError, KeyError, TypeError, SnapshotArchiveOffline):
            todo = []
    for number, snapshots in todo:
        try:
            post = snapshots[0][1]
            quote = select_quote(history, int(number), post)
            selected = win.select_scoring_snapshot(snapshots, quote)
            if selected is None:
                raise ValueError('no scoring snapshot before quote')
            created, post, logic, manifest_path, logic_bytes = selected
            scored = model._hkjc_logic_rows(logic.parent, int(number), verified_bytes=logic_bytes)
            from datetime import timedelta
            computed = compute_stage2('hkjc_pla_t10',
                {'model': model, 'model_version': model_version, 'prior': prior, 'day': day,
                 'history': history, 'coef': coef},
                {'scored': scored, 'number': number, 'post': post, 'created': created}, post - timedelta(minutes=10))
            names, f, pi, p, quote, k, delta = (computed[x] for x in ('names', 'f', 'pi', 'p', 'quote', 'k', 'delta'))
            row = {'kind': 'place_seal', 'arm': 'hkjc_pla_t10', 'protocol': PROTOCOL,
                   'code_version': CODE_VERSION, 'date': day, 'venue': venue, 'race': int(number),
                   'model_version': model_version, 'k': k, **coef, 'delta': delta,
                   'snapshot_path': str(logic.parent.resolve()), 'snapshot_sha256': win.hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                   'snapshot_ts': created.isoformat(), 'post_time': post.isoformat(),
                   'quote_path': str((meeting / 'HKJC_Odds_History.json').resolve()),
                   'quote_sha256': quote['sha256'], 'quote_ts': quote['captured_at'],
                   'runners': [{'no': n, 'name': names[n], 'f': f[n], 'pi': pi[n], 'p': p[n]} for n in names]}
            win._append_event(output, row)
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            if report is not None:
                report['skipped'].append({'race': int(number), 'arm': 'hkjc_pla_t10', 'reason': str(exc)})
            continue
    result_files = sorted(meeting.glob('*全日賽果.json'))
    if not result_files:
        return
    try:
        results = __import__('json').loads(result_files[0].read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return
    for seal in win._read_records(output):
        if seal.get('kind') != 'place_seal' or seal.get('arm') != 'hkjc_pla_t10' or seal.get('date') != day or seal.get('venue') != venue:
            continue
        event = {'arm': 'hkjc_pla_t10', 'date': day, 'venue': venue, 'race': int(seal['race'])}
        try:
            race = results.get(str(seal['race']))
            if not win.is_confirmed_race(race, day, venue, seal['race']):
                raise ValueError('unconfirmed official race')
            normalized = []
            for x in race.get('results', []):
                if is_unsealed_withdrawal(x, [r['name'] for r in seal['runners']]):
                    continue
                pos = str(x.get('pos', '')).strip()
                placing = result_position(pos)
                normalized.append({'number': str(x.get('horse_no', '')).strip(), 'name': x.get('horse_name'),
                                   'status': 'finished' if placing is not None else win.result_status(pos), 'placing': placing})
            placed = match_result({str(x['no']): x['name'] for x in seal['runners']}, normalized, seal['k'])
            if placed is None:
                win._append_event(output, {'kind': 'place_void', **event, 'reason': 'scratched_after_seal'})
            else:
                win._append_event(output, {'kind': 'place_result', **event,
                    'placed': [{'no': x['number'], 'name': x['name']} for x in normalized if x['number'] in placed]})
        except win.UnsettledRace:
            continue
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            win._append_event(output, {'kind': 'place_settle_error', **event, 'reason': str(exc)})


def coefficients(history, prior_days, target_day):
    """Fit race-mean binary loss from prior settled days, refitting every seven."""
    from datetime import date, timedelta
    target = date.fromisoformat(target_day)
    days = sorted(set(prior_days))
    if any(date.fromisoformat(d) >= target for d in days):
        raise ValueError('calendar must be strictly prior')
    warmup = {'alpha': 0.0, 'beta': 1.0, 'version': 'warmup', 'fit_until': (target - timedelta(days=1)).isoformat()}
    if len(days) < 20:
        return warmup
    count = 20 + ((len(days) - 20) // 7) * 7
    train = [r for r in history if r['day'] in days[:count]]
    fit_until = days[count - 1]
    if len({r['day'] for r in train}) < 20:
        return {**warmup, 'version': 'insufficient_fit', 'fit_until': fit_until}
    from scipy.optimize import minimize
    def loss(x):
        total = 0.0
        for row in train:
            p = combine(row['f'], row['pi'], float(x[0]), float(x[1]), row['k'])
            placed = set(row['placed'])
            if len(placed) < row['k'] or not placed.issubset(p):
                raise ValueError('ambiguous placement')
            total -= sum(math.log(max(1e-15, v if n in placed else 1-v))
                         for n, v in p.items()) / len(p)
        return total / len(train)
    result = minimize(loss, [0.0, 1.0], method='BFGS')
    if not result.success or not all(math.isfinite(float(v)) for v in result.x):
        raise ValueError('MLE did not converge')
    return {'alpha': float(result.x[0]), 'beta': float(result.x[1]),
            'version': f'mle-{fit_until}', 'fit_until': fit_until}
