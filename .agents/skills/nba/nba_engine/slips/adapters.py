"""Read-only conversion of legacy exports to immutable decisions and mirrored events."""
from copy import deepcopy

from .ledger import slip_id
from .payout import profit
from nba_daily_auto.nba_bonus_sgm import REFUND

_OUTCOME = {'state', 'profit', 'settled_at', 'actual', 'void_reason', 'withdrawn_at',
            'outcome', 'clv', 'closing_price', 'close_price', 'closing_odds', 'close_odds'}


def adapt(kind, row):
    row = deepcopy(row)
    day = row.get('day') or row.get('target_date')
    version = row.get('rule') or row.get('model_version') or 'legacy-unknown'
    book = row.get('book') or row.get('platform') or ('ladbrokes' if kind == 'ladbrokes' else 'sportsbet')
    slot = (str(row.get('leg_count')) if kind == 'return' else str(row.get('game_tag') or row.get('id')))
    identity = slip_id(day, version, str(book), kind + ':' + slot)
    decision = {k: v for k, v in row.items() if k not in _OUTCOME and k != 'legs'}
    decision['legs'] = [{k: v for k, v in leg.items() if k not in _OUTCOME} for leg in row.get('legs', [])]
    outcome = {k: row[k] for k in _OUTCOME if k in row}
    outcome['legs'] = [{k: v for k, v in leg.items() if k in _OUTCOME} for leg in row.get('legs', [])]
    if kind == 'return':
        state = row.get('state')
        outcome['profit'] = profit(state, row.get('odds'))
        outcome['profit_bonus'] = profit(state, row.get('odds'), REFUND)
        outcome['profit_cash'] = profit(state, row.get('odds'), 1)
    return ({'day': day, 'slip_id': identity, 'schema_version': 1, 'kind': kind,
             'legacy_id': row.get('id'), 'tracking_kind': row.get('tracking_kind'),
             'roi_scope': {'sgm': 'nba', 'featured': 'nba_featured', 'return': 'bet_return', 'ladbrokes': 'ladbrokes'}[kind],
             'missing_reason': {'legacy_id': 'not present in legacy source'} if not row.get('id') else {},
             'source': decision},
            {'day': day, 'slip_id': identity, 'source': outcome})


def sgm(row):
    return adapt('sgm', row)


def featured(row):
    return adapt('featured', row)


def bet_return(row):
    return adapt('return', row)


def ladbrokes(row):
    return adapt('ladbrokes', row)
