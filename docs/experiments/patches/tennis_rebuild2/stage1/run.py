"""2022 warm-up / 2023 development only. No network or later-year queries."""
import csv, json, math, re, sqlite3, unicodedata
from difflib import SequenceMatcher
from collections import defaultdict, Counter
from datetime import date
from pathlib import Path
import numpy as np
from kernel import distribution

ROOT=Path(__file__).resolve().parent
DB='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-unified-20261028/warehouse.db'
ODDS=Path('/private/tmp/tennis-odds')

def norm(s):
    return ''.join(c for c in unicodedata.normalize('NFKD',s.lower()) if c.isascii() and c.isalpha())

def name_key(s, abbreviated=False):
    if abbreviated:
        parts=s.rsplit(' ', 1)
        return (norm(parts[0]), norm(parts[1])[:1]) if len(parts)==2 else ('','')
    parts=s.split()
    return norm(''.join(parts[1:])), norm(parts[0])[:1] if parts else ''

def name_compatible(short, full):
    a, initial = name_key(short, True)
    b, first = name_key(full)
    if not a or not b or initial != first: return False
    # Alternate transliterations and omitted surname prefixes / middle names.
    return a in b or b in a or SequenceMatcher(None, a, b).ratio() >= .84

def score_raw(s):
    result=[]
    for t in s.split():
        m=re.fullmatch(r'(\d+)-(\d+)(?:\(\d+\))?',t)
        if not m: return None
        result.append(tuple(map(int,m.groups())))
    return tuple(result)

def score_odds(r):
    try: return tuple((int(r[f'W{i}']),int(r[f'L{i}'])) for i in range(1,4) if r[f'W{i}'] and r[f'L{i}'])
    except ValueError: return ()

def data():
    db=sqlite3.connect('file:'+DB+'?mode=ro&immutable=1',uri=True)
    sources={}
    for year in (2022,2023):
        rows=db.execute("select response_json from raw_api_responses where provider_name=? and endpoint like ?",('jeff_sackmann',f'%/atp_matches_{year}.csv')).fetchall()
        if len(rows)!=1: raise ValueError(f'unexpected {year} annual source count {len(rows)}')
        sources[year]=json.loads(rows[0][0])
    db.close()
    result=[]; counts=Counter()
    for year in (2022,2023):
        index=defaultdict(list); score_index=defaultdict(list); name_index=set()
        for r in sources[year]:
            if r['tourney_level'] not in ('A','M','F','G') or r['best_of']!='3': continue
            score=score_raw(r['score'])
            if score is None: continue
            names=(name_key(r['winner_name']),name_key(r['loser_name']))
            name_index.add(names)
            index[(*names,score)].append(r)
            score_index[score].append(r)
        with (ODDS/f'atp_{year}.csv').open(newline='',encoding='utf-8-sig') as f:
            for row in csv.DictReader(f):
                if row['Best of']!='3' or row['Comment']!='Completed': continue
                counts[f'{year}_eligible_odds']+=1
                d=date.fromisoformat(row['Date'][:10]); score=score_odds(row)
                candidates=[]
                names=(name_key(row['Winner'],True),name_key(row['Loser'],True))
                for r in index[(*names,score)]:
                    week=date.fromisoformat(f"{r['tourney_date'][:4]}-{r['tourney_date'][4:6]}-{r['tourney_date'][6:]}")
                    if -1 <= (d-week).days <= 20 and r['surface'].lower()==row['Surface'].lower(): candidates.append(r)
                if not candidates:
                    for r in score_index[score]:
                        week=date.fromisoformat(f"{r['tourney_date'][:4]}-{r['tourney_date'][4:6]}-{r['tourney_date'][6:]}")
                        if (-1 <= (d-week).days <= 20 and r['surface'].lower()==row['Surface'].lower()
                            and name_compatible(row['Winner'],r['winner_name']) and name_compatible(row['Loser'],r['loser_name'])):
                            candidates.append(r)
                    if len(candidates)==1: counts[f'{year}_fuzzy_matched']+=1
                if len(candidates)!=1:
                    counts[f'{year}_unmatched_or_ambiguous']+=1
                    reason='no_name_pair' if names not in name_index else ('ambiguous' if len(candidates)>1 else 'score_date_surface_mismatch')
                    counts[f'{year}_{reason}']+=1
                    continue
                r=candidates[0]
                try:
                    wp=(int(r['w_1stWon'])+int(r['w_2ndWon']),int(r['w_svpt']))
                    lp=(int(r['l_1stWon'])+int(r['l_2ndWon']),int(r['l_svpt']))
                    if not all(0<y<n for y,n in (wp,lp)): raise ValueError()
                except (KeyError, ValueError):
                    counts[f'{year}_missing_points']+=1; continue
                counts[f'{year}_matched']+=1
                result.append(dict(date=d, surface=row['Surface'], w=r['winner_id'], l=r['loser_id'], wp=wp,lp=lp, score=score, odds=row, raw=r, key=(r['tourney_id'],r['match_num'])))
    if len({x['key'] for x in result})!=len(result): raise ValueError('duplicate source match')
    return sorted(result,key=lambda x:x['date']),counts

class History:
    def __init__(self): self.stats={}; self.elo=defaultdict(lambda:1500.)
    def _get(self,player,surface,day):
        y,n,old=self.stats.get((player,surface),(0.,0.,day))
        factor=2**(-(day-old).days/365)
        return y*factor,n*factor
    def rate(self,player,surface,day):
        ya,na=self._get(player,'ALL',day); ys,ns=self._get(player,surface,day)
        overall=(ya+0.64*400)/(na+400)
        return (ys+overall*300)/(ns+300)
    def update(self,m):
        d,s=m['date'],m['surface']
        for player,surf,(y,n) in [(m['w'],s,m['wp']),(m['l'],s,m['lp']), (m['w'],'RETURN_'+s,m['lp']), (m['l'],'RETURN_'+s,m['wp'])]:
            for category in (surf, 'RET_ALL' if surf.startswith('RETURN_') else 'ALL'):
                a,b=self._get(player,category,d); self.stats[(player,category)]=(a+y,b+n,d)
        ew=self.elo[(m['w'],s)]; el=self.elo[(m['l'],s)]
        change=20*(1-1/(1+10**((el-ew)/400)))
        self.elo[(m['w'],s)]+=change; self.elo[(m['l'],s)]-=change
    def return_rate(self,player,surface,day):
        ya,na=self._get(player,'RET_ALL',day); ys,ns=self._get(player,'RETURN_'+surface,day)
        return (ys+300*(ya+400*.64)/(na+400))/(ns+300)

# Separate return history from own serve history.
def predict(h,w,l,s,day):
    return (min(.85,max(.45,h.rate(w,s,day)+h.return_rate(l,s,day)-.64)),min(.85,max(.45,h.rate(l,s,day)+h.return_rate(w,s,day)-.64)))

def ll(p,y):
    p=min(1-1e-12,max(1e-12,p)); return -math.log(p if y else 1-p)

def walk_forward(matches):
    """Yield 2023 predictions with all same-day outcomes still unavailable."""
    history=History(); byday=defaultdict(list)
    for m in matches: byday[m['date']].append(m)
    for day,items in sorted(byday.items()):
        for m in items:
            if day.year != 2023: continue
            s,w,l=m['surface'],m['w'],m['l']
            pa,pb=predict(history,w,l,s,day)
            ew=history.elo[(w,s)]; el=history.elo[(l,s)]
            yield m,pa,pb,1/(1+10**((el-ew)/400))
        for m in items: history.update(m)

def main():
    matches,counts=data(); out=[]
    for m,pa,pb,ep in walk_forward(matches):
            day=m['date']; s=m['surface']
            dist=distribution(pa,pb); winner=sum(v for (a,b,_,_),v in dist.items() if a>b)
            total=defaultdict(float); margin=defaultdict(float)
            for (_,_,a,b),p in dist.items(): total[a+b]+=p; margin[a-b]+=p
            t=sum(a+b for a,b in m['score']); gd=sum(a-b for a,b in m['score'])
            try:
                ow=float(m['odds']['PSW']); ol=float(m['odds']['PSL'])
                if ow<=1 or ol<=1: raise ValueError()
                market=(1/ow)/(1/ow+1/ol)
            except (ValueError,TypeError): market=None
            record={'date':str(day),'surface':s,'tournament':m['odds']['Tournament'],'winner':m['odds']['Winner'],'loser':m['odds']['Loser'],'pa':pa,'pb':pb,'model':winner,'elo':ep,'market':market,'total':t,'margin':gd,'total_nll':-math.log(max(total[t],1e-15)),'margin_nll':-math.log(max(margin[gd],1e-15)),'total_dist':dict(total),'margin_dist':dict(margin)}
            for line in (20.5,21.5,22.5): record[f'total_{line}_ll']=ll(sum(p for k,p in total.items() if k>line),t>line)
            for line in (-3.5,-2.5,2.5,3.5): record[f'handicap_{line}_ll']=ll(sum(p for k,p in margin.items() if k+line>0),gd+line>0)
            out.append(record)
    (ROOT/'predictions.jsonl').write_text(''.join(json.dumps(x,sort_keys=True)+'\n' for x in out))
    paired=[x for x in out if x['market'] is not None]; rng=np.random.default_rng(20260826)
    def summarize(rows):
        result={'n':len(rows)}
        for key in ('model','elo','market'):
            result[key]={'logloss':float(np.mean([ll(x[key],1) for x in rows])), 'brier':float(np.mean([(1-x[key])**2 for x in rows]))}
            values=[(x[key],1) if j%2==0 else (1-x[key],0) for j,x in enumerate(rows)]
            result[key]['calibration']=[{'range':f'{i/10:.1f}-{(i+1)/10:.1f}','n':len(b),'mean_prediction':float(np.mean([p for p,y in b])) if b else None,'win_rate':float(np.mean([y for p,y in b])) if b else None} for i in range(10) for b in [[(p,y) for p,y in values if i/10<=p<(i+1)/10]]]
        days=sorted({x['date'] for x in rows}); groups={d:[x for x in rows if x['date']==d] for d in days}
        for other in ('elo','market'):
            for metric in ('logloss','brier'):
                def delta(x): return (ll(x['model'],1)-ll(x[other],1)) if metric=='logloss' else ((1-x['model'])**2-(1-x[other])**2)
                sums=np.array([sum(delta(x) for x in groups[d]) for d in days]); ns=np.array([len(groups[d]) for d in days]); ix=rng.integers(0,len(days),size=(4000,len(days)))
                samples=sums[ix].sum(axis=1)/ns[ix].sum(axis=1)
                result[f'delta_{other}_{metric}']={'estimate':float(sums.sum()/ns.sum()),'ci95':list(map(float,np.quantile(samples,[.025,.975])))}
        return result
    summary={'counts':dict(counts),'all_predictions':len(out),'paired':summarize(paired),'total_nll':float(np.mean([x['total_nll'] for x in out])),'margin_nll':float(np.mean([x['margin_nll'] for x in out])),'lines':{k:float(np.mean([x[k] for x in out])) for k in out[0] if k.endswith('_ll')},'months':{month: {'n':len(rows), 'model_logloss':float(np.mean([ll(x['model'],1) for x in rows])), 'elo_logloss':float(np.mean([ll(x['elo'],1) for x in rows])), 'market_logloss':float(np.mean([ll(x['market'],1) for x in rows if x['market'] is not None])) if any(x['market'] is not None for x in rows) else None} for month in sorted({x['date'][:7] for x in out}) for rows in [[x for x in out if x['date'][:7]==month]]}}
    (ROOT/'results.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n')
    print(json.dumps(summary,indent=2))
if __name__=='__main__': main()
