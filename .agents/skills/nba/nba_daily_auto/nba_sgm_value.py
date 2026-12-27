"""Research-only two-player SGM quote observations; no betting decisions."""
from __future__ import annotations

from itertools import combinations
from math import prod
import time

from nba_engine.banker import c_selection_and_pool, same_player_key
from nba_engine.run import quote_payload
from nba_sgm_quote import quote_combo
from nba_identity import leg_identity


def pair_rows(odds, legs, *, target_date, game_tag, snapshot_id, model_commit,
              phase=None, quote=quote_combo, seen=frozenset(), deadline=None, on_row=None):
    """Build observations for the first five legs of C's actual selected pool.

    Quote clients are injectable for offline tests. This function does not append rows
    or decide which snapshot is eligible; the caller must supply those safeguards.
    """
    _, rule, candidates = c_selection_and_pool(legs, phase)
    event_id = (odds.get('sgm_pricing') or {}).get('event_external_id')
    rows = []
    seen = set(seen)
    for pair in combinations(candidates[:5], 2):
        if same_player_key(pair[0]) == same_player_key(pair[1]):
            continue
        payload = quote_payload(pair)
        from nba_sgm_quote import legs_identity
        pair_id = legs_identity(payload)
        if pair_id in seen:
            continue
        seen.add(pair_id)
        try:
            if deadline is not None and time.monotonic() >= deadline:
                result = {"status": "budget_exhausted"}
            else:
                result = quote(odds, payload).quote
            if not isinstance(result, dict):
                result = {'status': 'quote_missing'}
        except Exception as exc:
            result = {'status': f'quote_error:{type(exc).__name__}'}
        row = {
            'row_type': 'sgm_value_obs', 'target_date': target_date,
            'game_tag': game_tag, 'event_id': event_id, 'snapshot_id': snapshot_id, 'pair_id': pair_id,
            'model_commit': model_commit, 'pool_rule': rule,
            'legs': [{**item, 'team': leg.team, 'p_final': leg.p_final,
                      'probability_model_id': leg.probability_model_id,
                      **leg_identity(leg)}
                     for item, leg in zip(payload, pair)],
            'independence_product': prod(leg.p_final for leg in pair),
            'quote_odds': result.get('decimal_odds'), 'quote_id': result.get('quote_id'),
            'request_sha256': result.get('request_sha256'),
            'quoted_at': result.get('captured_at'),
            'failure_reason': None if result.get('status') == 'ok' else result.get('status', 'quote_missing'),
        }
        rows.append(row)
        if on_row is not None:
            on_row(row)
    return rows
