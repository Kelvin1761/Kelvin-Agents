#!/usr/bin/env python3
"""EXP-20261216-07: inventory standards only; never loads target results."""
import argparse
import gzip
import json
from pathlib import Path

import ft

CUTOFF = '2026-11-17'


def load_pages(root):
    pages = []
    for path in sorted(Path(root).glob('2026-*/[0-9]*.json.gz')):
        if path.parent.name < CUTOFF:
            continue
        with gzip.open(path, 'rt', encoding='utf-8') as fh:
            page = json.load(fh)
        day = page['day']
        if day != path.parent.name or day < CUTOFF:
            raise ValueError(f'Invalid page date: {path}')
        for horse in page['runners']:
            horse['runs'] = [r for r in horse['runs']
                             if not r.get('unparsed') and r.get('date', '9999') < day]
        pages.append(({'day': day}, page['runners']))
    return pages


def inventory(root):
    pages = load_pages(root)
    runs = ft.distinct_runs(pages)
    _, _, info = ft.build(runs)
    return {'pages': len(pages), 'days': len({e['day'] for e, _ in pages}),
            'pre_cutoff_runs': sum(d < ft.STD_BEFORE for _, d, _ in runs),
            'distinct_runs': info['distinct_runs'], 'std_cells': info['std_cells'],
            'variant_cells': info['variant_cells']}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root')
    args = parser.parse_args()
    print(json.dumps(inventory(args.root), ensure_ascii=False, indent=2))
