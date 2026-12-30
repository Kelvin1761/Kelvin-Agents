"""Shared HKJC TabICL feature extraction; historical runs must predate the race."""
import datetime as dt
import gzip
import json
import math
import sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine.starts import is_valid_start

CLEAN_VERSION = 'EXP-20261229-08'
LEGACY_DELTAS = ('model_blend_delta', 'draw_style_delta', 'trial_score_delta')


def model_input_raw(auto, *, clean):
    deltas = (*LEGACY_DELTAS, 'surface_move_delta') if clean else LEGACY_DELTAS
    raw = round(num(auto['ability_score_raw']) - sum(float(auto.get(k) or 0) for k in deltas), 4)
    if not math.isfinite(raw):
        raise ValueError('invalid engine raw')
    return raw


def card_current(meta, cls):
    return dict(rating=num(meta.get('rating')), wt=num(meta.get('weight')),
                draw=num(meta.get('barrier')), cls=cls)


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
def past(runs, date, cur, dist, *, clean=False):
    prior = [r for r in runs if r['d'] < date]
    if clean:
        prior = [r for r in prior if is_valid_start(r['status'])]
        if len({r['d'] for r in prior}) != len(prior):
            raise ValueError('ambiguous prior starts on same date')
    p = prior[-10:]
    out = {}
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
            o.append(dict(d=d, status=r.get('pos'), s=surface(r.get('venue_track')), dist=num(r.get('distance')), pos=q, lbw=lbw(r.get('lbw'), q), odds=num(r.get('win_odds')),
                          rating=num(r.get('rating')), wt=num(r.get('actual_wt')), draw=num(r.get('draw')), cls=num(''.join(c for c in str(r.get('class') or '') if c.isdigit()))))
        if h['horse_id'] in runs:
            raise ValueError('duplicate horse profile')
        runs[h['horse_id']] = sorted(o, key=lambda x: x['d'])
    return runs

def feature_values(horse, current, runs, date, surface_name, distance, venue, field_size, *, clean=False):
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
    row.update({'x_' + k: v for k, v in past(runs, date, surface_name, distance, clean=clean).items()})
    return row


def engine_values(auto, columns, *, clean):
    """Identical extraction from a scored Logic object for replay and prerace."""
    required = ('ability_score_raw', 'matrix_scores', 'feature_scores', 'derived_feature_scores', 'reason_codes')
    if not all(k in auto for k in required):
        raise ValueError('incomplete engine fields')
    keys = [c[2:] for c in columns if c.startswith('m_')]
    if not all(isinstance(auto[k], dict) for k in ('matrix_scores', 'feature_scores', 'derived_feature_scores')):
        raise ValueError('invalid engine features')
    if not set(keys) <= auto['matrix_scores'].keys():
        raise ValueError('missing matrix fields')
    return dict(raw=model_input_raw(auto, clean=clean),
                debut=any('debut' in str(c).lower() for c in auto['reason_codes']),
                m={k: num(auto['matrix_scores'][k]) for k in keys},
                f={**auto['feature_scores'], **auto['derived_feature_scores']})
