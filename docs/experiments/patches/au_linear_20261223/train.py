#!/usr/bin/env python3
"""Frozen EXP-41 dev-only fitting and walk-forward diagnostics; one BLAS thread."""
import os
for key in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'VECLIB_MAXIMUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[key] = '1'
import hashlib
import json
import sys
from pathlib import Path
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / 'au_tabicl_20261222'
sys.path.insert(0, str(OLD))
from controls import (build_dead_heat_target, center_within_race, fit_conditional_logit,
                      fit_nonneg_cal_weights, standardize_by_train, _engine_direction_map)
from evaluate import _parse_finish_pos, _check_dev_dates
from run_tabicl import check_feature_columns, folds

def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main(base, out):
    base, out = Path(base), Path(out)
    paths = [base / 'full_v3/features.csv.gz', base / 'full_v3/labels.csv.gz', base / 'pred_v3.csv']
    expected = ['d9663d3a2deacc08e99a46de236ab5b8d74c54750b8ee34256ccf1d58968f111', '1bc769324821e1316f1196c600cc93be270221184f33bdbcbdd8bf527cd0d645']
    hashes = [sha(p) for p in paths]
    if hashes[:2] != expected:
        raise ValueError('v3 inputs differ from documented dev-only hashes; refusing to read')
    f = pd.read_csv(paths[0]); l = pd.read_csv(paths[1]); p = pd.read_csv(paths[2])
    _check_dev_dates(f.date, 'features'); _check_dev_dates(p.date, 'predictions')
    cols = [c for c in check_feature_columns(list(f.columns)) if c not in ('distance_m', 'field_size')]
    l['finish_pos'] = _parse_finish_pos(l.finish_pos)
    j = f.merge(l[['race_id','horse_no','finish_pos']], on=['race_id','horse_no'], how='left', validate='one_to_one').merge(p[['race_id','horse_no','date','fold']], on=['race_id','horse_no','date'], how='left', validate='one_to_one').sort_values(['date','race_id','horse_no']).reset_index(drop=True)
    bad = set(j.loc[pd.to_numeric(j.ability, errors='coerce').isna(), 'race_id'])
    j = j[~j.race_id.isin(bad)].reset_index(drop=True)
    rid = j.race_id.to_numpy(); days = j.date.astype(str).to_numpy()
    y, valid = build_dead_heat_target(rid, j.finish_pos.to_numpy(float))
    z = center_within_race(j, cols); lin = np.full(len(j), np.nan); weights=[]
    for fid, (train, test) in enumerate(folds(days, warmup=60, step=14)):
        tr = np.isin(days, train) & valid; te = np.isin(days, test)
        x, sd = standardize_by_train(z, tr)
        w = fit_conditional_logit(x[tr], rid[tr], y[tr], ridge=.002)
        weights.append(w); lin[te] = x[te] @ w
        found = j.loc[te, 'fold'].dropna().unique()
        if len(found) != 1 or int(found[0]) != fid: raise ValueError('fold mismatch')
    weights = np.array(weights); j['lin'] = lin; j['y'] = y; j['valid'] = valid
    ev = j[j['fold'].notna() & np.isfinite(j.lin) & j.valid].copy()
    records=[]
    for fid in sorted(ev.fold.unique())[1:]:
        hist=ev[ev.fold < fid]; test=ev[ev.fold == fid]
        if hist.date.max() >= test.date.min(): raise ValueError('fold leakage')
        wl=fit_nonneg_cal_weights(hist[['lin']].to_numpy(float),hist.race_id.to_numpy(),hist.y.to_numpy(float))[0]
        we=fit_nonneg_cal_weights((hist.ability.to_numpy(float)/10)[:,None],hist.race_id.to_numpy(),hist.y.to_numpy(float))[0]
        for race,g in test.groupby('race_id', sort=True):
            def nll(s):
                s=s-np.max(s); return float(np.log(np.exp(s).sum())-np.dot(g.y.to_numpy(float),s))
            records.append((g.date.iloc[0], nll(g.ability.to_numpy(float)*we/10)-nll(g.lin.to_numpy(float)*wl)))
    r=pd.DataFrame(records, columns=['date','delta']); day=r.groupby('date').delta.agg(['mean','count'])
    if len(r)!=1600 or len(day)!=36: raise ValueError(f'unexpected v3 scored sample {len(r)}/{len(day)}')
    overall=r.delta.mean(); influence=day['count']/day['count'].mean()*(day['mean']-overall)
    sigma=float(day['mean'].std(ddof=1)); weighted_sigma=float(influence.std(ddof=1)); rate=len(r)/len(day)
    sizes={}
    from scipy.stats import norm
    for effect in (.0133,.00665):
        n=int(np.ceil(((norm.ppf(.975)+norm.ppf(.8))*sigma/effect)**2))
        sizes[str(effect)]={'days':n,'races':int(np.ceil(n*rate))}
    hist=ev
    temp_weight=float(fit_nonneg_cal_weights(hist[['lin']].to_numpy(float),hist.race_id.to_numpy(),hist.y.to_numpy(float))[0])
    x, sd=standardize_by_train(z,valid)
    w=fit_conditional_logit(x[valid],rid[valid],y[valid],ridge=.002)
    model={'schema':'au-linear/v1','columns':cols,'mean_centered':np.mean(z[valid],axis=0).tolist(),'sd':sd.tolist(),'weights':w.tolist(),'calibration_inverse_temperature':temp_weight,'ridge':.002,'training_range':['2026-08-05','2026-11-23'],'input_sha256':dict(zip(['features','labels','predictions'],hashes)),'script_sha256':sha(__file__),'dependency_sha256':{p.name:sha(p) for p in [OLD/'controls.py',OLD/'evaluate.py',OLD/'run_tabicl.py']},'training_races':int(pd.Series(rid[valid]).nunique()),'calibration':'all available forward OOF folds; nonnegative likelihood weight','missing_values':'within-race mean imputation'}
    meta=_engine_direction_map(cols)
    table=[{'column':c,'mean_standardized_weight':float(weights[:,i].mean()),'sign_consistent_folds':int(np.sum(np.sign(weights[:,i])==np.sign(weights[:,i].mean()))),'fold_count':len(weights),'fold_weights':weights[:,i].tolist(),**meta[c]} for i,c in enumerate(cols)]
    diag={'schema':'au-linear-diagnostic/v1','weights':table,'scored_races':len(r),'scored_days':len(day),'historical_delta_ll':float(overall),'day_influence_sd':weighted_sigma,'day_mean_sd':sigma,'races_per_day':rate,'power_80pct_two_sided_5pct':sizes,'caveat':'Post-hoc dev diagnostic; coefficients on correlated features cannot directly be compared to engine coefficients or used as scoring evidence.'}
    out.mkdir(parents=True,exist_ok=True)
    (out/'model.json').write_text(json.dumps(model,indent=2,allow_nan=False)+'\n')
    (out/'diagnostic.json').write_text(json.dumps(diag,indent=2,allow_nan=False)+'\n')
    print(json.dumps({k:v for k,v in diag.items() if k!='weights'},indent=2))
if __name__=='__main__':
    if len(sys.argv)!=3: raise SystemExit('usage: train.py DATA_ROOT OUTPUT_DIR')
    main(*sys.argv[1:])
