"""EXP-20261202-01：SGM 穩膽（C 公式）應唔應該復出 —— 絕對 ROI forward（Kelvin 2026-12-02）。

重用 EXP-20261129-10（`nba_sgm_c/evaluate.py`）嘅凍結載入同結算：production 21:00 C 注單、開波前 Sportsbet 真報價、
grace 3 日核實結算。只取 `live`（C）臂嘅絕對 ROI，唔同 B2 比。判決凍結：
  夠數 = ≥30 個有注比賽日而且 ≥100 注（整日截）；
  按日 bootstrap 2,000 次（seed 20261202）ROI 95% CI：下限 > 0 = bring_back（建議復出，Kelvin 決定）；
  上限 < 0 = stay_track_only；跨零 = undecided（繼續追蹤，唔准提早停）。
修訂 1（Kelvin 2026-12-26）：按 `probability_model_id` 分開計、分開判，做法同 SC 一樣；混合版本嘅注報異常，唔計入任何一個版本。
"""
import argparse
import importlib.util
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
_spec = importlib.util.spec_from_file_location('nba_sgm_c_eval', HERE.parents[1] / 'nba_sgm_c' / 'evaluate.py')
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)

EXPERIMENT = 'EXP-20261202-01'
TEST = 'SR'
START = '2026-11-30'
CHECKPOINT = {'days': 30, 'bets': 100}


def _days(ledger=None, analysis=None, details=None, *, start=None):
    """start：dashboard 對照只要呢日起嘅賽日（冇畀就照舊全部，判決一律用全部）。"""
    kwargs = {'start': start} if start else {}
    return [d for d in base.load(ledger, analysis, diagnostics=details if details is not None else {}, **kwargs) if d['day'] >= START]


def progress(days):
    used, bets = [], 0
    for day in days:
        if not day['live']:
            continue
        used.append(day)
        bets += len(day['live'])
        if len(used) >= CHECKPOINT['days'] and bets >= CHECKPOINT['bets']:
            break
    rows = [r for d in used for r in d['live']]
    return {'days': len(used), 'bets': bets, 'checkpoint': CHECKPOINT.copy(),
            'ready': len(used) >= CHECKPOINT['days'] and bets >= CHECKPOINT['bets'],
            'roi_so_far': sum(r['pnl'] for r in rows) / len(rows) if rows else None,
            'hit_rate_so_far': sum(r['win'] for r in rows) / len(rows) if rows else None}


def judge(days):
    used = [day for day in days if day['live']][:progress(days)['days']]
    rows = [r for d in used for r in d['live']]
    roi = sum(r['pnl'] for r in rows) / len(rows) if rows else None
    rng = random.Random(20261202)
    draws = []
    for _ in range(2000):
        sample = [rng.choice(used) for _ in used]
        xs = [r['pnl'] for d in sample for r in d['live']]
        if xs:
            draws.append(sum(xs) / len(xs))
    draws.sort()
    lo, hi = (draws[int(.025 * len(draws))], draws[int(.975 * len(draws)) - 1]) if draws else (None, None)
    verdict = ('insufficient' if roi is None or lo is None else
               'bring_back' if lo > 0 else 'stay_track_only' if hi < 0 else 'undecided')
    return {'days': len(used), 'n_bets': len(rows), 'roi': roi, 'ci95': [lo, hi], 'verdict': verdict,
            'hit_rate': sum(r['win'] for r in rows) / len(rows) if rows else None,
            'profit_units': sum(r['pnl'] for r in rows)}


def status(ledger=None, analysis=None, *, days=None):
    details = {}
    days = _days(ledger, analysis, details) if days is None else days
    return {TEST: {**base.helpers.segment_status(base.split(days), progress, details), 'start': START}}


def evaluate(ledger=None, analysis=None, out_dir=None, *, force=False, only=None, days=None, version=None):
    """version 冇畀 = 現役模型版本。舊嘅唔分版本凍結檔如果存在就照讀，唔會重判。"""
    if only and only != TEST:
        return {}
    path = Path(out_dir or base.REPORTS) / f'{EXPERIMENT}-{TEST}-result.json'
    if path.is_file() and not force:
        return {TEST: json.loads(path.read_text())}
    parts = None
    if version is None:
        parts = base.split(_days(ledger, analysis) if days is None else days)
        version = parts[-1][0] if parts else None
    if version:
        path = base.helpers.segment_path(path.parent, EXPERIMENT, TEST, version)
        if path.is_file() and not force:
            return {TEST: json.loads(path.read_text())}
    if parts is None:
        parts = base.split(_days(ledger, analysis) if days is None else days)
    days = dict(parts).get(version, [])
    state = progress(days)
    if not state['ready']:
        return {TEST: {'status': 'not_ready', 'progress': state}}
    result = {'experiment': EXPERIMENT, 'test': TEST, 'probability_model_id': version, 'evaluated_at': datetime.now(timezone.utc).isoformat(),
              'start': START, 'progress': state, **judge(days)}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    tmp.replace(path)
    return {TEST: result}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('status', 'evaluate'))
    args = parser.parse_args()
    print(json.dumps(status() if args.mode == 'status' else evaluate(), ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
