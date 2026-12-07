#!/usr/bin/env python3
"""DEV ONLY: expanding month walk-forward diagnostics. No engine changes or betting advice."""
import argparse
import json
import subprocess
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

# Explicit allowlist: C/MS/final encode price; market, outcomes and identifiers excluded.
FEATURES = ['line', 'p_s', 'p_s2', 'p_l10_base_rate', 'hit_l5', 'cov', 'minutes_ratio',
            'minutes_ratio_m2', 'minutes_ratio_m3', 'pool_persist', 'first_game_out_pool',
            'returning_pool', 'l10_mean', 'l10_minutes_mean', 'home', 'availability_out',
            'availability_dtd', 'season_rate', 'rest_days', 'opponent_defense']
MARKETS = ('pts', 'reb', 'ast', 'fg3m')
DEFAULT_CUTOFF = '2026-11-28'


def logit(p):
    p = np.clip(np.asarray(p, dtype=float), .0001, .9999)
    return np.log(p / (1 - p))


def loss(y, p):
    p = np.clip(np.asarray(p, dtype=float), .0001, .9999)
    return -(np.asarray(y) * np.log(p) + (1-np.asarray(y))*np.log1p(-p))


def folds(df):
    months = pd.to_datetime(df.date).dt.to_period('M').astype(str)
    for month in sorted(months.unique())[1:]:
        train, test = np.flatnonzero(months < month), np.flatnonzero(months == month)
        if len(train) and len(test):
            assert df.iloc[train].date.max() < df.iloc[test].date.min()
            yield month, train, test


def bootstrap(y, pred, market, days, draws=1000, seed=20261208):
    delta = loss(y, pred) - loss(y, market)
    days = np.asarray(days); unique = np.unique(days)
    if len(unique) < 2: return [None, None]
    grouped = [delta[days == day] for day in unique]
    rng = np.random.default_rng(seed)
    sums = np.array([g.sum() for g in grouped]); counts = np.array([len(g) for g in grouped])
    idx = rng.integers(0, len(unique), size=(draws, len(unique)))
    samples = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    return np.quantile(samples, [.025, .975]).tolist()


def metrics(frame, pred):
    p = np.asarray(pred, float); mask = np.isfinite(p) & frame.label.notna().to_numpy()
    f = frame.loc[mask]; p = p[mask]; y = f.label.to_numpy(int)
    if not len(y): return {'n': 0}
    cal = []
    for lo in np.arange(0, 1, .1):
        ix = (p >= lo) & (p < lo+.1 if lo < .9 else p <= 1)
        if ix.any(): cal.append({'lo': round(float(lo),1), 'n': int(ix.sum()), 'pred': float(p[ix].mean()), 'actual': float(y[ix].mean())})
    out = {'n':len(y), 'log_loss':float(loss(y,p).mean()), 'brier':float(np.mean((p-y)**2)),
           'auc':float(roc_auc_score(y,p)) if len(np.unique(y)) == 2 else None, 'calibration':cal}
    paired = f.market_fair.notna().to_numpy(); m = f.market_fair.to_numpy(float)[paired]
    if paired.any():
        yy = y[paired]; pp = p[paired]
        out['paired_market'] = {'n':int(paired.sum()), 'delta_log_loss':float(np.mean(loss(yy,pp)-loss(yy,m))),
                                'ci95_by_day':bootstrap(yy,pp,m,f.date.to_numpy()[paired])}
        out['disagreement'] = {}
        for threshold in (.05,.10,.20):
            sel = np.abs(pp-m) > threshold
            out['disagreement'][str(threshold)] = {'n':int(sel.sum()), 'delta_log_loss':float(np.mean(loss(yy[sel],pp[sel])-loss(yy[sel],m[sel]))) if sel.any() else None,
              'ci95_by_day':bootstrap(yy[sel],pp[sel],m[sel],f.date.to_numpy()[paired][sel]) if sel.any() else [None,None]}
    return out


def matrix(train, test):
    cols = FEATURES + ['family_pts','family_reb','family_ast','family_fg3m']
    def prep(f):
        z = f.reindex(columns=FEATURES).apply(pd.to_numeric, errors='coerce')
        for m in MARKETS: z['family_'+m] = (f.market == m).astype(float)
        return z.reindex(columns=cols).replace([np.inf,-np.inf], np.nan)
    a, b = prep(train), prep(test)
    # Preserve all-missing columns on old as well as new sklearn versions.
    keep = a.notna().any(axis=0)
    imputer = SimpleImputer(strategy='median')
    return imputer.fit_transform(a.loc[:,keep]), imputer.transform(b.loc[:,keep])


def run(df, gpu=True):
    df = df.sort_values('date').reset_index(drop=True).copy()
    for c in ['p_final','market_fair','label'] + FEATURES:
        df[c] = pd.to_numeric(df[c], errors='coerce') if c in df else np.nan
    preds = {a:np.full(len(df), np.nan) for a in ('p_final','market','platt','isotonic','market_mix','xgb','catboost','xgb_family')}
    errors = []; fold_info = []
    for month, tr, te in folds(df):
        train, test = df.iloc[tr], df.iloc[te]; fold_info.append({'month':month,'train_n':len(tr),'test_n':len(te),'train_end':train.date.max()})
        preds['p_final'][te] = test.p_final; preds['market'][te] = test.market_fair
        y = train.label
        valid = train.p_final.between(0,1) & y.isin([0,1]); vt = test.p_final.between(0,1)
        if valid.sum() >= 20 and y[valid].nunique() == 2:
            ptrain, yt = train.loc[valid,'p_final'].to_numpy(), y[valid].to_numpy(int)
            lr = LogisticRegression(max_iter=1000).fit(logit(ptrain).reshape(-1,1), yt)
            preds['platt'][te[vt]] = lr.predict_proba(logit(test.loc[vt,'p_final']).reshape(-1,1))[:,1]
            iso = IsotonicRegression(out_of_bounds='clip').fit(ptrain,yt)
            preds['isotonic'][te[vt]] = iso.predict(test.loc[vt,'p_final'])
        vm = valid & train.market_fair.between(0,1); vmt = vt & test.market_fair.between(0,1)
        if vm.sum() >= 20 and y[vm].nunique() == 2:
            lr = LogisticRegression(max_iter=1000).fit(np.column_stack([logit(train.loc[vm,'market_fair']),logit(train.loc[vm,'p_final'])]), y[vm].astype(int))
            preds['market_mix'][te[vmt]] = lr.predict_proba(np.column_stack([logit(test.loc[vmt,'market_fair']), logit(test.loc[vmt,'p_final'])]))[:,1]
        valid_y = y.isin([0,1]);
        if valid_y.sum() < 20 or y[valid_y].nunique() < 2: continue
        x, xt = matrix(train.loc[valid_y],test); yy = y[valid_y].astype(int)
        try:
            from xgboost import XGBClassifier
            model = XGBClassifier(n_estimators=150, max_depth=3, learning_rate=.04, subsample=.8, colsample_bytree=.8, tree_method='hist', device='cuda' if gpu else 'cpu', n_jobs=2, random_state=7)
            model.fit(x,yy); preds['xgb'][te] = model.predict_proba(xt)[:,1]
            for family in MARKETS:
                trf = valid_y & (train.market == family); tef = test.market == family
                if trf.sum() < 50 or y[trf].nunique() < 2 or not tef.any(): continue
                a,b = matrix(train.loc[trf],test.loc[tef]); model.fit(a,y[trf].astype(int)); preds['xgb_family'][te[tef]] = model.predict_proba(b)[:,1]
        except Exception as exc: errors.append({'month':month,'arm':'xgb','error':str(exc)[:300]})
        try:
            from catboost import CatBoostClassifier
            model = CatBoostClassifier(iterations=150, depth=4, learning_rate=.04, verbose=False, task_type='GPU' if gpu else 'CPU', random_seed=7, thread_count=2)
            model.fit(x,yy); preds['catboost'][te] = model.predict_proba(xt)[:,1]
        except Exception as exc: errors.append({'month':month,'arm':'catboost','error':str(exc)[:300]})
    if not fold_info: raise ValueError('Need observations in at least two distinct calendar months')
    scored = np.zeros(len(df), dtype=bool)
    for _, _, te in folds(df): scored[te] = True
    return {'folds':fold_info, 'arms':{name:metrics(df.loc[scored],p[scored]) for name,p in preds.items()}, 'errors':errors,
            'warning':'Diagnostics only; p_final already embeds market; matched market subset and sample sizes differ across arms.'}


def main():
    p=argparse.ArgumentParser(); p.add_argument('--input',default='/content/t4-nba-dev.csv'); p.add_argument('--output',default='/content/t4-nba-results.json'); p.add_argument('--dev-end',default=DEFAULT_CUTOFF); p.add_argument('--cpu',action='store_true'); args=p.parse_known_args()[0]
    df=pd.read_csv(args.input, dtype={'date':str}); dates=pd.to_datetime(df.date, format='%Y-%m-%d', errors='raise')
    if len(df)==0: raise ValueError('Empty dev dataset')
    old = df.date.isin(['2026-10-29','2026-11-01','2026-11-02','2026-11-03']) | df.date.between('2026-11-12','2026-11-24')
    if old.any(): raise ValueError('Prior experiment holdout dates present')
    if dates.isna().any() or dates.max() > pd.Timestamp(args.dev_end): raise ValueError('Input contains missing or post-dev date')
    if not df.label.isin([0,1]).all(): raise ValueError('Labels must be binary')
    if not args.cpu:
        try:
            subprocess.run(['nvidia-smi', '-L'], check=True, capture_output=True, timeout=10)
            import xgboost
            if int(xgboost.__version__.split('.')[0]) < 2: raise RuntimeError('XGBoost >= 2 required for device=cuda')
            if not xgboost.build_info().get('USE_CUDA'): raise RuntimeError('XGBoost lacks CUDA support')
            import catboost  # Both requested GPU arms must be installed.
        except Exception as exc:
            raise RuntimeError('GPU preflight failed; refusing silent CPU fallback') from exc
    result=run(df,gpu=not args.cpu)
    Path(args.output).write_text(json.dumps(result, indent=2, allow_nan=False)); print(json.dumps(result, indent=2, allow_nan=False))
    if not args.cpu and result['errors']:
        raise RuntimeError('GPU arm failed; inspect errors above')

if __name__=='__main__': main()
