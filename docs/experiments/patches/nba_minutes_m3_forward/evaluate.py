"""M3 rollback guard: provisional M2 thresholds, pending Opus approval.

Compare first pre-tip M3 production observation with its M2 shadow, segmented by
full probability model ID (the whole ID, not only the M3 coefficient sha: changing the M2／MS2
coefficients while the M3 file stays the same starts a new segment and a new frozen verdict);
affected = first-out or returning pool > 0. Never changes the model.

Scope: only the FIRST pre-tip production observation of each leg is evaluated. A leg whose first
observation fell back to M2 (no `p_ms4`) is not counted, even if a later observation had M3.
"""
import json
import hashlib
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
EXPERIMENT, TEST = 'EXP-20261203-01', 'M3F'
CHECKPOINT = {'persist_player_games': 400, 'days': 21}
SKILLS = REPO / '.agents/skills/nba'


def _ll(p, y):
    p = min(max(float(p), 1e-6), 1 - 1e-6)
    return -math.log(p if y else 1 - p)


def coefficient_version():
    """Full probability model ID the current code publishes under M3 (empty if it would publish M2)."""
    sys.path.insert(0, str(SKILLS))
    from nba_engine import model
    import os
    saved = os.environ.pop('WC_NBA_MINUTES_MODEL', None)
    try:
        ident = model.probability_model_id()
    finally:
        if saved is not None:
            os.environ['WC_NBA_MINUTES_MODEL'] = saved
    return ident if ident.startswith('nba_engine:ms2m3:') else ''


def rows(ledger=None, version=None):
    version = version or coefficient_version()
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
                  ):
                if key not in obs or str(r.get('recorded_at')) < str(obs[key].get('recorded_at')):
                    obs[key] = r
        for key, r in obs.items():
            s = settle.get(key)
            # 先揀最早嘅合資格 obs，再核對完整 ID／p_ms4；唔符合 = 成腿唔計（唔會跳去第二筆）
            if (not s or not version or str(r.get('probability_model_id') or '') != version
                    or r.get('p_ms2_m2') is None or r.get('p_ms4') is None):
                continue
            y = s['outcome'] == 'hit'
            out.append({'day': day, 'player_game': (day, key[0], key[1]), 'persist': float(r.get('first_game_out_pool') or 0) > 0 or float(r.get('returning_pool') or 0) > 0,
                        'd': _ll(r['p_ms4'], y) - _ll(r['p_ms2_m2'], y)})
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
    version = coefficient_version()
    p = progress(rows(ledger, version))
    p['coefficient_version'] = version
    p.pop('used_days')
    return {TEST: p}


def evaluate(ledger=None, analysis=None, out_dir=None, *, force=False, only=None):
    if only and only != TEST:
        return {}
    version = coefficient_version()
    path = Path(out_dir or REPORTS) / f'{EXPERIMENT}-{TEST}-{hashlib.sha256(version.encode()).hexdigest()[:12]}-result.json'
    if path.is_file() and not force:
        return {TEST: json.loads(path.read_text())}
    data = rows(ledger, version)
    p = progress(data)
    if not p['ready']:
        p.pop('used_days')
        return {TEST: {'status': 'not_ready', 'progress': p}}
    used = [r for r in data if r['day'] in set(p['used_days'])]
    mean, ci = _boot(used)
    smean, sci = _boot([r for r in used if r['persist']])
    verdict = 'recommend_rollback' if ci[0] is not None and ci[0] > 0 else 'keep'
    p.pop('used_days')
    result = {'experiment': EXPERIMENT, 'test': TEST, 'probability_model_id': version, 'evaluated_at': datetime.now(timezone.utc).isoformat(),
              'coefficient_version': version, 'progress': p, 'n_legs': len(used), 'delta_new_minus_old': mean, 'ci95': ci,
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
