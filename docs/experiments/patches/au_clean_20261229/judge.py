"""Local paired D11 impact and prior-fold recalibration. Never publishes a verdict or writes frozen weights."""
from __future__ import annotations

import argparse
import json
import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from prepare import DEC24, FROZEN, KEY, OLD, OUT, V3, aligned, digest, locked_inputs
from withdrawals import REMOVED, START, MAX_DEV_END
from au_tabicl_features import fit_weights_arrays, logit_array, race_nll_from_arrays
from run_tabicl import folds
import evaluate
import au_bsp
import au_logloss_ruler as ruler
from au_eval import FIELD_BUCKETS

QUEUE = Path.home()/'WongChoiData/WongChoiControl/colab_queue'


def forecast_source(arm, out, aliases):
    if arm in ('v3','dec24'):
        return arm
    directory = out/'predictions'/arm
    present = [(directory/name).is_file() for name in ('pred.csv','receipt.json')]
    if any(present) and not all(present):
        raise ValueError(f'incomplete forecast/receipt for {arm}')
    return arm if all(present) else aliases.get(arm,arm)


def paired_panel(features, labels, forecasts, days):
    if features.duplicated(KEY).any() or labels.duplicated(KEY).any() or forecasts.duplicated(KEY).any():
        raise ValueError('duplicate key')
    fold_by_day = {d:k for k,(_,test) in enumerate(folds(days)) for d in test}
    expected = features[features.date.isin(fold_by_day)].copy()
    expected['fold'] = expected.date.map(fold_by_day)
    keys = KEY + ['date','fold']
    if set(map(tuple,expected[keys].values)) != set(map(tuple,forecasts[keys].values)):
        raise ValueError('incomplete or misdated OOF forecast')
    panel = expected.merge(forecasts[keys+['p_win','p_top3']],on=keys,validate='one_to_one')
    panel = panel.merge(labels,on=KEY,how='left',indicator=True,validate='one_to_one')
    if not panel.pop('_merge').eq('both').all() or not panel.date.between(START,MAX_DEV_END).all():
        raise ValueError('unmatched labels or non-dev date')
    for col in ('p_win','p_top3'):
        if not panel[col].between(0,1).all():
            raise ValueError('invalid probability')
    pos = panel.finish_pos.dropna()
    if (pos <= 0).any() or (pos != np.floor(pos)).any():
        raise ValueError('invalid finish')
    panel['z'] = panel.ability/10
    panel['lt'] = logit_array(panel.p_win)
    return panel


def forecast_frame(arm, out, old, labels, status):
    removed = set(map(tuple,status.loc[status.prior.isin(REMOVED),KEY].values))
    file = {'v3':OLD,'v3_control':OLD,'dec24':DEC24}.get(arm,out/f'{arm}.csv.gz')
    feat = aligned(old,pd.read_csv(file),removed if arm in ('scratch','combined') else set())
    aliases_path = out/'prediction_aliases.json'
    resolved = forecast_source(arm,out,json.loads(aliases_path.read_text()) if aliases_path.is_file() else {})
    alias = None if resolved==arm else resolved
    if alias:
        source_path = {'v3':OLD,'dec24':DEC24}.get(alias,out/f'{alias}.csv.gz')
        from au_tabicl_features import build_feature_matrix, check_model_feature_columns
        source = aligned(old,pd.read_csv(source_path),removed if alias in ('scratch','combined') else set())
        pd.testing.assert_frame_equal(feat[KEY+['date']],source[KEY+['date']])
        cols = check_model_feature_columns(feat.columns)
        np.testing.assert_array_equal(build_feature_matrix(source,cols),build_feature_matrix(feat,cols))
        arm = alias
    if arm == 'v3':
        pred = V3.parent/'pred_v3.csv'
        expected = FROZEN['fit_source_sha256']
    elif arm == 'dec24':
        meta = json.loads((QUEUE/'done/au-mix-rejudge-20261224.json').read_text())
        if any(digest(Path(x['path'])) != x['sha256'] for x in meta['hashes']):
            raise ValueError('12-24 source disagrees with job manifest')
        staged = pd.concat([pd.read_csv(p) for p in meta['args']['input']],ignore_index=True)
        expected_rows = (source if alias else feat).drop(columns='horse').merge(labels[KEY+['finish_pos']],on=KEY,validate='one_to_one')
        pd.testing.assert_frame_equal(expected_rows,staged[expected_rows.columns],rtol=1e-13,atol=1e-13)
        pred = Path(meta['outputs'][0]['path'])
        expected = meta['outputs'][0]['sha256']
    else:
        pack = out/'jobs'/arm
        receipt = json.loads((out/'predictions'/arm/'receipt.json').read_text())
        manifest = json.loads((pack/'manifest.json').read_text())
        if (not receipt.get('runtime') or receipt['inputs'] != manifest['inputs'] or digest(pack/'run.py') != manifest['script']
                or receipt['script_sha256'] != manifest['script'] or receipt['tabicl'] != '2.2.1'):
            raise ValueError('forecast input provenance mismatch')
        parts = []
        for name,sha in manifest['inputs'].items():
            if digest(pack/name) != sha:
                raise ValueError('input shard checksum mismatch')
            parts.append(pd.read_csv(pack/name))
        staged = pd.concat(parts,ignore_index=True)
        rows = (source if alias else feat).drop(columns='horse').merge(labels[KEY+['finish_pos']],on=KEY,validate='one_to_one')
        pd.testing.assert_frame_equal(rows,staged[rows.columns],rtol=1e-13,atol=1e-13)
        pred = out/'predictions'/arm/'pred.csv'
        expected = receipt['pred_sha256']
    if digest(pred) != expected:
        raise ValueError('forecast checksum mismatch')
    panel = paired_panel(feat,labels,pd.read_csv(pred),old.date.unique())
    panel.attrs['runtime'] = None if arm in ('v3','dec24') else receipt['runtime']
    return panel


def weights(panel):
    x = np.asfortranarray(panel[['z','lt']].to_numpy())
    keys,codes = np.unique(panel.race_id,return_inverse=True)
    win = panel.finish_pos.eq(1).to_numpy()
    return dict(engine_weight=float(fit_weights_arrays(x[:,:1],codes,win,len(keys))[0]),
                blend_weights=fit_weights_arrays(x,codes,win,len(keys)).tolist())


def score(panel, mode):
    if mode == 'fixed':
        w = FROZEN['blend_weights']
        return panel.assign(score=panel.z*w[0]+panel['lt']*w[1]), None
    refits, parts = {}, []
    for k in sorted(panel.fold.unique())[1:]:
        train, test = panel[panel.fold < k],panel[panel.fold == k]
        if train.date.max() >= test.date.min():
            raise ValueError('calibration time overlap')
        refits[int(k)] = weights(train)
        a,b = refits[int(k)]['blend_weights']
        parts.append(test.assign(score=test.z*a+test['lt']*b))
    return pd.concat(parts),dict(prior_fold=refits,all_dev_for_future_only=weights(panel))


def race_results(data):
    records = {}
    data = data.sort_values(['race_id','score','horse_no'],ascending=[True,False,True])
    ids,codes = np.unique(data.race_id,return_inverse=True)
    losses = race_nll_from_arrays(data.score.to_numpy(),codes,data.finish_pos.eq(1).to_numpy(),len(ids))
    for (rid,g),ll in zip(data.groupby('race_id',sort=True),losses):
        pos = {int(n):int(p) for n,p in zip(g.horse_no,g.finish_pos) if pd.notna(p)}
        picks = g.horse_no.tolist()
        m = evaluate.race_metrics(picks,[n for n,p in pos.items() if p<=3],actual_pos=pos,field_size=len(g))
        c,n = evaluate.top3_pairwise_counts([(s,int(p)) for s,p in zip(g.score,g.finish_pos) if pd.notna(p)],top_k=None)
        records[rid] = dict(date=g.date.iloc[0],size=len(g),nll=ll,auc=c/n if n else np.nan,champion=float(m['champion']),
                            gold=float(m['gold']),good=float(m['good_positional']),top2=float(m['top2_any_hit']),
                            first=picks[0],four=tuple(sorted(picks[:4])))
    return pd.DataFrame.from_dict(records,orient='index')


def dev_bsp():
    # Sources explicitly marked holdout stay closed. Filter by filename before opening any price file.
    directory = au_bsp.CSV_GLOB_ROOT/'betfair_bsp'
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        for p in directory.glob('dwbfpricesaus*.csv'):
            d = datetime.strptime(p.stem[-8:],'%d%m%Y').date().isoformat()
            if START <= d <= MAX_DEV_END:
                (Path(tmp)/p.name).symlink_to(p)
        return au_bsp.load_csv([Path(tmp)])


def bsp_values(panel, bsp):
    return [(bsp.get((d,au_bsp.dump_venue(rid.split('|')[1]),int(rid.rsplit('|',1)[1]),au_bsp.norm(h))) or {}).get('win')
            for d,rid,h in zip(panel.date,panel.race_id,panel.horse)]


def compare(left,right,*,market=True):
    l,r = race_results(left),race_results(right)
    if not l.index.equals(r.index) or not l.date.equals(r.date):
        raise ValueError('unequal evaluation races')
    result = {}
    for key in ('nll','auc','champion','gold','good','top2','first','four'):
        if key in ('first','four'):
            delta = (r[key] != l[key]).astype(float)
        else:
            delta = l[key]-r[key] if key == 'nll' else r[key]-l[key]
        boot = dict(n_boot=ruler.BOOTSTRAP,seed=7) if key == 'auc' else {}
        result[key] = evaluate.paired_day_bootstrap_ci(delta,l.date,**boot)
    result['field_buckets'] = {}
    for lo,hi,label in FIELD_BUCKETS:
        mask = l['size'].between(lo,hi)
        result['field_buckets'][label] = {k:evaluate.paired_day_bootstrap_ci((r[k]-l[k])[mask],l.date[mask])
                                         for k in ('gold','good')}
    if market:
        # Market ruler requires a fully observed, identical field on both sides.
        panel = left[['race_id','horse_no','date','finish_pos','sp','score','horse']].merge(
            right[KEY+['score']],on=KEY,how='outer',indicator=True,suffixes=('_old','_new'),validate='one_to_one')
        incomplete = panel.loc[panel._merge.ne('both'),'race_id'].unique()
        panel = panel[~panel.race_id.isin(incomplete)].rename(columns={'score_old':'ability','score_new':'score_mix'})
        result['market_roster_mismatches'] = len(incomplete)
        result['sp'] = evaluate._compute_m3_market_check(panel)
        base, cand = [], []
        for rid,g in panel.groupby('race_id'):
            if not g.finish_pos.notna().all():
                continue
            d,meet,rn = rid.split('|')
            g = g.sort_values('horse_no')
            for races,col in ((base,'ability'),(cand,'score_mix')):
                rows = [{'n':int(n),'pos':int(pos),'ability':float(raw)}
                        for n,pos,raw in zip(g.horse_no,g.finish_pos,g[col])]
                races.append(dict(date=d,meeting=meet,race=int(rn),rows=rows))
        result['ranking_v2_complete_fields'] = ruler.evaluate(ruler.eligible(base),ruler.eligible(cand))
        bsp = dev_bsp()
        panel = panel.copy()
        panel['sp'] = bsp_values(panel,bsp)
        result['bsp'] = evaluate._compute_m3_market_check(panel)
    return result


def eligible(panel, removed):
    field = panel[~pd.MultiIndex.from_frame(panel[KEY]).isin(removed)]
    winners = field.loc[field.finish_pos.eq(1),'race_id']
    missing = field.loc[~np.isfinite(field.ability),'race_id']
    return field[field.race_id.isin(winners) & ~field.race_id.isin(missing)]


def fixed_probability_component(panel, features):
    rows = panel.drop(columns=['ability','z']).merge(features[KEY+['ability']],on=KEY,how='left',
                                                     validate='one_to_one',indicator=True)
    if not rows.pop('_merge').eq('both').all() or not np.isfinite(rows.ability).all():
        raise ValueError('unmatched or unavailable engine score')
    return score(rows.assign(z=rows.ability/10),'fixed')[0]


def engine_components():
    old,labels = locked_inputs()
    status = pd.read_csv(OUT/'status_local.csv.gz')
    prior = set(map(tuple,status.loc[status.prior.isin(REMOVED),KEY].values))
    final = set(map(tuple,status.loc[status.settled.isin(REMOVED),KEY].values))
    forecast = eligible(forecast_frame('dec24',OUT,old,labels,status),final)
    bsp = dev_bsp()
    base = fixed_probability_component(forecast,old)
    for arm in ('official','verified','unavailable','identity','scratch','combined'):
        features = aligned(old,pd.read_csv(OUT/(arm+'.csv.gz')),prior if arm in ('scratch','combined') else set())
        candidate = fixed_probability_component(forecast,features)
        result = compare(base,candidate,market=False)
        prices = base[['race_id','horse_no','horse','date','finish_pos','sp','score']].rename(columns={'score':'ability'})
        prices = prices.merge(candidate[KEY+['score']].rename(columns={'score':'score_mix'}),on=KEY,validate='one_to_one')
        result['sp'] = evaluate._compute_m3_market_check(prices)
        prices['sp'] = bsp_values(prices,bsp)
        result['bsp'] = evaluate._compute_m3_market_check(prices)
        result['fixed_forecast_source'] = 'dec24'
        before = 'v3' if arm == 'official' else 'official'
        dest = OUT/f'component-{before}-{arm}.json'
        tmp = dest.with_suffix('.tmp')
        tmp.write_text(json.dumps(result,indent=2,allow_nan=False))
        tmp.replace(dest)
        print(dest.name,result['nll'],flush=True)
        if arm == 'official':
            base = candidate


def missing_contexts(arms, out):
    aliases = json.loads((out/'prediction_aliases.json').read_text())
    missing = []
    for arm in sorted({forecast_source(a,out,aliases) for a in arms} - {'v3', 'dec24'}):
        directory = out/'predictions'/arm
        present = [(directory/name).is_file() for name in ('pred.csv','receipt.json')]
        if any(present) and not all(present):
            raise ValueError(f'incomplete forecast/receipt for {arm}')
        if not any(present):
            missing.append(arm)
    return missing


def main(argv=None):
    import sys
    argv = sys.argv[1:] if argv is None else argv
    if argv == ['--engine-component']:
        return engine_components()
    if argv in (['--suite'], ['--status']):
        # All declared single-factor contrasts, then full context, then recalibration.
        pairs = [('v3','dec24','historical'),('v3','dec24','paired'),('dec24','official','paired'),
                 ('official','verified','paired'),('official','unavailable','paired'),
                 ('official','identity','paired'),('official','scratch','paired'),
                 ('official','official','change'),('v3','combined','paired'),('v3','combined','change'),
                 ('v3_control','official','paired'),('official','combined','paired'),
                 ('v3','v3','change'),('v3','v3_control','paired'),('v3_control','combined','paired')]
        contrasts = [(b,a,s,'fixed') for b,a,s in pairs]
        contrasts.extend([('v3','dec24','paired','refit'),
                          ('dec24','dec24','paired','calibration'), ('v3','combined','paired','refit'),
                          ('combined','combined','paired','calibration'),
                          ('v3_control','combined','paired','refit')])
        status = {}
        equal = json.loads((OUT/'context_manifest.json').read_text())['same_d11_context']
        for base,arm,settlement,stage in contrasts:
            key = '-'.join((base,arm,settlement,stage))
            missing = missing_contexts((base,arm),OUT)
            if missing:
                status[key] = {'missing_predictions':missing}
                if (stage == 'fixed' and settlement == 'paired' and
                        forecast_source(base,OUT,equal) == forecast_source(arm,OUT,equal)):
                    status[key]['fixed_score_delta_from_identical_inputs'] = 0
            elif argv == ['--status']:
                report = OUT/('judge-'+key+'.json')
                cb,ca = (v if (OUT/'predictions'/v/'receipt.json').is_file() else equal.get(v,v) for v in (base,arm))
                source = OUT/('judge-'+'-'.join((cb,ca,settlement,stage))+'.json')
                if report.is_file():
                    status[key] = {'report':report.name}
                elif source.is_file():
                    status[key] = {'report':source.name,'identical_d11_inputs':[cb,ca]}
                else:
                    status[key] = {'ready_to_evaluate':True}
            else:
                main(['--baseline',base,'--candidate',arm,'--stage',stage,'--settlement',settlement])
                status[key] = {'report':'judge-'+key+'.json'}
        (OUT/'suite_status.json').write_text(json.dumps(status,indent=2))
        if argv == ['--suite'] and any('missing_predictions' in item for item in status.values()):
            raise SystemExit('部分折外預測未齊，已完成嘅比較見 suite_status.json')
        return
    ap = argparse.ArgumentParser(description=__doc__)
    for option in ('baseline','candidate'):
        ap.add_argument('--'+option,choices=('v3','v3_control','dec24','official','verified','unavailable','identity','scratch','combined'),required=True)
    ap.add_argument('--stage',choices=('fixed','refit','calibration'),required=True)
    ap.add_argument('--settlement',choices=('historical','paired','change'),required=True,
                    help='historical: old denominator both; paired: final scratches excluded both; change: only candidate corrects it')
    args = ap.parse_args(argv)
    old,labels = locked_inputs()
    status = pd.read_csv(OUT/'status_local.csv.gz')
    removed = set(map(tuple,status.loc[status.settled.isin(REMOVED),KEY].values))
    left = forecast_frame(args.baseline,OUT,old,labels,status)
    right = forecast_frame(args.candidate,OUT,old,labels,status)
    runtimes = [p.attrs['runtime'] for p in (left,right)]
    if all(runtimes) and runtimes[0] != runtimes[1]:
        raise ValueError('paired model runs used different runtimes')
    left = eligible(left,removed if args.settlement=='paired' else set())
    right = eligible(right,removed if args.settlement!='historical' else set())
    if set(left.race_id) != set(right.race_id):
        raise ValueError('different eligible race cohort')
    if args.stage == 'calibration' and (args.baseline != args.candidate or args.settlement == 'change'):
        ap.error('calibration contrast requires one context and one settlement policy')
    left,lfit = score(left,'fixed' if args.stage=='calibration' else args.stage)
    right,rfit = score(right,args.stage)
    if args.stage == 'calibration':
        left = left[left.fold.isin(right.fold.unique())]
    result = compare(left,right)
    gap = (result['sp'].get('paired_gap_change') or {}).get('dll_per_race')
    checks = dict(primary=result['nll']['ci_low']>0,top2=result['top2']['ci_high']>=0,
                  auc=result['auc']['ci_low']>ruler.AUC_GUARD,gold=result['gold']['mean']*100>ruler.GUARDRAIL_PP,
                  good=result['good']['mean']*100>ruler.GUARDRAIL_PP,market=gap is not None and gap<=0)
    if args.settlement == 'change':
        interpretation = '結算分母敏感度；退出狀態喺賽後確認，唔代表賽前預測改善'
    elif args.stage == 'fixed':
        interpretation = '凍結係數嘅歷史資料影響；原係數用過同一段 dev'
    else:
        interpretation = '值得再驗' if all(checks.values()) else '未有足夠證據建議換版'
    result.update(args=vars(args),runtimes=runtimes,baseline_fit=lfit,candidate_fit=rfit,checks=checks,interpretation=interpretation)
    out = OUT/f'judge-{args.baseline}-{args.candidate}-{args.settlement}-{args.stage}.json'
    tmp = out.with_suffix('.tmp')
    tmp.write_text(json.dumps(result,indent=2,allow_nan=False))
    tmp.replace(out)
    print(out, result['nll'],checks)
    print('判決：'+interpretation)


if __name__ == '__main__':
    main()
