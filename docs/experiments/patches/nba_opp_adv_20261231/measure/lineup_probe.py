# 唯讀探測：ESPN 公開 summary 開場前幾多分鐘先出現正選。每 3 分鐘一次，每場由開場前 100 分鐘到開場後 5 分鐘。
import json,time,urllib.request,datetime as dt,sys
OUT='/Users/imac/wt/logs/nbaadv/lineup_probe.jsonl'; U='https://site.api.espn.com/apis/site/v2/sports/basketball/nba/'
END=time.time()+float(sys.argv[1])*3600
def get(p):
    with urllib.request.urlopen(urllib.request.Request(U+p,headers={'User-Agent':'Mozilla/5.0'}),timeout=20) as r: return json.load(r)
now=lambda:dt.datetime.now(dt.timezone.utc)
ev={}; last=0
while time.time()<END:
    try:
        if time.time()-last>3600:
            for k in(0,1):
                d=(now()-dt.timedelta(hours=8)+dt.timedelta(days=k)).strftime('%Y%m%d')
                for e in get('scoreboard?dates='+d)['events']: ev[e['id']]=(e['shortName'],dt.datetime.fromisoformat(e['date'].replace('Z','+00:00')))
            last=time.time()
        for i,(n,t) in ev.items():
            m=(t-now()).total_seconds()/60
            if not -5<=m<=100: continue
            s=get('summary?event='+i); b=s.get('boxscore',{}).get('players',[])
            st=[sum(bool(a.get('starter')) for g in x.get('statistics',[]) for a in g.get('athletes',[])) for x in b]
            r=[sum(bool(a.get('starter')) for a in x.get('roster',[])) for x in s.get('rosters',[])]
            with open(OUT,'a') as f: f.write(json.dumps(dict(at=now().isoformat()[:19],game=n,min_to_tip=round(m,1),box_starters=st,roster_starters=r,state=s['header']['competitions'][0]['status']['type']['name']))+'\n')
    except Exception as e:
        with open(OUT,'a') as f: f.write(json.dumps(dict(at=now().isoformat()[:19],error=repr(e)[:200]))+'\n')
    time.sleep(180)
