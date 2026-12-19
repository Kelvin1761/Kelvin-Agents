"""Paper ticket comparisons. Inputs are the model's own calibrated probabilities.

Price evidence can annotate a combination, never choose the ticket or change a
horse's score. Quotes obtained before this projection are illustrative only.
"""
from __future__ import annotations

import math
from datetime import date, datetime
from itertools import combinations

import numpy as np

from exotic_probability import ipf, joint, project_top3


def distribution(numbers, win, top3, fit, day):
    """Return the three pools from one ordered top-three distribution.

    Use the same discounted Harville and constrained marginals as the existing
    engines. Do not generate a fourth-place tensor for a three-pool display.
    """
    ids = list(numbers)
    n = len(ids)
    if not 4 <= n <= 32 or len(set(ids)) != n or any(type(i) is not int or i < 1 for i in ids):
        raise ValueError('invalid field')
    if date.fromisoformat(fit['fit_until']) >= date.fromisoformat(day):
        raise ValueError('fit must predate the meeting')
    coeffs = [float(fit[key]) for key in ('lambda2', 'lambda3')]
    if not all(0 <= c <= 2 for c in coeffs):
        raise ValueError('invalid coefficients')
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


def preview(dist, *, quotes, start, sealed, fixed):
    """Three highest model-probability combinations per pool, grouped only if exact.

    No union probabilities are displayed. In particular QP legs overlap.
    """
    if (start.utcoffset() is None or (sealed is None and quotes)
            or (sealed is not None and (sealed.utcoffset() is None or sealed >= start))):
        raise ValueError('missing or late seal')
    pools = {}
    bonus = []
    for pool in ('Q', 'QP', 'Trifecta'):
        ordered = pool == 'Trifecta'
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
        # Fixed quotes can cover other combinations. Retain those for the
        # conditional bonus comparison without sorting the full permutation set.
        if fixed:
            top = {key for key, _ in ranked}
            ranked.extend((key, dist[pool][key]) for key in book if key not in top and book[key])
        rows = []
        for key, p in ranked:
            if p <= 0:
                continue
            item = {'numbers': list(key), 'p': p, 'fair': 1 / p}
            quote = book.get(key)
            if quote:
                item.update(**quote, ev=p * quote['price'] - 1)
                if fixed:
                    bonus.append({**item, 'pool': pool, 'conversion': p * (quote['price'] - 1)})
            if len(rows) < 3:
                rows.append(item)
            if len(rows) == 3 and not fixed:
                break
        if not rows:
            continue
        common = set.intersection(*(set(r['numbers'][:1] if ordered else r['numbers']) for r in rows))
        pools[pool] = {'rows': rows, 'banker': next(iter(common)) if len(common) == 1 and len(rows) > 1 else None}
    result = {'pools': pools, 'fixed': fixed, 'start_at': start.isoformat()}
    if bonus:
        result['bonus'] = {**max(bonus, key=lambda x: x['conversion']), 'compared': len(bonus)}
    return result
