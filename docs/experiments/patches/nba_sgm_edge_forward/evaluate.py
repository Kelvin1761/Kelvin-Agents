"""Frozen EXP-20261218-09: 600 settled bets, day-cluster bootstrap."""
import json
import random
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

TEST = 'SGM_EDGE'
EXPERIMENT = 'EXP-20261218-09'


def load(analysis):
    path = Path(analysis) / 'forward' / 'sgm_edge_v1.jsonl'
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def progress(rows):
    settled = [r for r in rows if r.get('row_type') == 'settlement' and r.get('outcome') in ('hit', 'miss')]
    return {'bets': len(settled), 'days': len({r['day'] for r in settled}),
            'checkpoint': {'bets': 600}, 'ready': len(settled) >= 600,
            'power_limit': '600 張未保證足夠功效；有效獨立樣本取決於賽日數同賠率波動。'}


def status(ledger=None, analysis=None, *, rows=None):
    if rows is None:
        if analysis is None:
            from wongchoi_paths import NBA_ANALYSIS
            analysis = NBA_ANALYSIS
        rows = load(analysis)
    return {TEST: progress(rows)}


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None, rows=None):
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
    state = progress(rows)
    if not state['ready']:
        return {TEST: {'status': 'not_ready', 'progress': state}}
    settled = sorted((r for r in rows if r.get('row_type') == 'settlement' and r.get('outcome') in ('hit', 'miss')),
                     key=lambda r: (r['day'], r['game_tag']))
    # Include the full day on which 600 is first reached.
    cutoff = settled[599]['day']
    settled = [r for r in settled if r['day'] <= cutoff]
    clusters = defaultdict(list)
    for row in settled:
        clusters[row['day']].append(row['pnl'])
    days = sorted(clusters)
    rng = random.Random(20261218)
    draws = []
    for _ in range(2000):
        sampled = [pnl for day in rng.choices(days, k=len(days)) for pnl in clusters[day]]
        draws.append(sum(sampled) / len(sampled))
    draws.sort()
    ci = [draws[49], draws[1949]]
    result = {'experiment': EXPERIMENT, 'test': TEST, 'evaluated_at': datetime.now(timezone.utc).isoformat(),
              'n_bets': len(settled), 'days': len(days), 'roi': sum(r['pnl'] for r in settled)/len(settled),
              'ci95': ci, 'pass': ci[0] > 0, 'progress': state, 'power_limit': state['power_limit']}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    tmp.replace(path)
    return {TEST: result}
