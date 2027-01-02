"""Frozen v2 versus contemporaneous v1 paper card rollback checkpoint.

Only recorded, settled shadow decisions are used. Resample whole game days jointly.
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from datetime import date, datetime, timedelta
from collections import Counter
from zoneinfo import ZoneInfo
import sys

sys.path.append(str(Path(__file__).resolve().parents[4] / ".agents/skills/shared_wong_choi"))
from frozen_specs import freeze_featured, read_featured

TEST = 'FEATURED_V2_ROLLBACK'
EXPERIMENT = 'EXP-20261220-01'
START = '2026-12-22'
NEED = 150


def _rest_day(base, day):
    """Cache only a confirmed historical, zero-game ESPN double query."""
    path = base / f'{day}.schedule.json'
    if path.is_file():
        try:
            data = json.loads(path.read_text())
            return (data.get('date') == day and data.get('source') == 'espn_two_us_dates'
                    and data.get('reachable') is True and data.get('game_tags') == [])
        except (OSError, ValueError, AttributeError):
            return False
    if date.fromisoformat(day) >= datetime.now(ZoneInfo('Australia/Sydney')).date():
        return False
    nba = Path(__file__).resolve().parents[4] / '.agents/skills/nba'
    if str(nba) not in sys.path:
        sys.path.insert(0, str(nba))
    from nba_schedule import load_espn_schedule
    tags, reachable = load_espn_schedule(day)
    if not reachable or tags:
        return False
    base.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('x', encoding='utf-8') as f:
            json.dump({'date': day, 'source': 'espn_two_us_dates',
                       'reachable': True, 'game_tags': []}, f)
    except FileExistsError:
        return _rest_day(base, day)
    return True


def _identity(pick):
    return tuple(pick.get(k) for k in ('game_tag', 'player', 'market', 'ou_line', 'side', 'price'))


def _result_identity(row):
    legs = row.get('legs')
    if not isinstance(legs, list) or len(legs) != 1 or not isinstance(legs[0], dict):
        return None
    return _identity({**legs[0], 'game_tag': row.get('game_tag'), 'price': row.get('odds')})


def _days(analysis):
    """([(日, v2 盈虧, v1 盈虧)], 停喺邊, 跳過嘅日子)。

    D41（Kelvin 2027-01-02 批准）：過咗去嘅賽日冇賽前決定檔，或者決定檔寫住有缺場＝系統原因冇得比，
    跳過兼列出，同精選 v3 一樣；呢個判斷只睇賽前檔，同賽果無關。未結算、對唔上、矛盾紀錄照舊停低。
    """
    skipped, today = [], datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    base = Path(analysis) / 'research' / 'featured_shadow'
    result = []
    root = Path(analysis)
    dates = {p.stem for p in base.glob('????-??-??.json') if p.stem >= START}
    dates |= {p.name[:10] for p in root.glob('????-??-?? NBA Analysis*') if p.is_dir() and p.name[:10] >= START}
    dates |= {p.name[:10] for p in base.glob('????-??-??.results.json') if p.name[:10] >= START}
    if not dates:
        return result, None, skipped
    current, last = date.fromisoformat(START), date.fromisoformat(max(dates))
    while current <= last:
        day = current.isoformat()
        current += timedelta(days=1)
        decision, path = base / f'{day}.json', base / f'{day}.results.json'
        if not decision.is_file() and not path.is_file() and _rest_day(base, day):
            continue
        if not decision.is_file() and not path.is_file() and day < today:
            skipped.append(day)
            continue
        raw = decision.read_bytes() if decision.is_file() else b''
        decision_data = json.loads(raw) if raw else {}
        arms = decision_data.get('arms') or {}
        baseline, shadow = decision_data.get('baseline'), arms.get('v1_shadow')
        # 今日或者之後嘅決定檔開波前仲可以補跑換走，未算缺日
        incomplete = bool(raw) and day < today and (bool(decision_data.get('missing'))
                                    or not isinstance(baseline, list) or not isinstance(shadow, list))
        if incomplete and not path.is_file():
            skipped.append(day)
            continue
        if not decision.is_file() or not path.is_file():
            return result, {'date': day, 'reason': 'missing_decision_or_result',
                            'has_decision': decision.is_file(), 'has_result': path.is_file()}, skipped
        data = json.loads(path.read_text())
        if data.get('decision_sha256') != hashlib.sha256(raw).hexdigest():
            raise ValueError(f'{day}: decision hash mismatch')
        if incomplete:
            skipped.append(day)
            continue
        if not isinstance(baseline, list) or not isinstance(shadow, list) or decision_data.get('missing'):
            return result, {'date': day, 'reason': 'missing_decisions'}, skipped
        arms = data.get('arms') or {}
        if not isinstance(arms.get('baseline'), list) or not isinstance(arms.get('v1_shadow'), list):
            return result, {'date': day, 'reason': 'missing_settlement_arms'}, skipped
        # v2 只會喺 v1 揀咗嘅注入面再篩（唔換注），所以每注 v2 都一定要有同場 v1 shadow 注；
        # 「v1 冇出」嘅場唔可能有 v2 注，唔接受任何豁免。
        v1_games = {p.get('game_tag') for p in shadow if isinstance(p, dict)}
        if any(not isinstance(p, dict) or not p.get('game_tag') or p['game_tag'] not in v1_games for p in baseline):
            return result, {'date': day, 'reason': 'missing_v1_game'}, skipped
        a, b = arms['baseline'], arms['v1_shadow']
        for arm, picks, rows in (('baseline', baseline, a), ('v1_shadow', shadow, b)):
            if (any(not isinstance(p, dict) or any(x is None for x in _identity(p)) for p in picks)
                    or any(not isinstance(r, dict) for r in rows)
                    or Counter(map(_identity, picks)) != Counter(map(_result_identity, rows))):
                missing = []
                if all(isinstance(p, dict) for p in picks) and all(isinstance(r, dict) for r in rows):
                    expected = Counter(map(_identity, picks))
                    actual = Counter(map(_result_identity, rows))
                    missing = [list(identity) for identity in (expected - actual).elements()]
                return result, {'date': day, 'reason': 'missing_or_mismatched_settlement',
                                'arm': arm, 'missing_picks': missing}, skipped
        if any(r.get('state') not in ('won', 'lost', 'void') for r in a + b):
            return result, {'date': day, 'reason': 'pending_settlement'}, skipped
        def profits(rows):
            out = []
            for row in rows:
                if row['state'] == 'void':
                    continue
                value = row.get('profit')
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    raise ValueError(f'{day}: missing settlement profit')
                out.append(float(value))
            return out
        result.append((day, profits(a), profits(b)))
    return result, None, skipped


def status(ledger=None, analysis=None):
    days, missing, skipped = _days(analysis)
    n = sum(len(a) for _, a, _ in days)
    return {TEST: {'bets': n, 'days': len(days), 'checkpoint': {'bets': NEED},
                   'ready': n >= NEED, 'missing': missing, 'skipped_days': skipped}}


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None):
    if only not in (None, TEST):
        return {}
    path = Path(out_dir) / f'{EXPERIMENT}-{TEST}-result.json'
    if path.is_file():
        return {TEST: read_featured(path, TEST)}
    days, n = [], 0
    usable, _, skipped = _days(analysis)
    for day in usable:
        days.append(day)
        n += len(day[1])
        if n >= NEED:
            break
    if n < NEED:
        return {TEST: {'status': 'not_ready', 'bets': n}}
    def difference(sample):
        a = [x for _, aa, _ in sample for x in aa]
        b = [x for _, _, bb in sample for x in bb]
        return sum(a) / len(a) - sum(b) / len(b) if a and b else None
    delta = difference(days)
    if delta is None or len(days) < 2:
        return {TEST: {'status': 'not_ready', 'bets': n}}
    rng = random.Random(20261220)
    samples = []
    for _ in range(10000):
        value = difference(rng.choices(days, k=len(days)))
        if value is not None:
            samples.append(value)
    samples.sort()
    if len(samples) < 9500:
        return {TEST: {'status': 'not_ready', 'bets': n}}
    lo, hi = samples[int(.025 * len(samples))], samples[int(.975 * len(samples))]
    result = {'test': TEST, 'experiment': EXPERIMENT, 'n_bets': n, 'baseline_bets': sum(len(b) for _, _, b in days),
              'days': len(days), 'through': days[-1][0], 'primary_delta': delta,
              'ci95': [lo, hi],
              'skipped_days': [d for d in skipped if d <= days[-1][0]], 'skipped_days_source': 'D41'}
    return {TEST: freeze_featured(path, result)}
