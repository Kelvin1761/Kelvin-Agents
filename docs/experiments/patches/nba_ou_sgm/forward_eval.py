"""Frozen forward evaluation for EXP-20261221-08 (OU_SGM_BUFFER) and EXP-20261221-09 (OU_SGM_VALUE)."""
import importlib.util
import json
import random
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

START = '2026-12-23'  # v2 首個賽日；12-22 冇單，留低會令 completed_days 永遠停喺缺日
CHECKPOINT_BETS = 100
BOOTSTRAP_DRAWS = 2000
REFERENCE_LABEL = '參考・唔凍結'

TESTS = {
    'OU_SGM_BUFFER': ('EXP-20261222-07', 'ou_sgm_buffer_v2.jsonl'),
    'OU_SGM_VALUE': ('EXP-20261221-09', 'ou_sgm_value_v1.jsonl'),
    'OU_SGM_LADBROKES': ('EXP-20261222-08', 'ou_sgm_buffer_ladbrokes_v1.jsonl'),
    'OU_SGM_OVER': ('EXP-20261222-22', 'ou_sgm_over_v1.jsonl'),
}
STARTS = {'OU_SGM_LADBROKES': '2026-12-24'}
CHECKPOINTS = {'OU_SGM_OVER': 200}   # 其餘照 CHECKPOINT_BETS


def load(analysis, test):
    _, filename = TESTS[test]
    path = Path(analysis) / 'forward' / filename
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def completed_days(rows, analysis=None, *, details=None, start=START):
    """Stop only at a day with an unsettled selected ticket.

    缺場／缺日係開波前嘅抓取問題，同賽果無關：照計其餘單，另外報數，唔可以令 forward 永遠停低
    （EXP-20261222-07，首張單之前登記；同 nba_strategy_forward_eval 一樣做法）。
    """
    snapshots = {r['day'] for r in rows if r.get('row_type') == 'snapshot' and r.get('day', '') >= start}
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
    current, last = date.fromisoformat(start), date.fromisoformat(max(snapshots))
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
                details.setdefault('missing_days', []).append(day)
            continue
        failures = [r for r in rows if r.get('day') == day and r.get('row_type') == 'skipped']
        if failures and details is not None:
            details.setdefault('skipped_games', []).extend(
                {'day': day, 'game_tag': r.get('game_tag'), 'reason': r.get('reason')} for r in failures)
        selected = decisions[day]
        results = settlements[day]
        if any(key not in results or results[key].get('outcome') not in ('hit', 'miss', 'void') for key in selected):
            break
        settled = [results[key] for key in selected if results[key]['outcome'] != 'void']
        completed.append({'day': day, 'shadow': settled})
    return completed


def progress(days, checkpoint=CHECKPOINT_BETS):
    used, count = [], 0
    for day in days:
        used.append(day)
        count += len(day['shadow'])
        if count >= checkpoint:
            break
    return {
        'bets': count,
        'days': len(used),
        'checkpoint': {'bets': checkpoint},
        'ready': count >= checkpoint,
    }


def _baseline(ledger, analysis, *, start=None):
    path = Path(__file__).resolve().parents[1] / 'nba_sgm_return' / 'evaluate.py'
    spec = importlib.util.spec_from_file_location('sgm_return_ou_baseline', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    details = {}
    days = module._days(ledger, analysis, details, start=start)
    return days, details


_DEFAULT_BASELINE = _baseline


def _load_baseline(ledger, analysis):
    if ledger is None and analysis is None and _baseline is _DEFAULT_BASELINE:
        return None
    try:
        days, _ = _baseline(ledger, analysis)
        return days
    except Exception:
        return None


def _roi(sample, arm):
    values = [row['pnl'] for day in sample for row in day[arm]]
    return sum(values) / len(values) if values else None


def _ci(xs):
    xs.sort()
    return [xs[int(len(xs) * .025)], xs[int(len(xs) * .975) - 1]] if xs else [None, None]


def _arm_stats(days):
    shadow = _roi(days, 'shadow')
    rng = random.Random(20261221)
    values = []
    for _ in range(BOOTSTRAP_DRAWS):
        sample = rng.choices(days, k=len(days))
        a = _roi(sample, 'shadow')
        if a is not None:
            values.append(a)
    return shadow, _ci(values)


def _leg_stats(rows, arm_days):
    """次指標（EXP-20261222-22）：入選單每隻腳平注 ROI；作廢腳不計，同一賽日一齊抽。"""
    legs = {(r['day'], r['ticket_id']): r.get('legs') or [] for r in rows
            if r.get('row_type') == 'decision' and r.get('status') == 'selected' and r.get('ticket_id')}
    days = []
    for day in arm_days:
        values = []
        for result in day['shadow']:
            picks, outcomes = legs.get((day['day'], result['ticket_id']), []), result.get('leg_outcomes') or []
            if len(picks) != len(outcomes):
                continue
            for pick, outcome in zip(picks, outcomes):
                if outcome.get('outcome') in ('won', 'lost') and pick.get('price'):
                    values.append({'pnl': pick['price'] - 1 if outcome['outcome'] == 'won' else -1.0})
        days.append({'day': day['day'], 'shadow': values})
    roi, ci95 = _arm_stats(days)
    return {'legs': sum(len(d['shadow']) for d in days), 'roi': roi, 'ci95': ci95}


def _baseline_reference(arm_days, cutoff, *, baseline, start=START):
    """Non-frozen contemporary SGM baseline reference; None if unavailable or empty."""
    if not cutoff or not arm_days or not baseline:
        return None
    try:
        byday = {
            d['day']: list(d.get('live', []))
            for d in baseline
            if start <= d.get('day', '') <= cutoff and d.get('live')
        }
        live_rows = [row for slips in byday.values() for row in slips]
        if not live_rows:
            return None
        paired = [
            {'day': d['day'], 'shadow': list(d['shadow']), 'live': byday.get(d['day'], [])}
            for d in arm_days
            if d['day'] <= cutoff
        ]
        shadow_days = {d['day'] for d in paired}
        paired.extend(
            {'day': day, 'shadow': [], 'live': slips}
            for day, slips in byday.items()
            if day not in shadow_days
        )
        paired.sort(key=lambda day: day['day'])
        shadow, live = _roi(paired, 'shadow'), _roi(paired, 'live')
        rng = random.Random(20261221)
        differences = []
        for _ in range(BOOTSTRAP_DRAWS):
            sample = rng.choices(paired, k=len(paired))
            a, b = _roi(sample, 'shadow'), _roi(sample, 'live')
            if a is not None and b is not None:
                differences.append(a - b)
        return {
            'label': REFERENCE_LABEL,
            'cutoff': cutoff,
            'baseline_bets': len(live_rows),
            'baseline_roi': live,
            'roi_difference': (shadow - live) if (shadow is not None and live is not None) else None,
            'difference_ci95': _ci(differences),
        }
    except Exception:
        return None


def _arm_days_for_cutoff(test, analysis, cutoff, *, rows=None):
    if not cutoff:
        return []
    try:
        if rows is None:
            if analysis is None:
                from wongchoi_paths import NBA_ANALYSIS
                analysis = NBA_ANALYSIS
            rows = load(analysis, test)
        return [d for d in completed_days(rows, analysis, start=STARTS.get(test, START)) if d['day'] <= cutoff]
    except Exception:
        return []


def status(ledger=None, analysis=None, *, rows=None, baseline=None):
    out = {}
    resolved_baseline = baseline
    baseline_loaded = baseline is not None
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
            all_days = completed_days(test_rows, analysis, details=details, start=STARTS.get(test, START))
            result = progress(all_days, CHECKPOINTS.get(test, CHECKPOINT_BETS))
            result.update(details)
            arm_days = all_days[:result['days']]
            cutoff = arm_days[-1]['day'] if arm_days else None
            if cutoff and not baseline_loaded:
                resolved_baseline = _load_baseline(ledger, analysis)
                baseline_loaded = True
            result['baseline_reference'] = _baseline_reference(
                arm_days, cutoff, baseline=resolved_baseline, start=STARTS.get(test, START),
            )
            out[test] = result
        except Exception as exc:  # isolate one arm's corrupt JSONL or duplicate row error
            out[test] = {'ready': False, 'error': f'{type(exc).__name__}: {exc}'}
    return out


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def _evaluate_one(test, ledger, analysis, out_dir, *, rows=None, baseline=None, baseline_loaded=False):
    experiment, _ = TESTS[test]
    path = Path(out_dir) / f'{experiment}-{test}-result.json'
    if path.exists():
        frozen = json.loads(path.read_text(encoding='utf-8'))
        cutoff = frozen.get('cutoff')
        arm_days = _arm_days_for_cutoff(test, analysis, cutoff, rows=rows)
        if cutoff and not baseline_loaded:
            baseline = _load_baseline(ledger, analysis)
            baseline_loaded = True
        ref = _baseline_reference(arm_days, cutoff, baseline=baseline, start=STARTS.get(test, START))
        return {**frozen, 'baseline_reference': ref}, baseline, baseline_loaded
    if rows is None:
        if analysis is None:
            from wongchoi_paths import NBA_ANALYSIS
            analysis = NBA_ANALYSIS
        rows = load(analysis, test)
    details = {}
    days = completed_days(rows, analysis, details=details, start=STARTS.get(test, START))
    state = progress(days, CHECKPOINTS.get(test, CHECKPOINT_BETS))
    state.update(details)
    arm_days = days[:state['days']]
    cutoff = arm_days[-1]['day'] if arm_days else None
    if not state['ready']:
        if cutoff and not baseline_loaded:
            baseline = _load_baseline(ledger, analysis)
            baseline_loaded = True
        ref = _baseline_reference(arm_days, cutoff, baseline=baseline, start=STARTS.get(test, START))
        return {'status': 'not_ready', 'progress': state, 'baseline_reference': ref}, baseline, baseline_loaded
    shadow, ci95 = _arm_stats(arm_days)
    frozen = {
        'experiment': experiment,
        'test': test,
        'evaluated_at': datetime.now(timezone.utc).isoformat(),
        'progress': state,
        'cutoff': cutoff,
        'roi': shadow,
        'ci95': ci95,
        'frozen': True,
    }
    if test == 'OU_SGM_OVER':
        frozen['leg_roi'] = _leg_stats(rows, arm_days)
    _write_json(path, frozen)
    if not baseline_loaded:
        baseline = _load_baseline(ledger, analysis)
        baseline_loaded = True
    ref = _baseline_reference(arm_days, cutoff, baseline=baseline, start=STARTS.get(test, START))
    return {**frozen, 'baseline_reference': ref}, baseline, baseline_loaded


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None, rows=None, baseline=None):
    if only and only not in TESTS:
        return {}
    if out_dir is None:
        raise ValueError('out_dir required')
    targets = [only] if only else list(TESTS)
    out = {}
    resolved_baseline = baseline
    baseline_loaded = baseline is not None
    for test in targets:
        test_rows = rows.get(test) if isinstance(rows, dict) else rows
        result, resolved_baseline, baseline_loaded = _evaluate_one(
            test, ledger, analysis, out_dir,
            rows=test_rows, baseline=resolved_baseline, baseline_loaded=baseline_loaded,
        )
        out[test] = result
    return out
