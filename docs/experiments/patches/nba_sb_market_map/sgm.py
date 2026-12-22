"""同一組三腳：全部用里程碑價 vs 每腳揀較高價盤，SGM 真報價比較（只問價）。"""
import sys,json,re,random,time,math,statistics as st,collections
sys.path[:0]=[f'/Users/imac/wongchoi-scheduler/.agents/{p}' for p in('skills/nba','scripts','skills/nba/nba_daily_auto')]
from nba_daily_auto.nba_market_ledger import _default_sgm_post as post
from dup import N
OD='/Users/imac/wongchoi-scheduler/2026-12-22 NBA Analysis/Sportsbet_Odds_%s.json'
def load(f):
    q=collections.defaultdict(dict)
    for ms in json.load(open(f)).values():
        for m in ms:
            if m.get('statusCode')!='A' or not m['sameGameMultiEnabled']: continue
            a=re.fullmatch(r'(.+) - (Alt )?(.+)',m['name']); b=re.fullmatch(r'To (?:Score|Record) (\d+)\+ (.+)',m['name']) or re.fullmatch(r'(\d+)\+ (Made Threes)',m['name'])
            for s in m['selections']:
                p=s.get('price') or {}
                if s.get('statusCode')!='A' or not p.get('winPriceDen'): continue
                v=dict(o=1+p['winPriceNum']/p['winPriceDen'],m=m['externalId'],s=s['externalId'])
                if a and a[3] in N:
                    t=re.fullmatch(r'(.+) (Over)(?: ([\d.]+))?',s['name'])
                    if t: q[(a[1],N[a[3]],float(t[3] or s['unformattedHandicap']))]['Alt' if a[2] else 'OU']=v
                elif b and b[2] in N: q[(s['name'].strip(),N[b[2]],int(b[1])-.5)]['MS']=v
    return q
def quote(ev,legs):
    h,p=post({**ev,'outcomesExternalIds':[{'marketExternalId':l['m'],'outcomeExternalId':l['s']} for l in legs]}); time.sleep(.4)
    v=(p or {}).get('price') or {}
    return 1+v['numerator']/v['denominator'] if h==200 and v.get('denominator') else None
rnd=random.Random(20261222); out=[]
if __name__=='__main__':
  for f,tag in(('indlal','IND_LAL'),('denlac','DEN_LAC')):
    pr=json.load(open(OD%tag))['sgm_pricing']; ev=dict(classExternalId=pr['class_external_id'],competitionExternalId=pr['competition_external_id'],eventExternalId=pr['event_external_id'])
    for band in((1.15,1.5),(1.5,2.1)):
        c=[]
        for k,v in load(f+'.json').items():
            b=max((v[x] for x in('Alt','OU') if x in v),key=lambda z:z['o'],default=None)
            if 'MS' in v and b and band[0]<=v['MS']['o']<band[1] and k[1] in('P','R','A'): c.append((k,v['MS'],b))
        for _ in range(8):
            t=rnd.sample(c,3)
            if len({x[0][0] for x in t})<3: continue
            A,B,C=[x[1] for x in t],[x[2] for x in t],[max(x[1:],key=lambda z:z['o']) for x in t]
            qa,qb,qc=quote(ev,A),quote(ev,B),quote(ev,C); g=lambda L:math.prod(x['o'] for x in L)
            if qa and qb and qc: out.append((band,qa,qb,qc,g(A),g(B),g(C))); print(tag,band,[x[0] for x in t],'里程碑',round(qa,2),'另類',round(qb,2),'揀高',round(qc,2),'乘積',round(g(A),2),round(g(B),2),round(g(C),2))
            else: print(tag,band,'報唔到',qa,qb,qc)
  for band in((1.15,1.5),(1.5,2.1)):
    o=[x for x in out if x[0]==band]
    if o: print(band,len(o),'另類÷里程碑 平均',round(st.mean(x[2]/x[1] for x in o),4),'揀高÷里程碑',round(st.mean(x[3]/x[1] for x in o),4),'揀高單較高',sum(x[3]>x[1]+.001 for x in o),'較低',sum(x[3]<x[1]-.001 for x in o))
