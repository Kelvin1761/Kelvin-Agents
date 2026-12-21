"""Selection primitives for proposed O/U paper SGMs; not wired to production."""
from __future__ import annotations

import heapq
import itertools
import math
from types import SimpleNamespace

from nba_daily_auto.nba_bonus_sgm import REFUND
from nba_engine import featured
from nba_engine.featured_strategy_shadow import signed_buffer
from nba_engine.legs import MARKET
from nba_engine.model import nb_median
from nba_engine.slips.joint import outcomes
from nba_identity import player_name_key

BUFFER = 'nba-ou-sgm-buffer-v1'
VALUE = 'nba-ou-sgm-value-v1'


def legs_for_arm(odds, sidecar, arm):
    """Use the frozen sidecar's model probabilities, never reconstruct from results."""
    if arm not in (BUFFER, VALUE):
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
        buffer = signed_buffer(pick, raw, require_ratio=True)
        if arm == BUFFER:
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


def ranked_groups(legs, arm):
    """Top four estimates; independence and multiplied single prices are approximations."""
    if arm not in (BUFFER, VALUE):
        raise ValueError('unknown arm')
    def groups():
        for group in itertools.combinations(legs, 3):
            names = [player_name_key(x['player']) for x in group]
            if not all(names) or len(set(names)) != 3:
                continue
            win, one, _ = outcomes([x['p_model'] for x in group])
            estimate = win * math.prod(x['price'] for x in group) - 1
            if arm == BUFFER:
                estimate += one * REFUND
            key = tuple(sorted((x['player'], x['market'], x['ou_line'], x['side']) for x in group))
            yield (-estimate, key, list(group))
    return [item[2] for item in heapq.nsmallest(4, groups(), key=lambda x: (x[0], x[1]))]


def select_quoted(items, arm):
    """Caller must validate every quote against its exact legs and event before calling."""
    if arm not in (BUFFER, VALUE):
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
        score = ev_return if arm == BUFFER else ev
        if score > 0:
            pool.append({**item, 'p_win': win, 'p_one_miss': one, 'ev': ev, 'ev_return': ev_return})
    pool.sort(key=lambda x: (-(x['ev_return'] if arm == BUFFER else x['ev']), x['game_tag']))
    chosen, used, counts = [], {}, {}
    for item in pool:
        game = item['game_tag']
        ids = {(player_name_key(x['player']), x['market'], x['ou_line'], x['side']) for x in item['legs']}
        if counts.get(game, 0) >= 2 or ids & used.get(game, set()):
            continue
        chosen.append(item)
        used.setdefault(game, set()).update(ids)
        counts[game] = counts.get(game, 0) + 1
        if len(chosen) == 10:
            break
    return chosen


def settle_verified(price, legs, verified):
    """Settle verified ESPN actuals; unknown values remain pending and any void voids the ticket."""
    if len(legs) != 3 or len(verified) != 3:
        raise ValueError('expected three legs')
    states = []
    for leg, row in zip(legs, verified):
        if row.get('outcome') == 'void':
            states.append('void')
            continue
        actual, line, side = row.get('actual'), leg.get('ou_line'), leg.get('side')
        if (not isinstance(actual, (int, float)) or isinstance(actual, bool) or not math.isfinite(actual)
                or not isinstance(line, (int, float)) or isinstance(line, bool) or not math.isfinite(line)
                or not math.isclose(line % 1, .5, abs_tol=1e-9) or side not in ('over', 'under')):
            states.append('pending')
        else:
            states.append('won' if (actual > line if side == 'over' else actual < line) else 'lost')
    if 'void' in states:
        return 'void', 0.0
    if 'pending' in states or not isinstance(price, (float, int)) or isinstance(price, bool) or not math.isfinite(price) or price <= 1:
        return 'pending', None
    misses = states.count('lost')
    return ('won', price - 1) if misses == 0 else ('lost', REFUND - 1 if misses == 1 else -1.0)
