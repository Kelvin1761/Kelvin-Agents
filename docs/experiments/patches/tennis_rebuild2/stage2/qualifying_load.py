"""Preregistered qualifying-load date-proxy experiment; 2022–2023 only."""
import sys, json, sqlite3, math, unicodedata
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime
import numpy as np
from scipy.optimize import brentq
from scipy.special import expit, logit
sys.path.insert(0, str(Path(__file__).resolve().parent.parent/'stage1'))
from run import data, DB, name_key, name_compatible, score_raw
from r2 import joint_fit, winprob, price
ROOT=Path(__file__).resolve().parent

def site(s):
    return ''.join(c for c in unicodedata.normalize('NFKD',s.casefold()) if c.isascii() and c.isalnum())

def dt(s):
    try: return datetime.strptime(s, '%Y%m%d').date()
    except (ValueError, TypeError): return None

def compatible(full, other):
    a, b=name_key(full)
    return bool(a and b) and (name_key(full)==name_key(other) or name_compatible(a+' '+b, other))

def load_qual():
    db=sqlite3.connect('file:'+DB+'?mode=ro&immutable=1',uri=True); rows=[]
    for year in (2022,2023):
        src=db.execute('select response_json from raw_api_responses where provider_name=? and endpoint=?',('tennismylife_history',f'https://stats.tennismylife.org/data/atp_quali/{year}_atp_quali.csv')).fetchall()
        if len(src)!=1: raise ValueError('missing or duplicate annual file')
        for r in json.loads(src[0][0]):
            r['_year']=year; r['_date']=dt(r.get('tourney_date')); rows.append(r)
    db.close(); return rows

def fit(rows, key):
    if not rows or not any(r['x'] for r in rows): return None
    x=np.array([r['x'] for r in rows],float); off=np.array([r[key] for r in rows])
    def grad(b): return float(np.dot(x,expit(off+b*x)-1))
    # Strictly convex when x is nonzero; finite optimum requires both signs.
    if not (np.any(x>0) and np.any(x<0)): return None
    a,b=-1.,1.
    while grad(a)>=0 and abs(a)<1e6: a*=2
    while grad(b)<=0 and abs(b)<1e6: b*=2
    if grad(a)>=0 or grad(b)<=0: return None
    return float(brentq(grad,a,b))

def summary(rows, key):
    if not rows: return {'n':0,'weeks':0,'delta':None,'ci95':None}
    d=np.array([np.logaddexp(0,-(r[key]+r['coef_'+key]*r['x']))-np.logaddexp(0,-r[key]) for r in rows])
    groups=defaultdict(list)
    for i,r in enumerate(rows): groups[r['week']].append(i)
    weeks=sorted(groups); result={'n':len(rows),'weeks':len(weeks),'delta':float(d.mean()),'ci95':None}
    if len(weeks)>=2:
        sums=np.array([d[groups[w]].sum() for w in weeks]); counts=np.array([len(groups[w]) for w in weeks]); rng=np.random.default_rng(20261208)
        ix=rng.integers(0,len(weeks),size=(4000,len(weeks))); boot=sums[ix].sum(axis=1)/counts[ix].sum(axis=1)
        result['ci95']=np.quantile(boot,[.025,.975]).tolist()
    return result

def main():
    matches, stage_counts=data(); qual=load_qual(); counts=Counter(); idx=defaultdict(list)
    for i,q in enumerate(qual): idx[(q['_year'],site(q['tourney_name']))].append((i,q))
    excluded=defaultdict(set); output=[]; target=[]
    counts['source_unknown_date'] = sum(q['_date'] is None for q in qual)
    for m in matches:
        if m['odds']['Round']!='1st Round': continue
        counts['first_round']+=1
        p=price(m['odds'],'PS')
        if not p: counts['missing_ps']+=1; continue
        counts['valid_ps']+=1
        raw=m['raw']; week=dt(raw['tourney_date']); candidates=idx[(m['date'].year,site(raw['tourney_name']))]
        # Date window is relative to the main tournament's Sackmann week date.
        qs=[]
        for i,q in candidates:
            if q['_date'] is None: excluded['unknown_date'].add(i); continue
            if week is None or abs((q['_date']-week).days)>10: continue
            qs.append((i,q))
        if qs: counts['site_covered_matches']+=1
        vals=[]; bad=False
        for prefix in ('winner','loser'):
            counts['players']+=1; nm=raw[prefix+'_name']; ids={q[p+'_id'] for _,q in qs for p in ('winner','loser') if compatible(nm,q[p+'_name'])}
            if len(ids)>1: counts['ambiguous_player']+=1; bad=True; vals.append(None); continue
            if not ids:
                counts['unmatched_players']+=1
                if qs: counts['unmatched_players_site_has_qual']+=1
                vals.append(0); continue
            counts['matched_players']+=1; player=next(iter(ids)); total=0; invalid=False
            for i,q in qs:
                if player not in (q['winner_id'],q['loser_id']): continue
                if q['_date']>=m['date']:
                    excluded['same_day' if q['_date']==m['date'] else 'later_date'].add(i); continue
                score=score_raw(q.get('score',''))
                if not score: invalid=True; excluded['invalid_score'].add(i); continue
                total+=sum(a+b for a,b in score)
            if invalid: counts['missing_score_player']+=1; bad=True; vals.append(None)
            else: vals.append(total); counts['zero_load_players' if total==0 else 'positive_load_players']+=1
        if bad: counts['excluded_load_match']+=1; continue
        counts['load_available']+=1
        if any(vals): counts['trigger_matches']+=1
        target.append({'m':m,'x':vals[0]-vals[1], 'trigger':bool(any(vals)), 'week':str(week), 'market':float(logit(p[1]/sum(p)))})
    bymonth=defaultdict(list)
    for r in target: bymonth[r['m']['date'].replace(day=1)].append(r)
    train=[]; skips={}; coefficients={}
    for month in sorted(bymonth):
        past=[m for m in matches if m['date']<month]; joint=joint_fit(past,month)
        monthrows=[]
        for r in bymonth[month]:
            m=r['m']; jp=winprob(joint(m['w'],m['l'],m['surface']),joint(m['l'],m['w'],m['surface']))
            rr={'date':str(m['date']),'week':r['week'],'x':r['x'],'trigger':r['trigger'],'market':r['market'],'joint':float(logit(np.clip(jp,1e-12,1-1e-12)))}; monthrows.append(rr)
        coefs={k:fit(train,k) for k in ('market','joint')}; coefficients[str(month)]=coefs
        if month.year==2023 or month.month>=3:
            for k in ('market','joint'):
                if coefs[k] is None: skips.setdefault(k,[]).append(str(month))
            for rr in monthrows:
                for k in ('market','joint'): rr['coef_'+k]=coefs[k]
                if all(coefs[k] is not None for k in coefs): output.append(rr)
        train.extend(monthrows)
        print(month, len(train),len(output),flush=True)
    result={'source_counts':{'qualifying':len(qual),'qualifying_by_year':dict(Counter(q['_year'] for q in qual))},'stage1_counts':dict(stage_counts),'counts':dict(counts),'excluded_unique_qualifying_rows':{k:len(excluded[k]) for k in ('same_day','later_date','unknown_date','invalid_score')},'skipped_months':skips,'coefficients':coefficients,'analysis':{}}
    for k in ('market','joint'):
        groups={'all':output,'trigger':[r for r in output if r['trigger']]}
        for year in (2022,2023): groups[str(year)]=[r for r in output if r['date'].startswith(str(year))]
        for month in sorted({r['date'][:7] for r in output}): groups[month]=[r for r in output if r['date'].startswith(month)]
        result['analysis'][k]={group:summary(rows,k) for group,rows in groups.items()}
    (ROOT/'results.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    (ROOT/'predictions.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in output))
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__': main()
