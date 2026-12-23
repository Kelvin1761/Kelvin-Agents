"""Frozen 3-leg Bet Return evaluation, compared with the original buffer arm."""
import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location('sgm_return3_eval_base', Path(__file__).with_name('forward_eval.py'))
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
base.TEST = 'SGM_RETURN3'
base.EXPERIMENT = 'EXP-20261221-08'


def load(analysis):
    path = Path(analysis) / 'forward' / 'sgm_buffer_return3_v1.jsonl'
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def baseline(ledger, analysis):
    if analysis is None:
        from wongchoi_paths import NBA_ANALYSIS
        analysis = NBA_ANALYSIS
    path = Path(analysis) / 'forward' / 'sgm_buffer_v1.jsonl'
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
    details = {}
    days = base.completed_days(rows, analysis, details=details)
    if details or not path.exists():
        raise ValueError('original buffer baseline incomplete')
    covered = {d['day'] for d in days}
    needed = {r['day'] for r in load(analysis) if r.get('row_type') == 'snapshot'}
    return [{'day': d['day'], 'live': d['shadow']} for d in days], {'pending': sorted(needed - covered)}

base.load = load
base._baseline = baseline
status = base.status
evaluate = base.evaluate
