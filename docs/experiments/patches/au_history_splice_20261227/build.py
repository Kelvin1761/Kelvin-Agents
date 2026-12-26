"""python build.py <repo root> <label>：受影響場次離線重砌（claw → orchestrator），只寫外置碟暫存。"""
import json,os,shutil,subprocess,sys,time
from pathlib import Path
R=Path(sys.argv[1]); L=sys.argv[2]; lim=int(sys.argv[3]) if len(sys.argv)>3 else 999
O=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/auhist-impact-20261227')/L; assert Path('/Volumes/Kelvin Hardisk 1').is_mount(); O.mkdir(parents=True,exist_ok=True)
a,b=[json.load(open(f)) for f in('old.json','new.json')]; rs=[r for r in json.load(open('races.json')) if a[r[-1]]!=b[r[-1]]]; print(len(rs),'場有差')
A=R/'.agents/skills/au_racing'; env={**os.environ,'WC_SB_CACHE_ONLY':'1','PYTHONPATH':str(R),'PYTHONDONTWRITEBYTECODE':'1','WC_AU_REFRESH_GUARD':'1','WC_SB_PEOPLE_TTL_DAYS':'21','WC_SB_CACHE':'/Users/imac/Antigravity-repo/.agents/skills/au_racing/.sportsbet_cache'}
SB=['sandbox-exec','-p','(version 1)(allow default)(deny file-write* (subpath "/Users/imac/WongChoiData") (subpath "/Users/imac/Antigravity-repo"))(deny network*)']
for f,n,mid,rid,day,venue,_ in rs[:lim]:
    f=Path(f); st=O/f'{f.name}-R{n}'/f.name
    if (st/f'Race_{n}_Logic.json').exists(): continue
    shutil.rmtree(st,ignore_errors=True); st.mkdir(parents=True); t=time.time()
    for x in('Race_Start_Times.json','ra_meeting.json','Meeting_Summary.md'):
        if (f/x).is_file(): shutil.copy2(f/x,st/x)
    g=json.load(open(f/f'Race_{n}_Logic.json')); going=(g.get('race_analysis') or {}).get('going') or ''
    for c in([sys.executable,A/'claw_sportsbet_form.py','--meeting-url',f'https://www.sportsbetform.com.au/{mid}/{rid}/','--races',rid,'--out-dir',st,'--date',day,'--venue',venue,'--delay','0'],
             [sys.executable,A/'au_wong_choi/scripts/au_orchestrator.py',st,'--auto','--skip-cloudflare-deploy','--race-workers','1',*(['--going',going] if going else [])]):
        p=subprocess.run(SB+[str(x) for x in c],cwd=A,env=env,capture_output=True,text=True,timeout=1800)
        if p.returncode: print(f.name,n,'rc',p.returncode,(p.stdout+p.stderr)[-400:]); break
        (st.parent/'log.txt').open('a').write(p.stdout[-6000:]+p.stderr[-3000:])
    print(f.name,n,(st/f'Race_{n}_Logic.json').exists(),round(time.time()-t),flush=True)
