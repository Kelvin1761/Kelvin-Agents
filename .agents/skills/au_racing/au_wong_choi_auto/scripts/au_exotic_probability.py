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
from engine_score import engine_races


def early_market(path, day, race, numbers, race_start, venue=None):
    """Use the same sealed T-10 quote selection as stage2."""
    try:
        evidence = _odds_evidence(path)
        document = evidence['document']
        if document.get('date') != day or venue is None or stage2.normalise_name(str(document.get('venue') or '')) != stage2.normalise_name(venue):
            return None
        quote = stage2.select_sb_quote(evidence, race_start=race_start, meeting_day=day)
        prices = quote['races'].get(str(race), {}) if quote else {}
        if set(prices) != {str(n) for n in numbers}:
            return None
        odds = [prices[str(n)].get('Sportsbet-FixedWin') for n in numbers]
        if not all(_valid_price(x) for x in odds):
            return None
        return np.asarray(devig.power([float(x) for x in odds]).probabilities)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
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
    train, counts = [], {'prior_races': 0, 'identity_mismatch': 0, 'invalid_result': 0, 'unpriced': 0, 'missing_race_start': 0}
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
        start = race.get('race_start')
        if not isinstance(start, datetime) or start.tzinfo is None or start.utcoffset() is None or start.astimezone(early.SYD).date().isoformat() != race['date']:
            counts['missing_race_start'] += 1
            continue
        path = odds_index.get(race['meeting'])
        venue = re.sub(r'\s+Race\s+\d+.*$', '', race['meeting'][11:], flags=re.I)
        pi = early_market(path, race['date'], race['race'], numbers, race['race_start'], venue) if path else None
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


class _HistoryCore:
    def __init__(self, core):
        self.core, self.snapshots, self.rows = core, {}, {}

    def __getattr__(self, name):
        return getattr(self.core, name)

    def select_prerace_snapshot(self, meeting, platform):
        key = (meeting, platform)
        if key not in self.snapshots:
            self.snapshots[key] = self.core.select_prerace_snapshot(meeting, platform)
        return self.snapshots[key]

    def load_prediction_rows(self, path, platform, *, sealed=None):
        if sealed is not None:
            return self.core.load_prediction_rows(path, platform, sealed=sealed)
        key = (Path(path), platform)
        if key not in self.rows:
            self.rows[key] = self.core.load_prediction_rows(path, platform)
        return self.rows[key]


_HISTORY = {}
_HISTORY_START = '2026-08-05'


def historical_races(root, day, coverage=None):
    coverage = coverage if coverage is not None else {}
    key = _cache_key(day, root)
    if key in _HISTORY:
        races, prior, saved_coverage = _HISTORY[key]
        coverage.update(saved_coverage)
        return races
    core = _HistoryCore(model_probability._core())
    races, prior = [], []
    from au_bsp import LOG_ROOT
    catalogues = {}
    for meeting in model_probability.meeting_list('au', root):
        if not (_HISTORY_START <= meeting.name[:10] < day):
            continue
        got, source = model_probability.collect_meeting('au', meeting, core)
        if source == 'offline':
            from wongchoi_paths import SnapshotArchiveOffline
            raise SnapshotArchiveOffline(f'snapshot offline: {meeting.name}')
        if source == 'corrupt':
            raise model_probability.SnapshotCorrupt(f'snapshot corrupt: {meeting.name}')
        prior.extend(engine_races(got))
        result_file = core.find_existing_results_file('au', meeting)
        if not result_file:
            coverage['meetings_no_results'] = coverage.get('meetings_no_results', 0) + 1
            continue
        snap, created, cutoff = core.select_prerace_snapshot(meeting, 'au')
        if not snap or not created or not cutoff:
            coverage['meetings_no_snapshot'] = coverage.get('meetings_no_snapshot', 0) + 1
            continue
        fields = core.load_prediction_rows(Path(snap), 'au')
        day_key = meeting.name[:10]
        if day_key not in catalogues:
            try:
                catalogues[day_key] = [json.loads(line) for line in (LOG_ROOT / day_key / 'catalogue.jsonl').read_text().splitlines() if line.strip()]
            except (OSError, ValueError):
                catalogues[day_key] = []
        venue = re.sub(r'\s+Race\s+\d+.*$', '', meeting.name[11:], flags=re.I)
        for number, result in core.load_structured_results('au', result_file).items():
            scratches = {str(n) for n in result.get('scratched_horse_numbers', [])}
            field = [r for r in fields.get(number, []) if str(r.get('horse_no')) not in scratches]
            results = [r for r in result.get('results', []) if str(r.get('horse_no')) not in scratches]
            races.append({'date': meeting.name[:10], 'meeting': meeting.name, 'race': number,
                          'field': field, 'results': results,
                          'race_start': stage2.sb_race_start(catalogues[day_key], day_key, venue, number)})
    _HISTORY[key] = (races, prior, dict(coverage))
    return races


def _fit_path(day, control_root=None):
    date.fromisoformat(day)
    control = Path(control_root or os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData' / 'WongChoiControl')
    return control / 'au_exotic_lambda' / (day + '.json')


def _stored_fit(path, key):
    def unique_object(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError('duplicate JSON key')
            result[name] = value
        return result

    def invalid_constant(_value):
        raise ValueError('non-finite JSON constant')

    try:
        cached = json.loads(path.read_text(), object_pairs_hook=unique_object,
                            parse_constant=invalid_constant)
        if cached.get('key') == list(key) and _valid_fit(cached, key[0]):
            return cached
    except (OSError, ValueError, TypeError, AttributeError, IndexError, RecursionError):
        pass
    return None


def cached_fit(day, root, control_root=None):
    path = _fit_path(day, control_root)
    key = list(_cache_key(day, root))
    cached = _stored_fit(path, key)
    if cached is not None:
        return cached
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
    order, weights = joint(p, gs[0], gs[1])
    if place is not None:
        top = np.asarray(place, dtype=float)
        if top.shape != (n,) or not np.all(np.isfinite(top)) or np.any(top < 0) or np.any(top > 1):
            raise ValueError('invalid place probabilities')
        target = (project_top2 if place_k == 2 else project_top3)(top, p)
        if place_k == 2:
            pairs, base2 = joint(p, gs[0])
            adjusted = ipf(pairs, base2, p, target, tol=1e-11)
            weights *= np.repeat(adjusted / base2, n - 2)
        else:
            weights = ipf(order, weights, p, target, tol=1e-11)
    result = {'exacta': {}, 'trifecta': {}, 'first4': {}, 'quinella': {}, 'duet': {}}
    w4 = p ** gs[2]
    w4_total = w4.sum()
    for row, value in zip(order, weights):
        a, b, c = map(int, row)
        triple = tuple(numbers[i] for i in row)
        pair = triple[:2]
        result['trifecta'][triple] = float(value)
        result['exacta'][pair] = result['exacta'].get(pair, 0.) + float(value)
        for d in range(n):
            if d not in (a, b, c):
                result['first4'][triple + (numbers[d],)] = float(value * w4[d] / (w4_total - w4[a] - w4[b] - w4[c]))
        for indexes in itertools.combinations(sorted((a, b, c)), 2):
            key = tuple(numbers[i] for i in indexes)
            result['duet'][key] = result['duet'].get(key, 0.) + float(value)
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
_ODDS = {}
_SNAPSHOTS = {}


def _odds_evidence(path):
    path = Path(path)
    stat = path.stat()
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    if key not in _ODDS:
        _ODDS[key] = stage2.load_sb_evidence(path)
    return _ODDS[key]


def _cache_key(day, root):
    files = (Path(__file__), Path(stage2.__file__), Path(model_probability.__file__),
             Path(early.__file__), Path(model_probability.L.__file__),
             _SHARED / 'exotic_probability.py', _SHARED / 'devig.py', _SHARED / 'engine_score.py', _SHARED / 'sealed_snapshot.py',
             _SHARED.parent / 'race_reflector/scripts/unified_reflector_core.py',
             model_probability.REPO / 'wongchoi_paths.py', model_probability.AU_GOLDEN,
             Path(__file__).with_name('au_bsp.py'), _SHARED / 'corpus_paths.py',
             _SHARED / 'corpus_exclusions.py', _SHARED.parent / 'resources/au_corpus_exclusions.json',
             _SHARED.parent / 'live_record_exclusions.py',
             _SHARED.parent / 'resources/live_record_exclusions.json')
    hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    return day, str(Path(root).resolve()), hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def _valid_fit(fit, day):
    try:
        if fit.get('status') != 'ok' or date.fromisoformat(fit['fit_until']) >= date.fromisoformat(day):
            return False
        # fit_lambdas uses the inclusive [0, 2] search bounds. JSON numbers
        # must be finite, never bool or text, for all three trained places.
        return all(type(fit[k]) in (int, float) and math.isfinite(fit[k])
                   and 0 <= fit[k] <= 2 for k in ('lambda2', 'lambda3', 'lambda4'))
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return False



def _model_cutoff(epoch):
    cut = datetime.fromisoformat(epoch.replace('Z', '+00:00'))
    if cut.utcoffset() is None:
        raise ValueError('AU model epoch requires a timezone')
    return cut


def _history_for_existing_fit(root, day, epoch):
    """Collect only possible current-model rows when lambdas need no refit.

    AU requires created < race cutoff; the current model requires created >
    epoch. Even if the interval is empty, still check snapshot availability.
    No cached prediction rows, altered selection rules or new data source.
    """
    from wongchoi_paths import SnapshotArchiveOffline, prediction_snapshot_dir

    cut = _model_cutoff(epoch)
    core = model_probability._core()
    history = []
    for meeting in model_probability.meeting_list('au', root):
        if not (_HISTORY_START <= meeting.name[:10] < day):
            continue
        post = core.au_prerace_cutoff(meeting)
        if post is not None and post <= cut:
            # Probe the offload marker even if the results file is missing.
            # Otherwise a disconnected archive can look like a harmless gap.
            for name in core.SNAPSHOT_DIRS:
                prediction_snapshot_dir(meeting, name)
            continue
        got, source = model_probability.collect_meeting('au', meeting, core)
        if source == 'offline':
            raise SnapshotArchiveOffline(f'snapshot offline: {meeting.name}')
        if source == 'corrupt':
            raise model_probability.SnapshotCorrupt(f'snapshot corrupt: {meeting.name}')
        history.extend(engine_races(got))
    return history


def _daily_context(day, root, log_root):
    key = _cache_key(day, root)
    if key not in _DAILY:
        epoch = model_probability.au_model_epoch()
        if epoch:
            epoch = _model_cutoff(epoch).isoformat()
        if key in _HISTORY:
            history = _HISTORY[key][1]
        elif epoch and _stored_fit(_fit_path(day), key) is not None:
            history = _history_for_existing_fit(root, day, epoch)
        else:
            historical_races(root, day)
            history = _HISTORY[key][1] if key in _HISTORY else engine_races(model_probability.collect('au', root, until=day, fail_offline=True)[0])
        model = model_probability.model_id('au')
        prior = model_probability.current_model_races(history, 'au', model, epoch)
        _DAILY[key] = {'day': day, 'prior': prior,
                       'params': model_probability.params_before(prior, day, 'au', warmup=20),
                       'predictions': stage2._read_rows(root / 'AU_Benter_Stage2.jsonl'),
                       'results': stage2._read_rows(root / 'AU_Benter_Stage2_Results.jsonl'),
                       'log_root': log_root, 'model_version': model, '_place_params': {}}
    return _DAILY[key]


def _daily_fit(day, root):
    key = _cache_key(day, root)
    if key not in _FITS or not _valid_fit(_FITS[key], day):
        _FITS[key] = cached_fit(day, root)
    return _FITS[key]


def _valid_price(value):
    try:
        return not isinstance(value, bool) and math.isfinite(float(value)) and float(value) > 1
    except (TypeError, ValueError, OverflowError):
        return False


def _racecard_field(meeting, race, now):
    cards = sorted(meeting.glob(f'* Race {race} Racecard.md'))
    if not cards:
        return {}, None
    card = cards[0]
    future = card.stat().st_mtime > now.timestamp()
    text = card.read_text(encoding='utf-8', errors='replace')
    names = {}
    for n, raw in re.findall(r'^(\d+)\.\s+(.+?)(?:\s*\|.*)?$', text, re.M):
        status = re.search(r'\s+-\s*status\s*:\s*([^|]+)', raw, re.I)
        name = raw[:status.start()] if status else raw
        name = re.sub(r'\s+\(\d+\)\s*$', '', name).strip()
        if future or not status:
            names[n] = name
    return names, 'racecard_after_now' if future else 'racecard'


def _scratched(item):
    if not isinstance(item, dict):
        return False
    value = item.get('scratched', item.get('Scratched', item.get('status')))
    return value is True or (isinstance(value, str) and value.strip().lower() in ('scratched', 'true'))


def race_exotics(meeting_dir, race_no, now):
    """Preview using a sealed quote, falling back to its priced field."""
    from au_racing_engine.market_reference import places_paid
    meeting_dir = Path(meeting_dir)
    day = meeting_dir.name[:10]
    result = {'status': 'unavailable', 'source': None, 'field_source': None, 'lambdas': None, 'runners': [],
              'Q': None, 'Duet': None, 'Exacta': None, 'Trifecta': None, 'First4': None}
    if now.tzinfo is None or now.utcoffset() is None or now.astimezone(early.SYD).date().isoformat() != day:
        raise ValueError('now must be timezone-aware and on the meeting day')
    root = model_probability.default_root('au')
    path = early.odds_index(root, meeting_dir.name).get(meeting_dir.name)
    if not path:
        result['reason'] = 'no_early_odds'
        return result
    try:
        from au_bsp import LOG_ROOT
        evidence = _odds_evidence(path)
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
                  and not _scratched(item) and _valid_price(item.get('Sportsbet-FixedWin'))}
        # Names are not present in Odds.json; use scoring names only as optional labels.
        rows = []
        win = place = None
        try:
            core = model_probability._core()
            _, _, cutoff = core.select_prerace_snapshot(meeting_dir, 'au')
            selected = stage2.select_sb_scoring_snapshot(core, meeting_dir, quote['captured_at'], cutoff) if cutoff else None
            if selected:
                _, created, all_rows = selected
                rows = all_rows.get(int(race_no), all_rows.get(str(race_no), []))
                if day >= stage2.SB_V2_SWITCH_DAY and stage2.valid_scoring_rows(rows):
                    meeting = _daily_context(day, root, LOG_ROOT)
                    race = {'rows': rows, 'number': race_no, 'venue': venue, 'created': created,
                            'sb_evidence': evidence, 'race_start': start, 'now': now}
                    win = stage2.compute_stage2('sb_early', meeting, race, None)
                    if win.get('p'):
                        place = stage2.compute_stage2('sb_place_early', meeting, race, None)
        except Exception:
            # A failed stage2 is not a prerequisite for the independent market path.
            win = place = None
        names, card_source = _racecard_field(meeting_dir, race_no, now)
        quote_runners = {str(n) for n in quoted if str(n).isdigit()}
        sb_field = (quote.get('field') or {}).get(str(race_no))
        use_sb = (isinstance(sb_field, dict)
                  and isinstance(sb_field.get('runners'), list)
                  and isinstance(sb_field.get('scratched'), list))
        sb_status = sb_field['scratched'] if use_sb else None
        if use_sb and card_source == 'racecard_after_now':
            names = {}
        field_source = 'sb_status' if use_sb else (card_source or 'quote_only')
        result['field_source'] = field_source
        # Without a racecard, every quoted runner counts as declared: a runner quoted without a
        # valid price is not a confirmed scratching (Astra r3), so the race is incomplete.
        active = ({str(n) for n in sb_field['runners']} - {str(n) for n in sb_status}) if use_sb else (set(names) if card_source else quote_runners)
        extras = quote_runners - active if card_source == 'racecard' and not use_sb else set()
        if extras:
            result['extra_quote_runners'] = sorted(extras, key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else x))
        priced = {n: item for n, item in priced.items() if n in active}
        missing = active - set(priced)
        if missing:
            result['status'] = 'incomplete_prices'
            result['missing_prices'] = sorted(missing, key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else x))
            return result
        if len(active) < 4:
            result['reason'] = 'too_few_priced'
            return result
        if card_source != 'racecard':
            names.update({str(r['horse_no']): r.get('horse_name') for r in rows if isinstance(r, dict) and 'horse_no' in r and r.get('horse_name')})
        if len(priced) < 4 and not missing:
            result['reason'] = 'too_few_priced'
            return result
        if not priced:
            result['status'] = 'incomplete_prices' if missing else 'unavailable'
            result['reason'] = 'no_priced_runners'
            return result
        market_place = None
        market_k = places_paid(len(active))
        if market_k and all(_valid_price(priced[n].get('Sportsbet-FixedPlace')) for n in priced):
            try:
                market_place = stage2.place_market_probs({n: float(priced[n]['Sportsbet-FixedPlace']) for n in priced}, market_k)
            except (ValueError, TypeError, RuntimeError, OverflowError):
                pass
        if win and win.get('p') and set(win['p']) == {r['horse_name'] for r in rows}:
            nums = [str(r['horse_no']) for r in rows]
            if set(nums) == set(priced):
                row_names = {str(r['horse_no']): r['horse_name'] for r in rows}
                p = {n: float(win['p'][row_names[n]]) for n in nums}
                pp = {n: float(place['p'][row_names[n]]) for n in nums} if place and place.get('p') and set(place['p']) == set(win['p']) else None
                k = place.get('k') if pp else places_paid(len(active))
                result['source'] = 'stage2'
        if result['source'] is None:
            nums = list(priced)
            p = dict(zip(nums, devig.power([float(priced[n]['Sportsbet-FixedWin']) for n in nums],
                                           allow_underround=True).probabilities))
            k = places_paid(len(active) if names else len(nums))
            pp = market_place
            result['source'] = 'early_market'
        result['runners'] = [{'no': n, 'name': names.get(n), 'p_win': float(p[n]),
                              'p_place': None, 'p_place_market': float(market_place[n]) if market_place else None} for n in nums]
        if missing:
            result['status'] = 'incomplete_prices'
            result['missing_prices'] = sorted(missing, key=lambda x: int(x) if x.isdigit() else x)
            return result
        fit = _daily_fit(day, root)
        if fit['status'] != 'ok':
            result['status'] = 'not_converged'
            return result
        result['lambdas'] = {f'lambda{i}': fit[f'lambda{i}'] for i in (2, 3, 4)}
        full = probabilities(nums, [p[n] for n in nums], [pp[n] for n in nums] if pp else None,
                             fit, day, place_k=k)
        if k in (2, 3):
            for runner in result['runners']:
                n = runner['no']
                runner['p_place'] = sum(v for combo, v in full['trifecta'].items() if n in combo[:k])
        distributions = {'Exacta': full['exacta'], 'Trifecta': full['trifecta'],
                         'First4': full['first4'], 'Q': full['quinella']}
        if len(nums) >= 8:
            distributions['Duet'] = full['duet']
        for label, values in distributions.items():
            result[label] = [{'combo': list(item['combination']), 'p': item['probability'],
                              'fair_odds': item['fair_odds'], 'bonus80_price': item['indicative_odds']}
                             for item in top_five(values)]
        result['status'] = 'ok'
        result['race_start'] = start.isoformat()
        result['quote_captured_at'] = quote['captured_at'].isoformat()
        result['odds_sha256'] = evidence.get('sha256')
        result['quote'] = quoted
        if use_sb:
            result['scratched'] = sb_status
    except OSError as exc:
        result['reason'] = 'input_or_cache_unavailable'
        result['detail'] = str(exc)
    except RuntimeError as exc:
        if 'IPF did not converge' not in str(exc):
            raise
        result['status'] = 'ipf_not_converged'
    return result
