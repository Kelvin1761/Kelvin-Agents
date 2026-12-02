"""EXP-20261202-02：NBA 精選失手三假設 ledger 回測（判決凍結見 EXP 記錄）。"""
import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'Horse_Racing_Dashboard/backend'))
from services.nba_tracking import _verified_settlement  # noqa: E402

LEDGER = Path.home() / 'WongChoiData/NBA_Market_Eval/ledger'
START = '2026-11-12'
BETA, GAMMA = 0.6514, 0.3494
INTERCEPT = {'pts': -0.2285, 'reb': -0.1958, 'ast': -0.1767, 'fg3m': -0.0545}
STAT = {'pts': 'pts', 'reb': 'reb', 'ast': 'ast', 'fg3m': 'fg3m', '3pm': 'fg3m', 'threes': 'fg3m'}


def logit(p):
    p = min(max(p, 0.02), 0.98)
    return math.log(p / (1 - p))


def ms2(market, price, p_s2):
    z = INTERCEPT[market] + BETA * logit(1 / price) + GAMMA * logit(p_s2)
    return 1 / (1 + math.exp(-z))


def _minutes(value):
    """settlement 嘅 minutes 係 'MM:SS' 字串（亦接受數字）。"""
    if isinstance(value, (int, float)):
        return float(value)
    try:
        mm, ss = str(value).split(':')
        return int(mm) + int(ss) / 60
    except (ValueError, AttributeError):
        return None


def load():
    obs, settle, avail, minutes, rebs = {}, {}, defaultdict(set), defaultdict(dict), defaultdict(dict)
    for path in sorted(LEDGER.glob('*.jsonl')):
        day = path.stem
        for line in path.open():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            t = r.get('row_type')
            if r.get('target_date') != day:
                continue
            if t == 'settlement' and r.get('outcome') in ('hit', 'miss', 'void') and _verified_settlement(r):
                m = STAT.get(str(r.get('market')).lower())
                key = (day, r.get('game_tag'), r.get('player'), m, float(r.get('line') or 0), r.get('side') or 'over')
                settle.setdefault(key, r)
                mins = _minutes(r.get('minutes'))
                if mins is not None:
                    minutes[r['player']][day] = mins
                if m == 'reb' and isinstance(r.get('actual'), (int, float)):
                    rebs[r['player']][day] = float(r['actual'])
            elif t == 'availability_obs' and r.get('snapshot_role') == 'production' and r.get('espn_status') == 'Out' and not r.get('post_tip'):
                avail[(day, r.get('team'))].add(r.get('player'))
            elif t == 'model_obs' and day >= START and r.get('snapshot_role') == 'production' and not r.get('post_tip') and not r.get('late_write'):
                m = STAT.get(str(r.get('market')).lower())
                if m is None:
                    continue
                key = (day, r.get('game_tag'), r.get('player'), m, float(r.get('line') or 0), r.get('side') or 'over')
                prev = obs.get(key)
                if prev is None or str(r.get('recorded_at')) < str(prev.get('recorded_at')):
                    obs[key] = r
    return obs, settle, avail, minutes, rebs


def history(series, day, n):
    xs = [v for d, v in sorted(series.items()) if d < day]
    return xs[-n:]


def rows():
    obs, settle, avail, minutes, rebs = load()
    out = []
    for key, r in obs.items():
        day, tag, player, m, line, side = key
        s = settle.get(key)
        if not s or s.get('outcome') not in ('hit', 'miss'):
            continue
        try:
            price, ps2 = float(r.get('price_at_model')), float(r.get('p_s2'))
        except (TypeError, ValueError):
            continue
        if not (price > 1 and 0 < ps2 < 1) or m not in INTERCEPT:
            continue
        p = ms2(m, price, ps2)
        y = 1.0 if s['outcome'] == 'hit' else 0.0
        l3, l10 = history(minutes.get(player, {}), day, 3), history(minutes.get(player, {}), day, 10)
        h1 = None
        if len(l10) >= 6 and len(l3) == 3:
            a3, a10 = sum(l3) / 3, sum(l10) / len(l10)
            h1 = (a3 - a10 >= 6) or (a10 > 0 and a3 / a10 >= 1.25)
        pm = 1 / price
        h2 = abs(ps2 - pm) >= 0.15
        h3 = None
        if m == 'reb':
            outs = avail.get((day, r.get('team')), set()) - {player}
            big = [o for o in outs if len(history(rebs.get(o, {}), day, 99)) >= 5
                   and sum(history(rebs[o], day, 99)) / len(history(rebs[o], day, 99)) >= 7]
            h3 = bool(big)
        out.append({'day': day, 'm': m, 'p': p, 'y': y, 'r': y - p, 'sgn': 1 if ps2 > pm else -1,
                    'H1': h1, 'H2': h2, 'H3': h3})
    return out


def boot(groups, stat, seed=20261202, n=2000):
    days = sorted(groups)
    rng = random.Random(seed)
    vals = []
    for _ in range(n):
        xs = [x for d in (rng.choice(days) for _ in days) for x in groups[d]]
        if xs:
            vals.append(stat(xs))
    vals.sort()
    return vals


def test(data, name):
    if name == 'H2':
        val = lambda r: r['r'] * r['sgn']   # 預期 < 0
        sign = -1
    else:
        val = lambda r: r['r']              # 預期 > 0
        sign = 1
    flagged = [r for r in data if r[name] is True]
    other = [r for r in data if r[name] is False]
    g = defaultdict(list)
    for r in flagged:
        g[r['day']].append(val(r))
    mean = sum(val(r) for r in flagged) / len(flagged) if flagged else None
    vals = boot(g, lambda xs: sum(xs) / len(xs)) if g else []
    lo, hi = (vals[50], vals[1949]) if len(vals) >= 2000 else (None, None)
    p_one = (sum(1 for v in vals if sign * v <= 0) + 1) / (len(vals) + 1) if vals else 1.0
    om = sum(val(r) for r in other) / len(other) if other else None
    return {'n_flagged': len(flagged), 'n_other': len(other), 'days': len(g), 'mean': mean, 'ci95': [lo, hi],
            'p_one_sided': p_one, 'other_mean': om, 'expected_sign': '>0' if sign > 0 else '<0'}


def main():
    data = rows()
    res = {h: test(data, h) for h in ('H1', 'H2', 'H3')}
    order = sorted(res, key=lambda h: res[h]['p_one_sided'])
    k = len(order)
    for i, h in enumerate(order):
        res[h]['p_holm'] = min(1.0, max(res[o]['p_one_sided'] * (k - j) for j, o in enumerate(order[:i + 1])))
        res[h]['supported'] = res[h]['p_holm'] < 0.05 and res[h]['n_flagged'] >= 200
    res['n_legs'] = len(data)
    res['days'] = len({r['day'] for r in data})
    res['range'] = [min(r['day'] for r in data), max(r['day'] for r in data)] if data else None
    res['by_stat'] = {h: {m: [round(sum(r['r'] for r in data if r[h] is True and r['m'] == m) / max(1, sum(1 for r in data if r[h] is True and r['m'] == m)), 4),
                              sum(1 for r in data if r[h] is True and r['m'] == m)] for m in INTERCEPT} for h in ('H1', 'H2', 'H3')}
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
