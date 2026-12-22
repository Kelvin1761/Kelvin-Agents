"""Paper O/U SGM arms; independent joint probability approximation.

BUFFER = v2（EXP-20261222-07，Kelvin 2026-12-22）：一定三腳、普通 EV > 0 就出、唔限張數、同場腳唔重複、
損益唔計 Bet Return 退款。
OVER = v1（EXP-20261222-22，Kelvin 2026-12-22 批）：BUFFER 合資格腳只留「大」，按帶方向緩衝總和排，真報價 ≥2，每場只出一張，
唔要求模型 EV > 0（探索見模型 EV > 0 嘅腳反而高估）；BUFFER 照記做對照。v1（EXP-20261221-08）冇出過單就被取代。VALUE（EXP-20261221-09）已停，排程唔再叫。
"""
from __future__ import annotations

import fcntl
import hashlib
import heapq
import itertools
import json
import math
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from nba_daily_auto.nba_bonus_sgm import REFUND
from nba_engine import featured
from nba_engine.featured_strategy_shadow import signed_buffer
from nba_engine.legs import MARKET
from nba_engine.model import nb_median
from nba_engine.slips.joint import outcomes
from nba_identity import player_name_key

BUFFER = 'nba-ou-sgm-buffer-v2'
VALUE = 'nba-ou-sgm-value-v1'
OVER = 'nba-ou-sgm-over-v1'
ARMS = (BUFFER, VALUE, OVER)
MIN_OVER_PRICE = 2.0
OVER_QUOTES_PER_GAME = 3   # 每場只出一張；多問兩組只為第一組報唔到價時補上
START = '2026-12-23'
# 估算 EV（單腳乘積）低過呢條線先唔使問價；入選永遠只睇真報價。大細 SGM 真報價中位只有乘積 0.905 倍（12-22 實測 12 組）。
MIN_ESTIMATE = -0.10
FILES = {
    BUFFER: 'ou_sgm_buffer_v2.jsonl',
    OVER: 'ou_sgm_over_v1.jsonl',
    VALUE: 'ou_sgm_value_v1.jsonl',
}
LOCKS = {
    BUFFER: '.ou_sgm_buffer_v2.lock',
    OVER: '.ou_sgm_over_v1.lock',
    VALUE: '.ou_sgm_value_v1.lock',
}
QUOTE_BUDGET_SECONDS = 60
QUOTE_TIMEOUT_SECONDS = 15
_SYDNEY = ZoneInfo('Australia/Sydney')


def legs_for_arm(odds, sidecar, arm):
    """Use the frozen sidecar's model probabilities, never reconstruct from results."""
    if arm not in ARMS:
        raise ValueError('unknown arm')
    raw = sidecar.get('legs') or []
    stat_by_market = {value: key for key, value in MARKET.items()}
    # Ambiguous milestones must not silently overwrite one another.
    counts = {}
    for row in raw:
        key = (row.get('player'), row.get('market'), row.get('line'))
        counts[key] = counts.get(key, 0) + 1
    model = [SimpleNamespace(player=r.get('player'), stat=stat_by_market[r['market']],
                             line=r.get('line'), team=r.get('team'),
                             p_final=r.get('p_final'), availability=r.get('availability'))
             for r in raw if r.get('market') in stat_by_market
             and counts[(r.get('player'), r.get('market'), r.get('line'))] == 1
             and isinstance(r.get('p_final'), (int, float))
             and not isinstance(r.get('p_final'), bool)
             and math.isfinite(r['p_final']) and 0 <= r['p_final'] <= 1]
    selected = []
    for pick in featured.candidates(odds, model):
        line = pick['ou_line']
        if not math.isclose(line % 1, .5, abs_tol=1e-9):
            continue
        if arm == OVER and pick['side'] != 'over':
            continue
        buffer = signed_buffer(pick, raw, require_ratio=True)
        if arm in (BUFFER, OVER):
            if buffer is None or buffer < featured.MIN_SIGNED_BUFFER:
                continue
            mu = line + buffer if pick['side'] == 'over' else line - buffer
            try:
                median = nb_median(mu, stat_by_market[pick['market']])
            except (ValueError, TypeError, KeyError, OverflowError, ZeroDivisionError):
                continue
            if not (median > line if pick['side'] == 'over' else median < line):
                continue
        else:
            if pick['edge'] < featured.MIN_EDGE or pick['price'] > featured.MAX_PRICE:
                continue
            median = None
        selected.append({**pick, 'signed_buffer': buffer, 'nb_median': median})
    return selected


def _leg_ids(legs):
    return {(player_name_key(x['player']), x['market'], x['ou_line'], x['side']) for x in legs}


def _total_buffer(legs):
    return round(sum(x['signed_buffer'] for x in legs), 9)   # 免得浮點加法次序影響排名


def ranked_groups(legs, arm):
    """Buffer: leg-disjoint groups by plain EV; over: by total buffer; value: top four. Prices are estimates."""
    if arm not in ARMS:
        raise ValueError('unknown arm')
    def groups():
        for group in itertools.combinations(legs, 3):
            names = [player_name_key(x['player']) for x in group]
            if not all(names) or len(set(names)) != 3:
                continue
            win, _, _ = outcomes([x['p_model'] for x in group])
            estimate = win * math.prod(x['price'] for x in group) - 1
            if arm == BUFFER and estimate <= MIN_ESTIMATE:
                continue
            key = tuple(sorted((x['player'], x['market'], x['ou_line'], x['side']) for x in group))
            yield (-_total_buffer(group) if arm == OVER else -estimate, key, list(group))
    if arm in (BUFFER, OVER):
        chosen, used = [], set()
        for _, _, group in sorted(groups(), key=lambda x: (x[0], x[1])):
            ids = _leg_ids(group)
            if ids & used:
                continue
            used |= ids
            chosen.append(group)
            if arm == OVER and len(chosen) == OVER_QUOTES_PER_GAME:
                break
        return chosen
    return [item[2] for item in heapq.nsmallest(4, groups(), key=lambda x: (x[0], x[1]))]


def select_quoted(items, arm):
    """Caller must validate every quote against its exact legs and event before calling."""
    if arm not in ARMS:
        raise ValueError('unknown arm')
    pool = []
    for item in items:
        legs, price = item.get('legs') or [], item.get('price')
        if len(legs) != 3 or not isinstance(price, (int, float)) or isinstance(price, bool) or not math.isfinite(price) or price <= 1:
            continue
        names = [player_name_key(x['player']) for x in legs]
        ps = [x.get('p_model') for x in legs]
        if not all(names) or len(set(names)) != 3 or any(not isinstance(p, (int, float)) or isinstance(p, bool) or not math.isfinite(p) or not 0 <= p <= 1 for p in ps):
            continue
        win, one, _ = outcomes(ps)
        ev = win * price - 1
        ev_return = ev + one * REFUND
        if price >= MIN_OVER_PRICE if arm == OVER else ev > 0:
            pool.append({**item, 'p_win': win, 'p_one_miss': one, 'ev': ev, 'ev_return': ev_return})
    pool.sort(key=lambda x: (-_total_buffer(x['legs']) if arm == OVER else -x['ev'], x['game_tag'], sorted(_leg_ids(x['legs']))))
    chosen, used, counts = [], {}, {}
    for item in pool:
        game = item['game_tag']
        ids = _leg_ids(item['legs'])
        if (arm == VALUE and counts.get(game, 0) >= 2) or (arm == OVER and counts.get(game, 0) >= 1) or ids & used.get(game, set()):
            continue
        chosen.append(item)
        used.setdefault(game, set()).update(ids)
        counts[game] = counts.get(game, 0) + 1
        if arm == VALUE and len(chosen) == 10:
            break
    return chosen


def quote_ranked(odds, legs, arm, *, quote=None, clock=time.monotonic, window_end=None):
    """Quote the ranked groups within a shared 60-second budget; retain failures."""
    if arm not in ARMS:
        raise ValueError('unknown arm')
    from nba_sgm_quote import quote_combo, quote_valid
    from nba_daily_auto.nba_market_ledger import _default_sgm_post

    quote = quote or quote_combo
    deadline = clock() + QUOTE_BUDGET_SECONDS
    results = []
    for group in ranked_groups(legs, arm):
        remaining = deadline - clock()
        if remaining <= 0:
            results.append({'legs': group, 'status': 'quote_timeout'})
            continue
        if window_end and datetime.now(timezone.utc) >= window_end:
            results.append({'legs': group, 'status': 'late_quote'})
            continue
        try:
            def post(body):
                left = deadline - clock()
                if left <= 0:
                    raise TimeoutError('quote_timeout')
                return _default_sgm_post(body, timeout=min(QUOTE_TIMEOUT_SECONDS, left))

            if quote is quote_combo and (os.environ.get('PYTEST_CURRENT_TEST') or 'pytest' in sys.modules):
                result = quote(odds, group).quote
            else:
                result = quote(odds, group, post=post).quote
            if clock() >= deadline:
                status = 'quote_timeout'
            elif window_end and datetime.now(timezone.utc) >= window_end:
                status = 'late_quote'
            elif quote_valid(result, odds, group, now=datetime.now(timezone.utc)):
                status = 'quoted'
            else:
                status = result.get('status') or 'no_quote'
                if status == 'ok':
                    status = 'invalid_quote'
        except Exception as exc:
            result = {}
            status = 'quote_timeout' if clock() >= deadline else f'quote_error:{type(exc).__name__}'
        results.append({
            'legs': group,
            'status': status,
            'quote': result,
            'price': result.get('decimal_odds') if status == 'quoted' else None,
        })
    return results


def _acquire_lock(lock, timeout=2.0):
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(0.05, max(0, deadline - time.monotonic())))


def _event_id(odds):
    raw = odds.get('sportsbet_event_id')
    if raw is None:
        raw = (odds.get('sgm_pricing') or {}).get('event_external_id')
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip()
    return text or None


def record(day, snapshot, root, arm, *, now=None, quote=None):
    """Record paper O/U SGM selections for one arm from a sealed 21:00 production snapshot."""
    if arm not in ARMS:
        raise ValueError('unknown arm')
    from nba_daily_auto.nba_sgm_edge import _atomic_rows
    from nba_sgm_quote import legs_identity

    snapshot, root = Path(snapshot), Path(root)
    manifest = json.loads((snapshot / 'manifest.json').read_text(encoding='utf-8'))
    created = datetime.fromisoformat(manifest['created_at'].replace('Z', '+00:00'))
    current = now or datetime.now(timezone.utc)
    local = created.astimezone(_SYDNEY)
    target = datetime.strptime(day, '%Y-%m-%d').date()
    if (day < START or created.utcoffset() is None or current.utcoffset() is None
            or manifest.get('snapshot_role') != 'production' or manifest.get('target_date') != day
            or local.date() != target - timedelta(days=1) or local.hour != 21
            or current < created or current.astimezone(_SYDNEY).date() != local.date()
            or current.astimezone(_SYDNEY).hour != 21):
        return 'ineligible_snapshot'
    entries = {entry['name']: entry for entry in manifest.get('files', [])}
    path = root / 'forward' / FILES[arm]
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / LOCKS[arm]).open('a') as lock:
        if not _acquire_lock(lock):
            return 'lock_timeout'
        existing = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()] if path.exists() else []
        if any(row.get('row_type') == 'snapshot' and row.get('day') == day for row in existing):
            return 'already_recorded'
        rows = [{
            'row_type': 'snapshot',
            'arm': arm,
            'day': day,
            'snapshot_id': snapshot.name,
            'snapshot_at': created.isoformat(),
            'independence_assumption': True,
        }]
        candidates = []
        for tag in manifest.get('game_tags') or []:
            if tag in (manifest.get('blocked_game_tags') or []):
                rows.append({'row_type': 'skipped', 'arm': arm, 'day': day, 'game_tag': tag, 'reason': 'blocked_game'})
                continue
            names = [f'Game_{tag}_Full_Analysis.md.market_legs.json', f'Sportsbet_Odds_{tag}.json']
            try:
                contents = []
                for name in names:
                    source = snapshot / name
                    data = source.read_bytes()
                    entry = entries[name]
                    if len(data) != entry['bytes'] or hashlib.sha256(data).hexdigest() != entry['sha256']:
                        raise ValueError('snapshot_integrity_failed')
                    contents.append(json.loads(data))
                sidecar, odds = contents
                tip = datetime.fromisoformat(odds['event_start_time'].replace('Z', '+00:00'))
                if tip.utcoffset() is None or tip <= created:
                    raise ValueError('invalid_tip')
                legs = legs_for_arm(odds, sidecar, arm)
                window_end = local.replace(hour=22, minute=0, second=0, microsecond=0)
                quoted = quote_ranked(odds, legs, arm, quote=quote, window_end=window_end)
                event_id = _event_id(odds)
                start_time = odds.get('event_start_time')
            except (OSError, KeyError, TypeError, ValueError) as exc:
                rows.append({'row_type': 'skipped', 'arm': arm, 'day': day, 'game_tag': tag, 'reason': str(exc)})
                continue
            for item in quoted:
                item.update(
                    arm=arm,
                    day=day,
                    game_tag=tag,
                    snapshot_id=snapshot.name,
                    ticket_id=legs_identity(item['legs']),
                    sportsbet_event_id=event_id,
                    start_time_utc=start_time,
                    independence_assumption=True,
                )
                rows.append({'row_type': 'quote_attempt', **item})
                if item['status'] == 'quoted':
                    candidates.append(item)
        selected = select_quoted(candidates, arm)
        for item in selected:
            rows.append({'row_type': 'decision', **item, 'status': 'selected'})
        _atomic_rows(path, existing + rows)
    return 'recorded' if selected else 'no_selections'


def _verified_actuals_by_stat(results, day, is_verified):
    """Aggregate verified ESPN settlement rows by (day, game_tag, player, market)."""
    grouped = {}
    for row in results:
        if (row.get('row_type') != 'settlement'
                or row.get('target_date') != day
                or row.get('outcome') not in ('hit', 'miss', 'void')
                or not is_verified(row)):
            continue
        key = (day, row.get('game_tag'), row.get('player'), row.get('market'))
        grouped.setdefault(key, []).append(row)
    resolved = {}
    for key, group in grouped.items():
        shas = sorted({r['results_sha256'] for r in group if r.get('results_sha256')})
        if any(r.get('outcome') == 'void' for r in group):
            resolved[key] = {'outcome': 'void', 'actual': None, 'results_sha256': shas}
            continue
        actuals = {float(r['actual']) for r in group
                   if isinstance(r.get('actual'), (int, float))
                   and not isinstance(r.get('actual'), bool)
                   and math.isfinite(r['actual'])}
        if len(actuals) == 1:
            resolved[key] = {'actual': next(iter(actuals)), 'results_sha256': shas}
    return resolved


def settle(day, root, ledger, arm):
    """Settle selected tickets for one arm against verified ESPN actuals in the ledger."""
    if arm not in ARMS:
        raise ValueError('unknown arm')
    from nba_daily_auto import nba_market_ledger
    from nba_daily_auto.nba_sgm_edge import _atomic_rows

    backend = Path(__file__).resolve().parents[4] / 'Horse_Racing_Dashboard' / 'backend'
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    from services.nba_tracking import _verified_settlement

    path = Path(root) / 'forward' / FILES[arm]
    if not path.exists():
        return 0
    with (path.parent / LOCKS[arm]).open('a') as lock:
        if not _acquire_lock(lock):
            return 'lock_timeout'
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        existing = {(r.get('day'), r.get('ticket_id')) for r in rows if r.get('row_type') == 'settlement'}
        results = nba_market_ledger.read_rows(Path(ledger), day)
        by_stat = _verified_actuals_by_stat(results, day, _verified_settlement)
        new = []
        for decision in rows:
            key = (day, decision.get('ticket_id'))
            if (decision.get('row_type') != 'decision' or decision.get('day') != day
                    or decision.get('status') != 'selected' or key in existing):
                continue
            tag = decision['game_tag']
            legs = decision.get('legs') or []
            if len(legs) != 3:
                continue
            verified = [by_stat.get((day, tag, leg['player'], leg['market']), {}) for leg in legs]
            state, pnl = settle_verified(decision.get('price'), legs, verified)
            if state == 'pending':
                continue
            leg_outcomes = []
            for leg, v in zip(legs, verified):
                leg_state = _leg_state(leg, v)
                actual = v.get('actual') if leg_state in ('won', 'lost') else None
                leg_outcomes.append({'outcome': leg_state, 'actual': actual})
            if state == 'void':
                outcome, ticket_state, out_pnl = 'void', 'void', None
            elif state == 'won':
                outcome, ticket_state, out_pnl = 'hit', 'won', round(float(pnl), 4)
            else:
                one_miss = sum(1 for lo in leg_outcomes if lo['outcome'] == 'lost') == 1
                outcome = 'miss'
                ticket_state = 'one_miss' if one_miss else 'lost'
                out_pnl = round(float(pnl), 4)
            shas = sorted({s for v in verified for s in v.get('results_sha256', [])})
            new.append({
                'row_type': 'settlement',
                'arm': arm,
                'day': day,
                'game_tag': tag,
                'ticket_id': key[1],
                'outcome': outcome,
                'ticket_state': ticket_state,
                'pnl': out_pnl,
                'leg_outcomes': leg_outcomes,
                'results_sha256': shas,
                'settled_at': datetime.now(timezone.utc).isoformat(),
            })
            existing.add(key)
        if new:
            _atomic_rows(path, rows + new)
        return len(new)


def _leg_state(leg, row):
    """Classify one verified leg as void, pending, won, or lost."""
    if row.get('outcome') == 'void':
        return 'void'
    actual, line, side = row.get('actual'), leg.get('ou_line'), leg.get('side')
    if (not isinstance(actual, (int, float)) or isinstance(actual, bool) or not math.isfinite(actual)
            or not isinstance(line, (int, float)) or isinstance(line, bool) or not math.isfinite(line)
            or not math.isclose(line % 1, .5, abs_tol=1e-9) or side not in ('over', 'under')):
        return 'pending'
    return 'won' if (actual > line if side == 'over' else actual < line) else 'lost'


def settle_verified(price, legs, verified):
    """Settle verified ESPN actuals; unknown values remain pending and any void voids the ticket."""
    if len(legs) != 3 or len(verified) != 3:
        raise ValueError('expected three legs')
    states = [_leg_state(leg, row) for leg, row in zip(legs, verified)]
    if 'void' in states:
        return 'void', 0.0
    if 'pending' in states or not isinstance(price, (float, int)) or isinstance(price, bool) or not math.isfinite(price) or price <= 1:
        return 'pending', None
    # 普通損益：失一腳都係輸一注，Bet Return 退款唔計（Kelvin 2026-12-22）。
    return ('won', price - 1) if 'lost' not in states else ('lost', -1.0)
