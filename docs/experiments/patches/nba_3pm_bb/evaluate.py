"""EXP-20261212-02 frozen 3PM shadow evaluation; no interim outcome analysis."""
from __future__ import annotations

import json
import math
import random
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

EXPERIMENT = 'EXP-20261212-02'
TEST = '3PM_BB'
START = '2026-12-12'
TARGET = 2000
DRAWS = 1000
SEED = 20261212
LEDGER = Path.home() / 'WongChoiData' / 'NBA_Market_Eval' / 'ledger'
REPORTS = Path.home() / 'WongChoiData' / 'NBA_Market_Eval' / 'reports'
_JSON = sqlite3.connect(':memory:', check_same_thread=False)      # 只用嚟驗 JSON，唔掂任何檔


def _key(row):
    try:
        line = float(row['line'])
        if not math.isfinite(line) or not row.get('game_tag') or not row.get('player'):
            return None
        return (row['target_date'], row['game_tag'], row['player'], line)
    except (KeyError, TypeError, ValueError):
        return None


def _prob(value):
    try:
        p = float(value)
        return p if math.isfinite(p) and 0 <= p <= 1 else None
    except (TypeError, ValueError):
        return None


def _looks_complete(line):
    """跳過之前先核對成行真係一個完整 JSON 物件。用 sqlite 驗，唔使砌 dict，快過 json.loads。

    以前只數引號同括號，夾得返但內容壞咗嘅行會靜靜跳過。有反斜線或者 NUL（sqlite 睇到 NUL 就當完）就唔估。
    """
    return ('\\' not in line and '\0' not in line and line.lstrip().startswith('{')
            and _JSON.execute('SELECT json_valid(?)', (line,)).fetchone()[0] == 1)


def load(ledger=None):
    rows = []
    for path in sorted(Path(ledger or LEDGER).glob('*.jsonl')):
        if path.stem < START:
            continue
        with path.open(encoding='utf-8') as handle:
            # 只解讀下面用到嘅行；其他市場佔八成（I208，結果逐項一樣）。唔係完整 JSON 嘅行照解讀，等佢照樣報錯。
            rows.extend(json.loads(line) for line in handle if line.strip() and (
                '"fg3m"' in line or '"no_prediction"' in line or not _looks_complete(line)))
    exclusions = {(r.get('target_date'), r.get('game_tag')) for r in rows if r.get('row_type') == 'no_prediction'}
    models, settlements = {}, {}
    for r in rows:
        key = _key(r)
        if not key or key[0] < START or r.get('market') != 'fg3m':
            continue
        if (key[0], None) in exclusions or (key[0], key[1]) in exclusions:
            continue
        side = r.get('side') or 'over'
        if side not in ('over', 'under'):
            continue
        kind = r.get('row_type')
        if kind == 'settlement':
            settlements.setdefault((key, side), r)
        elif kind in ('model_obs', 'ou_model_obs') and r.get('snapshot_role') == 'production' and r.get('post_tip') is False:
            p, bb = _prob(r.get('p_final')), _prob(r.get('p_3pm_bb'))
            if p is None or bb is None or not r.get('recorded_at'):
                continue
            rank = (str(r['recorded_at']), 0 if side == 'over' else 1, str(r.get('snapshot_id', '')))
            if key not in models or rank < models[key][0]:
                models[key] = (rank, r, p, bb, side)
    out = []
    for key, (_, r, p, bb, side) in sorted(models.items()):
        s = settlements.get((key, side))
        if not s or s.get('outcome') not in ('hit', 'miss') or s.get('y') not in (0, 1):
            continue
        y = int(s['y'])
        if side == 'under':
            p, bb, y = 1 - p, 1 - bb, 1 - y
        day = (date.fromisoformat(key[0]) - timedelta(days=1)).isoformat()
        out.append({'day': day, 'side': side, 'p_final': p, 'p_3pm_bb': bb, 'y': y})
    return out


def window(rows):
    selected = []
    for day in sorted({r['day'] for r in rows}):
        selected.extend(r for r in rows if r['day'] == day)
        if len(selected) >= TARGET:
            break
    return selected


def progress(rows):
    used = window(rows)
    return {'bets': len(used), 'days': len({r['day'] for r in used}),
            'checkpoint': {'bets': TARGET}, 'ready': len(used) >= TARGET}


def _loss(p, y):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return -math.log(p if y else 1 - p)


def _summary(rows):
    if not rows:
        return {'n': 0, 'delta': None}
    return {'n': len(rows), 'delta': sum(_loss(r['p_3pm_bb'], r['y']) - _loss(r['p_final'], r['y']) for r in rows) / len(rows)}


def judge(rows):
    rows = window(rows)
    groups = defaultdict(list)
    for r in rows:
        groups[r['day']].append(_loss(r['p_3pm_bb'], r['y']) - _loss(r['p_final'], r['y']))
    keys = sorted(groups)
    rng = random.Random(SEED)
    draws = []
    for _ in range(DRAWS):
        sample = [v for day in (rng.choice(keys) for _ in keys) for v in groups[day]]
        draws.append(sum(sample) / len(sample))
    draws.sort()
    ci = [draws[24], draws[974]]
    delta = _summary(rows)['delta']
    verdict = '建議上線' if ci[1] < 0 else '交 Kelvin' if delta < 0 else 'REJECT'
    calibration = []
    for i in range(10):
        group = [r for r in rows if min(int(r['p_3pm_bb'] * 10), 9) == i]
        calibration.append({'bin': f'{i / 10:.1f}–{(i + 1) / 10:.1f}', 'n': len(group),
                            'p_3pm_bb': sum(r['p_3pm_bb'] for r in group) / len(group) if group else None,
                            'p_final': sum(r['p_final'] for r in group) / len(group) if group else None,
                            'hit_rate': sum(r['y'] for r in group) / len(group) if group else None})
    return {'n_legs': len(rows), 'days': len(groups), 'primary_delta': delta, 'ci95': ci,
            'verdict': verdict, 'calibration': calibration,
            'sides': {side: _summary([r for r in rows if r['side'] == side]) for side in ('over', 'under')},
            'sides_note': '按每條線去重後選用嘅原始方向分組，同時有兩邊時優先同時間嘅 Over；機率及結果統一為 Over',
            'featured_change': '無法從 shadow 機率推斷精選改變；需要完整揀注反事實資料',
            'rollback': '如上線，另開 2000 腿撤回 forward；CI 下界 > 0 即撤回'}


def status(ledger=None, analysis=None):
    return {TEST: progress(load(ledger))}


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None):
    if only and only != TEST:
        return {}
    path = Path(out_dir or REPORTS) / f'{EXPERIMENT}-{TEST}-result.json'
    if path.is_file():
        return {TEST: json.loads(path.read_text(encoding='utf-8'))}
    rows = load(ledger)
    state = progress(rows)
    if not state['ready']:
        return {TEST: {'status': 'not_ready', 'progress': state}}
    result = {'experiment': EXPERIMENT, 'test': TEST, 'evaluated_at': datetime.now(timezone.utc).isoformat(),
              'progress': state, **judge(rows)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return {TEST: result}
