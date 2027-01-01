"""Draft evaluation for EXP-20261221-01; not wired to tracker or production."""
import importlib.util
import json
import random
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

TEST = 'SGM_BUFFER'
EXPERIMENT = 'EXP-20261221-01'
START = '2026-12-22'
# D33（Kelvin 2027-01-01 批准）：12-26 斷網令 21:00 班提早跑，冇合格快照；逐日寫死，將來有資料都唔計。
EXCLUDED_DAYS = frozenset({'2026-12-26'})


def load(analysis):
    path = Path(analysis) / 'forward' / 'sgm_buffer_v1.jsonl'
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def completed_days(rows, analysis=None, *, details=None):
    """Stop at the first recorded day containing an unsettled selected ticket."""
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
        if day in EXCLUDED_DAYS:
            if details is not None:
                details.setdefault('excluded_days', []).append(day)
            continue
        if day not in snapshots:
            if analysis is not None:
                path = Path(__file__).resolve().parents[1] / 'nba_featured_v2' / 'forward_eval.py'
                spec = importlib.util.spec_from_file_location('featured_v2_rest_days', path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                if module._rest_day(Path(analysis) / 'research' / 'featured_shadow', day):
                    continue
            # D34（Kelvin 2027-01-01 批准）：系統原因缺日跳過並寫明，同 nba_ou_sgm 一樣
            if details is not None:
                details.setdefault('missing_days', []).append(day)
            continue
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
        if count >= 100:
            break
    return {'bets': count, 'days': len(used), 'checkpoint': {'bets': 100}, 'ready': count >= 100}


def status(ledger=None, analysis=None, *, rows=None):
    if rows is None:
        if analysis is None:
            from wongchoi_paths import NBA_ANALYSIS
            analysis = NBA_ANALYSIS
        rows = load(analysis)
    details = {}
    result = progress(completed_days(rows, analysis, details=details))
    result.update(details)
    return {TEST: result}


def _baseline(ledger, analysis, *, start=None):
    path = Path(__file__).resolve().parents[1] / 'nba_sgm_return' / 'evaluate.py'
    spec = importlib.util.spec_from_file_location('sgm_return_buffer_baseline', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    details = {}
    days = module._days(ledger, analysis, details, start=start)
    return days, details


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None, rows=None, baseline=None):
    if only and only != TEST:
        return {}
    if out_dir is None:
        raise ValueError('out_dir required')
    path = Path(out_dir) / f'{EXPERIMENT}-{TEST}-result.json'
    if path.exists():
        return {TEST: json.loads(path.read_text())}
    if rows is None:
        if analysis is None:
            from wongchoi_paths import NBA_ANALYSIS
            analysis = NBA_ANALYSIS
        rows = load(analysis)
    details = {}
    days = completed_days(rows, analysis, details=details)
    state = progress(days)
    state.update(details)
    if not state['ready']:
        return {TEST: {'status': 'not_ready', 'progress': state}}
    days = days[:state['days']]
    left_out = EXCLUDED_DAYS | set(state.get('missing_days', []))   # 紙上注冇參與嘅日子，同期對照一樣唔計
    baseline_missing = False
    if baseline is None:
        try:
            baseline, details = _baseline(ledger, analysis)
            baseline_missing = (any(START <= d <= days[-1]['day'] for d in details.get('pending', []))   # 上游遇未結算即停，之後嘅日子讀唔到，剔走都唔算齊
                                or any(START <= item.get('day', '') <= days[-1]['day'] and item.get('day') not in left_out
                                       for item in details.get('skipped', [])))
        except Exception:
            baseline, baseline_missing = [], True
    if baseline_missing:
        baseline = []
    byday = {d['day']: d.get('live', []) for d in baseline if d['day'] not in left_out}
    cutoff = days[-1]['day']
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
    for _ in range(2000):
        sample = rng.choices(days, k=len(days))
        a, b = roi(sample, 'shadow'), roi(sample, 'live')
        if a is not None:
            values.append(a)
        if a is not None and b is not None:
            differences.append(a - b)
    def ci(xs):
        xs.sort()
        return [xs[int(len(xs)*.025)], xs[int(len(xs)*.975)-1]] if xs else [None, None]
    result = {'experiment': EXPERIMENT, 'test': TEST, 'evaluated_at': datetime.now(timezone.utc).isoformat(),
              'progress': state, 'cutoff': cutoff, 'roi': shadow, 'ci95': ci(values),
              'baseline_missing': baseline_missing or not any(d['live'] for d in days),
              'baseline_bets': sum(len(d['live']) for d in days), 'baseline_roi': live,
              'roi_difference': shadow-live if live is not None else None, 'difference_ci95': ci(differences),
              'excluded_days': [d for d in state.get('excluded_days', []) if d <= cutoff], 'excluded_days_source': 'D33',
              'missing_days': [d for d in state.get('missing_days', []) if d <= cutoff], 'missing_days_source': 'D34'}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    tmp.replace(path)
    return {TEST: result}
