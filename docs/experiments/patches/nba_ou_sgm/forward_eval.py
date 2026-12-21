"""Frozen forward evaluation for EXP-20261221-08 (OU_SGM_BUFFER) and EXP-20261221-09 (OU_SGM_VALUE)."""
import importlib.util
import json
import random
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

START = '2026-12-22'
CHECKPOINT_BETS = 100
BOOTSTRAP_DRAWS = 2000

TESTS = {
    'OU_SGM_BUFFER': ('EXP-20261221-08', 'ou_sgm_buffer_v1.jsonl'),
    'OU_SGM_VALUE': ('EXP-20261221-09', 'ou_sgm_value_v1.jsonl'),
}


def load(analysis, test):
    _, filename = TESTS[test]
    path = Path(analysis) / 'forward' / filename
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def completed_days(rows, analysis=None, *, details=None):
    """Stop at the first recorded day containing an unsettled selected ticket or gap."""
    snapshots = {r['day'] for r in rows if r.get('row_type') == 'snapshot' and r.get('day', '') >= START}
    decisions, settlements = defaultdict(dict), defaultdict(dict)
    for row in rows:
        day, key = row.get('day'), row.get('ticket_id')
        if day not in snapshots or not key:
            continue
        if row.get('row_type') == 'decision' and row.get('status') == 'selected':
            if key in decisions[day]:
                raise ValueError('duplicate decision')
            decisions[day][key] = row
        elif row.get('row_type') == 'settlement':
            if key in settlements[day]:
                raise ValueError('duplicate settlement')
            settlements[day][key] = row
    completed = []
    if not snapshots:
        return completed
    current, last = date.fromisoformat(START), date.fromisoformat(max(snapshots))
    while current <= last:
        day = current.isoformat()
        current += timedelta(days=1)
        if day not in snapshots:
            if analysis is not None:
                path = Path(__file__).resolve().parents[1] / 'nba_featured_v2' / 'forward_eval.py'
                spec = importlib.util.spec_from_file_location('featured_v2_rest_days', path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                if module._rest_day(Path(analysis) / 'research' / 'featured_shadow', day):
                    continue
            if details is not None:
                details.update(blocked_day=day, reason='missing_day')
            break
        failures = [r for r in rows if r.get('day') == day and r.get('row_type') == 'skipped']
        if failures:
            if details is not None:
                details.update(blocked_day=day, reason='snapshot_incomplete', failures=failures)
            break
        selected = decisions[day]
        results = settlements[day]
        if any(key not in results or results[key].get('outcome') not in ('hit', 'miss', 'void') for key in selected):
            break
        settled = [results[key] for key in selected if results[key]['outcome'] != 'void']
        completed.append({'day': day, 'shadow': settled})
    return completed


def progress(days):
    used, count = [], 0
    for day in days:
        used.append(day)
        count += len(day['shadow'])
        if count >= CHECKPOINT_BETS:
            break
    return {
        'bets': count,
        'days': len(used),
        'checkpoint': {'bets': CHECKPOINT_BETS},
        'ready': count >= CHECKPOINT_BETS,
    }


def status(ledger=None, analysis=None, *, rows=None):
    out = {}
    for test in TESTS:
        try:
            if rows is None:
                if analysis is None:
                    from wongchoi_paths import NBA_ANALYSIS
                    analysis = NBA_ANALYSIS
                test_rows = load(analysis, test)
            elif isinstance(rows, dict):
                if test not in rows:
                    continue
                test_rows = rows[test]
            else:
                test_rows = rows
            details = {}
            result = progress(completed_days(test_rows, analysis, details=details))
            result.update(details)
            out[test] = result
        except Exception as exc:  # isolate one arm's corrupt JSONL or duplicate row error
            out[test] = {'ready': False, 'error': f'{type(exc).__name__}: {exc}'}
    return out


def _baseline(ledger, analysis):
    path = Path(__file__).resolve().parents[1] / 'nba_sgm_return' / 'evaluate.py'
    spec = importlib.util.spec_from_file_location('sgm_return_ou_baseline', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    details = {}
    days = module._days(ledger, analysis, details)
    missing = []
    helpers = module.base.helpers
    ledger_path = Path(ledger or module.base.LEDGER)
    for day, dirs in sorted(helpers.day_folders(analysis).items()):
        if day < START:
            continue
        for tag, report, _odds_path, published in helpers.production_games(dirs, day, ledger_path):
            sidecar_path = Path(str(report) + '.market_legs.json')
            try:
                sc = json.loads(sidecar_path.read_text(encoding='utf-8'))
                if not isinstance(sc, dict):
                    raise ValueError('sidecar not object')
                if sc.get('sgm_rule') == module.base.RULE:
                    datetime.fromisoformat(published.replace('Z', '+00:00'))
            except (OSError, ValueError, TypeError, AttributeError):
                missing.append({'day': day, 'reason': f'missing_sidecar: {tag}'})
    details['missing_sidecars'] = missing
    return days, details


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def _evaluate_one(test, ledger, analysis, out_dir, *, rows=None, baseline=None):
    experiment, _ = TESTS[test]
    out_dir = Path(out_dir)
    path = out_dir / f'{experiment}-{test}-result.json'
    cutoff_path = out_dir / f'{experiment}-{test}-cutoff.json'
    locked_cutoff = None
    marker = None
    if path.exists():
        existing = json.loads(path.read_text(encoding='utf-8'))
        if (existing.get('baseline_bets') or 0) > 0:
            return existing
        locked_cutoff = existing.get('cutoff')
    if rows is None:
        if analysis is None:
            from wongchoi_paths import NBA_ANALYSIS
            analysis = NBA_ANALYSIS
        rows = load(analysis, test)
    details = {}
    days = completed_days(rows, analysis, details=details)
    if cutoff_path.exists():
        marker = json.loads(cutoff_path.read_text(encoding='utf-8'))
        locked_cutoff = marker.get('cutoff')
    if locked_cutoff is not None:
        days = [d for d in days if d['day'] <= locked_cutoff]
        if details.get('blocked_day') and details['blocked_day'] > locked_cutoff:
            details = {}
        state = progress(days)
        state.update(details)
        if not days or days[-1]['day'] < locked_cutoff:
            return (marker or {}).get('provisional') or {
                'status': 'baseline_incomplete',
                'cutoff': locked_cutoff,
                'progress': state,
                'baseline_missing': True,
                'frozen': False,
            }
        cutoff = locked_cutoff
    else:
        state = progress(days)
        state.update(details)
        if not state['ready']:
            return {'status': 'not_ready', 'progress': state}
        days = days[:state['days']]
        cutoff = days[-1]['day']
    baseline_missing = False
    if baseline is None:
        try:
            baseline, b_details = _baseline(ledger, analysis)
            baseline_missing = (
                any(START <= d <= cutoff for d in b_details.get('pending', []))
                or any(START <= item.get('day', '') <= cutoff for item in b_details.get('skipped', []))
                or any(
                    START <= (item.get('day', '') if isinstance(item, dict) else str(item)) <= cutoff
                    for item in b_details.get('missing_sidecars', [])
                )
            )
        except Exception:
            baseline, baseline_missing = [], True
    if baseline_missing:
        baseline = []
    byday = {d['day']: d.get('live', []) for d in baseline}
    for day in days:
        day['live'] = byday.get(day['day'], [])
    shadow_days = {d['day'] for d in days}
    days.extend({'day': day, 'shadow': [], 'live': slips} for day, slips in byday.items()
                if START <= day <= cutoff and day not in shadow_days)
    days.sort(key=lambda day: day['day'])

    def roi(sample, arm):
        values = [row['pnl'] for day in sample for row in day[arm]]
        return sum(values) / len(values) if values else None

    shadow, live = roi(days, 'shadow'), roi(days, 'live')
    rng = random.Random(20261221)
    values, differences = [], []
    for _ in range(BOOTSTRAP_DRAWS):
        sample = rng.choices(days, k=len(days))
        a, b = roi(sample, 'shadow'), roi(sample, 'live')
        if a is not None:
            values.append(a)
        if a is not None and b is not None:
            differences.append(a - b)

    def ci(xs):
        xs.sort()
        return [xs[int(len(xs) * .025)], xs[int(len(xs) * .975) - 1]] if xs else [None, None]

    baseline_bets = sum(len(d['live']) for d in days)
    baseline_incomplete = baseline_missing or baseline_bets == 0
    result = {
        'experiment': experiment,
        'test': test,
        'evaluated_at': datetime.now(timezone.utc).isoformat(),
        'progress': state,
        'cutoff': cutoff,
        'roi': shadow,
        'ci95': ci(values),
        'baseline_missing': baseline_incomplete,
        'baseline_bets': baseline_bets,
        'baseline_roi': live,
        'roi_difference': shadow - live if live is not None else None,
        'difference_ci95': ci(differences),
        'frozen': not baseline_incomplete,
    }
    if baseline_incomplete:
        result['status'] = 'baseline_incomplete'
        if not cutoff_path.exists():
            _write_json(cutoff_path, {
                'cutoff': cutoff,
                'recorded_at': result['evaluated_at'],
                'provisional': result,
            })
        return result
    _write_json(path, result)
    cutoff_path.unlink(missing_ok=True)
    return result


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None, rows=None, baseline=None):
    if only and only not in TESTS:
        return {}
    if out_dir is None:
        raise ValueError('out_dir required')
    targets = [only] if only else list(TESTS)
    out = {}
    for test in targets:
        test_rows = rows.get(test) if isinstance(rows, dict) else rows
        out[test] = _evaluate_one(test, ledger, analysis, out_dir, rows=test_rows, baseline=baseline)
    return out
