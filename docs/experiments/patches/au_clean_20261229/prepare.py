"""Align against the frozen roster, compare every raw/relative cell, stage only approved CSV inputs."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd

from rebuild import ARCHIVE, AU, MAX_DEV_END, OUT, PACK, SCRATCH, START, V3
from au_tabicl_features import build_feature_matrix, check_model_feature_columns, RACE_CTX_COLS
import run_tabicl
from withdrawals import REMOVED

KEY = ['race_id','horse_no']
FROZEN = json.loads((AU/'au_daily_auto/resources/au_tabicl_frozen.json').read_text())
OLD = V3/'features.csv.gz'
DEC24 = SCRATCH/'au-mix-rejudge-20261224/full/features.csv.gz'
LABEL = V3/'labels.csv.gz'
V3_HASH = 'd9663d3a2deacc08e99a46de236ab5b8d74c54750b8ee34256ccf1d58968f111'
LABEL_HASH = '1bc769324821e1316f1196c600cc93be270221184f33bdbcbdd8bf527cd0d645'


def digest(path):
    h = hashlib.sha256()
    with open(path,'rb') as f:
        for chunk in iter(lambda: f.read(1024*1024), b''):
            h.update(chunk)
    return h.hexdigest()


def locked_inputs():
    if digest(OLD) != V3_HASH or digest(LABEL) != LABEL_HASH:
        raise ValueError('v3 input checksum mismatch')
    for name, expected in FROZEN['training_sha256'].items():
        if digest(ARCHIVE/'au-tabicl-paper'/name) != expected:
            raise ValueError(f'frozen checksum mismatch: {name}')
    old = pd.read_csv(OLD)
    labels = pd.read_csv(LABEL)
    paper = ARCHIVE/'au-tabicl-paper'
    pd.testing.assert_frame_equal(old,pd.concat([pd.read_csv(p) for p in sorted(paper.glob('features_part_*.csv.gz'))],
                                                ignore_index=True),check_exact=True)
    pd.testing.assert_frame_equal(labels.drop(columns='sp'),pd.read_csv(paper/'train_labels.csv.gz'),check_exact=True)
    if not old[KEY].equals(labels[KEY]) or old.duplicated(KEY).any():
        raise ValueError('baseline label key mismatch')
    return old, labels


def aligned(old, candidate, removed):
    if list(candidate.columns) != FROZEN['input_columns']:
        raise ValueError('raw column drift')
    expected = old[~pd.MultiIndex.from_frame(old[KEY]).isin(removed)]
    if candidate.duplicated(KEY).any() or set(map(tuple,candidate[KEY].values)) != set(map(tuple,expected[KEY].values)):
        raise ValueError('candidate roster mismatch')
    result = candidate.set_index(KEY).loc[pd.MultiIndex.from_frame(expected[KEY])].reset_index()[old.columns]
    if not result[['horse','date']].equals(expected[['horse','date']].reset_index(drop=True)):
        raise ValueError('candidate horse/date mismatch')
    if not result.date.between(START,MAX_DEV_END).all():
        raise ValueError('non-dev input')
    return result


def verify_live_matrix(frame, cols, matrix):
    path = AU/'au_daily_auto/resources/au_tabicl_cloud.py'
    if digest(path) != FROZEN['cloud_sha256']:
        raise ValueError('cloud entry differs from D11 freeze')
    spec = importlib.util.spec_from_file_location('d11_cloud', path)
    cloud = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cloud)
    np.testing.assert_array_equal(cloud.build_feature_matrix(frame, cols), matrix)


def difference(old, new, labels, path):
    """Sparse old/new cell pairs plus one reconciliation record even for unchanged/removed rows."""
    from evaluate import paired_day_bootstrap_ci
    cols = check_model_feature_columns(old.columns)
    names = cols + [c+'_d' for c in cols if c not in RACE_CTX_COLS]
    if len(names) != 66:
        raise ValueError('expected 66 model inputs')
    mats = []
    for frame in (old,new):
        matrix = build_feature_matrix(frame,cols)
        verify_live_matrix(frame,cols,matrix)
        np.testing.assert_array_equal(matrix, run_tabicl.build_feature_matrix(frame,cols))
        mats.append(pd.DataFrame(matrix,index=pd.MultiIndex.from_frame(frame[KEY]),columns=names))
    a,b = mats
    if not b.index.isin(a.index).all():
        raise ValueError('unexpected runner additions')
    missing = ~a.index.isin(b.index)
    values = b.reindex(a.index).to_numpy()
    different = ~(np.equal(a.to_numpy(),values) | (np.isnan(a.to_numpy()) & np.isnan(values)))
    different[missing] = False
    any_change = different.any(axis=1)
    raw_change = different[:,:len(cols)].any(axis=1)
    matched_label = labels.set_index(KEY).loc[a.index,'finish_pos'].notna().to_numpy()
    out = a.index.to_frame(index=False)
    out['horse'] = old.horse.to_numpy()
    out['labelled'] = matched_label
    out['removed'] = missing
    out['changed_cells'] = different.sum(axis=1)
    def value(x):
        return None if np.isnan(x) else float(x)
    cells = a.to_numpy()
    out['old_new'] = [json.dumps({names[j]:[value(cells[i,j]),value(values[i,j])]
                                  for j in np.flatnonzero(row)},separators=(',',':')) for i,row in enumerate(different)]
    # D11 also consumes the stored ability in float64, before conversion to the ML matrix.
    raw_a = old.set_index(KEY)[cols].to_numpy(dtype=float)
    raw_b = new.set_index(KEY)[cols].reindex(a.index).to_numpy(dtype=float)
    raw_different = ~(np.equal(raw_a,raw_b) | (np.isnan(raw_a) & np.isnan(raw_b)))
    raw_different[missing] = False
    out['stored_old_new'] = [json.dumps({cols[j]:[value(raw_a[i,j]),value(raw_b[i,j])]
                                        for j in np.flatnonzero(row)},separators=(',',':'))
                             for i,row in enumerate(raw_different)]
    out.to_csv(path,index=False)
    rate = paired_day_bootstrap_ci(any_change[matched_label],old.date.to_numpy()[matched_label])
    rate['labelled_rows'] = rate.pop('races')
    return dict(total=len(a),removed=int(missing.sum()),raw=int(raw_change.sum()),
                stored_raw_changed=int(raw_different.any(axis=1).sum()),
                relative_or_raw=int(any_change.sum()),labelled_changed=int((any_change & matched_label).sum()),
                labelled_change_rate=rate,
                per_column={col:int(n) for col,n in zip(names,different.sum(axis=0))})


def pack(frame, labels, directory):
    import colab_queue
    directory.mkdir(parents=True, exist_ok=True)
    if list(frame.columns) != FROZEN['input_columns'] or frame.duplicated(KEY).any():
        raise ValueError('wrong feature schema/keys')
    if labels.duplicated(KEY).any():
        raise ValueError('duplicate label key')
    joined = frame.drop(columns='horse').merge(labels[KEY+['finish_pos']],on=KEY,how='left',validate='one_to_one',indicator=True)
    if not joined.pop('_merge').eq('both').all():
        raise ValueError('missing label key')
    # A failed retry must never leave an old job descriptor pointing to new CSVs.
    for marker in ('job.json','manifest.json'):
        (directory/marker).unlink(missing_ok=True)
    inputs = []
    for i, start in enumerate(range(0,len(joined),10000)):
        p = directory/f'rows_{i}.csv'
        joined.iloc[start:start+10000].to_csv(p,index=False)
        if p.stat().st_size > 10_000_000:
            raise ValueError('CSV shard too large')
        inputs.append(p)
    hashes = {p.name:digest(p) for p in inputs}
    runner = Path(run_tabicl.__file__).read_text().split('\nif __name__ == "__main__":')[0]
    runner += '''
if __name__ == "__main__":
    import hashlib, json, platform, torch
    from importlib.metadata import version
    import pandas as pd
    root = Path('/content')
    hashes = INPUT_HASHES
    if version('tabicl') != '2.2.1':
        raise ValueError('wrong TabICL version')
    for name, expected in hashes.items():
        if hashlib.sha256((root/name).read_bytes()).hexdigest() != expected:
            raise ValueError('input checksum mismatch')
    train = pd.concat([pd.read_csv(root/name) for name in hashes],ignore_index=True)
    train = train.sort_values(['date','race_id','horse_no']).reset_index(drop=True)
    columns = check_feature_columns(train.drop(columns='finish_pos').columns)
    run_walk_forward(train, columns, kind='tabicl', out_path=root/'pred.csv')
    (root/'receipt.json').write_text(json.dumps({'inputs':hashes,'tabicl':'2.2.1',
        'runtime':{'python':platform.python_version(),'torch':version('torch'),'numpy':version('numpy'),
                   'pandas':version('pandas'),'sklearn':version('scikit-learn'),
                   'device':torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'cpu'},
        'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'pred_sha256':hashlib.sha256((root/'pred.csv').read_bytes()).hexdigest()}))
'''.replace('INPUT_HASHES',repr(hashes))
    script = directory/'run.py'
    script.write_text(runner)
    job = dict(domain='au',script=str(script),input=[str(p) for p in inputs],output=['/content/pred.csv','/content/receipt.json'],
               gpu='L4',gpu_fallbacks=['T4'],pip=['tabicl==2.2.1'],timeout=7200)
    colab_queue.validate_job(job,'AU dev context '+directory.name,priority=1,est_cu=1,max_attempts=1)
    (directory/'manifest.json').write_text(json.dumps(dict(inputs=hashes,script=digest(script)),indent=2))
    tmp = directory/'job.tmp'
    tmp.write_text(json.dumps(job,indent=2))
    tmp.replace(directory/'job.json')
    return hashes


def split_evidence_controls(official, trial, audit):
    """Separate untraceable legacy summaries from demonstrated changes in dated followups."""
    uncertain = {(r['race_id'],r['horse_no']) for r in audit if r['arm'] == 'trial'
                 and any(k in r['counts'] for k in ('unverifiable_summary','wrong_as_of'))}
    mask = pd.MultiIndex.from_frame(official[KEY]).isin(uncertain)
    if not official[KEY].equals(trial[KEY]):
        raise ValueError('misaligned evidence controls')
    verified, unavailable = trial.copy(), official.copy()
    verified.loc[mask] = official.loc[mask]
    unavailable.loc[mask] = trial.loc[mask]
    return verified, unavailable


def verify_exposure(frames, audit, out):
    observed = pd.read_csv(out/'exposure_local.csv.gz').set_index(KEY,verify_integrity=True)
    observed = observed.reindex(pd.MultiIndex.from_frame(frames['official'][KEY]))
    if observed.evidence.isna().any():
        raise ValueError('missing archived evidence inventory')
    only = observed[(observed.trials > 0) & (observed.trials == observed.observations)].copy()
    for arm in ('v3','official','verified'):
        only[arm] = frames[arm].set_index(KEY).loc[only.index,'f_formline_score']
    only.to_csv(out/'all-trial-cases.csv')
    result = dict(rows=len(observed),evidence=int(observed.evidence.sum()),
                  exposed=int((observed.trials>0).sum()),
                  labelled_exposed=int(((observed.trials>0)&observed.finish_pos.notna()).sum()),
                  fit_exposed=int(((observed.trials>0)&observed.fit).sum()),
                  only_trial=len(only),only_trial_fit=int(only.fit.sum()),
                  only_trial_reproduced=int(only.v3.eq(only.official).sum()),
                  only_trial_changed=int(only.official.ne(only.verified).sum()),
                  only_trial_range=[float(x) for x in (only.verified-only.official).agg(['min','max'])])
    for reason in ('other_pedigree','unresolved_pedigree','unverifiable_summary','outside_window','wrong_as_of'):
        arm = 'identity' if reason.endswith('pedigree') else 'trial'
        matches = [r for r in audit if r['arm']==arm and r['counts'].get(reason)]
        ix = pd.MultiIndex.from_tuples([(r['race_id'],r['horse_no']) for r in matches],names=KEY)
        rows = observed.loc[ix]
        result[reason] = dict(observations=sum(r['counts'][reason] for r in matches),rows=len(rows),
                              labelled=int(rows.finish_pos.count()),fit=int(rows.fit.sum()))
    (out/'case_verification.json').write_text(json.dumps(result,indent=2,allow_nan=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out',type=Path,default=OUT)
    args = ap.parse_args()
    out = args.out
    old, labels = locked_inputs()
    status = pd.read_csv(out/'status_local.csv.gz')
    pit = set(map(tuple,status.loc[status.prior.isin(REMOVED),KEY].values))
    final = set(map(tuple,status.loc[status.settled.isin(REMOVED),KEY].values))
    sources = dict(v3=OLD,dec24=DEC24,**{a:out/(a+'.csv.gz') for a in ('official','trial','identity','clean')})
    sources.update(scratch=out/'scratch.csv.gz',combined=out/'combined.csv.gz')
    summary = {}
    frames = {arm:aligned(old,pd.read_csv(p),pit if arm in ('scratch','combined') else set()) for arm,p in sources.items()}
    with (out/'evidence.jsonl').open() as stream:
        audit = [json.loads(line) for line in stream]
    verified,unavailable = split_evidence_controls(frames['official'],frames['trial'],audit)
    for name,frame in [('verified',verified),('unavailable',unavailable)]:
        frames[name] = frame
        frame.to_csv(out/(name+'.csv.gz'),index=False)
    verify_exposure(frames,audit,out)
    for base,arm in [('v3','dec24'),('dec24','official'),('official','trial'),('official','identity'),
                     ('official','verified'),('official','unavailable'),
                     ('official','scratch'),('official','combined'),('v3','combined')]:
        summary[base+'-'+arm] = difference(frames[base],frames[arm],labels,out/f'diff-{base}-{arm}.csv.gz')
        print(base,arm,'rows with changed model inputs:',summary[base+'-'+arm]['relative_or_raw'],flush=True)
    # A settlement-only upper bound. No feature or model job receives this projected roster.
    post = old[~pd.MultiIndex.from_frame(old[KEY]).isin(final)].copy()
    summary['settled_sensitivity'] = difference(old,post,labels,out/'diff-posthoc-local.csv.gz')
    # Identical full-context matrices, including which runners are labelled, can reuse a four-fold run.
    # Unrounded raw ability is still kept per arm for the independent D11 calibration.
    aliases, signatures = {}, {}
    d11_aliases, d11_signatures = {}, {}
    for arm in ('v3','dec24','official','verified','unavailable','identity','scratch','combined'):
        f = frames[arm].sort_values(['date',*KEY]).reset_index(drop=True)
        ctx = hashlib.sha256(f[KEY+['date']].to_csv(index=False).encode())
        ctx.update(build_feature_matrix(f,check_model_feature_columns(f.columns)).tobytes())
        signature = ctx.hexdigest()
        if signature in signatures:
            aliases[arm] = signatures[signature]
        else:
            signatures[signature] = arm
        ctx.update(f.ability.to_numpy(dtype='float64').tobytes())
        signature = ctx.hexdigest()
        if signature in d11_signatures:
            d11_aliases[arm] = d11_signatures[signature]
        else:
            d11_signatures[signature] = arm
    (out/'prediction_aliases.json').write_text(json.dumps(aliases,indent=2))
    for arm in ('v3_control','official','verified','unavailable','identity','scratch','combined'):
        print('validating local upload bundle:',arm,flush=True)
        pack(frames['v3' if arm=='v3_control' else arm], labels, out/'jobs'/arm)
    same = [k for k,v in summary.items()
            if not (v['removed'] or v['stored_raw_changed'] or v['relative_or_raw'])]
    local_inputs = {**sources,'verified':out/'verified.csv.gz','unavailable':out/'unavailable.csv.gz',
                    'labels':LABEL,'dev_dates':PACK/'dev_dates.json','dev_pack_manifest':PACK/'manifest.json',
                    'evidence':out/'evidence.jsonl','withdrawals':out/'status_local.csv.gz',
                    'frozen_config':AU/'au_daily_auto/resources/au_tabicl_frozen.json'}
    (out/'context_manifest.json').write_text(json.dumps({
        'rows':len(old),'races':old.race_id.nunique(),'days':old.date.nunique(),'labelled':int(labels.finish_pos.count()),
        'same_raw_and_66_matrix':same,'same_prediction_context':aliases,'same_d11_context':d11_aliases,
        'inputs':{k:{'path':str(p),'sha256':digest(p)} for k,p in local_inputs.items()}},indent=2))
    (out/'reconciliation.json').write_text(json.dumps(summary,indent=2))
    print({k:(v['labelled_changed'],v['removed']) for k,v in summary.items()})


if __name__ == '__main__':
    main()
