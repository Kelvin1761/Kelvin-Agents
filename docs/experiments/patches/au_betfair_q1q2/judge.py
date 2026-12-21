#!/usr/bin/env python3
"""EXP-20261106-02: pre-analysis data gates. Never reads winner/loser outcomes.

Run: python3 docs/experiments/patches/au_betfair_q1q2/judge.py
The protocol requires stopping at a failed gate; Q1/Q2 are deliberately not run.
"""
import json
import math
import os
import statistics
from datetime import datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/betfair-market-log')
OUT = Path(__file__).with_name('results.json')
WINDOWS = {'t60': (70, 60), 't15': (18, 15), 't5': (8, 5)}


def rows(path):
    if path.exists():
        with path.open(encoding='utf-8') as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


def odds(value):
    try:
        x = float(value)
        return x if math.isfinite(x) and x > 1 else None
    except (ValueError, TypeError):
        return None


def ladder():
    result = []
    for lo, hi, step in [('1.01','2','0.01'), ('2','3','0.02'), ('3','4','0.05'),
                         ('4','6','0.1'), ('6','10','0.2'), ('10','20','0.5'),
                         ('20','30','1'), ('30','50','2'), ('50','100','5'), ('100','1000','10')]:
        x, end, inc = Decimal(lo), Decimal(hi), Decimal(step)
        while x < end:
            result.append(float(x))
            x += inc
    result.append(1000.)
    return {round(x, 2): i for i, x in enumerate(result)}


def main():
    if not os.path.ismount('/Volumes/Kelvin Hardisk 1') or not ROOT.is_dir():
        raise SystemExit('External disk not mounted or log root missing')
    ticks = ladder()
    settled_count = eligible = used = inplay = active = good_spread = both_quotes = 0
    mid_runners = missing_quotes = bsp_pairs = missing_bsp = complete_books = 0
    books, divergences = [], []
    day_counts = {}
    source = {'midpoint': 0, 'ltp': 0, 'missing': 0}
    for folder in sorted(p for p in ROOT.glob('20*') if p.is_dir()):
        cat = {r['market']: r for r in rows(folder / 'catalogue.jsonl') if (r.get('type') or 'WIN') == 'WIN'}
        settled = {r['market']: r for r in rows(folder / 'settle.jsonl') if r.get('status') == 'CLOSED' and r.get('market') in cat}
        settled_count += len(settled)
        starts = {mid: datetime.fromisoformat(cat[mid]['start'].replace('Z', '+00:00')).timestamp() * 1000
                  for mid in settled if cat[mid].get('start')}
        picked = {}
        for snap in rows(folder / 'snapshots.jsonl'):
            mid = snap.get('market')
            if mid not in starts or snap.get('status') != 'OPEN' or snap.get('inplay') is not False:
                continue
            ts = snap['ts']
            for key, (early, late) in WINDOWS.items():
                if starts[mid] - early*60000 <= ts <= starts[mid] - late*60000:
                    slots = picked.setdefault(mid, {})
                    if key not in slots or ts > slots[key]['ts']:
                        slots[key] = snap
        day_counts[folder.name] = 0
        for mid, snaps in picked.items():
            if len(snaps) != 3:
                continue
            eligible += 1
            day_counts[folder.name] += 1
            used += 3
            inplay += sum(s.get('inplay') is not False for s in snaps.values())
            for snap in snaps.values():
                for r in snap.get('runners', []):
                    if r.get('status') != 'ACTIVE':
                        continue
                    back, lay = odds(r.get('back')), odds(r.get('lay'))
                    source['midpoint' if back and lay else 'ltp' if odds(r.get('ltp')) else 'missing'] += 1
            # Include every runner active at T-5, including subsequent withdrawals:
            # later outcome must not affect the availability or spread denominator.
            rs = [r for r in snaps['t5'].get('runners', []) if r.get('status') == 'ACTIVE']
            settlement = {r['id']: r for r in settled[mid].get('runners', [])}
            prices = []
            for r in rs:
                active += 1
                b, l = odds(r.get('back')), odds(r.get('lay'))
                if not (b and l):
                    missing_quotes += 1
                    continue
                both_quotes += 1
                bi, li = ticks.get(round(b, 2)), ticks.get(round(l, 2))
                if bi is not None and li is not None and 0 <= li-bi <= 2:
                    good_spread += 1
                midprice = (b+l)/2
                mid_runners += 1
                prices.append(midprice)
                bsp = odds(settlement.get(r['id'], {}).get('bsp'))
                if bsp:
                    bsp_pairs += 1
                    divergences.append(abs(math.log(midprice / bsp)))
                else:
                    missing_bsp += 1
            if rs and len(prices) == len(rs):
                books.append(sum(1/p for p in prices))
                complete_books += 1
    ratio = lambda a, b: a / b if b else None
    median = lambda a: statistics.median(a) if a else None
    mbook, mdiv = median(books), median(divergences)
    gates = {
        '1_eligible_settled': {'numerator': eligible, 'denominator': settled_count, 'value': ratio(eligible, settled_count), 'pass': bool(settled_count and eligible / settled_count >= .60)},
        '2_spread_at_most_two_ticks': {'numerator': good_spread, 'denominator': active, 'value': ratio(good_spread, active), 'pass': bool(active and good_spread / active >= .80)},
        '3_used_inplay': {'numerator': inplay, 'denominator': used, 'pass': bool(used and inplay == 0)},
        '4_midpoint_book_median': {'value': mbook, 'complete_markets': complete_books, 'pass': bool(mbook is not None and .95 <= mbook <= 1.10)},
        '5_midpoint_bsp_abs_log_median': {'value': mdiv, 'paired_runners': bsp_pairs, 'missing_bsp_on_midpoint_runners': missing_bsp, 'pass': bool(mdiv is not None and mdiv <= .15)},
    }
    result = {'protocol': 'EXP-20261106-02', 'window_reference': 'catalogue marketStartTime; OPEN and inplay exactly false',
              'denominator_notes': 'Spread denominator: all T-5 ACTIVE runners, missing/invalid quotes count as not within two ticks. Book uses markets with midpoint for every T-5 ACTIVE runner. BSP comparison uses available midpoint/BSP pairs; missing BSP is reported.',
              'counts': {'eligible_days': sum(n > 0 for n in day_counts.values()), 't5_active_runners': active, 't5_two_quotes': both_quotes, 't5_missing_quotes': missing_quotes, 'price_sources_all_three_windows': source, 'eligible_by_day': day_counts},
              'checks': gates, 'minimum_2000_eligible': eligible >= 2000, 'q1_q2': 'not run: data checks failed' if not all(g['pass'] for g in gates.values()) else 'not run: analysis implementation requires completion', 'seed': 7}
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
