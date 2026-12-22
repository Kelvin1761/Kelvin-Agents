"""Shared HKJC TabICL feature extraction; historical runs must predate the race."""
import datetime as dt
import gzip
import json
import numpy as np

def surface(text):
    text = str(text or '').upper()
    if any(x in text for x in ('全天候', '泥地', 'AWT', 'ALL WEATHER')):
        return 'awt'
    if any(x in text for x in ('草地', 'TURF')):
        return 'turf'
    return None


def num(x):
    try: return float(str(x).replace(',', ''))
    except (ValueError, TypeError): return np.nan
def lbw(x, pos):
    if pos == 1: return 0.0
    s = str(x or '').strip(); t = 0.0
    if s in ('', '-', '---'): return np.nan
    for w, v in (('短馬頭', .1), ('鼻位', .05), ('頭位', .2), ('頸位', .3)):
        if w in s: return v
    try:
        for p in s.split('-'): t += eval_frac(p)
        return t
    except ValueError: return np.nan
def eval_frac(p):
    if '/' in p: a, b = p.split('/'); return float(a)/float(b)
    return float(p)
def past(runs, date, cur, dist):
    p = [r for r in runs if r['d'] < date][-10:]; out = {}
    out['n_past'] = len(p); out['days'] = (dt.date.fromisoformat(date)-dt.date.fromisoformat(p[-1]['d'])).days if p else np.nan
    for k in range(6):
        r = p[-1-k] if k < len(p) else None
        for f in ('pos', 'lbw', 'odds', 'rating', 'wt', 'draw', 'cls'): out[f'l{k+1}_{f}'] = r[f] if r else np.nan
        out[f'l{k+1}_same_surf'] = float(r['s'] == cur) if r else np.nan
        out[f'l{k+1}_ddist'] = r['dist']-dist if r else np.nan
    same = [r for r in p if r['s'] == cur]; oth = [r for r in p if r['s'] != cur]
    out['same_n'], out['oth_n'] = len(same), len(oth)
    out['same_pos'] = np.nanmean([r['pos'] for r in same]) if same and not all(np.isnan(r['pos']) for r in same) else np.nan
    out['oth_pos'] = np.nanmean([r['pos'] for r in oth]) if oth and not all(np.isnan(r['pos']) for r in oth) else np.nan
    return out
def load_runs(path):
    runs = {}
    for line in gzip.open(path, 'rt', encoding='utf-8'):
        h = json.loads(line); o = []
        for r in h.get('runs') or []:
            try: d = dt.datetime.strptime(r['date'], '%d/%m/%Y').date().isoformat()
            except (ValueError, KeyError, TypeError): continue
            q = num(''.join(c for c in str(r.get('pos') or '') if c.isdigit()))
            o.append(dict(d=d, s=surface(r.get('venue_track')), dist=num(r.get('distance')), pos=q, lbw=lbw(r.get('lbw'), q), odds=num(r.get('win_odds')),
                          rating=num(r.get('rating')), wt=num(r.get('actual_wt')), draw=num(r.get('draw')), cls=num(''.join(c for c in str(r.get('class') or '') if c.isdigit()))))
        runs[h['horse_id']] = sorted(o, key=lambda x: x['d'])
    return runs

def feature_values(horse, current, runs, date, surface_name, distance, venue, field_size):
    """Build F2 input values; current contains only pre-race card fields."""
    row = dict(raw=horse['raw'], debut=float(bool(horse['debut'])))
    row.update({'m_' + k: v for k, v in horse['m'].items()})
    row.update({'f_' + k: v for k, v in horse['f'].items() if isinstance(v, (int, float))})
    row.update(x_awt=float(surface_name == 'awt'), x_hv=float('跑馬地' in venue),
               x_dist=distance, x_field=field_size,
               x_rating=current['rating'] if current else np.nan,
               x_wt=current['wt'] if current else np.nan,
               x_draw=current['draw'] if current else np.nan,
               x_cls=current['cls'] if current else np.nan)
    row.update({'x_' + k: v for k, v in past(runs, date, surface_name, distance).items()})
    return row
