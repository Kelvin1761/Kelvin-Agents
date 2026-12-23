#!/usr/bin/env python3
"""Extract explicitly supplied settled paper files; never discovers or replays results."""
import argparse
import json
import math
from pathlib import Path


def extract_au(path):
    with path.open(encoding='utf8') as f:
        doc = json.load(f)
    for row in doc['rows']:
        if row.get('type') != 'Q' or not row.get('priced') or row.get('result') not in ('win', 'loss'):
            continue
        price = float(row['price'])
        if not math.isfinite(price) or price <= 1:
            raise ValueError('invalid price')
        yield dict(category='AU Fixed Q', date=doc['day'], odds=price,
                   gross_return=price if row['result'] == 'win' else 0)


def extract_nba(path, category):
    decisions, settlements = {}, {}
    with path.open(encoding='utf8') as f:
        for line in f:
            row = json.loads(line)
            key = (row.get('day'), row.get('ticket_id'))
            if not all(key):
                continue
            if row.get('row_type') == 'decision' and row.get('status') == 'selected':
                if key in decisions:
                    raise ValueError('duplicate decision')
                decisions[key] = row
            elif row.get('row_type') == 'settlement':
                if key in settlements:
                    raise ValueError('duplicate settlement')
                settlements[key] = row
    for key, decision in sorted(decisions.items()):
        settlement = settlements.get(key, {})
        if settlement.get('outcome') not in ('hit', 'miss'):
            continue
        price = float(decision['price'])
        gross = 1 + float(settlement['pnl'])
        if not math.isfinite(price) or price <= 1 or not math.isfinite(gross) or gross < 0 or gross > price + 1e-8:
            raise ValueError('invalid settlement')
        yield dict(category=category, date=key[0], odds=price, gross_return=gross)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--au', action='append', type=Path, default=[])
    p.add_argument('--nba-buffer', action='append', type=Path, default=[])
    p.add_argument('--nba-value', action='append', type=Path, default=[])
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    rows = []
    for path in a.au:
        rows.extend(extract_au(path))
    for category, paths in [('NBA 高緩衝大細 SGM', a.nba_buffer), ('NBA high value SGM', a.nba_value)]:
        for path in paths:
            rows.extend(extract_nba(path, category))
    a.output.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + '\n', encoding='utf8')

if __name__ == '__main__':
    main()
