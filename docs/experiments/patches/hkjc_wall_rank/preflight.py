#!/usr/bin/env python3
"""Count preregistered dev feature coverage without loading race outcomes."""
import argparse
import collections
import json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('features', help='EXP-20261218-04 dev-only feature JSONL')
    args = parser.parse_args()
    counts = collections.Counter()
    races = set()
    with open(args.features, encoding='utf-8') as source:
        for line in source:
            row = json.loads(line)
            date = row['date']
            if not '2020-09-01' <= date <= '2024-07-31':
                raise ValueError(f'outside dev window: {date}')
            race = (row['meeting'], row['race'])
            races.add(race)
            counts['runners'] += 1
            for name in ('j', 'f'):
                value = row['arms'][name]
                counts[f'{name}_known'] += value is not None
                if name == 'j':
                    counts['j_positive'] += value is True
    print(json.dumps({'races': len(races), **counts}, sort_keys=True))


if __name__ == '__main__':
    main()
