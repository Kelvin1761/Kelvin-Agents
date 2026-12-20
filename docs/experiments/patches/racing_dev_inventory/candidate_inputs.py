"""EXP-121. Count usable inputs across the pinned development corpus. No judgments."""
from collections import Counter, defaultdict
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[3] / '.agents' / 'skills'
sys.path[:0] = list(map(str, (SKILLS / 'shared_wong_choi', SKILLS / 'au_racing' / 'au_wong_choi_auto' / 'scripts',
                            HERE.parent / 'racing_calibration')))
from calibration_dev import PIN  # noqa: E402
import dev_paired  # noqa: E402
import learning_specificity  # noqa: E402


def _races(path, domain):
    pin, start, end = PIN[domain]
    path = Path(path)
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 64 * 1024**2:
        raise ValueError('dev source')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError('unverified development data')
    rows = json.loads(raw)['races'] if domain == 'au' else [json.loads(line) for line in raw.splitlines()]
    seen = set()
    for race in rows:
        day = race['date']
        if not (date.fromisoformat(day).isoformat() == day and start <= day <= end):
            raise ValueError('outside development dates')
        k = (day, race['meeting'], str(race['race']))
        field = race['rows' if domain == 'au' else 'horses']
        if domain == 'hkjc':
            if 'rows' in race:
                raise ValueError("ambiguous roster")
            race['rows'] = field
        if (k in seen or not k[1] or type(race['race']) is not int or race['race'] < 1
                or not isinstance(field, list) or type(race['field']) is not int or race['field'] < 2
                or len(field) < 2
                or any(type(r) is not dict or type(r.get('n')) is not int or r['n'] <= 0 for r in field)
                or len({r['n'] for r in field}) != len(field)):
            raise ValueError('ambiguous field')
        seen.add(k)
    if not seen:
        raise ValueError('empty development records')
    return rows


def _finite(x):
    return type(x) in (int, float) and -1e308 < x < 1e308 and math.isfinite(x)


def _column(race, key):
    try:
        return [dev_paired._value(race, row, key) for row in race['rows']]
    except (KeyError, TypeError, ValueError):
        return None


def _condition(value):
    return (type(value) is bool or _finite(value) or
            (isinstance(value, str) and bool(value.strip())))


def _matches(value, expected):
    # A stored zero must never silently mean a missing boolean flag.
    return (type(value) is type(expected) and value == expected) or (
        _finite(value) and _finite(expected) and value == expected)


def _group(columns, field, conditions):
    values = columns[field]
    if not values or not all(map(_finite, values)):
        return 'missing_field', 0
    if any(not columns[k] or not all(map(_condition, columns[k])) for k, _ in conditions):
        return 'missing_condition', 0
    median = statistics.median(values)
    if min(values) == max(values):
        return 'constant', 0
    matches = [i for i in range(len(values))
               if all(_matches(columns[k][i], v) for k, v in conditions)]
    if not matches:
        return 'no_condition_match', 0
    selected = sum(values[i] > median for i in matches)
    if not 0 < selected < len(values):
        return 'invariant_group', 0
    return 'varied', selected


def coverage(races, proposals, domain):
    """Use the existing median definition only. Omit outcomes, scores, predictions and odds."""
    if domain not in PIN or not races or not proposals:
        raise ValueError("expected a racing cohort")
    grouped, fields, ids = defaultdict(list), set(), set()
    cat = learning_specificity.catalogue(domain)
    for p in proposals:
        if (not isinstance(p.get('id'), str) or not p['id'] or p['id'] in ids
                or learning_specificity._validate(p, domain, cat) is not None
                or p.get('comparator') != {'op': 'gt', 'value': '同場賽前中位數'}
                or p.get('direction') not in ('model_under', 'model_over')):
            raise ValueError("unsupported or duplicate proposal")
        dev_paired.validate_selection(p)
        ids.add(p['id'])
        cond = p['condition']
        fields.update((p['field'], *cond))
        grouped[p['field'], json.dumps(cond, ensure_ascii=True, sort_keys=True, allow_nan=False)].append(p['id'])
    signatures = [(k, tuple(json.loads(k[1]).items())) for k in grouped]
    tally, days = defaultdict(Counter), defaultdict(set)
    for race in races:
        if (type(race.get('field')) is not int or race['field'] < 2
                or not isinstance(race.get('rows'), list) or race['field'] != len(race['rows'])):
            for sig, _ in signatures:
                tally[sig]['field_count_mismatch'] += 1
            continue
        columns = {key: _column(race, key) for key in fields}
        for sig, cond in signatures:
            reason, n = _group(columns, sig[0], cond)
            tally[sig][reason] += 1
            if n:
                days[sig].add(race['date'])
                tally[sig]['selected_rows'] += n
    by_id = {}
    summary = defaultdict(Counter)
    for sig, group in grouped.items():
        field, _ = sig
        stat = tally[sig]
        if sum(stat.values()) - stat['selected_rows'] != len(races):
            raise ValueError('incomplete denominator')
        for identity in group:
            by_id[identity] = dict(stat, varied_days=len(days[sig]))
        group_stats = summary[field]
        group_stats['proposals'] += len(group)
        if stat['varied']:
            group_stats['some_variation'] += len(group)
            group_stats['most_varied_races'] = max(group_stats['most_varied_races'], stat['varied'])
            group_stats['most_days'] = max(group_stats['most_days'], len(days[sig]))
        if (stat['field_count_mismatch'] < len(races)
                and stat['missing_field'] + stat['field_count_mismatch'] == len(races)):
            group_stats['never_complete'] += len(group)
    if set(by_id) != ids:
        raise ValueError('missing ids')
    return {'by_id': by_id, 'by_field': {k: dict(summary[k]) for k in sorted(summary)},
            'races': len(races), 'days': len({r['date'] for r in races}),
            'evaluated': 0, 'pit_verified': False, 'eligible_for_promotion': False}


def audit(dev, rows, domain):
    return coverage(_races(dev, domain), [p for p in rows if p['domain'] == domain], domain)


def hk_features(races):
    """Project registered, identical names only, from hkjc_eval_harness --dump-matrix."""
    engine = str(SKILLS / 'hkjc_racing' / 'hkjc_wong_choi_auto' / 'scripts')
    if engine not in sys.path:
        sys.path.insert(0, engine)
    from hkjc_racing_engine import dimensions
    leaves = {field for group in dimensions.formulas().values() for field, _ in group}
    requested = {'jockey_score', 'trainer_score', 'trackwork_trend_score', 'speed_score'}
    if not requested <= leaves or 'sectional' not in dimensions.all_keys():
        raise ValueError("dimension registry changed")
    expected = {'f': requested, 'm': {'sectional'}}
    fields = []
    for race in races:
        out = {k: race[k] for k in ('date', 'field', 'venue', 'distance') if k in race}
        projected = []
        for r in race['rows']:
            if (type(r) is not dict or type(r.get('features', {})) is not dict
                    or any(type(r.get(b)) is not dict for b in expected)):
                raise ValueError("missing matrix block")
            features = {}
            for block, keys in expected.items():
                for key in keys:
                    if (key in r or key in r.get('features', {}) or key in race
                            or key in r.get('m' if block == 'f' else 'f', {})):
                        raise ValueError("conflicting field location")
                    if key in r[block]:
                        features[key] = r[block][key]
            projected.append({'features': features})
        fields.append(dict(out, rows=projected))
    return fields


def hk_diagnostic(dev, rows):
    subjects = [p for p in rows if p['domain'] == 'hkjc']
    races = _races(dev, 'hkjc')
    mapped = hk_features(races)
    result = coverage(mapped, subjects, 'hkjc')
    flat = [r['features'] for race in mapped for r in race['rows']]
    result['feature_entries'] = len(flat)
    result['field_count_mismatch'] = sum(len(r['rows']) != r['field'] for r in mapped)
    result['speed_sectional_equal'] = sum(
        _finite(r.get("sectional")) and r['sectional'] == r.get("speed_score") for r in flat)
    result['draw_group_questions'] = sum('_draw_group' in p['condition'] for p in subjects)
    result['venue_conditions'] = sorted({p['condition']['venue'] for p in subjects if 'venue' in p['condition']})
    return result
