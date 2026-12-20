"""Reproduce EXP-173 locally, using only paired development-day totals."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'hkjc_paired_dividends'))
import condition_blocks as blocks

PLAYED = 'e5ea0dbeb7459530ec68663aa0dc44acf7fef95108cd4c2f412efb1261c8a269'
CALENDAR = '1519ae705025c1e6d5f07250d332e90962a3543f57cf041105a4c1a446616e24'


def paired_days(report):
    played, calendar = report['played'], report['matrix']
    for data, pin, expected in ((played, PLAYED, [93]*3+[56]*3),
                                (calendar, CALENDAR, [209]*6)):
        if len(data) != 352 or blocks.validate(data, pin)['totals'] != expected:
            raise ValueError('unexpected data')
    return np.concatenate([np.asarray(played, dtype=float), np.asarray(calendar, dtype=float)],
                          axis=1).reshape((352,12,3))


def compare(raw):
    """Stake, candidate return, comparator return for each basket and each day."""
    days, width, _ = raw.shape
    result = np.stack([raw[:,:,0], raw[:,:,1]-raw[:,:,2]], axis=2)
    totals = result.sum(axis=0)
    if np.any(totals[:,0] <= 0) or width != 12 or days % 8:
        raise ValueError('invalid comparison dimensions')
    return result, (totals[:,1]/totals[:,0]).tolist()


def intervals(result, draws=blocks.DRAWS):
    # Each family of six retains its own simultaneous intervals. Do not use
    # retained capital on skipped days as an estimate of return on stakes.
    if type(draws) is not int or draws <= 0 or draws % 512:
        raise ValueError('expected positive multiple of 512')
    days, width, _ = result.shape
    rng = np.random.default_rng(blocks.SEED+1)
    levels = [.025/6,.025,.5,.975,1-.025/6]
    ci = {}
    for size in (1,8):
        groups = np.stack([np.roll(result,-i,axis=0) for i in range(size)]).sum(0)
        estimates = []
        for _ in range(draws//512):
            starts = rng.integers(days, size=(512,days//size))
            freq = np.bincount((starts + np.arange(512)[:,None]*days).ravel(),
                               minlength=512*days).reshape(512,days)
            sample = (freq @ groups.reshape(days,-1)).reshape(512,width,2)
            if np.any(sample[:,:,0] <= 0):
                raise ValueError('no opportunities in resample')
            estimates.append(sample[:,:,1]/sample[:,:,0])
        ci[str(size)] = np.quantile(np.concatenate(estimates),levels,axis=0).T.tolist()
    return ci


def summarize(report):
    raw = paired_days(report)
    result, point = compare(raw)
    active = raw[:,:6,0] == 1
    paid = raw[:,:6,1]
    return dict(point=point, profitable=(active & (paid>1)).sum(0).tolist(),
                total_loss=(active & (paid==0)).sum(0).tolist(),
                intervals=intervals(result), draws=blocks.DRAWS,
                seed=blocks.SEED+1, unit='meeting_day', eligible_for_promotion=False)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('report', type=Path, help='JSON from confidence_days.py, default paired sample')
    args = p.parse_args()
    print(json.dumps(summarize(json.loads(args.report.read_bytes())),allow_nan=False))
