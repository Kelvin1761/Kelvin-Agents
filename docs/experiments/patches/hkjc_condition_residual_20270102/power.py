"""EXP-20270102-07 design calculation, using only a sealed fold's pre-race covariates."""
import csv
from collections import Counter
from datetime import date
import json
from pathlib import Path
from statistics import NormalDist
import sys

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/scripts'))
import colab_queue as queue

FOLD = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-views-20261229-pack/2023')
HISTORICAL_SE = 0.000447
IDEAL_GAIN = 0.001


def coverage(rows):
    counts, eligible = Counter(), Counter()
    seen = set()
    for row in rows:
        day = date.fromisoformat(row['date'])
        if not queue.HKJC_DEV_START <= day <= queue.domain_dev_end('hkjc'):
            raise ValueError('outside HKJC dev')
        runner = (day, int(row['race']), int(row['n']))
        if runner in seen:
            raise ValueError('duplicate race-day runner')
        seen.add(runner)
        n_past = int(row['x_n_past'])
        if not 0 <= n_past <= 10:
            raise ValueError('invalid truncated history count')
        season = day.year - (day.month < 9)
        if season >= 2021:
            counts[season] += 1
            eligible[season] += n_past >= 3
    if set(counts) != {2021, 2022, 2023}:
        raise ValueError('need all three scoring seasons')
    return counts, eligible


def holm_power_bound(c):
    """Bound for discovering one beneficial arm with five true nulls, conditional on the design scale."""
    n = NormalDist()
    z = n.inv_cdf(1 - .05 / (2 * 6))
    first_step = n.cdf(IDEAL_GAIN * c / HISTORICAL_SE - z)
    return min(1.0, first_step + 5 * .05 / 6)


def main():
    shards = sorted(FOLD.glob('dev_*.csv'))
    queue.validate_hkjc_views_pack(FOLD / 'run.py', shards)

    def rows():
        for path in shards:
            with path.open(encoding='utf-8', newline='') as stream:
                yield from csv.DictReader(stream)

    counts, eligible = coverage(rows())
    c = sum(eligible.values()) / sum(counts.values())
    print(json.dumps(dict(runners=counts, at_least_three=eligible, coverage=c,
                          condition_pass_upper=holm_power_bound(c),
                          full_coverage_pass_upper=holm_power_bound(1)), sort_keys=True))


if __name__ == '__main__':
    main()
