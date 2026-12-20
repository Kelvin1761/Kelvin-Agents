"""Local cross-check with Cholesky factors and independent NumPy draws."""
from statistics import NormalDist
import json
import math

import numpy as np
import gaussian_group_experiment as study


def reference(batches=128, seed=study.SEED+1):
    rng = np.random.default_rng(seed)
    size = study.GROUPS*study.WIDTH
    k = study.WIDTH
    levels = np.asarray(study.LEVELS)
    target = np.asarray([NormalDist().inv_cdf(1 - x) for x in levels])
    output = {}
    for rho in study.CORRELATIONS:
        corr = rho*np.ones((k,k)) + (1.-rho)*np.eye(k)
        root = np.linalg.cholesky(corr)
        delta = math.sqrt(float(corr.sum())*study.GROUPS)
        rows = []
        for _ in range(batches):
            x = rng.standard_normal((study.REPLICATES,study.GROUPS,k)) @ root.T
            batches_stats = []
            for y in (x.reshape(-1,size),x.sum(2)):
                # A signed sum exceeds the observed sum iff the sub-sum of
                # observations with negative signs is non-positive.
                mask = rng.integers(2,size=(len(y[0]),study.DRAWS),dtype=np.int8)
                hits = ((y @ mask.astype(float)) <= 5e-12).sum(axis=1)
                batches_stats.append(((hits[:,None]+1) <= levels*(study.DRAWS+1)).mean(0))
            batches_stats.append((x.sum(axis=(1,2))[:,None] >= target*delta).mean(0))
            rows.append(batches_stats)
        output[str(rho)] = dict(rate=np.mean(rows,0).tolist(),
                                se=(np.std(rows,0,ddof=1)/math.sqrt(batches)).tolist())
    return output


if __name__ == '__main__':
    print(json.dumps(reference(),allow_nan=False))
