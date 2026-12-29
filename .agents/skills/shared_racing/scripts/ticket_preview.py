"""Paper ticket comparisons. Inputs are the model's own calibrated probabilities.

Price evidence can annotate a combination, never choose the ticket or change a
horse's score. Quotes obtained before this projection are illustrative only.
"""
from __future__ import annotations

import math
from datetime import date, datetime
from itertools import combinations, permutations

import numpy as np

from exotic_probability import ipf, joint, project_top3


def fit_coefficients(fit, day):
    if date.fromisoformat(fit['fit_until']) >= date.fromisoformat(day):
        raise ValueError('fit must predate the meeting')
    coeffs = [fit[key] for key in ('lambda2', 'lambda3')]
    if not all(type(c) in (int, float) and 0 <= c <= 2 for c in coeffs):
        raise ValueError('invalid coefficients')
    return coeffs


def distribution(numbers, win, top3, fit, day):
    """Return the three pools from one ordered top-three distribution.

    Use the same discounted Harville and constrained marginals as the existing
    engines. Do not generate a fourth-place tensor for a three-pool display.
    """
    ids = list(numbers)
    n = len(ids)
    if not 4 <= n <= 32 or len(set(ids)) != n or any(type(i) is not int or i < 1 for i in ids):
        raise ValueError('invalid field')
    coeffs = fit_coefficients(fit, day)
    f, top = np.asarray(win, dtype=float), np.asarray(top3, dtype=float)
    if (f.shape != (n,) or top.shape != (n,) or not np.isfinite(f).all()
            or not np.isfinite(top).all() or np.any(f <= 0) or np.any(top <= 0)
            or np.any(top > 1) or not math.isclose(float(f.sum()), 1., abs_tol=1e-9)):
        raise ValueError('invalid probabilities')
    order, base = joint(f, *coeffs)
    probs = ipf(order, base, f, project_top3(top, f))
    if not np.isfinite(probs).all() or np.any(probs < 0) or abs(probs.sum() - 1) > 1e-8:
        raise ValueError('invalid joint distribution')
    # A Q has one winning pair. A QP has three, and they can win together.
    pairs = list(combinations(range(n), 2))
    by_pool = {}
    for pool, width in (('Q', 2), ('QP', 3)):
        totals = np.zeros(n * n)
        for left, right in combinations(range(width), 2):
            a, b = order[:, left], order[:, right]
            ix = np.minimum(a, b) * n + np.maximum(a, b)
            totals += np.bincount(ix, weights=probs, minlength=n*n)
        by_pool[pool] = {tuple(sorted((ids[i], ids[j]))): float(totals[i*n+j]) for i, j in pairs}
    by_pool['Trifecta'] = {tuple(ids[i] for i in row): float(p) for row, p in zip(order, probs)}
    return by_pool


def _quote(row, start, sealed, fixed):
    price = row.get('price') if fixed else row.get('odds')
    if type(price) not in (int, float) or not math.isfinite(price) or price <= 1 or (not fixed and price == 999):
        return None
    try:
        text = row['price_captured_at']
        at = datetime.fromisoformat(text.replace('Z', '+00:00'))
        if not sealed <= at < start:
            return None
        if fixed and not row.get('quotation_id'):
            return None
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
    return {'price': price, 'at': text}


def _attach_any_hit(pools, ordered):
    """Annotate displayed groups using each possible podium at most once."""
    ids = {n for podium in ordered for n in podium}
    n = len(ids)
    if (not 4 <= n <= 32 or len(ordered) != n*(n-1)*(n-2)
            or any(type(h) is not int or h <= 0 for h in ids)
            or any(len(k) != 3 or len(set(k)) != 3 or not math.isfinite(p) or p < 0
                   for k, p in ordered.items())
            or not math.isclose(math.fsum(ordered.values()), 1., abs_tol=1e-8)):
        return
    for label, pool in pools.items():
        rows = pool['rows']
        if len(rows) < 2:
            continue
        chosen = {tuple(r['numbers']): 0. for r in rows}
        union = 0.
        for podium, probability in ordered.items():
            if label == 'Trifecta':
                winning = (podium,)
            elif label == 'Q':
                winning = (tuple(sorted(podium[:2])),)
            else:
                winning = combinations(sorted(podium), 2)
            found = False
            for ticket in winning:
                if ticket in chosen:
                    chosen[ticket] += probability
                    found = True
            if found:
                union += probability
        if len(chosen) == len(rows) and all(
                math.isclose(chosen[tuple(r['numbers'])], r['p'], abs_tol=1e-8) for r in rows):
            pool['p_any'] = min(union, 1.)


def swap_two_orders(picks):
    """Two specified leaders in either order, then exactly one of ranks 3–5."""
    if (not isinstance(picks, (tuple, list)) or len(picks) != 5
            or any(type(n) is not int or n < 1 for n in picks) or len(set(picks)) != 5):
        raise ValueError('invalid five-rank field')
    a, b = picks[:2]
    return [(x, y, third) for third in picks[2:] for x, y in ((a, b), (b, a))]


def _roving_trifecta(ordered, ranked):
    """Kelvin's roving-banker ticket (2026-12-22): both bankers and one leg fill
    the first three in any order. Bankers are ranks 1-2, legs ranks 3-6 = 24 lines.
    Return the complete ticket or nothing at all."""
    ids = {n for order in ordered for n in order}
    if (not isinstance(ranked, (list, tuple)) or len(ranked) < 6 or len(ranked) != len(ids)
            or any(type(x) is not int or x < 1 for x in ranked) or set(ranked) != ids):
        return None
    bankers, legs = list(ranked[:2]), list(ranked[2:6])
    rows = []
    for leg in legs:
        for entry in permutations((*bankers, leg)):
            p = ordered.get(entry)
            if type(p) not in (int, float) or not math.isfinite(p) or not 0 < p <= 1:
                return None
            rows.append({'numbers': list(entry), 'p': p})
    return {'method': 'roving_two', 'bankers': bankers, 'legs': legs, 'banker': None, 'rows': rows}


def qp_banker(qp, numbers):
    """一膽兩腳：揀同最夾兩隻腳加埋位置 Q 機率最高嗰匹做膽。回 (膽, [腳, 腳])。

    歷史回放（EXP-20261224-60 qp_live.py）同線上共用呢一份。
    """
    best = None
    for banker in numbers:
        legs = sorted(((qp[tuple(sorted((banker, n)))], -n) for n in numbers if n != banker), reverse=True)[:2]
        expected = sum(p for p, _ in legs)
        if best is None or expected > best[0]:
            best = expected, banker, [-n for _, n in legs]
    return best[1], best[2]


def qp_parlay(races):
    """每日三場位置 Q 過關，每場一膽兩腳（兩組位置 Q）。

    ``races`` 每場一份 {'race','start_at','field','banker','legs','qp','any'}：
    `qp` 係兩組各自機率，`any` 係最少中一組。揀兩組加埋機率最高嘅三場。
    2 關 3×(2×2)=12 注，3 關 2×2×2=8 注。最少兩場有中先有收回。
    """
    if len(races) < 3 or len({r['race'] for r in races}) != len(races):
        return None
    if any(len(r['qp']) != 2 or not all(0 < p <= r['any'] + 1e-9 for p in r['qp'])
           or not r['any'] <= min(1., sum(r['qp'])) + 1e-9 for r in races):
        return None
    legs = sorted(sorted(races, key=lambda r: (-sum(r['qp']), r['race']))[:3], key=lambda r: r['race'])
    a, b, c = (min(r['any'], 1.) for r in legs)
    three = a * b * c
    return {'method': 'qp_banker_2_3', 'lines': 20, 'legs': legs, 'p_three': three,
            'p_one': 1 - (1 - a) * (1 - b) * (1 - c),
            'p_return': a * b + a * c + b * c - 2 * three}


def preview(dist, *, quotes, start, sealed, fixed, hk_ranked=None):
    """Three highest model-probability combinations, except the HK roving-banker trifecta.

    hk_ranked=None preserves prior research replay. An empty verified order
    suppresses just this pool. No single-order substitution is permitted.

    QP legs may overlap. Count each possible top-three finish once for p_any.
    """
    if (start.utcoffset() is None or (sealed is None and quotes)
            or (sealed is not None and (sealed.utcoffset() is None or sealed >= start))):
        raise ValueError('missing or late seal')
    pools = {}
    for pool in ('Q', 'QP', 'Trifecta'):
        ordered = pool == 'Trifecta'
        if ordered and not fixed and hk_ranked is not None:
            roving = _roving_trifecta(dist[pool], hk_ranked)
            if roving:
                pools[pool] = roving
            continue
        book = {}
        for quote in quotes.get(pool, []):
            try:
                raw = quote['combo' if fixed else 'combination']
                if not isinstance(raw, (tuple, list)) or not all(
                        type(v) is int or (isinstance(v, str) and v.isascii() and v.isdigit()) for v in raw):
                    continue
                key = tuple(int(v) for v in raw)
                if not ordered:
                    key = tuple(sorted(key))
                if key not in dist[pool]:
                    continue
                book[key] = _quote(quote, start, sealed, fixed) if key not in book else None
            except (KeyError, TypeError, ValueError):
                continue
        from heapq import nsmallest
        ranked = nsmallest(3, dist[pool].items(), key=lambda item: (-item[1], item[0]))
        rows = []
        for key, p in ranked:
            if p <= 0:
                continue
            item = {'numbers': list(key), 'p': p, 'fair': 1 / p}
            quote = book.get(key)
            if quote:
                item.update(**quote, ev=p * quote['price'] - 1)
            rows.append(item)
        if not rows:
            continue
        common = set.intersection(*(set(r['numbers'][:1] if ordered else r['numbers']) for r in rows))
        pools[pool] = {'rows': rows, 'banker': next(iter(common)) if len(common) == 1 and len(rows) > 1 else None}
    _attach_any_hit(pools, dist['Trifecta'])
    if not fixed and hk_ranked is not None and 'p_any' not in pools.get('Trifecta', {}):
        pools.pop('Trifecta', None)
    return {'pools': pools, 'fixed': fixed, 'start_at': start.isoformat()}
