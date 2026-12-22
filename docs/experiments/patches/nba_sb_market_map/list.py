import sys,json,time,re,collections
sys.path[:0]=['/Users/imac/wongchoi-scheduler/.agents/skills/nba/nba_data_extractor/scripts','/Users/imac/wongchoi-scheduler/.agents/skills/nba','/Users/imac/wongchoi-scheduler/.agents/scripts']
from curl_cffi import requests as R
s=R.Session(impersonate='chrome120'); B='https://www.sportsbet.com.au/apigw/sportsbook-sports/Sportsbook/Sports/Events/'
ev=sys.argv[1]; c=s.get(B+ev+'/SportCard?displayWinnersPriceMkt=true&includeLiveMarketGroupings=false&includeCollection=true',timeout=10).json()
e=c.get('event') if isinstance(c.get('event'),dict) else c; G=c.get('marketGrouping',e.get('marketGrouping')); out={}
for g in G:
    i=str(g.get('id') or g.get('marketGroupingId')); time.sleep(.5)
    try: b=s.get(B+ev+f'/MarketGroupings/{i}/Markets',timeout=10).json()
    except Exception as x: print(g['name'],type(x).__name__); continue
    m=b.get('markets') if isinstance(b,dict) else b; out[g['name']]=m or []
    n=collections.Counter(re.sub(r'^.* - ','<球員> - ',x.get('name','')) for x in (m or [])); print('##',g['name'],len(m or []),dict(n.most_common(14)))
json.dump(out,open(sys.argv[2],'w'))
