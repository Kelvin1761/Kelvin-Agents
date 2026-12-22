"""Frozen F2 TabICLv2 cloud prediction; inputs are staged under /content."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


def feats(df, group='F2'):
    """The experiment's ordered raw features and within-race differences."""
    c = [k for k in df.columns if k == 'raw' or k == 'debut' or k.startswith(('m_', 'f_'))]
    if group == 'F2':
        c += [k for k in df.columns if k.startswith('x_')]
    X = df[c].astype(float)
    g = X.groupby(df['race'])
    ctx = [k for k in c if k in ('x_awt', 'x_hv', 'x_dist', 'x_field')]
    rel = [k for k in c if k not in ctx]
    Z = (X[rel] - g[rel].transform('mean')).add_suffix('_d')
    return pd.concat([X, Z], axis=1).to_numpy(np.float32)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as src:
        for block in iter(lambda: src.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def main(root=Path('/content')):
    from tabicl import TabICLClassifier
    train_paths = [root / f'features_{i}.csv' for i in range(3)]
    current_path = root / 'prerace.csv'
    train = pd.concat([pd.read_csv(p) for p in train_paths], ignore_index=True)
    current = pd.read_csv(current_path)
    if list(current.columns) != [c for c in train.columns if c != 'pos']:
        raise ValueError('prerace columns do not match training')
    if not (train['date'].between('2020-09-01', '2024-07-31')).all():
        raise ValueError('training outside dev period')
    model = TabICLClassifier(random_state=0, n_estimators=2)
    model.fit(feats(train), (train.pos <= 3).astype(int).to_numpy())
    prob = model.predict_proba(feats(current))[:, 1]
    if not np.isfinite(prob).all() or (prob < 0).any() or (prob > 1).any():
        raise ValueError('invalid predictions')
    output = current[['race', 'n']].copy()
    output['p'] = prob
    output.to_csv(root / 'pred.csv', index=False)
    meta = {'script_sha256': sha256(__file__), 'training_sha256': [sha256(p) for p in train_paths],
            'input_sha256': sha256(current_path), 'output_sha256': sha256(root / 'pred.csv'),
            'model': {'name': 'TabICLv2', 'random_state': 0, 'n_estimators': 2}}
    model_manifest = {k: meta[k] for k in ('model', 'script_sha256', 'training_sha256')}
    meta['model_sha256'] = hashlib.sha256(json.dumps(model_manifest, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    (root / 'pred_meta.json').write_text(json.dumps(meta, sort_keys=True), encoding='utf-8')


if __name__ == '__main__':
    main()
