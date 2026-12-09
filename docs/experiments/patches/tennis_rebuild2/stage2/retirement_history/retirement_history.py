"""Date-verified observable retirement history only; development years 2022–23."""
import csv, json, re, sqlite3, sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
import numpy as np
from scipy.special import logit
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from qualifying_load import fit, summary
from run import DB, ODDS, data, name_compatible, name_key, score_odds
from r2 import joint_fit, winprob, price

def read_odds():
    out = []
    for year in (2022, 2023):
        with (ODDS / f'atp_{year}.csv').open(encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f):
                r['_date'] = date.fromisoformat(r['Date'][:10]); out.append(r)
    return out

def retirement_sources():
    db = sqlite3.connect('file:'+DB+'?mode=ro&immutable=1', uri=True)
    out=[]; counts=Counter()
    for year in (2022,2023):
        for kind, provider, endpoint in (
            ('main','jeff_sackmann',f'https://raw.githubusercontent.com/JeffSackmann/tennis_atp/master/atp_matches_{year}.csv'),
            ('qualifying','tennismylife_history',f'https://stats.tennismylife.org/data/atp_quali/{year}_atp_quali.csv'),
            ('challenger','tennismylife_history',f'https://stats.tennismylife.org/data/{year}_challenger.csv')):
            found=db.execute('select response_json from raw_api_responses where provider_name=? and endpoint=?',(provider,endpoint)).fetchall()
            if len(found)!=1: raise ValueError((provider,endpoint,len(found)))
            rows=json.loads(found[0][0]); ret=[r for r in rows if re.search(r'\bRET\b',r.get('score',''),re.I)]
            counts[f'{year}_{kind}_rows']=len(rows); counts[f'{year}_{kind}_ret']=len(ret)
            if kind=='main': out.extend(ret)
    db.close(); return out,counts

def pair_retirements(odds, sources):
    idx=defaultdict(list); counts=Counter(); events=[]
    for s in sources:
        try: week=date.fromisoformat(f"{s['tourney_date'][:4]}-{s['tourney_date'][4:6]}-{s['tourney_date'][6:]}")
        except (ValueError,KeyError): counts['source_missing_date']+=1; continue
        idx[(week.year,name_key(s['winner_name']),name_key(s['loser_name']))].append((week,s))
    for r in odds:
        if r['Comment']!='Retired': continue
        counts['odds_retired']+=1
        # Require at least one recorded game to distinguish started matches.
        score=score_odds(r)
        if not score or not any(a+b for a,b in score): counts['no_played_score']+=1; continue
        names=(name_key(r['Winner'],True),name_key(r['Loser'],True)); candidates=[]
        for week,s in idx[(r['_date'].year,*names)]:
            pairs=[tuple(map(int,m)) for m in re.findall(r'(\d+)-(\d+)(?:\(\d+\))?',s['score'])]
            if (-1 <= (r['_date']-week).days <= 20 and r['Surface'].lower()==s['surface'].lower()
                    and pairs[:len(score)]==list(score)
                    and name_compatible(r['Winner'],s['winner_name']) and name_compatible(r['Loser'],s['loser_name'])):
                candidates.append(s)
        if len(candidates)!=1: counts['unmatched_or_ambiguous']+=1; continue
        events.append((r['_date'],candidates[0]['loser_id'])); counts['matched']+=1
    return events,counts

def first_round(m, odds):
    r=m['odds']; d=m['date']
    days=[x['_date'] for x in odds if x['Tournament']==r['Tournament'] and x['Location']==r['Location']
          and x['Round']=='1st Round' and 0 <= (d-x['_date']).days <= 20]
    return min(days) if days else None

def flag(events, player, day, cutoff):
    return int(any(p==player and 1 <= (day-d).days <= 30 and d<cutoff for d,p in events))

def main():
    odds=read_odds(); sources, source_counts=retirement_sources(); events,pair_counts=pair_retirements(odds,sources)
    matches,stage_counts=data(); counts=Counter(); bymonth=defaultdict(list)
    for m in matches:
        counts['stage1_matched']+=1
        p=price(m['odds'],'PS')
        if not p: counts['missing_pinnacle']+=1; continue
        cutoff=first_round(m,odds)
        if cutoff is None: counts['missing_first_round_cutoff']+=1; continue
        for ed,player in events:
            if player in (m['w'],m['l']) and 0 <= (m['date']-ed).days <= 30 and ed >= cutoff:
                counts['excluded_event_player_match_same_day' if ed==m['date'] else 'excluded_event_player_match_after_cutoff']+=1
        w=flag(events,m['w'],m['date'],cutoff); l=flag(events,m['l'],m['date'],cutoff)
        counts['eligible']+=1; counts['trigger']+=int(bool(w or l)); counts['both_trigger']+=int(bool(w and l))
        bymonth[m['date'].replace(day=1)].append((m,w-l,bool(w or l),p))
    training=[]; output=[]; coefficients={}; skipped=defaultdict(list)
    for month,items in sorted(bymonth.items()):
        past=[m for m in matches if m['date']<month]; joint=joint_fit(past,month); current=[]
        for m,x,trigger,p in items:
            jp=winprob(joint(m['w'],m['l'],m['surface']),joint(m['l'],m['w'],m['surface']))
            current.append({'date':str(m['date']),'week':m['raw']['tourney_date'],'x':x,'trigger':trigger,
                            'market':float(logit(p[1]/sum(p))),'joint':float(logit(np.clip(jp,1e-12,1-1e-12)))})
        coefs={k:fit(training,k) for k in ('market','joint')}; coefficients[str(month)]=coefs
        if month.year==2023 or month.month>=3:
            for k,v in coefs.items():
                if v is None: skipped[k].append(str(month))
            if all(v is not None for v in coefs.values()):
                for row in current:
                    for k,v in coefs.items(): row['coef_'+k]=v
                    output.append(row)
        training.extend(current); print(month,len(training),len(output),flush=True)
    analysis={}
    for k in ('market','joint'):
        groups={'all':output,'trigger':[r for r in output if r['trigger']]}
        for year in (2022,2023): groups[str(year)]=[r for r in output if r['date'].startswith(str(year))]
        for month in sorted({r['date'][:7] for r in output}): groups[month]=[r for r in output if r['date'].startswith(month)]
        analysis[k]={group:summary(rows,k) for group,rows in groups.items()}
    result={'source_counts':dict(source_counts),'retirement_pair_counts':dict(pair_counts),'stage1_counts':dict(stage_counts),'counts':dict(counts),'evaluation_trigger':sum(r['trigger'] for r in output),'skipped_months':dict(skipped),'coefficients':coefficients,'analysis':analysis}
    (HERE/'results.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    (HERE/'predictions.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in output))
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__': main()
