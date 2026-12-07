#!/usr/bin/env python3
"""Export only pre-21:00, pre-tip, verified NBA dev observations; no holdout rows read."""
import argparse
import csv
import gzip
import hashlib
import json
import math
import re
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SYD = ZoneInfo('Australia/Sydney')
LEDGER = Path.home() / 'WongChoiData/NBA_Market_Eval/ledger'
ANALYSIS = Path.home() / 'WongChoiData/Wong Choi NBA Analysis'
OUT = Path('/private/tmp/t4-nba-dev.csv.gz')
# Conservatively exclude prior experiments' holdout days as well as the new 20% tail.
PRIOR_HOLDOUT = {'2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'}

def prior_holdout(day):
    return day in PRIOR_HOLDOUT or '2026-11-12' <= day <= '2026-11-24'
FEATURES = ['p_s', 'p_s2', 'p_l10_base_rate', 'hit_l5', 'cov', 'minutes_ratio',
            'minutes_ratio_m2', 'minutes_ratio_m3', 'pool_persist', 'first_game_out_pool',
            'returning_pool', 'l10_mean', 'l10_minutes_mean', 'home', 'availability_out',
            'availability_dtd', 'season_rate', 'rest_days', 'opponent_defense']
FIELDS = ['date', 'game', 'player', 'market', 'line', 'side', 'snapshot_id', 'model_id',
          'p_c', 'p_s', 'p_ms', 'p_final', 'p_s2'] + [x for x in FEATURES if x not in ('p_s','p_s2')] + ['price', 'complement_price', 'market_fair', 'market_status', 'label']


def parse_time(value):
    try:
        x = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return x if x.tzinfo else None
    except (ValueError, TypeError):
        return None


def cutoff(day):
    return datetime.combine(date.fromisoformat(day) - timedelta(days=1), time(21), SYD)


def split_days(paths):
    days = sorted({p.stem for p in paths if re.fullmatch(r'\d{4}-\d{2}-\d{2}', p.stem)})
    n = math.ceil(len(days) * .2)
    if len(days) < 2:
        raise ValueError('Need at least two ledger dates')
    return days[:-n], days[-n:]


def key(r):
    try:
        return (r['game_tag'], r['player'], str(r['market']).lower().replace('3pm', 'fg3m'), float(r['line']), r.get('side') or 'over')
    except (KeyError, ValueError, TypeError):
        return None


def verified_settlement(r):
    # Mirrors services.nba_tracking._verified_settlement; voids excluded by caller.
    at = parse_time(r.get('settled_at'))
    actual = r.get('actual')
    return (at is not None and at <= datetime.now(timezone.utc)
            and re.fullmatch(r'[0-9a-f]{64}', str(r.get('results_sha256') or '')) is not None
            and isinstance(actual, (int, float)) and not isinstance(actual, bool) and math.isfinite(actual))


def is_pretip(r, day, timestamp):
    t, tip = parse_time(r.get(timestamp)), parse_time(r.get('tip_off'))
    return (t is not None and tip is not None and t <= cutoff(day) and t < tip
            and r.get('post_tip') is False and not r.get('late_write') and r.get('tip_unknown') is not True)


def snapshot_ok(r, day, analysis, cache):
    sid, tag = r.get('snapshot_id'), r.get('game_tag')
    if not isinstance(sid, str) or not re.fullmatch(r'[0-9A-Za-z_-]+', sid) or not re.fullmatch(r'[A-Za-z0-9_]+', str(tag)):
        return False
    k = (day, sid, tag)
    if k not in cache:
        folder = analysis / f'{day} NBA Analysis' / '_prediction_snapshots' / sid
        name = f'Game_{tag}_Full_Analysis.md.market_legs.json'
        try:
            manifest = json.loads((folder / 'manifest.json').read_text())
            created = parse_time(manifest.get('created_at'))
            entry = next(x for x in manifest['files'] if x.get('name') == name)
            raw = (folder / name).read_bytes()
            cache[k] = (created is not None and created <= cutoff(day) and
                        hashlib.sha256(raw).hexdigest() == entry.get('sha256'),
                        json.loads(raw))
        except (OSError, ValueError, KeyError, StopIteration, TypeError):
            cache[k] = (False, {})
    ok, sidecar = cache[k]
    # Verify the exact leg and values against the sealed sidecar, not just ledger claims.
    for leg in sidecar.get('legs', []) if ok else []:
        if (key({'game_tag': tag, **leg}) == key(r)
                and all(leg.get(f) == r.get(f) for f in ('p_c', 'p_s', 'p_ms', 'p_final', 'p_s2'))):
            return leg
    return None


def mean(xs):
    if not isinstance(xs, list): return None
    xs = [x for x in xs if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)]
    return sum(xs) / len(xs) if xs else None


def build_day(path, analysis):
    day = path.stem
    observations, settlements, prices = {}, {}, {}
    cache = {}
    with path.open() as f:
        for line in f:
            try: r = json.loads(line)
            except ValueError: continue
            if r.get('target_date') != day: continue
            k = key(r)
            if not k or k[-1] != 'over': continue
            typ = r.get('row_type')
            if typ == 'settlement' and r.get('outcome') in ('hit', 'miss') and verified_settlement(r):
                settlements.setdefault(k, r)
            elif typ == 'model_obs' and is_pretip(r, day, 'snapshot_created_at') and is_pretip(r, day, 'recorded_at'):
                leg = snapshot_ok(r, day, analysis, cache)
                if leg and (k not in observations or parse_time(r['snapshot_created_at']) < parse_time(observations[k][0]['snapshot_created_at'])):
                    observations[k] = (r, leg)
            elif typ == 'price_obs' and r.get('price_source') == 'ou_two_way' and is_pretip(r, day, 'captured_at') and is_pretip(r, day, 'recorded_at'):
                p, q = r.get('price'), r.get('complement_price')
                if all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 1 for x in (p,q)):
                    if k not in prices or parse_time(r['captured_at']) > parse_time(prices[k]['captured_at']): prices[k] = r
    out = []
    for k, (r, leg) in observations.items():
        s = settlements.get(k)
        if not s: continue
        p = prices.get(k)
        vals = {f: leg.get(f) for f in FEATURES}
        vals.update(l10_mean=None, l10_minutes_mean=None)
        away_home = k[0].split('_'); team = leg.get('team')
        vals['home'] = int(team == away_home[1]) if len(away_home) == 2 and team in away_home else None
        # No inferred context: absent or provenance-unclear values remain missing.
        availability = str(leg.get('availability') or '').lower()
        vals.update(availability_out=int(availability == 'out') if availability in ('ok','out','dtd') else None,
                    availability_dtd=int(availability == 'dtd') if availability in ('ok','out','dtd') else None,
                    season_rate=None, rest_days=None, opponent_defense=None)
        fair = (1/p['price'])/(1/p['price']+1/p['complement_price']) if p else None
        out.append(dict(date=day, game=k[0], player=k[1], market=k[2], line=k[3], side=k[4],
                        snapshot_id=r.get('snapshot_id'), model_id=r.get('probability_model_id'),
                        p_c=r.get('p_c'), p_s=r.get('p_s'), p_ms=r.get('p_ms'), p_final=r.get('p_final'), p_s2=r.get('p_s2'),
                        **{x: vals[x] for x in FEATURES if x not in ('p_s','p_s2')},
                        price=p['price'] if p else None, complement_price=p['complement_price'] if p else None,
                        market_fair=fair, market_status='paired' if p else 'no_pre_cutoff_pair', label=int(s['outcome']=='hit')))
    return out


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--ledger', type=Path, default=LEDGER); ap.add_argument('--analysis', type=Path, default=ANALYSIS); ap.add_argument('--out', type=Path, default=OUT)
    a = ap.parse_args()
    paths = sorted(a.ledger.glob('????-??-??.jsonl')); dev, _ = split_days(paths); dev_end = dev[-1]
    rows = []
    for path in paths:
        if path.stem <= dev_end and not prior_holdout(path.stem): rows.extend(build_day(path, a.analysis))
    assert all(r['date'] <= dev_end and not prior_holdout(r['date']) for r in rows)
    with gzip.open(a.out, 'wt', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, FIELDS); w.writeheader(); w.writerows(rows)
    with gzip.open(a.out, 'rt', encoding='utf-8', newline='') as f:
        dates = [r['date'] for r in csv.DictReader(f)]
    assert all(d <= dev_end and not prior_holdout(d) for d in dates)
    print('dev_end:', dev_end, 'rows:', len(rows), 'date_range:', (min(dates),max(dates)) if dates else 'none')
    print('monthly:', dict(sorted(Counter(r['date'][:7] for r in rows).items())))
    print('markets:', dict(Counter(r['market'] for r in rows)), 'players:', len({r['player'] for r in rows}), 'paired:', sum(r['market_status']=='paired' for r in rows))
    if not rows: print('NO DATA: strict pre-21:00 snapshot and verified settlement intersection empty; do not run training.')

if __name__ == '__main__': main()
