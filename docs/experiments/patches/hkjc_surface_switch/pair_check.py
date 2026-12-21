#!/usr/bin/env python3
"""Dev-only replay preflight: reject unpaired inputs and report score-change coverage.

This does not compute the contract metrics or make a model decision.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path

START, END = '2020-09-01', '2024-07-31'


def read(path):
    races = {}
    with Path(path).open(encoding='utf-8') as src:
        for line_no, line in enumerate(src, 1):
            row = json.loads(line)
            day = row.get('date', '')
            if not START <= day <= END:
                raise ValueError(f'{path}:{line_no}: outside dev: {day!r}')
            if row.get('error') or not isinstance(row.get('horses'), list):
                raise ValueError(f'{path}:{line_no}: failed or missing horses')
            key = (day, row['meeting'], row['race'])
            if key in races:
                raise ValueError(f'duplicate race: {key}')
            horses = {}
            for h in row['horses']:
                n = h['n']
                if n in horses:
                    raise ValueError(f'duplicate horse: {key} {n}')
                if h.get('raw') is None or 'pos' not in h:
                    raise ValueError(f'missing score or result: {key} {n}')
                horses[n] = h
            races[key] = horses
    if not races:
        raise ValueError('empty replay')
    return races


def compare(base, candidate):
    if base.keys() != candidate.keys():
        raise ValueError('race sets differ')
    result = defaultdict(lambda: {'races': 0, 'runners': 0, 'changed_races': 0, 'changed_runners': 0})
    for (day, meeting, race), before in base.items():
        after = candidate[(day, meeting, race)]
        if before.keys() != after.keys():
            raise ValueError(f'runner sets differ: {day} {meeting} {race}')
        if any(before[n]['pos'] != after[n]['pos'] for n in before):
            raise ValueError(f'results differ: {day} {meeting} {race}')
        season = int(day[:4]) - (day[5:7] < '09')
        out = result[str(season)]
        changed = sum(before[n]['raw'] != after[n]['raw'] for n in before)
        out['races'] += 1
        out['runners'] += len(before)
        out['changed_races'] += bool(changed)
        out['changed_runners'] += changed
    return dict(sorted(result.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base')
    parser.add_argument('candidate')
    args = parser.parse_args()
    print(json.dumps(compare(read(args.base), read(args.candidate)), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
