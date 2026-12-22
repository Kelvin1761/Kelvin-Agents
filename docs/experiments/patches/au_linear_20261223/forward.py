#!/usr/bin/env python3
"""EXP-41 offline forward evaluation of pre-start seals and matched result JSON.

Results are separate files named like seals, schema au-linear-result/v1:
{race_id, horses: {number: {horse_name, placing}}}. Null placing denotes an
unranked starter; scratched or mismatched rosters are rejected, not inferred.
No results for dates before 2026-12-23 are opened. No partial scores are emitted.
"""
import argparse
import datetime as dt
import json
import math
from pathlib import Path
import numpy as np

TARGET_DAYS = 100
TARGET_RACES = 4445
START = '2026-12-23'

def timestamp(value):
    t = dt.datetime.fromisoformat(value.replace('Z','+00:00'))
    if t.tzinfo is None: raise ValueError('timezone_required')
    return t.astimezone(dt.timezone.utc)

def validate_seal(s, model, now):
    if s.get('schema') != 'au-tabicl-seal/v1': raise ValueError('schema')
    day = dt.date.fromisoformat(s['date'])
    if day.isoformat() < START: raise ValueError('pre_forward_date')
    start = timestamp(s['start_utc']); sealed = timestamp(s['sealed_at'])
    if sealed >= start: raise ValueError('sealed_after_start')
    if sealed > now: raise ValueError('future_seal')
    if now < start: raise ValueError('race_not_started')
    # A race date must match its Sydney local start date.
    from zoneinfo import ZoneInfo
    if start.astimezone(ZoneInfo('Australia/Sydney')).date() != day: raise ValueError('date_mismatch')
    if not isinstance(s.get('race_id'),str) or not s['race_id']: raise ValueError('race_id')
    horses=s['horses']
    if not isinstance(horses,dict) or len(horses)<2: raise ValueError('roster')
    missing={}
    for n,h in horses.items():
        if not str(n).isdigit() or not isinstance(h,dict) or not str(h.get('horse_name') or '').strip(): raise ValueError('horse_identity')
        feat=h.get('features')
        absent=[c for c in model['columns'] if not isinstance(feat,dict) or c not in feat]
        if absent: missing[n]=absent
        if isinstance(feat,dict):
            for c in model['columns']:
                if c in feat and feat[c] is not None:
                    v=float(feat[c])
                    if not math.isfinite(v): raise ValueError('invalid_feature')
        p=float(h['engine_p'])
        if not math.isfinite(p) or p<=0 or p>1: raise ValueError('engine_probability')
    if missing: return missing
    if abs(sum(float(h['engine_p']) for h in horses.values())-1)>1e-5: raise ValueError('engine_probability_sum')
    return {}

def validate_result(s, res):
    if res.get('schema')!='au-linear-result/v1' or res.get('race_id')!=s['race_id']: raise ValueError('result_identity')
    horses=s['horses']; rows=res['horses']
    if set(horses)!=set(rows): raise ValueError('result_roster')
    pos={}
    for n,h in horses.items():
        row=rows[n]
        if str(h['horse_name']).strip().casefold()!=str(row.get('horse_name') or '').strip().casefold(): raise ValueError('result_horse_name')
        p=row.get('placing')
        if p is not None and (isinstance(p,bool) or not isinstance(p,int) or p<1): raise ValueError('result_placing')
        pos[n]=p
    if not any(p==1 for p in pos.values()) or sum(p is not None and p<=3 for p in pos.values())<3: raise ValueError('incomplete_results')
    return pos

def score(s, pos, model):
    horses=s['horses']; nums=sorted(horses,key=int)
    vals=[]
    for n in nums:
        row=[]
        for c in model['columns']:
            v=horses[n]['features'][c]
            if v is None: row.append(np.nan); continue
            v=float(v)
            if not math.isfinite(v): raise ValueError('invalid_feature')
            row.append(v)
        vals.append(row)
    a=np.array(vals,dtype=float); valid=np.isfinite(a); counts=valid.sum(axis=0)
    means=np.divide(np.where(valid,a,0).sum(axis=0),counts,out=np.zeros(a.shape[1]),where=counts>0)
    z=np.where(valid,a-means,0.0)
    scores=((z-np.array(model['mean_centered']))/np.array(model['sd']))@np.array(model['weights'])*model['calibration_inverse_temperature']
    scores-=scores.max(); prob=np.exp(scores); prob/=prob.sum()
    eng=np.array([float(horses[n]['engine_p']) for n in nums]); winners=[i for i,n in enumerate(nums) if pos[n]==1]
    delta=float(np.mean(np.log(prob[winners])-np.log(eng[winners])))
    def top2(p):
        rank=sorted(range(len(nums)),key=lambda i:(-p[i],int(nums[i])))[:2]
        return int(any(pos[nums[i]] is not None and pos[nums[i]]<=3 for i in rank))
    return delta,top2(prob),top2(eng)

def evaluate(seal_dir, result_dir, model, *, now=None, target_days=TARGET_DAYS, target_races=TARGET_RACES, bootstrap=10000, seed=20261222):
    now=now or dt.datetime.now(dt.timezone.utc)
    accepted=[]; excluded=[]; seen=set()
    for path in sorted(Path(seal_dir).rglob('*.json')):
        try:
            s=json.loads(path.read_text()); missing=validate_seal(s,model,now)
            if missing:
                excluded.append({'file':str(path.relative_to(seal_dir)),'reason':'missing_features','missing':missing}); continue
            if s['race_id'] in seen: raise ValueError('duplicate_race')
            seen.add(s['race_id'])
            result_path=Path(result_dir)/path.relative_to(seal_dir)
            res=json.loads(result_path.read_text())
            pos=validate_result(s,res)
            accepted.append((s,pos))
        except (ValueError,KeyError,TypeError,OSError,json.JSONDecodeError) as exc:
            excluded.append({'file':str(path.relative_to(seal_dir)),'reason':str(exc) if isinstance(exc,ValueError) else type(exc).__name__})
    days=sorted({s['date'] for s,_ in accepted})
    out={'ready':len(accepted)>=target_races and len(days)>=target_days,'races':len(accepted),'days':len(days),'target_races':target_races,'target_days':target_days,'excluded':excluded}
    if not out['ready']: return out
    rows=[]
    for s,pos in accepted:
        delta, lt, et=score(s,pos,model); rows.append((s['date'],delta,lt,et,s['race_id']))
    grouped={d:[r for r in rows if r[0]==d] for d in days}
    sums=np.array([[sum(r[1] for r in grouped[d]),sum(r[2]-r[3] for r in grouped[d]),len(grouped[d])] for d in days],float)
    rng=np.random.default_rng(seed); ix=rng.integers(0,len(days),size=(bootstrap,len(days)))
    bs=sums[ix].sum(axis=1); cis=np.percentile(bs[:,:2]/bs[:,2,None],[2.5,97.5],axis=0)
    out['results']={'delta_ll_mean':float(sums[:,0].sum()/len(rows)), 'delta_ll_ci95':cis[:,0].tolist(), 'linear_top2_hit':float(sum(r[2] for r in rows)/len(rows)), 'engine_top2_hit':float(sum(r[3] for r in rows)/len(rows)), 'top2_delta_ci95':cis[:,1].tolist(),'bootstrap':bootstrap,'seed':seed,'races':[{'race_id':r[4],'date':r[0],'delta_ll':r[1],'linear_top2_hit':r[2],'engine_top2_hit':r[3]} for r in rows]}
    return out

def main():
    p=argparse.ArgumentParser(); p.add_argument('--seals',required=True); p.add_argument('--results',required=True); p.add_argument('--model',default=str(Path(__file__).with_name('model.json'))); args=p.parse_args()
    model=json.loads(Path(args.model).read_text())
    print(json.dumps(evaluate(args.seals,args.results,model),ensure_ascii=False,indent=2,allow_nan=False))
if __name__=='__main__': main()
