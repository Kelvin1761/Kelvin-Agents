"""WTA development only: opens 2018–2023 TML and 2022–2023 odds files."""
import csv, json
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
import numpy as np
from scipy.special import logit
from run import ROOT, History, ll, name_key, name_compatible, score_raw, score_odds
from r2 import joint_fit, feats, residual_fit, price, num
from r3 import choose

TML=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tml-wta-20261208')
ODDS=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-odds-2022-23')
START=date(2018,1,1); END=date(2024,1,1); REPS=1000

def parse_date(s):
    return date(int(s[:4]),int(s[4:6]),int(s[6:8]))

def valid_date(s):
    try: return START <= parse_date(s) < END
    except (ValueError,TypeError,IndexError): return False

def devig(a,b):
    if a<=1 or b<=1: raise ValueError('invalid odds')
    return (1/a)/(1/a+1/b)

def read_tml():
    matches=[]; counts=Counter()
    for year in range(2018,2024):
        with (TML/f'{year}_wta.csv').open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f):
                if not valid_date(row.get('tourney_date','')): continue
                counts['dated_rows']+=1
                d=parse_date(row['tourney_date']); score=score_raw(row['score'])
                try:
                    wp=(int(row['w_1stWon'])+int(row['w_2ndWon']),int(row['w_svpt']))
                    lp=(int(row['l_1stWon'])+int(row['l_2ndWon']),int(row['l_svpt']))
                    if not all(0<y<n for y,n in (wp,lp)): raise ValueError()
                    if not score or row['best_of']!='3' or not row['surface']: raise ValueError()
                except (ValueError,KeyError):
                    counts['invalid_score_points_or_format']+=1; continue
                matches.append({'date':d,'available':d+timedelta(days=21),'surface':row['surface'], 'w':row['winner_id'],'l':row['loser_id'],'wp':wp,'lp':lp,'score':score,'raw':row,'key':(row['tourney_id'],row['match_num'])})
    if len({m['key'] for m in matches})!=len(matches): raise ValueError('duplicate TML match')
    counts['usable_tml']=len(matches)
    return matches,counts

def candidates(row, records):
    d=date.fromisoformat(row['Date'][:10]); score=score_odds(row)
    names=(name_key(row['Winner'],True),name_key(row['Loser'],True))
    dated=[m for m in records if abs((d-m['date']).days)<=1]
    name_hits=[m for m in dated if (name_key(m['raw']['winner_name']),name_key(m['raw']['loser_name']))==names or (name_compatible(row['Winner'],m['raw']['winner_name']) and name_compatible(row['Loser'],m['raw']['loser_name']))]
    hits=[m for m in name_hits if abs((d-m['date']).days)<=1 and m['surface'].lower()==row['Surface'].lower() and m['score']==score]
    return hits, bool(name_hits)

def match_odds(records):
    result=[]; counts=Counter(); used=set()
    for year in (2022,2023):
        pool=[m for m in records if m['date'].year in (year-1,year,year+1)]
        with (ODDS/f'wta_{year}.csv').open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f):
                try: d=date.fromisoformat(row['Date'][:10])
                except ValueError: counts[f'{year}_invalid_date']+=1; continue
                if not START<=d<END: continue
                counts[f'{year}_comment_{row["Comment"]}']+=1
                if row['Best of']!='3' or row['Comment']!='Completed': continue
                counts[f'{year}_eligible']+=1
                hits,had_name=candidates(row,pool)
                if len(hits)!=1:
                    reason='no_name_pair_within_date' if not had_name else ('ambiguous' if len(hits)>1 else 'date_score_surface')
                    counts[f'{year}_{reason}']+=1; continue
                m=hits[0]
                if m['key'] in used: counts[f'{year}_duplicate_source']+=1; continue
                used.add(m['key']); counts[f'{year}_matched']+=1
                result.append({**m,'date':d,'odds':row})
    return sorted(result,key=lambda m:m['date']),counts

def grouped(values, dates):
    g=defaultdict(list)
    for v,d in zip(values,dates): g[date.fromisoformat(d).isocalendar()[:2]].append(v)
    if not g: return None
    sums=np.array([sum(x) for x in g.values()]); ns=np.array([len(x) for x in g.values()]); rng=np.random.default_rng(20261208)
    ix=rng.integers(0,len(g),(REPS,len(g)))
    return {'estimate':float(sums.sum()/ns.sum()),'ci95':np.quantile(sums[ix].sum(axis=1)/ns[ix].sum(axis=1),[.025,.975]).tolist() if len(g)>1 else None,'weeks':len(g)}

def evaluate(rows):
    keys=('joint','elo','market','residual'); out={'n':len(rows),'logloss':{k:float(np.mean([ll(r[k],1) for r in rows])) for k in keys},'deltas':{},'strategies':{}}
    for a,b in (('joint','elo'),('joint','market'),('residual','market')):
        out['deltas'][a+'_minus_'+b]=grouped([ll(r[a],1)-ll(r[b],1) for r in rows],[r['date'] for r in rows])
    for model in ('residual','market'):
        for source in ('PS','B365'):
            bets=[(r,choose(r,model,source)) for r in rows]; bets=[(r,s) for r,s in bets if s is not None]
            out['strategies'][model+'_'+source]={'bets':len(bets),'roi':grouped([r['prices'][source][s]-1 if s==0 else -1 for r,s in bets],[r['date'] for r,s in bets])}
    out['price_coverage']={s:sum(bool(r['prices'][s]) for r in rows) for s in ('PS','B365')}
    return out

def run(records, matched):
    h=History(); hist=defaultdict(list); train=[]; result=[]; cursor=0
    available=sorted(records,key=lambda m:m['available']); months=sorted({m['date'].replace(day=1) for m in matched})
    for month in months:
        past=[m for m in records if m['available']<month]
        # Weight by tournament start, but include only conservatively available tournaments.
        joint=joint_fit(past,month); residual=residual_fit(train)
        days=sorted({m['date'] for m in matched if m['date'].replace(day=1)==month})
        for day in days:
            while cursor<len(available) and available[cursor]['available']<day:
                m=available[cursor]; cursor+=1
                update={**m,'date':m['available']}; h.update(update)
                for player,other,won,prefix in ((m['w'],m['l'],True,'winner'),(m['l'],m['w'],False,'loser')):
                    hist[player].append({'date':m['available'],'sets':len(m['score']),'games':sum(a+b for a,b in m['score']),'location':m['raw']['tourney_name'],'surface':m['surface'],'rank':num(m['raw'].get(prefix+'_rank'),0),'opponent':other,'won':won})
            new=[]
            for m in (v for v in matched if v['date']==day):
                jp,_,ep,x=feats(m,h,hist,joint); prices={s:price(m['odds'],s) for s in ('PS','B365')}
                if not prices['PS']: continue
                market=devig(*prices['PS']); offset=logit(market)
                rec={'date':str(day),'joint':jp,'elo':ep,'market':market,'residual':residual(x,offset),'x':x,'offset':float(offset),'prices':prices}
                new.append(rec); result.append(rec)
            train.extend(new)
        print(month,len(past),len(result),flush=True)
    return result

def main():
    records,counts=read_tml(); matches,mc=match_odds(records); counts.update(mc)
    rows=[r for r in run(records,matches) if r['date']>='2022-03-01']
    periods={p:evaluate([r for r in rows if r['date'].startswith(p)]) for p in sorted({r['date'][:4] for r in rows}|{r['date'][:7] for r in rows})}
    result={'counts':dict(counts),'replicates':REPS,'periods':periods}
    (ROOT/'wta_results.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    (ROOT/'wta_predictions.jsonl').write_text(''.join(json.dumps({k:v for k,v in r.items() if k not in ('x','offset')},sort_keys=True)+'\n' for r in rows))
    print(json.dumps({'counts':dict(counts),'years':{k:v for k,v in periods.items() if len(k)==4}},indent=2))
if __name__=='__main__': main()
