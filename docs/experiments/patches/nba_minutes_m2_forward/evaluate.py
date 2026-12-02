"""EXP-20261202-06：M2 上場時間上線後嘅 rollback forward（凍結）。

母體：ledger 每腿第一個開波前 production model_obs，`probability_model_id` 以 `nba_engine:ms2m2:` 開頭
（M2 發佈），有 `p_ms2`（舊 MS2，rollback shadow）同 `p_ms3`（新發佈）、價、核實結算（hit／miss）。
夠數：`pool_persist` ≥ 20 嘅球員場次 ≥ 400 而且 ≥ 21 個比賽日（整日截），判一次、凍結。
判決：Δ = 平均 log-loss(新 p_ms3) − log-loss(舊 p_ms2)，按日 bootstrap 2,000 次（seed 20261206）：
  CI 下限 > 0（舊版顯著較好）= recommend_rollback（Kelvin 決定）；否則 keep。全體同持續傷缺子集都報。
"""
import json
import math
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'Horse_Racing_Dashboard/backend'))
from services.nba_tracking import _verified_settlement  # noqa: E402

LEDGER = Path.home() / 'WongChoiData/NBA_Market_Eval/ledger'
REPORTS = Path.home() / 'WongChoiData/NBA_Market_Eval/reports'
EXPERIMENT, TEST = 'EXP-20261202-06', 'M2F'
CHECKPOINT = {'persist_player_games': 400, 'days': 21}
PREFIX = 'nba_engine:ms2m2:'


def _ll(p, y):
    p = min(max(float(p), 1e-6), 1 - 1e-6)
    return -math.log(p if y else 1 - p)


def rows(ledger=None):
    out = []
    for path in sorted(Path(ledger or LEDGER).glob('????-??-??.jsonl')):
        day = path.stem
        obs, settle = {}, {}
        for line in path.open():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get('target_date') != day:
                continue
            key = (r.get('game_tag'), r.get('player'), r.get('market'), r.get('line'), r.get('side') or 'over')
            if r.get('row_type') == 'settlement' and r.get('outcome') in ('hit', 'miss') and _verified_settlement(r):
                settle.setdefault(key, r)
            elif (r.get('row_type') == 'model_obs' and r.get('snapshot_role') == 'production' and r.get('post_tip') is False
                  and not r.get('late_write') and r.get('tip_unknown') is not True
                  and str(r.get('probability_model_id') or '').startswith(PREFIX)):
                if key not in obs or str(r.get('recorded_at')) < str(obs[key].get('recorded_at')):
                    obs[key] = r
        for key, r in obs.items():
            s = settle.get(key)
            if not s or r.get('p_ms2') is None or r.get('p_ms3') is None:
                continue
            y = s['outcome'] == 'hit'
            out.append({'day': day, 'player_game': (day, key[0], key[1]), 'persist': float(r.get('pool_persist') or 0) >= 20,
                        'd': _ll(r['p_ms3'], y) - _ll(r['p_ms2'], y)})
    return out


def progress(data):
    days = sorted({r['day'] for r in data})
    used, pg = [], set()
    for d in days:
        used.append(d)
        pg |= {r['player_game'] for r in data if r['day'] == d and r['persist']}
        if len(used) >= CHECKPOINT['days'] and len(pg) >= CHECKPOINT['persist_player_games']:
            break
    return {'days': len(used), 'persist_player_games': len(pg), 'checkpoint': dict(CHECKPOINT),
            'ready': len(used) >= CHECKPOINT['days'] and len(pg) >= CHECKPOINT['persist_player_games'], 'used_days': used}


def _boot(data, seed=20261206):
    g = defaultdict(list)
    for r in data:
        g[r['day']].append(r['d'])
    days = sorted(g)
    if len(days) < 2:
        return None, [None, None]
    rng = random.Random(seed)
    b = []
    for _ in range(2000):
        xs = [x for d in (rng.choice(days) for _ in days) for x in g[d]]
        b.append(sum(xs) / len(xs))
    b.sort()
    allx = [r['d'] for r in data]
    return sum(allx) / len(allx), [b[50], b[1949]]


def status(ledger=None, analysis=None):
    p = progress(rows(ledger))
    p.pop('used_days')
    return {TEST: p}


def evaluate(ledger=None, analysis=None, out_dir=None, *, force=False, only=None):
    if only and only != TEST:
        return {}
    path = Path(out_dir or REPORTS) / f'{EXPERIMENT}-{TEST}-result.json'
    if path.is_file() and not force:
        return {TEST: json.loads(path.read_text())}
    data = rows(ledger)
    p = progress(data)
    if not p['ready']:
        p.pop('used_days')
        return {TEST: {'status': 'not_ready', 'progress': p}}
    used = [r for r in data if r['day'] in set(p['used_days'])]
    mean, ci = _boot(used)
    smean, sci = _boot([r for r in used if r['persist']])
    verdict = 'recommend_rollback' if ci[0] is not None and ci[0] > 0 else 'keep'
    p.pop('used_days')
    result = {'experiment': EXPERIMENT, 'test': TEST, 'evaluated_at': datetime.now(timezone.utc).isoformat(),
              'progress': p, 'n_legs': len(used), 'delta_new_minus_old': mean, 'ci95': ci,
              'persist_subset': {'delta': smean, 'ci95': sci}, 'verdict': verdict}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    tmp.replace(path)
    return {TEST: result}


if __name__ == '__main__':
    import argparse
    a = argparse.ArgumentParser(); a.add_argument('mode', choices=('status', 'evaluate')); m = a.parse_args().mode
    print(json.dumps(status() if m == 'status' else evaluate(), ensure_ascii=False, indent=1))
