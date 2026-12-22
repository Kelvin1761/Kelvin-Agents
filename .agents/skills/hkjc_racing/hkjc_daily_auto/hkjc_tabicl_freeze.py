"""Freeze EXP-20261222-36 parameters from the dev walk-forward test predictions."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize

HERE = Path(__file__).resolve().parent


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def nll(df, cols, w):
    # Identical calculation and BFGS starting values to the experiment's evaluate.py.
    scores = df[cols].to_numpy() @ np.atleast_1d(w)
    races, ix = np.unique(df.race.to_numpy(), return_inverse=True)
    mx = np.full(len(races), -1e9)
    np.maximum.at(mx, ix, scores)
    e = np.exp(scores - mx[ix])
    den = np.bincount(ix, e)
    win = df.pos.to_numpy() == 1
    k = np.bincount(ix, win)
    v = np.bincount(ix, win * -(np.log(e + 1e-300) - np.log(den[ix])))
    return pd.Series(np.where(k > 0, v / np.maximum(k, 1), np.nan), index=races)


def fit(df, cols):
    result = minimize(lambda w: nll(df, cols, w).mean(), np.ones(len(cols)) * .5, method='BFGS')
    if not result.success or not np.isfinite(result.x).all():
        raise ValueError(f'fit failed: {result.message}')
    return result.x.tolist()


def freeze(pred, train, cloud):
    df = pd.read_csv(pred)
    df = df[(df['group'] == 'F2') & (df['part'] == 'test')].copy()
    if set(df.season.astype(str)) != {'2021', '2022', '2023'} or df.empty:
        raise ValueError('expected all three F2 test seasons')
    if df[['race', 'n']].duplicated().any() or df.groupby('race').date.nunique().max() != 1:
        raise ValueError('ambiguous race identities')
    if not np.isfinite(df[['pos', 'raw', 'p']].to_numpy(dtype=float)).all() or not df.p.between(0, 1).all():
        raise ValueError('invalid prediction inputs')
    if not (df.groupby('race').pos.apply(lambda x: (x == 1).any())).all():
        raise ValueError('race without winner')
    df['z'] = df.raw / 10
    p = np.clip(df.p, 1e-4, 1 - 1e-4)
    df['lt'] = np.log(p / (1 - p))
    headers = []
    for path in train:
        with open(path, newline='', encoding='utf-8-sig') as f:
            headers.append(next(csv.reader(f)))
    if len(train) != 3 or any(x != headers[0] for x in headers) or headers[0].count('pos') != 1:
        raise ValueError('inconsistent training headers')
    return {'experiment': 'EXP-20261222-36', 'version': 1,
            'engine_weight': fit(df, ['z'])[0], 'blend_weights': fit(df, ['z', 'lt']),
            'fit_source_sha256': sha256(pred), 'fit_selection': {'group': 'F2', 'part': 'test', 'seasons': ['2021', '2022', '2023']},
            'input_columns': [c for c in headers[0] if c != 'pos'], 'training_columns': headers[0],
            'model': {'name': 'TabICLv2', 'random_state': 0, 'n_estimators': 2},
            'training_sha256': {p.name: sha256(p) for p in train}, 'cloud_sha256': sha256(cloud)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pred', type=Path, required=True)
    p.add_argument('--train-dir', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    result = freeze(a.pred, [a.train_dir / f'features_{i}.csv' for i in range(3)], HERE / 'hkjc_tabicl_cloud.py')
    with a.output.open('x', encoding='utf-8') as f:
        json.dump(result, f, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
        f.write('\n')


if __name__ == '__main__':
    main()
