"""EXP-20261223-14：精選 v3（得分緩衝 1.5）對 v2（0.5）整張卡，首個累積滿 150 注已結算嘅完整賽日判一次。只建議，由 Kelvin 決定。"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import random
from collections import Counter
from pathlib import Path

TEST, EXPERIMENT, START, NEED = 'FEATURED_V3_POINTS', 'EXP-20261223-14', '2026-12-24', 150
_spec = importlib.util.spec_from_file_location(
    'nba_featured_v2_forward_base', Path(__file__).resolve().parents[1] / 'nba_featured_v2/forward_eval.py')
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)


def _days(analysis):
    """([(日, {arm: [(身份, 盈虧)]})], 停喺邊, 冇計嘅日子)。

    冇決定檔、決定檔冇兩張整卡或者有缺場（未生效、當晚失敗、混合版本、殘缺快照）＝嗰日冇得比，跳過兼列出；呢個判斷只睇賽前檔，同賽果無關。
    有兩張卡但未結算／對唔上＝停喺嗰度等，唔准跳過。
    """
    root, out, skipped = Path(analysis) / 'research/featured_shadow', [], []
    days = {p.stem for p in root.glob('????-??-??.json')} | {
        p.name[:10] for p in Path(analysis).glob('????-??-?? NBA Analysis*') if p.is_dir()}
    for day in sorted(d for d in days if d >= START):
        decision = root / f'{day}.json'
        if not decision.is_file():
            skipped.append(day)
            continue
        raw = decision.read_bytes()
        frozen = json.loads(raw)
        arms = frozen.get('arms') or {}
        if frozen.get('missing') or not all(isinstance(arms.get(a), list) for a in ('v2_card', 'v3_card')):
            skipped.append(day)
            continue
        path = root / f'{day}.results.json'
        if not path.is_file():
            return out, {'date': day, 'reason': 'missing_result'}, skipped
        settled = json.loads(path.read_text())
        if settled.get('decision_sha256') != hashlib.sha256(raw).hexdigest():
            raise ValueError(f'{day}: decision hash mismatch')
        row = {}
        for arm in ('v2_card', 'v3_card'):
            rows = (settled.get('arms') or {}).get(arm)
            if (not isinstance(rows, list)
                    or Counter(map(base._identity, arms[arm])) != Counter(map(base._result_identity, rows))):
                return out, {'date': day, 'reason': 'missing_or_mismatched_settlement', 'arm': arm}, skipped
            if any(r.get('state') not in ('won', 'lost', 'void') for r in rows):
                return out, {'date': day, 'reason': 'pending_settlement'}, skipped
            done = [r for r in rows if r['state'] != 'void']
            if any(isinstance(r.get('profit'), bool) or not isinstance(r.get('profit'), (int, float)) for r in done):
                raise ValueError(f'{day}: missing settlement profit')
            row[arm] = [(base._result_identity(r), float(r['profit'])) for r in done]
        out.append((day, row))
    return out, None, skipped


def status(ledger=None, analysis=None):
    days, missing, skipped = _days(analysis)
    n = sum(len(r['v3_card']) for _, r in days)
    return {TEST: {'bets': n, 'days': len(days), 'checkpoint': {'bets': NEED}, 'ready': n >= NEED and len(days) > 1, 'missing': missing, 'skipped_days': skipped}}


def _roi(values):
    return sum(values) / len(values) if values else None


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None):
    if only not in (None, TEST):
        return {}
    path = Path(out_dir) / f'{EXPERIMENT}-{TEST}-result.json'
    if path.is_file():
        return {TEST: json.loads(path.read_text())}
    days, n = [], 0
    for day in _days(analysis)[0]:
        days.append(day)
        n += len(day[1]['v3_card'])
        if n >= NEED:
            break

    def difference(sample):
        new, old = (_roi([v for _, r in sample for _, v in r[a]]) for a in ('v3_card', 'v2_card'))
        return None if new is None or old is None else round(new - old, 9)   # 浮點誤差唔可以觸發判決
    if n < NEED or len(days) < 2 or difference(days) is None:
        return {TEST: {'status': 'not_ready', 'bets': n}}
    rng = random.Random(20261223)
    boot = sorted(x for x in (difference(rng.choices(days, k=len(days))) for _ in range(10000)) if x is not None)
    dropped, added = [], []   # 兩張卡唯一唔同嘅注，淨係描述
    for _, r in days:
        new, old = ({i for i, _ in r[a]} for a in ('v3_card', 'v2_card'))
        dropped += [v for i, v in r['v2_card'] if i not in new]
        added += [v for i, v in r['v3_card'] if i not in old]
    delta = difference(days)
    result = {'test': TEST, 'experiment': EXPERIMENT, 'n_bets': n, 'baseline_bets': sum(len(r['v2_card']) for _, r in days),
              'days': len(days), 'through': days[-1][0], 'primary_delta': delta,
              'ci95': [boot[int(.025 * len(boot))], boot[int(.975 * len(boot))]],
              'dropped': {'bets': len(dropped), 'roi': _roi(dropped)}, 'added': {'bets': len(added), 'roi': _roi(added)},
              'verdict': 'recommend_rollback' if delta < 0 else 'continue'}
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('x', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    except FileExistsError:
        result = json.loads(path.read_text())
    return {TEST: result}
