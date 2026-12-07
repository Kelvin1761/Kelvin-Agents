#!/usr/bin/env python3
"""HKJC dev-only expanding-season conditional-logit experiment."""
import json
from pathlib import Path
import sys
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit, logsumexp
from asof_rates import add_asof_rates

ROOT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch')
OUT = Path(__file__).with_name('hkjc_r3_results.json')
sys.path.insert(0, str(Path(__file__).resolve().parents[5] / '.agents/skills/shared_racing'))
from eval_metrics import race_metrics


def read_input(path, raw=False):
    # Inputs are pre-existing dev extracts. Enforce the cutoff before use.
    d = pd.read_csv(path)
    if (d.date >= '2024-08-01').any() or (d.date < '2019-08-01').any():
        raise ValueError('outside authorised development date range')
    return d


def make_features(d):
    d['distance'] = pd.to_numeric(d.raw__distance.str.extract(r'(\d+)', expand=False), errors='coerce')
    d['style'] = np.nan  # no running-style field in the specified extract
    groups = {'jockey_rate':['raw__jockey'], 'trainer_rate':['raw__trainer'], 'sire_rate':['raw__sire'],
              'draw_rate':['raw__draw'], 'draw_distance':['raw__draw','distance'],
              'jockey_distance':['raw__jockey','distance'], 'draw_style':['raw__draw','style'],
              'sire_surface':['raw__sire','raw__surface']}
    d = add_asof_rates(d, groups)
    leaf = [c for c in d if c.startswith('leaf__')]
    raw = ['raw__draw','raw__weight','distance','jockey_rate','trainer_rate','sire_rate','draw_rate']
    x = d[leaf+raw+list(groups.keys())[4:]].apply(pd.to_numeric, errors='coerce')
    # Race-context main effects can interact with horse variables; standalone race constants
    # cancel in conditional logit. Dummies retain missingness without using test levels.
    return d, x, leaf, raw


def transform(train, test):
    means = train.mean().fillna(0)
    missing_train = train.isna().astype(float).add_suffix('__missing')
    missing_test = test.isna().astype(float).add_suffix('__missing')
    a = pd.concat([train.fillna(means), missing_train], axis=1)
    b = pd.concat([test.fillna(means), missing_test], axis=1)
    mu = a.mean(); sd = a.std().replace(0, 1).fillna(1)
    return ((a-mu)/sd).to_numpy(), ((b-mu)/sd).to_numpy()


def train_cl(x, frame, l2=1.0, positive=False):
    starts = np.r_[0, np.flatnonzero(frame.race_key.to_numpy()[1:] != frame.race_key.to_numpy()[:-1])+1]
    winner = np.flatnonzero(frame.finish_pos.to_numpy() == 1)
    def objective(beta):
        s=x@beta; maximum=np.maximum.reduceat(s, starts); e=np.exp(s-np.repeat(maximum, np.diff(np.r_[starts,len(s)])))
        sums=np.add.reduceat(e, starts); p=e/np.repeat(sums,np.diff(np.r_[starts,len(s)]))
        loss=np.sum(maximum+np.log(sums))-s[winner].sum()+l2*(beta@beta)/2
        grad=x.T@p-x[winner].sum(axis=0)+l2*beta
        return loss/len(starts),grad/len(starts)
    result=minimize(objective,np.zeros(x.shape[1]),jac=True,method='L-BFGS-B',bounds=[(0,None)] if positive else None,options={'maxiter':300,'ftol':1e-9})
    if not result.success: raise RuntimeError(str(result.message))
    return result.x


def ptop3(score):
    p=np.exp(score-logsumexp(score)); n=len(p); out=p.copy()
    for i in range(n):
        for j in range(n):
            if i==j: continue
            q=p[i]*p[j]/(1-p[i]); out[j]+=q
            mask=np.ones(n,dtype=bool); mask[[i,j]]=False
            out[mask]+=q*p[mask]/(1-p[i]-p[j])
    return np.clip(out,1e-12,1-1e-12)


def main():
    left=read_input(ROOT/'t4-gbm/hkjc_dev.csv.gz')
    right=read_input(ROOT/'racing-full/racing-stage1-hkjc-raw.csv.gz',True)
    keys=['race_key','horse_number']; rawcols=[c for c in right if c.startswith('raw__')]
    d=left.merge(right[keys+rawcols],on=keys,how='left',validate='one_to_one',indicator=True)
    join={'matched':int((d._merge=='both').sum()),'rows':len(d),'rate':float((d._merge=='both').mean())}
    d['finish_pos']=pd.to_numeric(d.finish_pos,errors='coerce')
    # Require unique complete finishing positions and finite E score for all runners.
    def valid(g):
        pos=g.finish_pos
        return len(g)>=4 and pos.notna().all() and np.array_equal(np.sort(pos.to_numpy()),np.arange(1,len(g)+1)) and np.isfinite(g.engine_score).all()
    ok=d.groupby('race_key',sort=False).apply(valid,include_groups=False)
    invalid = d[d.race_key.isin(ok.index[~ok])]
    tied = invalid.groupby('race_key').finish_pos.apply(lambda s: s.dropna().duplicated().any())
    dropped={'races':int((~ok).sum()), 'rows':len(invalid),
             'tied_races':int(tied.sum()), 'other_incomplete_or_invalid_races':int((~tied).sum())}
    availability = {c: int(d[c].notna().sum()) for c in rawcols}

    d=d[d.race_key.isin(ok.index[ok])].sort_values(['date','race_key','horse_number']).reset_index(drop=True)
    d,x,leaf,raw=make_features(d)
    d['season']=pd.to_datetime(d.date).dt.year-(pd.to_datetime(d.date).dt.month<8).astype(int)
    interactions=['draw_distance','jockey_distance','draw_style','sire_surface']
    arms={'E':None,'CL-leaf':leaf,'CL-leaf+raw':leaf+raw,'CL-all':leaf+raw+interactions}
    for interaction in interactions: arms['drop-'+interaction]=leaf+raw+[c for c in interactions if c!=interaction]
    records=[]; folds={}
    for season in range(2020,2024):
        tr=d.season<season; te=d.season==season
        folds[str(season)]={'train_races':int(d.loc[tr,'race_key'].nunique()),'test_races':int(d.loc[te,'race_key'].nunique())}
        if not tr.any() or not te.any(): continue
        train=d.loc[tr].reset_index(drop=True); test=d.loc[te].reset_index(drop=True)
        print('season',season,folds[str(season)],flush=True)
        scores={}
        # E temperature is trained on prior seasons with positive inverse temperature.
        a=train.engine_score.to_numpy()[:,None]; b=test.engine_score.to_numpy()[:,None]
        scores['E']=(b@train_cl(a,train,l2=0,positive=True)).ravel()
        for name,columns in arms.items():
            if columns is None: continue
            a,b=transform(x.loc[tr,columns],x.loc[te,columns]); scores[name]=b@train_cl(a,train)
            print(name,flush=True)
        for name,s in scores.items():
            test2=test.copy(); test2['score']=s
            for _,g in test2.groupby('race_key',sort=False):
                sc=g.score.to_numpy(); pos=g.finish_pos.to_numpy(); prob=ptop3(sc); y=(pos<=3).astype(int)
                losses=-(y*np.log(prob)+(1-y)*np.log1p(-prob))
                order=np.argsort(-sc,kind='stable'); picks=g.horse_number.to_numpy()[order]; actual=g.horse_number.to_numpy()[pos<=3]
                m=race_metrics(picks,actual); p=np.exp(sc-logsumexp(sc)); first=np.flatnonzero(pos==1)[0]; second=np.flatnonzero(pos==2)[0]
                records.append({'date':g.date.iloc[0], 'race':g.race_key.iloc[0], 'season':season,'arm':name,'loss_sum':float(losses.sum()),'n':len(g),'gold':int(m['top3_capture_at4_count']==3),'good':int(np.sum(pos[order[:2]]<=3)==2),'pl_top2':float(p[first]*p[second]/(1-p[first]))})
    data=pd.DataFrame(records); result={'input':join,'dropped':dropped,'folds':folds,'sp_nonnull':int(d.sp.notna().sum()),'raw_nonnull_before_exclusions':availability,'style_available':False,'l2':1.0,'bootstrap_seed':20261208,'bootstrap_replicates':1000,'metrics':{}}
    rng=np.random.default_rng(20261208)
    dates=sorted(data.date.unique()); samples=rng.integers(0,len(dates),size=(1000,len(dates))); base=data[data.arm=='E'].set_index('race')
    for name in arms:
        q=data[data.arm==name].set_index('race'); paired=q.join(base,rsuffix='_E')
        day=paired.groupby('date')[['loss_sum','loss_sum_E','n','gold','gold_E','good','good_E','pl_top2','pl_top2_E']].sum().reindex(dates)
        # race-weight all metrics except horse-weighted loss.
        counts=paired.groupby('date').size().reindex(dates).to_numpy(); arr=day.to_numpy(); boots=arr[samples].sum(axis=1); ns=counts[samples].sum(axis=1)
        stats={'top3_logloss':float(q.loss_sum.sum()/q.n.sum()),'gold':float(q.gold.mean()),'good':float(q.good.mean()),'pl_top2':float(q.pl_top2.mean()),'races':len(q),'horses':int(q.n.sum())}
        for metric,boot in [('top3_logloss',(boots[:,0]-boots[:,1])/boots[:,2]),('gold',(boots[:,3]-boots[:,4])/ns),('good',(boots[:,5]-boots[:,6])/ns),('pl_top2',(boots[:,7]-boots[:,8])/ns)]:
            stats[metric+'_delta_E']=float({'top3_logloss':(paired.loss_sum-paired.loss_sum_E).sum()/paired.n.sum(),'gold':(paired.gold-paired.gold_E).mean(),'good':(paired.good-paired.good_E).mean(),'pl_top2':(paired.pl_top2-paired.pl_top2_E).mean()}[metric]); stats[metric+'_delta_E_ci95']=[float(v) for v in np.quantile(boot,[.025,.975])]
        result['metrics'][name]=stats
    result['season_metrics'] = {}
    for (season, name), q in data.groupby(['season','arm']):
        result['season_metrics'].setdefault(str(season), {})[name] = {
            'races':len(q), 'horses':int(q.n.sum()), 'top3_logloss':float(q.loss_sum.sum()/q.n.sum()),
            'gold':float(q.gold.mean()), 'good':float(q.good.mean()), 'pl_top2':float(q.pl_top2.mean())}
    OUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__': main()
