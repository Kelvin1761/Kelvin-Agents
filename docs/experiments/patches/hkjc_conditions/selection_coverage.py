"""Anonymous missing-outcome bounds for the fixed three-race HK dev selection.

Pure in-memory diagnostic. Evidence is supplied by a caller that has checked
official result identity and payout tables; this module cannot authenticate it.
No prices, individual selections, outcomes or external paths are returned.
"""
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
import math
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'hkjc_paired_dividends'))
import three_leg

MARKETS = ('WIN', 'PLA')
REASONS = {'missing', 'unmatched', 'invalid', 'unverified', 'not_checked'}


def _season(day):
    date.fromisoformat(day)
    return str(int(day[:4]) if int(day[5:7]) >= 9 else int(day[:4]) - 1)


def _gap(value):
    # Fixed, interpretable displayed-score bands, using the weakest selected gap.
    return '<2' if value < 2 else '2_to_<4' if value < 4 else '>=4'


def _field(value):
    # Largest selected field: small <=8, medium 9-11, large >=12 runners.
    return '<=8' if value <= 8 else '9_to_11' if value <= 11 else '>=12'


def from_verified_race(race, horse, tables, *, results_verified, place_count=None):
    """Adapt independently verified historic race + three_leg dividend tables.

    Caller must separately establish result-page identity/positions even when
    a dividend pool is missing. place_count must reflect verified declaration/
    withdrawal rules, not merely an assumed current starter count.
    """
    if not isinstance(race, dict) or not isinstance(tables, dict) or type(results_verified) is not bool:
        raise ValueError('invalid source')
    day, number, positions = race.get('date'), race.get('race'), race.get('positions')
    if (not isinstance(day, str) or date.fromisoformat(day).isoformat() != day
            or type(number) is not int or number < 1 or type(horse) is not int or horse < 1):
        raise ValueError('invalid identity')
    if not results_verified:
        if tables:
            raise ValueError('unverified result tables')
        unknown = {'hit': None, 'result_verified': False, 'payout_verified': False,
                   'outcome_reason': 'unverified', 'price_reason': 'unverified'}
        return (day, number), {'horse': horse, 'WIN': dict(unknown), 'PLA': dict(unknown)}
    if (not isinstance(positions, dict) or horse not in positions or not positions
            or any(type(n) is not int or n < 1 or type(p) is not int or p < 1
                   for n, p in positions.items())):
        raise ValueError('invalid verified positions')
    if place_count is not None and (type(place_count) is not int or place_count not in (2, 3)):
        raise ValueError('invalid place basis')
    item = {'horse': horse}
    for market, limit in (('WIN', 1), ('PLA', place_count)):
        table = tables.get(market)
        if table is not None and (limit is None or not isinstance(table, dict)
                or set(table) != {n for n, p in positions.items() if p <= limit}
                or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in table.values())):
            raise ValueError('payout does not match verified positions')
        hit = positions[horse] <= limit if limit is not None else None
        item[market] = {'hit': hit, 'result_verified': hit is not None, 'payout_verified': table is not None,
                        **({'outcome_reason': 'unverified'} if hit is None else {}),
                        **({'price_reason': 'missing'} if table is None else {})}
    return (day, number), item


def _empty():
    return {'opportunities': 0, 'jointly_priced': 0,
            'markets': {market: {'all_hits_known': 0, 'all_hits': 0, 'known_defeat': 0,
                                 'unresolved': 0, 'priced_complete': 0, 'unpriced': 0,
                                 'unpriced_reasons': Counter(), 'outcome_missing_reasons': Counter()}
                        for market in MARKETS}}


def _leg(evidence, key, horse, market):
    item = evidence.get(key)
    if item is None:
        return None, False, 'missing', 'missing'
    if not isinstance(item, dict) or type(item.get('horse')) is not int or item.get('horse') != horse:
        raise ValueError('evidence identity mismatch')
    row = item.get(market)
    if row is None:
        return None, False, 'missing', 'missing'
    if not isinstance(row, dict):
        raise ValueError('invalid evidence')
    hit, priced = row.get('hit'), row.get('payout_verified')
    if hit is not None and (type(hit) is not bool or row.get('result_verified') is not True):
        raise ValueError('unverified outcome')
    if type(priced) is not bool or (priced and hit is None):
        raise ValueError('invalid payout verification')
    if hit is None and row.get('result_verified') is not False:
        raise ValueError('unverified outcome')
    outcome_reason = row.get('outcome_reason') if hit is None else None
    price_reason = row.get('price_reason') if not priced else None
    if (hit is None and outcome_reason not in REASONS) or (not priced and price_reason not in REASONS):
        raise ValueError('missing bounded reason')
    return hit, priced, outcome_reason, price_reason


def _add(group, outcomes):
    group['opportunities'] += 1
    if all(all(x[1] for x in outcomes[m]) for m in MARKETS):
        group['jointly_priced'] += 1
    for market in MARKETS:
        rows = outcomes[market]
        hits = [row[0] for row in rows]
        target = group['markets'][market]
        target['all_hits_known'] += all(x is not None for x in hits)
        target['all_hits'] += all(x is True for x in hits)
        target['known_defeat'] += any(x is False for x in hits)
        target['unresolved'] += not any(x is False for x in hits) and any(x is None for x in hits)
        complete = all(x[1] for x in rows)
        target['priced_complete'] += complete
        target['unpriced'] += not complete
        target['unpriced_reasons'].update({x[3] for x in rows if x[3] is not None})
        target['outcome_missing_reasons'].update({x[2] for x in rows if x[2] is not None})


def _finish(group):
    n = group['opportunities']
    for target in group['markets'].values():
        low = target['all_hits']
        high = n - target['known_defeat']
        target['all_three_bounds'] = {'lower_count': low, 'upper_count': high,
                                      'lower_rate': low / n if n else None,
                                      'upper_rate': high / n if n else None}
        for key in ('unpriced_reasons', 'outcome_missing_reasons'):
            target[key] = dict(sorted(target[key].items()))
    return group


def evaluate(cards, chosen, evidence, *, calendar=None):
    """Audit pre-frozen `three_leg.select_days` choices on the full calendar.

    evidence[(day, race)] = {'horse': selected_number, 'WIN': market, 'PLA': market}.
    Each market carries hit=True/False/None, result_verified=True for a known
    hit, payout_verified=bool, plus outcome_reason/price_reason for unknowns.
    A caller must bind results and payout verification to the exact race and
    selected runner before constructing this mapping. Unknown evidence is not
    imputed. Distinct missing reasons are counted once per day and market.
    """
    if not isinstance(cards, list) or not isinstance(chosen, dict) or not isinstance(evidence, dict):
        raise ValueError('invalid inputs')
    reference, _ = three_leg.select_days(cards, calendar=calendar)
    if set(reference) != set(chosen):
        raise ValueError('calendar mismatch')
    lookup = {(r['date'], r['race']): r for r in cards}
    if len(lookup) != len(cards):
        raise ValueError('duplicate race')
    groups = {key: defaultdict(_empty) for key in ('season', 'venue', 'gap', 'field')}
    overall, excluded = _empty(), Counter()
    for day in sorted(chosen):
        selection = chosen[day]
        if selection is None:
            if reference[day] is not None:
                raise ValueError('eligible opportunity removed')
            excluded['invalid_or_incomplete_card'] += 1
            continue
        if selection != reference[day] or len(selection) != 3:
            raise ValueError('selection is not fixed gap order')
        rows = [lookup[day, leg[1]] for leg in selection]
        venue = '沙田' if rows[0]['venue'] in ('沙田', '沙田AWT') else rows[0]['venue']
        if venue not in ('沙田', '跑馬地'):
            raise ValueError('invalid venue')
        gaps = [-leg[0] for leg in selection]
        if any(not math.isfinite(g) or g < 0 for g in gaps):
            raise ValueError('invalid gap')
        values = {'season': _season(day), 'venue': venue, 'gap': _gap(min(gaps)),
                  'field': _field(max(len(row['horses']) for row in rows))}
        outcomes = {m: [_leg(evidence, (day, leg[1]), leg[2], m) for leg in selection] for m in MARKETS}
        _add(overall, outcomes)
        for kind, value in values.items():
            _add(groups[kind][value], outcomes)
    return {'overall': _finish(overall), 'groups': {k: {name: _finish(value)
            for name, value in sorted(bucket.items())} for k, bucket in groups.items()},
            'excluded': dict(excluded), 'research_only': True, 'eligible_for_promotion': False,
            'notes': ['calendar selected before outcomes; no substitutions',
                      'reconstructed starters, not authenticated pre-race availability',
                      'outcome and price attestations require independent source verification',
                      'bounds are logical hit bounds, not ROI or execution estimates']}
