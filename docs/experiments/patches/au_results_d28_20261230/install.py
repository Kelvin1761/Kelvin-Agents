# -*- coding: utf-8 -*-
"""D28：將重抓嘅 AU 賽果換入。
  install.py plan               # 由暫存賽果砌換入計劃（記舊檔 sha256）
  install.py files  [--root R --csv C]   # 備份 → 原子換賽果檔 → ingest 補訓練 CSV
  install.py ledger [--board B]          # 重算受影響日子（板上舊數要同計劃一致先寫）
  install.py restore --backup DIR        # 還原賽果檔、CSV、ROI 板嗰啲日子
只換計劃列明嘅 `## Race N` 段；舊段入面有名次嘅馬，新段一定要有而且名次一樣，否則停。"""
import argparse,glob,hashlib,json,os,re,shutil,subprocess,sys,tempfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path
REPO=Path('/Users/imac/wongchoi-scheduler'); AUD=REPO/'.agents/skills/au_racing/au_daily_auto'
sys.path[:0]=[str(REPO),str(REPO/'.agents/skills/shared_racing/scripts'),str(AUD)]
D=Path(os.path.expanduser('~/wt/logs/i409')); RS='Race_Results_Reflector.md'; PLAN=D/'plan.json'
BK=Path(os.path.expanduser('~/WongChoiData/WongChoiControl/handover'))
sha=lambda b: hashlib.sha256(b).hexdigest()
def secs(t):
    p=re.split(r'^## Race (\d+)[ \t]*$',t,flags=re.M); return p[0],{int(p[i]):p[i+1] for i in range(1,len(p),2)}
def rows(b): return {int(n):int(p) for p,n in re.findall(r'^(\d+)(?:st|nd|rd|th)=?:\s*#(\d+)\s',b,re.M)}
def nline(b): return len(re.findall(r'^[^:\n#][^:\n]*:\s*#(?:\d+|\?)\s',b,re.M))
def merged(old,new):
    h,s=secs(old)
    for r,b in new.items(): s[int(r)]='\n'+b.strip('\n')+'\n\n'
    return h+''.join(f'## Race {r}{s[r]}' for r in sorted(s)).rstrip('\n')+'\n'
def atomic(p,b):
    fd,t=tempfile.mkstemp(dir=p.parent,prefix='.d28-')
    with os.fdopen(fd,'wb') as f: f.write(b); f.flush(); os.fsync(f.fileno())
    shutil.copymode(p,t) if p.exists() else os.chmod(t,0o644); os.replace(t,p)
def plan(arch):
    best=defaultdict(dict); skip=[]
    for f in glob.glob(str(D/'out/*/*'/Path(RS))):
        for r,b in secs(open(f,encoding='utf-8').read())[1].items():
            m=Path(f).parent.name
            if nline(b)>nline(best[m].get(r,'')): best[m][r]=b
    out={}
    for m,s in sorted(best.items()):
        raw=(arch/m/RS).read_bytes(); old=secs(raw.decode())[1]; ch={}
        for r,b in s.items():
            o=old.get(r,'')
            if nline(b)<=nline(o): continue
            a,z=rows(o),rows(b)
            bad={k:(v,z.get(k)) for k,v in a.items() if z.get(k)!=v}
            pos=sorted(v for v in z.values() if v)[:3]
            if bad or pos!=[1,2,3]: skip.append((m,r,bad,pos)); continue
            ch[r]=b
        if ch: out[m]={'old_sha':sha(raw),'races':ch}
    import au_betting as B
    board=json.load(open(BK.parent/'roi_board.json'))['domains']['au']['days']
    days={m[:10]:board.get(m[:10]) for m in out}
    PLAN.write_text(json.dumps({'meetings':out,'days':days},ensure_ascii=False,indent=1))
    print('馬場',len(out),'場',sum(len(x['races']) for x in out.values()),'日',len(days)); print('唔換',skip)
def main():
    ap=argparse.ArgumentParser(); ap.add_argument('cmd'); ap.add_argument('--root',type=Path); ap.add_argument('--csv',type=Path)
    ap.add_argument('--board',type=Path); ap.add_argument('--backup',type=Path); a=ap.parse_args()
    import au_betting as B, au_daily_schedule as S
    arch=a.root or Path(S.ARCHIVE_ROOT); csvp=a.csv or Path(S.AU_RACING)/'AU_Historical_Raw_Race_Results.csv'
    board=a.board or BK.parent/'roi_board.json'
    if a.cmd=='plan': return plan(arch)
    with S.single_run_lock() as ok:
        if not ok: print('❌ AU 排程揸住鎖'); return 2
        if a.cmd=='restore':
            for f in (a.backup/'files').glob('*/'+RS): atomic(arch/f.parent.name/RS,f.read_bytes())
            atomic(csvp,(a.backup/csvp.name).read_bytes()); print('已還原賽果檔同 CSV；ROI 板用 board.json 內 days 人手寫返'); return 0
        P=json.loads(PLAN.read_text()); 
        if a.cmd=='files':
            new={}
            for m,x in P['meetings'].items():
                raw=(arch/m/RS).read_bytes()
                if sha(raw)!=x['old_sha']: print('❌ 正本同計劃唔同，停',m); return 3
                new[m]=merged(raw.decode(),x['races']).encode()
            bk=(a.root.parent if a.root else BK)/f"d28-backup-{datetime.now():%Y%m%d-%H%M%S}"
            for m in new:
                (bk/'files'/m).mkdir(parents=True); shutil.copy2(arch/m/RS,bk/'files'/m/RS)
                assert sha((bk/'files'/m/RS).read_bytes())==P['meetings'][m]['old_sha']
            shutil.copy2(csvp,bk/csvp.name); shutil.copy2(board,bk/'board.json'); print('備份',bk)
            for m,b in new.items(): atomic(arch/m/RS,b)
            ing=REPO/'.agents/skills/au_racing/au_wong_choi_auto/scripts/au_results_ingest.py'
            for flag in ('--dry-run','--apply'):
                r=subprocess.run([sys.executable,str(ing),'--archive-root',str(arch),'--results-csv',str(csvp),flag],capture_output=True,text=True)
                print(flag,r.returncode,r.stdout[-700:],r.stderr[-300:])
                if r.returncode: return 4
        elif a.cmd=='ledger':
            import wongchoi_roi as W
            cur=json.loads(board.read_text())['domains']['au']; todo={}
            for d,old in P['days'].items():
                if cur['days'].get(d)!=old: print('❌ 板上舊數變咗，停',d); return 3
                fs=B._folders(d); fs=[arch/f.name if (arch/f.name).exists() else f for f in fs]
                data=B.settle_data(d,folders=fs)
                if data and (data.get('sealed') or data.get('pending')): print('❌ 有封存／未結算，停',d); return 3
                todo[d]=B._roi_of(data)
            before=dict(cur['cumulative'])
            e=W.record_days('au',todo,day=cur['day'],since=B.ROI_SINCE,path=board,merge=True)
            now=json.loads(board.read_text())['domains']['au']; print('累計',before,'→',now['cumulative'],'最近日',cur['day'],now['day'])
    return 0
if __name__=='__main__': sys.exit(main() or 0)
