"""Standalone after pack.py embeds the registered model helpers and job specification."""
import argparse
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

STATS = ('PTS', 'REB', 'AST', 'FG3M')
CAPS = (90, 40, 32, 18)
NBA_KEYS = ['game_id', 'player_id']
TENNIS_GAP = pd.Timedelta(days=14)


def cuts(frame, stat):
    average = (frame['z_minutes_m5'] * frame['z_rate_e5_' + stat.lower()]).to_numpy()
    if not np.isfinite(average).all() or (average < 0).any():
        raise ValueError('invalid recent average')
    return np.clip(np.floor(average[:, None] * [.7, 1., 1.3] + .5),
                   1, CAPS[STATS.index(stat)]).astype(int)


def probabilities(X, y, test, classes, fake):
    observed = np.unique(y)
    if len(observed) < 2:
        raise ValueError('context has fewer than two classes')
    if fake:
        from sklearn.ensemble import HistGradientBoostingClassifier
        model = HistGradientBoostingClassifier(max_iter=4, min_samples_leaf=2, random_state=0)
    else:
        from tabicl import TabICLClassifier
        model = TabICLClassifier(device='cuda', n_estimators=2, random_state=0)
    model.fit(X, y)
    blocks = []
    for i in range(0, len(test), 512):
        partial = model.predict_proba(test[i:i + 512])
        out = np.zeros((len(partial), classes))
        out[:, model.classes_.astype(int)] = partial
        if not np.isfinite(out).all() or out.min() < 0 or out.max() > 1 or not np.allclose(out.sum(1), 1, atol=1e-5):
            raise ValueError('invalid model probabilities')
        blocks.append(out)
    return np.concatenate(blocks)


def warm_dates(dates, first):
    dates = pd.DatetimeIndex(sorted(set(dates)))
    eligible = dates[dates <= pd.Timestamp(first) - TENNIS_GAP]
    if len(eligible) < 6:
        raise ValueError('insufficient warm-up history')
    return eligible[int(len(eligible) * .8):]


def tennis(job, raw, save, done):
    # setup, alone_inputs, mirror, booster, odd, pick_rounds from the A study.
    # Keep the original ordering for A. Its fit includes both orientations.
    helpers = job['helpers']
    settings = helpers['setup'](helpers['prepare'](raw))
    y, X, diff, _ = helpers['alone_inputs'](raw, settings)
    dates = pd.to_datetime(raw.date)
    folds = {dates[te].min().date().isoformat(): (tr, te) for tr, te in settings['folds']}
    first = min(folds)
    warm = warm_dates(dates, first)
    for part in job['folds']:
        if part in done:
            continue
        cal = part == 'warm'
        date = warm.min() if cal else pd.Timestamp(part)
        if cal:
            tr = np.isfinite(y) & (dates <= date - TENNIS_GAP).to_numpy()
            te = np.isfinite(y) & dates.isin(warm).to_numpy()
        else:
            tr, te = folds[part]
        if not tr.any() or not te.any() or dates[tr].max() > dates[te].min() - TENNIS_GAP:
            raise ValueError('empty or overlapping tennis fold')
        print(part, 'last training day', dates[tr].max().date(), 'test rows', int(te.sum()), flush=True)
        ids = raw.loc[tr].sort_values(['date', 'match_id']).index[-4096:]
        mirror = helpers['mirror']
        both = np.vstack([X[ids], mirror(X[ids], diff)])
        query = np.vstack([X[te], mirror(X[te], diff)])
        q = probabilities(both, np.r_[y[ids], 1-y[ids]].astype(int), query, 2, job['fake'])[:, 1]
        forward, reverse = np.split(q, 2)
        result = raw.loc[te, ['match_id', 'date', 'y']].copy()
        result['p'] = (forward + 1 - reverse) / 2
        result['a'] = np.nan
        if cal:
            rounds, _ = helpers['pick_rounds'](y, X, diff, settings['day'], settings['day'][te].min())
            model = helpers['booster'](y, X, diff, tr, rounds)
            result['a'] = 1 / (1 + np.exp(-helpers['odd'](model, X[te], diff)))
        save(part, result)


def survival(pmf, lines):
    """An integer cutoff has one probability even when rounding ties two cutoffs."""
    tails = np.cumsum(pmf[:, ::-1], axis=1)[:, -2::-1].clip(0, 1)
    # Assign impossible intermediate-bin mass to the upper bin. For k=1,
    # P(count >= cutoff) is then the first tail in the tied group.
    for k in (1, 2):
        tied = lines[:, k] == lines[:, k-1]
        tails[tied, k] = tails[tied, k-1]
    return tails


def nba(job, frame, save, done):
    year = job['season']
    train = frame.date < f'{year-1}-09-01'
    test = ~train
    if frame.date.max() >= f'{year}-09-01' or not test.any() or not train.any():
        raise ValueError('invalid season partition')
    # Recent complete previous season, stable sample independent of target.
    history = frame[train].sort_values(['date', *NBA_KEYS])
    pool = history[history.date >= f'{year-2}-09-01']
    positions = np.random.default_rng(20261229).choice(len(pool), min(8192, len(pool)), replace=False)
    idx = pool.index.take(np.sort(positions))
    if not len(idx):
        raise ValueError('empty NBA context')
    X = frame.filter(regex='^z_').to_numpy('float32')
    if not np.isfinite(X).all():
        raise ValueError('missing NBA features')
    targets = frame.y.str.split('|', expand=True).astype(int)
    for j, stat in enumerate(STATS, 1):
        if stat in done:
            continue
        print(year, stat, 'context', len(idx), 'through', frame.date.iloc[idx].max(), flush=True)
        y = targets[j].to_numpy()
        lines = cuts(frame, stat)
        bins = (y[:, None] >= lines).sum(axis=1)
        pmf = probabilities(X[idx], bins[idx], X[test], 4, job['fake'])
        tails = survival(pmf, lines[test])
        result = frame.loc[test, ['date', *NBA_KEYS]].assign(stat=stat, y=y[test])
        for k in range(3):
            result[f'l{k}'] = lines[test, k]
            result[f'p{k}'] = tails[:, k]
        save(stat, result)


def run_reference(job, root, save, done):
    # Embedded, SHA-checked -47 trainer. Its fit, calibration, fold order and
    # distribution stay intact. Only select the season and consume its PMF.
    def emit(g, pmf, features, stat):
        if stat in done:
            return
        lines = cuts(features, stat)
        result = g[['date', *NBA_KEYS, 'stat', 'y']].copy()
        result['old_p'] = g.p1_avg
        result['old_line'] = g.l1
        tail = 1 - np.cumsum(pmf, axis=1)
        for k in range(3):
            result[f'l{k}'] = lines[:, k]
            result[f'p{k}'] = tail[np.arange(len(g)), lines[:, k]-1].clip(0, 1)
        save(stat, result)
    env = dict(emit=emit, SEASON=job['season'], REFERENCE_ROOT=str(root), REFERENCE_FILES=[str(root/n) for n in job['inputs']], FINISHED=done, FIXTURE=job['fake'])
    exec(compile(job['trainer'], 'registered_nba_train', 'exec'), env)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def execute(job, root, out, script):
    for name, expected in job['inputs'].items():
        if digest(root / name) != expected:
            raise ValueError('input signature mismatch: ' + name)
    if not job['fake']:
        import torch
        if not torch.cuda.is_available():
            raise ValueError('CUDA required')
    name = job['name']
    out.mkdir(parents=True, exist_ok=True)
    pred, summary = out / (name + '.csv.gz'), out / (name + '.json')
    state = dict(script=digest(script), fixture=job['fake'], folds=[], complete=False)
    parts = []
    pending = summary.with_suffix('.pending')
    if pending.exists() and pred.exists():
        candidate = json.loads(pending.read_text())
        if candidate['sha256'] == digest(pred):
            os.replace(pending, summary)
    if summary.exists():
        old = json.loads(summary.read_text())
        if old['script'] != state['script'] or old['fixture'] != job['fake'] or old['sha256'] != digest(pred):
            raise ValueError('checkpoint provenance mismatch')
        state = old
        parts.append(pd.read_csv(pred, float_precision='round_trip'))
    done = set(state['folds'])
    def save(fold, rows):
        if fold in done or rows.empty or fold not in job['folds']:
            raise ValueError('unexpected fold ' + fold)
        print(name, fold, len(rows), 'rows', flush=True)
        parts.append(rows.assign(fold=fold))
        tmp = pred.with_suffix('.tmp')
        pd.concat(parts, ignore_index=True).to_csv(tmp, index=False, compression='gzip', float_format='%.17g')
        done.add(fold)
        state.update(folds=sorted(done), sha256=digest(tmp), complete=done == set(job['folds']))
        info = summary.with_suffix('.tmp')
        info.write_text(json.dumps(state))
        os.replace(info, pending)
        os.replace(tmp, pred)
        os.replace(pending, summary)

    if done == set(job['folds']):
        return
    print(name, 'starting', len(done), '/', len(job['folds']), flush=True)
    if job['kind'] == 'ref':
        run_reference(job, root, save, done)
    else:
        frame = pd.concat([pd.read_csv(root / n) for n in job['inputs']], ignore_index=True)
        if job['kind'] == 'tennis':
            tennis(job, frame, save, done)
        else:
            nba(job, frame, save, done)
    if done != set(job['folds']):
        raise ValueError('incomplete job')


def main(job):
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', type=Path, default=Path('/content'))
    ap.add_argument('--out', type=Path, default=Path('/content'))
    args, _ = ap.parse_known_args()
    import signal
    signal.alarm(job['timeout'])
    execute(job, args.root, args.out, Path(__file__))
