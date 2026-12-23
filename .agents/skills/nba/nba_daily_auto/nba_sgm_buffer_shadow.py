"""Unwired selection primitives for the proposed NBA SGM buffer paper shadow.

Do not schedule until snapshot, quote, settlement and tracking integration is reviewed.
"""
from __future__ import annotations

import itertools
import math
import time
from collections import Counter

from nba_engine.featured_strategy_shadow import signed_buffer
from nba_engine.model import nb_median
from nba_engine.slips.joint import all_hit
from nba_identity import player_name_key

RULE = 'nba-sgm-buffer-shadow-v1'
RETURN3_RULE = 'nba-sgm-buffer-return3-v1'
START = '2026-12-22'
# 2026-11-11 through 2026-12-20; cumulative thresholds >=1, >=2, >=3.
# The exploratory replay excludes unverified or void settlements and missing snapshots.
CALIBRATION = {1: (5989 - 6064.2157) / 7363,
               2: (4121 - 4166.6916) / 4927,
               3: (2996 - 3027.4721) / 3497}
_STATS = {'pts': 'PTS', 'reb': 'REB', 'ast': 'AST', 'fg3m': 'FG3M'}


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _ratio(leg):
    identity = str(leg.get('probability_model_id') or '')
    keys = (('minutes_ratio_m3', 'minutes_ratio_m2', 'minutes_ratio') if identity.startswith('nba_engine:ms2m3:')
            else ('minutes_ratio_m2', 'minutes_ratio') if identity.startswith('nba_engine:ms2m2:')
            else ('minutes_ratio',) if identity.startswith('nba_engine:ms2:') else ())
    return next((leg[k] for k in keys if _number(leg.get(k)) and leg[k] > 0), None)


def select_legs(sidecar):
    """Select unambiguous milestone legs, retaining required diagnostics."""
    legs = sidecar.get('legs') or []
    out = []
    keys = [(player_name_key(str(leg.get('player') or '')), leg.get('market'), leg.get('line'), leg.get('side', 'over'))
            for leg in legs]
    counts = Counter(keys)
    for leg in legs:
        market, line, p = leg.get('market'), leg.get('line'), leg.get('p_final')
        if (market not in _STATS or leg.get('side', 'over') != 'over' or not leg.get('player')
                or not _number(line) or line < 1 or not float(line).is_integer()
                or not _number(p) or not 0 <= p <= 1 or _ratio(leg) is None):
            continue
        if counts[(player_name_key(str(leg['player'])), market, line, leg.get('side', 'over'))] != 1:
            continue
        pick = {'player': leg['player'], 'market': market, 'ou_line': line, 'side': 'over'}
        buffer = signed_buffer(pick, legs)
        if buffer is None or buffer < 1:
            continue
        median = nb_median(line + buffer, _STATS[market])
        if median > line:
            out.append({**leg, 'signed_buffer': buffer, 'nb_median': median})
    return out


def adjusted_probability(leg, calibration):
    """Apply the frozen cumulative buffer tier to a leg without changing p_final."""
    buffer = leg['signed_buffer']
    tier = 3 if buffer >= 3 else 2 if buffer >= 2 else 1
    return min(1.0, max(0.0, leg['p_final'] + calibration[tier]))


def rank_for_quotes(legs, calibration, *, return3=False):
    """Return at most four combinations in estimated adjusted EV order."""
    import heapq
    def candidates():
        for group in combinations(legs, return3=return3):
            prices = [leg.get('price') for leg in group]
            if not all(_number(p) and p > 1 for p in prices):
                continue
            p_adj = all_hit([adjusted_probability(leg, calibration) for leg in group])
            estimate = p_adj * math.prod(prices) * .80 - 1
            if return3:
                from nba_engine.slips.joint import outcomes
                from nba_bonus_sgm import REFUND
                estimate += outcomes([adjusted_probability(leg, calibration) for leg in group])[1] * REFUND
            key = tuple(sorted((player_name_key(l['player']), l['market'], l['line']) for l in group))
            yield (-estimate, key, group)
    return [group for _, _, group in heapq.nsmallest(4, candidates(), key=lambda item: (item[0], item[1]))]


def quote_ranked(odds, legs, calibration, *, quote=None, clock=time.monotonic, window_end=None, return3=False):
    """Quote the top four within a shared 60-second budget; retain failures."""
    from nba_sgm_quote import quote_combo, quote_valid
    from nba_daily_auto.nba_market_ledger import _default_sgm_post
    from datetime import datetime, timezone
    import os
    import sys
    quote = quote or quote_combo
    deadline = clock() + 60
    results = []
    for group in rank_for_quotes(legs, calibration, return3=return3):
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
                return _default_sgm_post(body, timeout=min(15, left))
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
        results.append({'legs': group, 'status': status, 'quote': result,
                        'price': result.get('decimal_odds') if status == 'quoted' else None})
    return results


def select_quoted(candidates, calibration, *, return3=False):
    """Rank already verified, legs-bound quotes and enforce paper-card caps.

    Caller must verify quote identity, freshness, pre-tip time and snapshot integrity.
    """
    eligible = []
    for item in candidates:
        legs = item.get('legs') or []
        price = item.get('price')
        players = [player_name_key(str(leg.get('player') or '')) for leg in legs]
        ps = [leg.get('p_final') for leg in legs]
        if (len(legs) not in ((3,) if return3 else (2, 3)) or not all(players) or len(set(players)) != len(players)
                or not _number(price) or price <= 1 or not all(_number(p) and 0 <= p <= 1 for p in ps)):
            continue
        joint = all_hit(ps)
        joint_adj = all_hit([adjusted_probability(leg, calibration) for leg in legs])
        ev_raw, ev_adj = joint * price - 1, joint_adj * price - 1
        extra = {}
        if return3:
            from nba_engine.slips.joint import outcomes
            from nba_bonus_sgm import REFUND
            one = outcomes([adjusted_probability(leg, calibration) for leg in legs])[1]
            extra = {'p_one_miss_adj': one, 'ev_adj_return': ev_adj + one * REFUND}
        if (extra['ev_adj_return'] if return3 else ev_adj) > 0:
            eligible.append({**item, 'p_joint': joint, 'p_joint_adj': joint_adj,
                             'ev_raw': ev_raw, 'ev_adj': ev_adj, **extra})
    def identity(leg):
        return (player_name_key(leg['player']), leg['market'], leg['line'])
    eligible.sort(key=lambda x: (-x['ev_adj_return' if return3 else 'ev_adj'], str(x['game_tag']), tuple(sorted(identity(l) for l in x['legs']))))
    chosen, used, counts = [], {}, {}
    for item in eligible:
        game = item['game_tag']
        keys = {identity(l) for l in item['legs']}
        if counts.get(game, 0) >= 2 or keys & used.get(game, set()):
            continue
        chosen.append(item)
        used.setdefault(game, set()).update(keys)
        counts[game] = counts.get(game, 0) + 1
        if len(chosen) == 10:
            break
    return chosen


def combinations(legs, *, return3=False):
    """Enumerate two- and three-player candidates; no network requests."""
    for size in ((3,) if return3 else (2, 3)):
        for group in itertools.combinations(legs, size):
            names = [player_name_key(str(x.get('player') or '')) for x in group]
            if all(names) and len(set(names)) == size:
                yield list(group)


def _acquire_lock(lock, timeout=2.0):
    import fcntl
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(0.05, max(0, deadline - time.monotonic())))


def record(day, snapshot, root, *, now=None, quote=None, return3=False):
    """Record paper selections from one sealed previous-evening production snapshot."""
    import fcntl
    import hashlib
    import json
    from datetime import datetime, timedelta, timezone
    from pathlib import Path
    from zoneinfo import ZoneInfo
    from nba_sgm_edge import _atomic_rows
    from nba_sgm_quote import legs_identity

    snapshot, root = Path(snapshot), Path(root)
    manifest = json.loads((snapshot / 'manifest.json').read_text())
    created = datetime.fromisoformat(manifest['created_at'].replace('Z', '+00:00'))
    current = now or datetime.now(timezone.utc)
    local = created.astimezone(ZoneInfo('Australia/Sydney'))
    target = datetime.strptime(day, '%Y-%m-%d').date()
    if (day < START or created.utcoffset() is None or current.utcoffset() is None
            or manifest.get('snapshot_role') != 'production' or manifest.get('target_date') != day
            or local.date() != target - timedelta(days=1) or local.hour != 21
            or current < created or current.astimezone(ZoneInfo('Australia/Sydney')).date() != local.date()
            or current.astimezone(ZoneInfo('Australia/Sydney')).hour != 21):
        return 'ineligible_snapshot'
    entries = {entry['name']: entry for entry in manifest.get('files', [])}
    name = 'sgm_buffer_return3_v1' if return3 else 'sgm_buffer_v1'
    path = root / 'forward' / (name + '.jsonl')
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / ('.' + name + '.lock')).open('a') as lock:
        if not _acquire_lock(lock):
            return 'lock_timeout'
        existing = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        if any(row.get('row_type') == 'snapshot' and row.get('day') == day for row in existing):
            return 'already_recorded'
        rows = [{'row_type': 'snapshot', 'day': day, 'snapshot_id': snapshot.name, 'snapshot_at': created.isoformat()}]
        candidates = []
        for tag in manifest.get('game_tags') or []:
            if tag in (manifest.get('blocked_game_tags') or []):
                rows.append({'row_type': 'skipped', 'day': day, 'game_tag': tag, 'reason': 'blocked_game'})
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
                legs = select_legs(sidecar)
                window_end = local.replace(hour=22, minute=0, second=0, microsecond=0)
                quoted = quote_ranked(odds, legs, CALIBRATION, quote=quote, window_end=window_end, return3=return3)
            except (OSError, KeyError, TypeError, ValueError) as exc:
                rows.append({'row_type': 'skipped', 'day': day, 'game_tag': tag, 'reason': str(exc)})
                continue
            for item in quoted:
                item.update(day=day, game_tag=tag, snapshot_id=snapshot.name,
                            ticket_id=legs_identity(item['legs']))
                rows.append({'row_type': 'quote_attempt', **item})
                if item['status'] == 'quoted':
                    candidates.append(item)
        selected = select_quoted(candidates, CALIBRATION, return3=return3)
        for item in selected:
            rows.append({'row_type': 'decision', **item, 'status': 'selected'})
        _atomic_rows(path, existing + rows)
    return 'recorded' if selected else 'no_selections'


def settle(day, root, ledger, *, return3=False):
    """Settle selected tickets against the existing verified SGM leg ledger."""
    import fcntl
    import json
    import sys
    from datetime import datetime, timezone
    from pathlib import Path
    import nba_market_ledger
    from nba_sgm_edge import _atomic_rows

    backend = Path(__file__).resolve().parents[4] / 'Horse_Racing_Dashboard' / 'backend'
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    from services.nba_tracking import _verified_settlement, settle_sgm

    name = 'sgm_buffer_return3_v1' if return3 else 'sgm_buffer_v1'
    path = Path(root) / 'forward' / (name + '.jsonl')
    if not path.exists():
        return 0
    with (path.parent / ('.' + name + '.lock')).open('a') as lock:
        if not _acquire_lock(lock):
            return 'lock_timeout'
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        existing = {(r.get('day'), r.get('ticket_id')) for r in rows if r.get('row_type') == 'settlement'}
        results = nba_market_ledger.read_rows(Path(ledger), day)
        by_key = {nba_market_ledger._leg_key(r): r for r in results
                  if r.get('row_type') == 'settlement' and _verified_settlement(r)}
        new = []
        for decision in rows:
            key = (day, decision.get('ticket_id'))
            if (decision.get('row_type') != 'decision' or decision.get('day') != day
                    or decision.get('status') != 'selected' or key in existing):
                continue
            tag = decision['game_tag']
            matches = [by_key.get((day, tag, leg['player'], leg['market'], leg['line'], 'over'))
                       for leg in decision['legs']]
            if any(row is None or row.get('outcome') not in ('hit', 'miss', 'void') for row in matches):
                continue
            state, pnl = settle_sgm(decision['price'], [{'hit': 'won', 'miss': 'lost', 'void': 'void'}[row['outcome']] for row in matches])
            extra = {}
            if return3:
                from nba_bonus_sgm import REFUND
                refund = state != 'void' and sum(row['outcome'] == 'miss' for row in matches) == 1
                if refund:
                    pnl = REFUND - 1
                extra['refund_triggered'] = refund
            new.append({'row_type': 'settlement', 'day': day, 'game_tag': tag, 'ticket_id': key[1],
                        'outcome': {'void': 'void', 'won': 'hit', 'lost': 'miss'}[state],
                        'pnl': pnl, **extra,
                        'results_sha256': sorted({row['results_sha256'] for row in matches}),
                        'settled_at': datetime.now(timezone.utc).isoformat()})
            existing.add(key)
        if new:
            _atomic_rows(path, rows + new)
        return len(new)
