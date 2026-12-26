import sys,json,os
from pathlib import Path
R=Path('/Users/imac/wongchoi-scheduler'); sys.dont_write_bytecode=True; os.environ['WC_SB_CACHE_ONLY']='1'
sys.path[:0]=[str(R/'.agents/skills/au_racing/au_daily_auto'),str(R/'.agents/skills/au_racing'),str(R)]
import au_daily_schedule as S
from claw_sportsbet_form import BASE,SportsbetFormFetcher
C=Path('/Users/imac/Antigravity-repo/.agents/skills/au_racing/.sportsbet_cache'); f=SportsbetFormFetcher(delay=0.0,verbose=False); out=[]
root=Path('/Users/imac/WongChoiData/Wong Choi Horse Race Analysis/AU_Racing')
for k,m in S.load_mapping().items():
    if m.get('date') not in sys.argv[1].split(','): continue
    ids,_=S._race_id_map(m)
    v=[d for d in root.glob(m['date']+' *') if S.venue_from_folder(d.name).lower() in k.lower() or S.venue_from_folder(d.name).lower() in str(m.get('venue','')).lower()]
    for n,r in ids.items():
        p=f._cache_path(f"{BASE}/{m['meetingId']}/{r}/"); 
        if p.exists() and v: out.append([str(v[0]),n,m['meetingId'],r,m['date'],S.venue_from_folder(v[0].name),str(p)])
json.dump(out,open(sys.argv[2],'w')); open(sys.argv[2]+'.txt','w').write('\n'.join(o[-1] for o in out)); print(len(out),len({o[0] for o in out}))
