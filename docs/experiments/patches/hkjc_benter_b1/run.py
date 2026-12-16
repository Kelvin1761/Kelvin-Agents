#!/usr/bin/env python3
"""Benter B1 preflight only. Does not fit or evaluate candidate weights."""
from __future__ import annotations
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine.scoring import DEBUT_MATRIX_WEIGHTS, MATRIX_WEIGHTS

SHA256 = '2d67a33460f99a9ea4672b59df10e33bc57debf7e887a5483eb68c9952638cdc'


def offset_error(horse):
    weights = DEBUT_MATRIX_WEIGHTS if horse['debut'] else MATRIX_WEIGHTS
    base = sum(weight * horse['m'][key] for key, weight in weights.items())
    return abs(base + (horse['raw'] - base) - horse['raw'])


def inspect(path):
    sha = hashlib.sha256()
    maximum = count = races = dead_heats = 0
    with open(path, 'rb') as stream:
        for line in stream:
            sha.update(line)
            row = json.loads(line)
            if not '2020-09-01' <= row['date'] <= '2024-07-31':
                raise ValueError('outside authorised dev window')
            races += 1
            dead_heats += sum(h['pos'] == 1 for h in row['horses']) > 1
            for horse in row['horses']:
                maximum = max(maximum, offset_error(horse))
                count += 1
    if sha.hexdigest() != SHA256:
        raise ValueError('input SHA256 mismatch')
    if count == 0 or maximum >= 1e-6:
        raise ValueError('offset sanity failed')
    return {'races': races, 'horses': count, 'dead_heat_winners': dead_heats,
            'max_offset_error': maximum, 'sha256': sha.hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    args = parser.parse_args()
    print(json.dumps(inspect(args.base), ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
