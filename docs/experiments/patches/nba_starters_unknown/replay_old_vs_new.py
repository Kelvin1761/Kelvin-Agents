"""Old-vs-new replay (Opus 2026-12-14). Usage: git show origin/main:.agents/skills/nba/nba_minutes.py > /tmp/old.py; python3 replay_old_vs_new.py /tmp/old.py. Offline (ESPN cache only). Result 12-14: ctx 181, players 5020, complete features+vectors identical 5020/5020."""
import sys, json, glob, importlib.util, math
from datetime import date
from pathlib import Path
WT=Path(__file__).resolve().parents[4]/'.agents/skills/nba'; sys.path.insert(0,str(WT))
import nba_minutes as new, nba_espn_league as L
spec=importlib.util.spec_from_file_location('old_m','sys.argv[1]')
old=importlib.util.module_from_spec(spec); spec.loader.exec_module(old)
def offline(*a,**k): raise OSError('offline')
coef=None
try:
    cfg=json.load(open(WT/'nba_engine'/'config.json'))
except Exception: cfg={}
D=Path.home()/'WongChoiData/Wong Choi NBA Analysis'
seen=set(); stats=dict(ctx=0,players=0,full_same=0,full_diff=0,unk_players=0,unk_vec_diff=0,errors=0)
gcache={}
for f in sorted(glob.glob(str(D/'2026-1[12]-* NBA Analysis/nba_game_data_*.json'))):
    if f[-40:] < '': pass
    try: p=json.load(open(f))
    except Exception: continue
    mc=p.get('minutes_context') or {}
    if mc.get('status')!='available': continue
    day=Path(f).parent.name[:10]; teams=tuple(sorted((mc.get('teams') or {}).keys()))
    key=(day,teams)
    if key in seen or day<'2026-11-15': continue
    seen.add(key)
    try:
        a=old.game_context(mc['season'],mc['history_date_to'],date.fromisoformat(day),teams,get=offline)
        b=new.game_context(mc['season'],mc['history_date_to'],date.fromisoformat(day),teams,get=offline)
    except Exception as e:
        stats['errors']+=1; print('ERR',day,teams,repr(e)[:120]); continue
    stats['ctx']+=1
    for t in teams:
        for pid,fa in a['teams'][t].items():
            fb=b['teams'][t][pid]; stats['players']+=1
            complete = fa.get('start_known')==min(fa['games'],5) and fb.get('started_prev') is not None
            va=[old.feature_vector(fa,s,fv) for s in (-8,0,6) for fv in (True,False)]
            try: vb=[new.feature_vector(fb,s,fv) for s in (-8,0,6) for fv in (True,False)]
            except Exception as e: vb=repr(e)
            same = va==vb and {k:v for k,v in fa.items()}=={k:v for k,v in fb.items() if k in fa}
            if complete: stats['full_same' if same else 'full_diff']+=1
            else:
                stats['unk_players']+=1; stats['unk_vec_diff']+= (va!=vb)
            if complete and not same and stats['full_diff']<4: print('DIFF',day,t,pid,va[:1],vb[:1] if isinstance(vb,list) else vb)
print(json.dumps(stats))
