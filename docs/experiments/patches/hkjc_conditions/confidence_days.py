"""EXP-172. Calendar-paired sensitivity to *model* confidence, never a market price.

The only settlement data are six pre-pinned sets of anonymous daily totals.
No results from the observation month may reach the calibration fit.
"""
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
import hashlib
import json
import math
import sys

from numpy.linalg import LinAlgError

import dataset

sys.path.insert(0, str(dataset.PAIR))
import three_leg

SETTLED = "ef8f72c59ecdcf7c597ab95349f4bcc7342ce1e4803db3ce32f11280d5010d78"
MARKETS = ('WIN','PLA')
BASKETS = ('singles', 'doubles', 'triple')
LIMIT = {'WIN': 1 / 2.5, 'PLA': 1 / 1.5}
TARGET = dataset.replay.TARGET_START
model = dataset.replay.model


class NoCalibration(ValueError):
    """Expected missing/invalid probabilities, distinct from a bad card."""


def fit_prior(pack, cutoff):
    if not cutoff.endswith('-01') or date.fromisoformat(cutoff).isoformat() != cutoff:
        raise ValueError('expected first of month')
    train = []
    for key in sorted(pack):
        day, number = key
        if day >= cutoff:
            continue
        scores, result = pack[key]
        train.append({'date':day, 'meeting':result['venue'], 'race':number,
                      'rows':[{'ability': scores[i], 'pos':result['positions'][i]} for i in sorted(scores)]})
    try:
        top = model.params_before(train, cutoff, 'hkjc')
        two = model.top2_params_before(train, cutoff, 'hkjc')
    except (LinAlgError, FloatingPointError, OverflowError) as exc:
        raise NoCalibration('unstable monthly fit') from exc
    for fit in (top, two):
        if (fit.get('status') != 'ok' or not fit.get('fit_until') or fit['fit_until'] >= cutoff
                or fit.get('n_days', 0) < 20):
            raise NoCalibration('incomplete calibration')
        if not all(math.isfinite(fit[key]) for key in ('a', 'alpha', 'gamma')):
            raise NoCalibration('invalid place calibration')
    if not (math.isfinite(top['beta_win']) and top['beta_win'] > 0):
        raise NoCalibration('invalid win calibration')
    return top, two


def predict(card, leg, params):
    """Use the reconstructed starter list. Its composition is not verified as of selection."""
    score, race, horse = leg
    if (type(race) is not int or race != card['race'] or not card['picks']
            or type(horse) is not int or card['picks'][0] != horse
            or score != -three_leg.base.declared_gap(card)):
        raise ValueError('selected leg mismatch')
    values = {r['n']:float(r['raw']) for r in card['horses']}
    ids = sorted(values)
    x = [values[i] for i in ids]
    which = ids.index(horse)
    top, two = params
    k = three_leg.paid_places(len(ids))
    win = model.win_probs(x, top['beta_win'])
    place = model.top2_probs(x, two) if k == 2 else model.top3_probs(x, top, 'hkjc')
    if (len(win) != len(ids) or len(place) != len(ids)
            or not math.isclose(math.fsum(win), 1., abs_tol=1e-8)
            or not all(0 < p < 1 for seq in (win, place) for p in seq)):
        raise NoCalibration('invalid forecast')
    return float(win[which]), float(place[which])


def keep(predictions):
    if (len(predictions) != 3 or any(len(p) != 2 for p in predictions)
            or any(type(a) not in (int,float) or not 0 < a < 1 for p in predictions for a in p)):
        raise ValueError('three complete probability pairs required')
    return {market: all(p[j] <= LIMIT[market] for p in predictions)
            for j,market in enumerate(MARKETS)}


def screen(days, pack, cards, chosen):
    lookup = {(r['date'],r['race']):r for r in cards}
    if (len(cards) != len(lookup) or days != sorted(chosen)
            or {d for d,_ in lookup} != set(days)):
        raise ValueError('card schedule mismatch')
    saved = {}
    for day in days:
        picks = chosen[day]
        if day < TARGET or picks is None:
            yield None
            continue
        if len(picks) != 3 or len({n for _,n,_ in picks}) != 3:
            raise ValueError('three different races required')
        month = day[:7]+'-01'
        if month not in saved:
            try:
                saved[month] = fit_prior(pack, month)
            except NoCalibration:
                saved[month] = None
        if saved[month] is None:
            yield 'no_fit'
            continue
        try:
            predictions = [predict(lookup[day,leg[1]], leg, saved[month]) for leg in picks]
        except NoCalibration:
            yield 'no_probability'
            continue
        yield keep(predictions)


def payout(row):
    if (len(row) != 18 or type(row[0]) is not int or row[0] not in (0,1)
            or any(type(x) is not int or x != row[0] for x in row[::3])
            or any(type(x) not in (int,float) or not math.isfinite(x) or x < 0 for x in row)
            or row[1] != row[4] or row[7] != row[10] or (not row[0] and any(row))):
        raise ValueError('invalid settlement')
    if not row[0]:
        return None
    return {'WIN':(row[2],row[5],row[1]), 'PLA':(row[8],row[11],row[7])}


def different_place_basis(cards, chosen, receipts):
    """Exclude the whole day at evaluation only; never re-select or change probabilities."""
    mismatch = set()
    for row in cards:
        day, n = row['date'], row['race']
        receipt = receipts.get((day, n, row['venue']))
        if not receipt or n not in {leg[1] for leg in chosen[day] or ()}:
            continue
        size = len(row['horses'])
        if (size != receipt['starters'] or size + len(receipt['withdrawn']) != receipt['declared']
                or len(set(receipt['withdrawn'])) != len(receipt['withdrawn'])
                or set(receipt['withdrawn']) & {r['n'] for r in row['horses']}):
            raise ValueError('inconsistent starter receipt')
        if three_leg.paid_places(size) != three_leg.paid_places(receipt['declared']):
            mismatch.add(day)
    return mismatch


def summarize(days, decisions, matrix, *, omit=frozenset()):
    if not len(days) == len(decisions) == len(matrix) or days != sorted(set(days)):
        raise ValueError('unpaired days')
    rows, active_rows, counts, buckets = [], [], Counter(), defaultdict(list)
    if not set(omit) <= set(days):
        raise ValueError('unknown exclusion day')
    for day, active, raw in zip(days,decisions,matrix):
        paid = payout(raw)
        if day < TARGET or active is None or isinstance(active, str) or paid is None or day in omit:
            if isinstance(active, str) and active not in ('no_fit', 'no_probability'):
                raise ValueError('unknown missing calibration code')
            why = ('warmup' if day < TARGET else 'invalid_card' if active is None else active
                   if isinstance(active, str) else 'no_settlement' if paid is None else 'different_place_basis')
            counts[why] += 1
            rows.append([0]*18)
            active_rows.append([0]*18)
            continue
        if set(active) != set(MARKETS) or not all(type(s) is bool for s in active.values()):
            raise ValueError('expected two recorded decisions')
        row, played = [], []
        counts['paired'] += 1
        for market in MARKETS:
            segment = 'active' if active[market] else 'skipped'
            for method, value in zip(BASKETS,paid[market]):
                # One daily budget. A reserved budget returns one unit mechanically.
                row.extend((1, value if active[market] else 1., value))
                played.extend((1, value, 1.) if active[market] else (0, 0., 0.))
                buckets[market,method,segment].append(value)
        rows.append(row)
        active_rows.append(played)
    summary = {}
    for market in MARKETS:
        stats = {}
        for segment in ('active','skipped'):
            samples = [buckets[market,m,segment] for m in BASKETS]
            n = len(samples[0])
            stats[segment] = dict(days=n, mean_net_per_day={
                m:math.fsum(values)/n-1 if n else None for m,values in zip(BASKETS,samples)})
        summary[market] = stats
    return {'matrix':rows, 'played':active_rows, 'counts':dict(counts), 'segments':summary, 'scope':'model_proxy_only',
            'eligible_for_promotion':False}


def run(root, source, *, original=False):
    path = dataset.pinned(root/'results/base.jsonl')
    days, pack, _ = dataset.replay.load_pinned(path)
    cards = [json.loads(line) for line in path.read_bytes().splitlines()]
    expected = dataset.fixture_inventory(root/'work/data/pit_rows_dev.csv.gz')
    chosen, _ = three_leg.select_days(cards, calendar=expected)
    decisions = list(screen(days, pack, cards, chosen))
    matrix = json.loads(source.read_bytes())['matrix']
    digest = hashlib.sha256(json.dumps(matrix, separators=(',',':'), allow_nan=False).encode()).hexdigest()
    if digest != SETTLED or len(days) != 352 or sum(r[0] for r in matrix) != 286:
        raise ValueError('unrecognized settlement matrix')
    import roster_replay
    omit = different_place_basis(cards, chosen, roster_replay.RECEIPTS)
    if len(omit) != 1:
        raise ValueError('unexpected receipt coverage')
    return summarize(days, decisions, matrix, omit=() if original else omit)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('source', type=Path)
    parser.add_argument('--original', action='store_true', help='Reproduce initial starter-count proxy')
    args = parser.parse_args()
    print(json.dumps(run(args.root, args.source, original=args.original), allow_nan=False, sort_keys=True))
