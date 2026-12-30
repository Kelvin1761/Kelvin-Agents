"""Offline I476 candidate preparation. No production manifest, promotion or scheduler."""
import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import numpy as np
import pandas as pd

from replay import DEV_END, HERE, I476_AFTER, aligned, fatigue, oriented_live, readonly
import freeze
from tennis_wc.model import ml_alone

AFTER_IMAGE = '09cd97a7cc8fb63e0dac7ad6ad21020441a386240594ee2e33612bb1fc49abe7'


def verified(db, table):
    sys.path.insert(0, str(HERE.parents[3] / 'tennis-wong-choi/scripts'))
    from repair_player_identity import file_hash
    if file_hash(table) != I476_AFTER:
        raise ValueError('expected sealed post-repair I476 table')
    if any(p.exists() and p.stat().st_size for p in (Path(str(db)+'-wal'), Path(str(db)+'-journal'))):
        raise ValueError('expected a closed I476 snapshot')
    if file_hash(db) != AFTER_IMAGE:
        raise ValueError('expected verified I476 after-image')


def fit(raw, rounds=600):
    """Same phase-2 matrices and antisymmetric LightGBM scorer as the original arms."""
    import lightgbm
    if lightgbm.__version__ != '4.6.0':
        raise ValueError('I476 requires LightGBM 4.6.0')
    if (raw.empty or raw.match_id.duplicated().any() or raw.date.max() > DEV_END
            or not raw.y.isin([0, 1]).all()):
        raise ValueError('invalid dev population')
    if not (raw[list(fatigue.COLUMNS)].nunique() > 1).all():
        raise ValueError('quartet has missing or constant inputs')
    prep = freeze.module(HERE.parent / 'tennis_factors_20261228/prep.py', 'fatigue_prep')
    ns = {'__name__': 'fatigue_refreeze'}
    exec(compile(prep.script(dict(phase=2, rounds=rounds, arms=['A','add_fatigue'],
                                  extra_groups=['fatigue'])), 'factor_engine', 'exec'), ns)
    raw = raw.assign(z_rating_model=1., z_pressure_edge=np.nan, z_pressure_big=np.nan)
    s = ns['setup'](ns['prepare'](raw))
    manifest = ml_alone.manifest()
    result = {}
    for arm in ('A', 'add_fatigue'):
        y, matrix, diff, names, _, _ = ns['factor_inputs'](raw, s, arm)
        expected = manifest['columns'] + (list(fatigue.COLUMNS) if arm == 'add_fatigue' else [])
        if names != expected or [c for c, d in zip(names, diff) if not d] != list(ml_alone.CONTEXT):
            raise ValueError('A/fatigue schema mismatch')
        blob, logits = freeze.freeze_payload(ns, raw, y, matrix, diff, names, np.isfinite(y), rounds,
                                             [*s['fill'], 'z_serve_edge'])
        model = json.loads(blob)
        py = np.asarray([ml_alone.features(r, model) for r in raw.to_dict('records')])
        if not np.array_equal(py, matrix, equal_nan=True):
            raise ValueError('live input matrix differs from phase 2')
        if not np.allclose(logits, [ml_alone.score(x, model) for x in py], atol=1e-9, rtol=0.):
            raise ValueError('live tree scorer differs from LightGBM')
        model.update(experiment='EXP-20261230-02', arm=arm)
        result[arm] = json.dumps(model, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
    return result


def build(db, table, out):
    verified(db, table)
    raw = pd.read_csv(table, float_precision='round_trip')
    # All I476 base rows stay. A row without an evidenced forecast has *four NaNs*;
    # it must never masquerade as an observed zero workload.
    with closing(readonly(db)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN')
        features = {int(r['match_id']): oriented_live(conn, r, fixture)
                    for r, _, fixture in aligned(conn, table, since='2026-10-28')}
    ext = pd.DataFrame.from_dict(features, orient='index', columns=fatigue.COLUMNS)
    raw = raw.join(ext, on='match_id', validate='one_to_one')
    models = fit(raw)
    receipt = dict(table_sha256=I476_AFTER, db_sha256=AFTER_IMAGE, dev_end=DEV_END, rows=len(raw),
                   witnessed=len(features), fill=raw[list(fatigue.COLUMNS)].count().to_dict(),
                   models={k: hashlib.sha256(v).hexdigest() for k, v in models.items()})
    if out.exists():
        raise ValueError('candidate directory already exists')
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work = Path(tmp) / 'candidate'
        work.mkdir()
        for name, blob in models.items():
            (work / (name + '.json')).write_bytes(blob)
        (work / 'receipt.json').write_text(json.dumps(receipt, indent=1))
        work.rename(out)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('db', 'table', 'out'):
        p.add_argument(name, type=Path)
    args = p.parse_args()
    os.environ[ml_alone.FATIGUE_SWITCH] = '1'  # this offline process only
    build(args.db, args.table, args.out)
