#!/usr/bin/env python3
"""Diagnostic only: chronological race ranking, no holdout and no promotion."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd

def read_input(path):
    path = Path(path)
    return pd.read_csv(path) if path.name.endswith('.csv.gz') else pd.read_parquet(path)



def prepare(df):
    required = {'date', 'race_key', 'horse_number', 'finish_pos', 'sp', 'engine_score', 'platform', 'dev_end'}
    if not required.issubset(df):
        raise ValueError(f'missing fields: {sorted(required - set(df))}')
    df = df.copy()
    df['date'] = pd.to_datetime(df.date, errors='raise')
    if df.empty or df.platform.nunique() != 1 or df.dev_end.nunique() != 1:
        raise ValueError('Missing or inconsistent platform/dev_end')
    platform = df.platform.iloc[0]
    end = pd.to_datetime(df.dev_end.iloc[0], errors='raise')
    if platform not in ('au', 'hkjc') or pd.isna(end) or df.date.isna().any() or (df.date > end).any():
        raise ValueError('Invalid platform or date beyond declared dev boundary')
    if platform == 'hkjc' and (end != pd.Timestamp('2024-07-31') or (df.date < pd.Timestamp('2020-09-01')).any()):
        raise ValueError('HKJC input outside contract development window')
    if df[['race_key','horse_number','finish_pos','engine_score']].isna().any().any():
        raise ValueError('Missing race, horse, finish, or engine score.')
    if df.duplicated(['race_key','horse_number']).any() or (df.groupby('race_key').date.nunique() != 1).any():
        raise ValueError('Duplicate runner or race key spanning dates.')
    features = sorted(c for c in df if c.startswith('leaf__'))
    if not features:
        raise ValueError('No leaf features.')
    for c in features:
        df[c] = pd.to_numeric(df[c], errors='raise').replace([np.inf,-np.inf], np.nan)
    return df.sort_values(['date','race_key','horse_number'], kind='stable').reset_index(drop=True), features


def folds(df):
    years = df.date.dt.year - ((df.platform.iloc[0] == 'hkjc') & (df.date.dt.month < 9)).astype(int)
    for year in sorted(years.unique())[1:]:
        train = years < year
        test = years == year
        if train.any() and test.any():
            yield int(year), train.to_numpy(), test.to_numpy()


def metrics(df, scores):
    data = df.copy()
    data['prediction'] = np.asarray(scores, dtype=float)
    if not np.isfinite(data.prediction).all():
        raise ValueError('Non-finite prediction')
    values, paired, race_nll = [], [], []
    for _, race in data.groupby('race_key', sort=False):
        if len(race) < 4 or (race.finish_pos == 1).sum() != 1 or (race.finish_pos <= 3).sum() < 3:
            raise ValueError('Incomplete race or dead heat: excluded upstream, never silently scored.')
        ranked = race.sort_values(['prediction','horse_number'], ascending=[False,True], kind='stable')
        # Common ordinal-rank softmax scale, no calibration fitted on the test fold.
        # This is a ranking-derived probability proxy, not a calibrated win probability.
        logits = -np.arange(len(ranked), dtype=float) / len(ranked)
        prob = np.exp(logits - logits.max()); prob /= prob.sum()
        winner = np.flatnonzero(ranked.finish_pos.to_numpy() == 1)[0]
        nll = float(-np.log(prob[winner]))
        values.append((float(winner == 0), float((ranked.finish_pos.iloc[:2] <= 3).all()), nll))
        item = {'race_key': str(ranked.race_key.iloc[0]), 'date': str(ranked.date.iloc[0].date()),
                'good': values[-1][1], 'nll': nll, 'sp_nll': None}
        sp = pd.to_numeric(ranked.sp, errors='coerce').to_numpy(dtype=float)
        if np.isfinite(sp).all() and (sp > 1).all():
            m = 1 / sp; m /= m.sum()
            item['sp_nll'] = float(-np.log(m[winner]))
            paired.append((nll, item['sp_nll']))
        race_nll.append(item)
    a = np.asarray(values); b = np.asarray(paired)
    return {'race_nll': race_nll, 'races': len(a), 'top1': float(a[:,0].mean()), 'good_positional': float(a[:,1].mean()),
            'mean_race_nll': float(a[:,2].mean()), 'market_paired_races': len(b),
            'market_paired_model_nll': float(b[:,0].mean()) if len(b) else None,
            'market_paired_sp_nll': float(b[:,1].mean()) if len(b) else None,
            'nll_minus_sp': float((b[:,0]-b[:,1]).mean()) if len(b) else None}


def good_day_bootstrap(baseline, challenger, repetitions=1000, seed=7):
    """Paired race differences, resampling entire dates and weighting races equally."""
    base = {r['race_key']: r for r in baseline['race_nll']}
    cand = {r['race_key']: r for r in challenger['race_nll']}
    if not base or base.keys() != cand.keys():
        raise ValueError('Bootstrap requires identical paired races')
    days = {}
    for key, b in base.items():
        c = cand[key]
        if b['date'] != c['date']:
            raise ValueError('Mismatched paired race dates')
        days.setdefault(b['date'], []).append(c['good'] - b['good'])
    sums = np.array([sum(v) for v in days.values()], dtype=float)
    counts = np.array([len(v) for v in days.values()], dtype=float)
    rng = np.random.default_rng(seed)
    sample = rng.integers(0, len(days), size=(repetitions, len(days)))
    delta = sums[sample].sum(axis=1) / counts[sample].sum(axis=1)
    return {'difference': float(sums.sum() / counts.sum()),
            'ci95': [float(x) for x in np.quantile(delta, [.025, .975])],
            'days': len(days), 'replicates': repetitions, 'seed': seed}


def fit_predict(kind, xtrain, y, groups, xtest, gpu):
    if kind in ('xgboost', 'xgboost_ndcg'):
        from xgboost import XGBRanker
        def fit(device):
            params = {'objective': 'rank:ndcg', 'lambdarank_pair_method': 'topk'} if kind == 'xgboost_ndcg' else {'objective': 'rank:pairwise'}
            model = XGBRanker(**params, tree_method='hist', device=device,
                              n_estimators=150, max_depth=4, learning_rate=.05, random_state=7, n_jobs=4)
            model.fit(xtrain, y, group=groups, verbose=False)
            return model.predict(xtest)
    elif kind == 'lightgbm':
        from lightgbm import LGBMRanker
        def fit(device):
            model = LGBMRanker(objective='lambdarank', n_estimators=150, max_depth=4,
                               learning_rate=.05, random_state=7, n_jobs=4, verbosity=-1)
            model.fit(xtrain, y, group=groups)
            return model.predict(xtest)
        return fit('cpu'), 'cpu', None
    elif kind == 'catboost':
        from catboost import CatBoostRanker
        def fit(device):
            model = CatBoostRanker(loss_function='YetiRank', task_type='GPU' if device == 'cuda' else 'CPU',
                                   iterations=150, depth=4, learning_rate=.05, random_seed=7, verbose=False,
                                   thread_count=4, allow_writing_files=False)
            group_id = np.repeat(np.arange(len(groups)), groups)
            model.fit(xtrain.fillna(-999), y, group_id=group_id)
            return model.predict(xtest.fillna(-999))
    else:
        raise ValueError(f'Unknown model: {kind}')
    if gpu:
        try:
            return fit('cuda'), 'gpu', None
        except Exception as exc:
            warning = f'{type(exc).__name__}: {exc}'
            return fit('cpu'), 'cpu_fallback', warning
    return fit('cpu'), 'cpu', None


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--input', default=None)
    p.add_argument('--output', default='/content/results.json')
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--gpu', dest='gpu', action='store_true')
    mode.add_argument('--cpu', dest='gpu', action='store_false')
    p.set_defaults(gpu=True)
    a = p.parse_known_args()[0]
    if a.input is None:
        candidates = [p for p in Path('/content').glob('*_dev.*') if p.name.endswith(('.parquet', '.csv.gz'))]
        if len(candidates) != 1:
            raise SystemExit('Expected exactly one /content/*_dev.parquet or *_dev.csv.gz; use --input')
        a.input = candidates[0]
    df, features = prepare(read_input(a.input))
    output = {'diagnostic_only': True, 'features': features, 'cutoff': str(df.dev_end.iloc[0]),
              'nll_method': 'softmax(-ordinal_rank/field_size), common fixed ranking proxy; not calibrated', 'folds': []}
    try:
        import lightgbm  # noqa: F401
        lightgbm_available = True
    except (ImportError, OSError) as exc:
        lightgbm_available = False
        output['lightgbm_skipped'] = f'{type(exc).__name__}: {exc}'
    for year, tr, te in folds(df):
        train, test = df.loc[tr], df.loc[te]
        group = train.groupby('race_key', sort=False).size().to_numpy()
        baseline = metrics(test, test.engine_score)
        record = {'year': year, 'train_rows': len(train), 'test_rows': len(test), 'engine': baseline, 'models': {}}
        for target in ('win','place'):
            y = (train.finish_pos == 1 if target == 'win' else train.finish_pos <= 3).astype(int)
            for model in ('xgboost','catboost'):
                pred, device, warning = fit_predict(model, train[features], y, group, test[features], a.gpu)
                record['models'][f'{model}_{target}'] = {'device': device, 'gpu_error': warning, **metrics(test, pred)}
        relevance = train.finish_pos.map({1: 3, 2: 2, 3: 1}).fillna(0).astype(int)
        for model in ['xgboost_ndcg'] + (['lightgbm'] if lightgbm_available else []):
            pred, device, warning = fit_predict(model, train[features], relevance, group, test[features], a.gpu)
            result = metrics(test, pred)
            record['models'][model] = {'device': device, 'gpu_error': warning, **result}
        for result in record['models'].values():
            result['good_minus_engine_day_bootstrap'] = good_day_bootstrap(baseline, result)
        output['folds'].append(record)
    if not output['folds']:
        raise SystemExit('No chronological folds: need at least two calendar years.')
    Path(a.output).write_text(json.dumps(output, indent=2, allow_nan=False), encoding='utf-8')
    print(f"wrote {a.output}; folds={len(output['folds'])}")

if __name__ == '__main__':
    main()
