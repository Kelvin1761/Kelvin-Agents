"""AU exotic research primitives.

Lambdas are fitted to same-day early-market pi; at runtime they apply to
combined win p. This module does not schedule, publish, or place bets.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import tempfile
import math
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

_SHARED = Path(__file__).resolve().parents[3] / 'shared_racing' / 'scripts'
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))
import devig
from exotic_probability import fit_lambdas, ipf, joint, project_top2, project_top3
import au_early_prices as early
import au_benter_stage2 as stage2
import model_probability


def early_market(path, day, race, numbers):
    """Use eval.py's same-day latest pre-10:30 snapshot and power devig."""
    import json
    try:
        choices = []
        for snap in json.loads(Path(path).read_text()).get('snapshots', []):
            try:
                dt = datetime.fromisoformat(snap['captured_at'].replace('Z', '+00:00'))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=ZoneInfo('Australia/Sydney'))
                if early.before_cutoff(dt, day):
                    choices.append(dt)
            except (KeyError, ValueError, TypeError):
                continue
        if not choices or max(choices).astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() != day:
            return None
        quotes = early.early_prices(Path(path), day).get(str(race), {})
        if set(quotes) != {str(n) for n in numbers}:
            return None
        odds = [quotes[str(n)] for n in numbers]
        if not all(math.isfinite(x) for x in odds):
            return None
        return np.asarray(devig.power(odds).probabilities)
    except (OSError, ValueError, TypeError, KeyError):
        return None


def match_result(field, results):
    """Require a unique, complete number AND normalized-name identity match."""
    def identity(row):
        return str(row.get('horse_no', row.get('n', ''))), stage2.normalise_name(str(row.get('horse_name', row.get('name', '')) or ''))
    left = [identity(row) for row in field]
    right = [identity(row) for row in results]
    for identities in (left, right):
        if (any(not n or not name for n, name in identities)
                or len({n for n, _ in identities}) != len(identities)
                or len({name for _, name in identities}) != len(identities)):
            return None
    if set(left) != set(right):
        return None
    by_identity = dict(zip(right, results))
    return [{'n': n, 'name': row.get('horse_name', row.get('name')),
             'pos': by_identity[(n, name)].get('placing', by_identity[(n, name)].get('pos'))}
            for row, (n, name) in zip(field, left)]


def fit_before(races, day, odds_index):
    """Fit only races with separately supplied prediction field and results."""
    date.fromisoformat(day)
    train, counts = [], {'prior_races': 0, 'identity_mismatch': 0, 'invalid_result': 0, 'unpriced': 0}
    for race in races:
        if not ('2026-08-05' <= race['date'] < day):
            continue
        counts['prior_races'] += 1
        rows = match_result(race.get('field', []), race.get('results', []))
        if rows is None or not rows:
            counts['identity_mismatch'] += 1
            continue
        try:
            numbers = [str(r['n']) for r in rows]
            pos = [int(r['pos']) for r in rows]
            if (len(rows) < 4 or any(pos.count(i) != 1 for i in range(1, 5))
                    or any(p < 1 for p in pos) or len(set(pos)) != len(pos)):
                raise ValueError('invalid result')
            order = [pos.index(i) for i in range(1, 5)]
        except (KeyError, TypeError, ValueError):
            counts['invalid_result'] += 1
            continue
        path = odds_index.get(race['meeting'])
        pi = early_market(path, race['date'], race['race'], numbers) if path else None
        if pi is None:
            counts['unpriced'] += 1
            continue
        train.append({'x': np.log(pi), 'n': len(rows), 'order': order, 'date': race['date']})
    result = {'n': len(train), 'n_races': len(train), 'coverage': counts}
    if not train:
        return {**result, 'status': 'not_converged'}
    try:
        values = fit_lambdas(train, 1., places=4)
    except RuntimeError:
        return {**result, 'status': 'not_converged'}
    return {**result, 'status': 'ok', 'fit_until': max(r['date'] for r in train),
            'lambda2': values[0], 'lambda3': values[1], 'lambda4': values[2],
            'meta': 'λ 用早價 π 擬合；runtime 套喺合併 p'}


def historical_races(root, day, coverage=None):
    coverage = coverage if coverage is not None else {}
    core = model_probability._core()
    races = []
    for meeting in model_probability.meeting_list('au', root):
        if not ('2026-08-05' <= meeting.name[:10] < day):
            continue
        result_file = core.find_existing_results_file('au', meeting)
        if not result_file:
            coverage['meetings_no_results'] = coverage.get('meetings_no_results', 0) + 1
            continue
        snap, created, cutoff = core.select_prerace_snapshot(meeting, 'au')
        if not snap or not created or not cutoff:
            coverage['meetings_no_snapshot'] = coverage.get('meetings_no_snapshot', 0) + 1
            continue
        fields = core.load_prediction_rows(Path(snap), 'au')
        for number, result in core.load_structured_results('au', result_file).items():
            scratches = {str(n) for n in result.get('scratched_horse_numbers', [])}
            field = [r for r in fields.get(number, []) if str(r.get('horse_no')) not in scratches]
            results = [r for r in result.get('results', []) if str(r.get('horse_no')) not in scratches]
            races.append({'date': meeting.name[:10], 'meeting': meeting.name, 'race': number,
                          'field': field, 'results': results})
    return races


def cached_fit(day, root, control_root=None):
    date.fromisoformat(day)
    control = Path(control_root or os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData' / 'WongChoiControl')
    path = control / 'au_exotic_lambda' / (day + '.json')
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in
              (Path(__file__), _SHARED / 'exotic_probability.py')}
    key = {'day': day, 'code_hash': hashes}
    try:
        cached = json.loads(path.read_text())
        if cached.get('key') == key and cached.get('status') in ('ok', 'not_converged'):
            return cached
    except (OSError, ValueError, AttributeError):
        pass
    source_coverage = {}
    races = historical_races(root, day, source_coverage)
    result = {**fit_before(races, day, early.odds_index(root)), 'key': key}
    result['coverage'].update(source_coverage)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.lambda-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(result, out, ensure_ascii=False, allow_nan=False)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return result


def probabilities(numbers, win, place, fit, meeting_date, *, place_k=None):
    """Calculate ordered and unordered combinations for a strictly prior fit."""
    if date.fromisoformat(fit['fit_until']) >= date.fromisoformat(meeting_date):
        raise ValueError('fit must be strictly prior')
    numbers = list(numbers)
    p = np.asarray(win, dtype=float)
    n = len(numbers)
    if (n < 4 or len(set(numbers)) != n or p.shape != (n,) or
            not np.all(np.isfinite(p)) or np.any(p <= 0) or
            not math.isclose(float(p.sum()), 1, abs_tol=1e-9)):
        raise ValueError('invalid win probabilities')
    gs = [float(fit[f'lambda{i}']) for i in (2, 3, 4)]
    if not all(math.isfinite(x) and 0 <= x <= 2 for x in gs):
        raise ValueError('invalid lambdas')
    if place is not None and place_k not in (2, 3):
        raise ValueError('place_k must identify the place market')
    result = {}
    for k, label in ((2, 'exacta'), (3, 'trifecta'), (4, 'first4')):
        order, weights = joint(p, *gs[:k-1])
        if place is not None and k == place_k:
            top = np.asarray(place, dtype=float)
            if top.shape != (n,) or not np.all(np.isfinite(top)) or np.any(top < 0) or np.any(top > 1):
                raise ValueError('invalid place probabilities')
            target = (project_top2 if k == 2 else project_top3)(top, p)
            weights = ipf(order, weights, p, target)
        result[label] = {tuple(numbers[i] for i in row): float(v) for row, v in zip(order, weights)}
    result['quinella'] = {}
    for a, b in itertools.combinations(numbers, 2):
        result['quinella'][(a, b)] = result['exacta'][(a, b)] + result['exacta'][(b, a)]
    return result


def top_five(distribution):
    return [{'combination': key, 'probability': p, 'fair_odds': 1 / p,
             'indicative_odds': 1 + .8 / p}
            for key, p in sorted(distribution.items(), key=lambda x: (-x[1], x[0]))[:5] if p > 0]


# Process-local caches are isolated by data root and by the code that produces them.
_DAILY = {}
_FITS = {}


def _cache_key(day, root):
    files = (Path(__file__), Path(stage2.__file__), Path(model_probability.__file__),
             _SHARED / 'exotic_probability.py', _SHARED / 'devig.py')
    digest = hashlib.sha256(b''.join(p.read_bytes() for p in files)).hexdigest()
    return day, str(Path(root).resolve()), digest


def _daily_context(day, root, log_root):
    key = _cache_key(day, root)
    if key not in _DAILY:
        history, _ = model_probability.collect('au', root, until=day, fail_offline=True)
        model = model_probability.model_id('au')
        prior = model_probability.current_model_races(history, 'au', model, model_probability.au_model_epoch())
        _DAILY[key] = {'day': day, 'prior': prior,
                       'params': model_probability.params_before(prior, day, 'au', warmup=20),
                       'predictions': stage2._read_rows(root / 'AU_Benter_Stage2.jsonl'),
                       'results': stage2._read_rows(root / 'AU_Benter_Stage2_Results.jsonl'),
                       'log_root': log_root, 'model_version': model, '_place_params': {}}
    return _DAILY[key]


def _daily_fit(day, root):
    key = _cache_key(day, root)
    if key not in _FITS:
        _FITS[key] = cached_fit(day, root)
    return _FITS[key]


def _valid_price(value):
    try:
        return not isinstance(value, bool) and math.isfinite(float(value)) and float(value) > 1
    except (TypeError, ValueError, OverflowError):
        return False


def race_exotics(meeting_dir, race_no, now):
    """Preview using a sealed quote, falling back to its priced field."""
    from au_racing_engine.market_reference import places_paid
    meeting_dir = Path(meeting_dir)
    day = meeting_dir.name[:10]
    result = {'status': 'unavailable', 'source': None, 'lambdas': None, 'runners': [],
              'Q': None, 'Duet': None, 'Exacta': None, 'Trifecta': None, 'First4': None}
    if now.tzinfo is None or now.utcoffset() is None or now.astimezone(early.SYD).date().isoformat() != day:
        raise ValueError('now must be timezone-aware and on the meeting day')
    root = model_probability.default_root('au')
    path = early.odds_index(root).get(meeting_dir.name)
    if not path:
        result['reason'] = 'no_early_odds'
        return result
    try:
        from au_bsp import LOG_ROOT
        evidence = stage2.load_sb_evidence(path)
        catalogue = [json.loads(line) for line in (LOG_ROOT / day / 'catalogue.jsonl').read_text().splitlines() if line.strip()]
        venue = re.sub(r'\s+Race\s+\d+.*$', '', meeting_dir.name[11:], flags=re.I)
        start = stage2.sb_race_start(catalogue, day, venue, race_no)
        quote = stage2.select_sb_quote(evidence, race_start=start, meeting_day=day, now=now)
        if not quote or start is None or now >= start:
            result['reason'] = 'no_eligible_early_quote'
            return result
        if (evidence['document'].get('date') != day or
                stage2.normalise_name(str(evidence['document'].get('venue') or '')) != stage2.normalise_name(venue)):
            result['reason'] = 'odds_meeting_mismatch'
            return result
        quoted = quote.get('races', {}).get(str(race_no), {})
        if not isinstance(quoted, dict):
            quoted = {}
        priced = {str(n): item for n, item in quoted.items() if isinstance(item, dict)
                  and _valid_price(item.get('Sportsbet-FixedWin'))}
        if len(priced) < 4:
            result['reason'] = 'too_few_priced'
            return result
        # Names are not present in Odds.json; use scoring names only as optional labels.
        rows = []
        win = place = None
        try:
            core = model_probability._core()
            _, _, cutoff = core.select_prerace_snapshot(meeting_dir, 'au')
            selected = stage2.select_sb_scoring_snapshot(core, meeting_dir, quote['captured_at'], cutoff) if cutoff else None
            if selected and day >= stage2.SB_V2_SWITCH_DAY:
                _, created, all_rows = selected
                rows = all_rows.get(int(race_no), all_rows.get(str(race_no), []))
                if stage2.valid_scoring_rows(rows):
                    meeting = _daily_context(day, root, LOG_ROOT)
                    race = {'rows': rows, 'number': race_no, 'venue': venue, 'created': created,
                            'sb_evidence': evidence, 'race_start': start, 'now': now}
                    win = stage2.compute_stage2('sb_early', meeting, race, None)
                    if win.get('p'):
                        place = stage2.compute_stage2('sb_place_early', meeting, race, None)
        except Exception:
            # A failed stage2 is not a prerequisite for the independent market path.
            win = place = None
        names = {str(r['horse_no']): r.get('horse_name') for r in rows if isinstance(r, dict) and 'horse_no' in r}
        if win and win.get('p') and set(win['p']) == {r['horse_name'] for r in rows}:
            nums = [str(r['horse_no']) for r in rows]
            if set(nums) == set(priced):
                p = {n: float(win['p'][names[n]]) for n in nums}
                pp = {n: float(place['p'][names[n]]) for n in nums} if place and place.get('p') and set(place['p']) == set(win['p']) else None
                k = place.get('k') if pp else None
                result['source'] = 'stage2'
        if result['source'] is None:
            nums = list(priced)
            p = dict(zip(nums, devig.power([float(priced[n]['Sportsbet-FixedWin']) for n in nums],
                                           allow_underround=True).probabilities))
            k = places_paid(len(nums))
            pp = None
            if k and all(_valid_price(priced[n].get('Sportsbet-FixedPlace')) for n in nums):
                try:
                    pp = stage2.place_market_probs({n: float(priced[n]['Sportsbet-FixedPlace']) for n in nums}, k)
                except (ValueError, TypeError, RuntimeError, OverflowError):
                    pp = None
            result['source'] = 'early_market'
        result['runners'] = [{'no': n, 'name': names.get(n), 'p_win': float(p[n]),
                              'p_place': float(pp[n]) if pp else None} for n in nums]
        fit = _daily_fit(day, root)
        if fit['status'] != 'ok':
            result['status'] = 'not_converged'
            return result
        result['lambdas'] = {f'lambda{i}': fit[f'lambda{i}'] for i in (2, 3, 4)}
        f = np.asarray([p[n] for n in nums], dtype=float)
        gs = [fit[f'lambda{i}'] for i in (2, 3, 4)]
        distributions = {}
        for size, label in ((2, 'Exacta'), (3, 'Trifecta'), (4, 'First4')):
            order, weights = joint(f, *gs[:size-1])
            if pp and size == k:
                target = (project_top2 if size == 2 else project_top3)([pp[n] for n in nums], f)
                weights = ipf(order, weights, f, target)
            distributions[label] = {tuple(nums[i] for i in order_row): float(w) for order_row, w in zip(order, weights)}
        exacta = distributions['Exacta']
        distributions['Q'] = {(a, b): exacta[(a, b)] + exacta[(b, a)] for a, b in itertools.combinations(nums, 2)}
        if len(nums) >= 8:
            duet = {pair: 0. for pair in itertools.combinations(nums, 2)}
            indexes = {n: i for i, n in enumerate(nums)}
            for combo, value in distributions['Trifecta'].items():
                for pair in itertools.combinations(sorted(combo, key=indexes.get), 2):
                    duet[pair] += value
            distributions['Duet'] = duet
        for label, values in distributions.items():
            result[label] = [{'combo': list(item['combination']), 'p': item['probability'],
                              'fair_odds': item['fair_odds'], 'bonus80_price': item['indicative_odds']}
                             for item in top_five(values)]
        result['status'] = 'ok'
    except OSError as exc:
        result['reason'] = 'input_or_cache_unavailable'
        result['detail'] = str(exc)
    except RuntimeError as exc:
        if 'IPF did not converge' not in str(exc):
            raise
        result['status'] = 'ipf_not_converged'
    return result
