# -*- coding: utf-8 -*-
"""D28：將重抓嘅 AU 賽果換入。
  install.py plan               # 由暫存賽果砌換入計劃（記舊檔 sha256）
  install.py files  [--root R --csv C]   # 備份 → 原子換賽果檔 → ingest 補訓練 CSV
  install.py ledger --backup DIR [--board B]   # 核實賽果檔已換入，再重算受影響日子（鎖內核對舊數先寫）
  install.py restore --backup DIR        # 還原賽果檔、剔走今次加嘅 CSV 行、ROI 板嗰啲日子
只換計劃列明嘅 `## Race N` 段；舊段入面有名次嘅馬，新段一定要有而且名次一樣，否則停。
ingest 只喺暫存夾（淨係目標馬場嘅目標場次）同 CSV 副本上面跑，核對新行全部屬目標場、舊行不變先換正本。"""
import argparse,copy,csv,glob,hashlib,json,os,re,shutil,subprocess,sys,tempfile
from collections import defaultdict
from datetime import datetime,timezone
from pathlib import Path
REPO=Path('/Users/imac/wongchoi-scheduler'); AUD=REPO/'.agents/skills/au_racing/au_daily_auto'
sys.path[:0]=[str(REPO),str(REPO/'.agents/skills/shared_racing/scripts'),str(AUD)]
D=Path(os.path.expanduser('~/wt/logs/i409')); RS='Race_Results_Reflector.md'; PLAN=D/'plan.json'
BK=Path(os.path.expanduser('~/WongChoiData/WongChoiControl/handover'))
sha=lambda b: hashlib.sha256(b).hexdigest()
def secs(t):
    p=re.split(r'^## Race (\d+)[ \t]*$',t,flags=re.M); return p[0],{int(p[i]):p[i+1] for i in range(1,len(p),2)}
RX=r'^(\d+)(?:st|nd|rd|th)=?:\s*#(\d+)\s'
def rows(b): return {int(n):int(p) for p,n in re.findall(RX,b,re.M)}
def nline(b): return len(re.findall(r'^[^:\n#][^:\n]*:\s*#(?:\d+|\?)\s',b,re.M))
def clash(o,b):
    """舊名次衝突、重複馬號或者冇齊頭三 → 原因；冇問題 → None。"""
    a,z=rows(o),rows(b); bad={k:(v,z.get(k)) for k,v in a.items() if z.get(k)!=v}
    if bad: return f'舊名次衝突 {bad}'
    if len(z)!=len(re.findall(RX,b,re.M)): return '重複馬號'
    if not {1,2,3}<=set(z.values()) and sorted(v for v in z.values() if v)[:3] not in ([1,1,3],[1,2,2]): return '冇齊頭三'
def merged(old,new):
    h,s=secs(old); end=lambda x: x if not x or x.endswith('\n') else x+'\n'
    out={r:end(b) for r,b in s.items()}
    for r,b in new.items(): out[int(r)]='\n'+b.strip('\n')+'\n\n'
    t=end(h)+''.join(f'## Race {r}{out[r]}' for r in sorted(out)); t=t.rstrip('\n')+'\n'
    h2,z=secs(t); tgt={int(r) for r in new}
    if set(z)!=set(s)|tgt or h2.rstrip()!=h.rstrip(): raise ValueError('合併後場次唔齊')
    if any(z[r].rstrip()!=s[r].rstrip() for r in s if r not in tgt): raise ValueError('非目標場次變咗')
    return t
def atomic(p,b):
    fd,t=tempfile.mkstemp(dir=p.parent,prefix='.d28-')
    try:
        with os.fdopen(fd,'wb') as f: f.write(b); f.flush(); os.fsync(f.fileno())
        shutil.copymode(p,t) if p.exists() else os.chmod(t,0o644); os.replace(t,p)
    except BaseException:
        if os.path.exists(t): os.unlink(t)
        raise
def plan(arch,board):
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
            why=clash(o,b)
            if why: skip.append((m,r,why)); continue
            ch[r]=b
        if ch: out[m]={'old_sha':sha(raw),'races':ch}
    days=json.loads(board.read_text())['domains']['au']['days']
    PLAN.write_text(json.dumps({'meetings':out,'days':{m[:10]:days.get(m[:10]) for m in out},'skip':skip},ensure_ascii=False,indent=1))
    print('馬場',len(out),'場',sum(len(x['races']) for x in out.values()),'日',len({m[:10] for m in out})); print('唔換',skip)
    return 3 if skip else 0
def read_csv(p):
    with open(p,encoding='utf-8-sig',newline='') as f: r=csv.DictReader(f); x=list(r); return r.fieldnames,x
def write_csv(p,fields,x):
    import io
    b=io.StringIO(newline=''); w=csv.DictWriter(b,fieldnames=fields,extrasaction='ignore'); w.writeheader(); w.writerows(x)
    atomic(p,b.getvalue().encode('utf-8-sig'))
def staged_csv(arch,csvp,P,new,I):
    """喺暫存夾跑 ingest：每個目標馬場只留目標場次嘅賽果，其他賽前檔用連結。回 (欄, 舊行, 新行)。"""
    with tempfile.TemporaryDirectory(dir=D,prefix='stage-') as t:
        t=Path(t); (t/'arch').mkdir(); c=t/csvp.name; shutil.copy2(csvp,c)
        for m,x in P['meetings'].items():
            (t/'arch'/m).mkdir()
            for f in (arch/m).iterdir():
                if f.name!=RS: (t/'arch'/m/f.name).symlink_to(f.resolve())
            h,s=secs(new[m].decode()); (t/'arch'/m/RS).write_text(h+''.join(f'## Race {r}{s[r]}' for r in sorted(s) if str(r) in x['races']),encoding='utf-8')
        r=subprocess.run([sys.executable,I.__file__,'--archive-root',str(t/'arch'),'--results-csv',str(c),'--apply'],capture_output=True,text=True)
        print(r.stdout[-500:],r.stderr[-300:])
        if r.returncode: raise RuntimeError('ingest 失敗')
        _,a=read_csv(csvp); fields,b=read_csv(c)
    keep=[{k:v for k,v in x.items() if k in (a[0] if a else x)} for x in b[:len(a)]]
    if keep!=a: raise RuntimeError('CSV 舊行變咗')
    return fields,b[:len(a)],b[len(a):]
def main():
    ap=argparse.ArgumentParser(); ap.add_argument('cmd',choices=('plan','files','ledger','restore')); ap.add_argument('--root',type=Path); ap.add_argument('--csv',type=Path)
    ap.add_argument('--board',type=Path); ap.add_argument('--backup',type=Path); ap.add_argument('--wait',type=float,default=0); a=ap.parse_args()
    import au_betting as B, au_daily_schedule as S, wongchoi_roi as W
    sys.path.insert(0,str(REPO/'.agents/skills/au_racing/au_wong_choi_auto/scripts')); import au_results_ingest as I
    arch=(a.root or Path(S.ARCHIVE_ROOT)).resolve(); csvp=a.csv or Path(S.AU_RACING)/'AU_Historical_Raw_Race_Results.csv'
    board=a.board or W.ledger_path()
    if a.cmd=='plan': return plan(arch,board)
    if a.cmd in ('ledger','restore') and not (a.backup and (a.backup/'manifest.json').is_file()): print('❌ 要 --backup，而且要有 manifest.json'); return 2
    with S.single_run_lock(wait_seconds=a.wait) as ok:
        if not ok: print('❌ AU 排程揸住鎖'); return 2
        if a.cmd=='files': return files(arch,csvp,board,a,I)
        M=json.loads((a.backup/'manifest.json').read_text())
        return (ledger if a.cmd=='ledger' else restore)(arch,csvp,board,a.backup,M,B,W,I)
def files(arch,csvp,board,a,I):
    P=json.loads(PLAN.read_text()); new={}
    if P.get('skip'): print('❌ 計劃有衝突場次，停',P['skip']); return 3
    for m,x in P['meetings'].items():
        raw=(arch/m/RS).read_bytes()
        if sha(raw)!=x['old_sha']: print('❌ 正本同計劃唔同，停',m); return 3
        old=secs(raw.decode())[1]
        for r,b in x['races'].items():
            why=clash(old.get(int(r),''),b)
            if why: print('❌',m,r,why); return 3
        new[m]=merged(raw.decode(),x['races']).encode()
    csv_sha=sha(csvp.read_bytes()); fields,old_rows,added=staged_csv(arch,csvp,P,new,I)
    key=lambda day,track,race: (day,re.sub(r'[^a-z0-9]','',track.lower()),int(race))
    want={key(m[:10],re.match(r'\S+ (.+?) Race ',m)[1],r) for m,x in P['meetings'].items() for r in x['races']}
    got={key(r['Date'].strip(),r['Track'],r['Race']) for r in added}
    if not added or not got<=want: print('❌ 新行唔屬目標場',sorted(got-want)[:5]); return 3
    for c in ('Distance','Barrier','Weight','Jockey','Trainer'):
        if sum(bool((r.get(c) or '').strip()) for r in added)<.9*len(added): print('❌ 新行大量欠',c); return 3
    bk=(a.root.parent if a.root else BK)/f"d28-backup-{datetime.now():%Y%m%d-%H%M%S}"
    for m in new:
        (bk/'files'/m).mkdir(parents=True); shutil.copy2(arch/m/RS,bk/'files'/m/RS)
        if sha((bk/'files'/m/RS).read_bytes())!=P['meetings'][m]['old_sha']: raise RuntimeError('備份唔一致')
    shutil.copy2(csvp,bk/csvp.name); shutil.copy2(board,bk/'board.json')
    (bk/'manifest.json').write_text(json.dumps({'new_sha':{m:sha(b) for m,b in new.items()},'days':P['days'],'added':[list(I.result_identity(r)) for r in added]},ensure_ascii=False))
    print('備份',bk)
    for m,b in new.items(): atomic(arch/m/RS,b)
    with I.results_csv_lock(csvp):
        if sha(csvp.read_bytes())!=csv_sha: print('❌ CSV 中途變咗：賽果檔已換，CSV 未郁；查清再補'); return 4
        write_csv(csvp,fields,old_rows+added)
    print('CSV 加',len(added),'行，場',len(got)); return 0
def swap_days(W,board,frm,to):
    """同一把鎖內：板上每日都要等於 frm 先換做 to，其他旺財同日子唔郁。"""
    def update(data):
        e=data['domains']['au']; days=e['days']; bad=[d for d in to if days.get(d)!=frm[d]]
        if bad: raise RuntimeError(f'板上舊數變咗，停 {bad}')
        for d,v in to.items():
            if v is None: days.pop(d,None)
            else: days[d]=v
        upto={k:v for k,v in days.items() if (e.get('since') or '')<=k<=e['day']}
        old=copy.deepcopy(e['cumulative']); e.update(cumulative=W.add_rows(upto.values()),latest=upto.get(e['day'],W.make_row()),
            updated_at=datetime.now(timezone.utc).isoformat(timespec='seconds'))
        return (old,e['cumulative']),True
    return W.write_row(board,update)
def ledger(arch,csvp,board,bk,M,B,W,I):
    for m,h in M['new_sha'].items():
        if sha((arch/m/RS).read_bytes())!=h: print('❌ 賽果檔唔係換入後嘅版本，停',m); return 3
    todo={}
    for d in M['days']:
        fs=[arch/f.name if (arch/f.name).exists() else f for f in B._folders(d)]
        data=B.settle_data(d,folders=fs)
        if data and (data.get('sealed') or data.get('pending')): print('❌ 有封存／未結算，停',d); return 3
        todo[d]=W._row(B._roi_of(data),complete=False)
    shutil.copy2(board,bk/f'board-before-ledger-{datetime.now():%H%M%S}.json')
    old,now=swap_days(W,board,M['days'],todo); M['ledger']=todo; (bk/'manifest.json').write_text(json.dumps(M,ensure_ascii=False))
    print('累計',old,'→',now); return 0
def restore(arch,csvp,board,bk,M,B,W,I):
    src={m:bk/'files'/m/RS for m in M['new_sha']}
    if any(not p.is_file() for p in src.values()): print('❌ 備份唔齊'); return 2
    for m,p in src.items():
        if sha((arch/m/RS).read_bytes()) not in (M['new_sha'][m],sha(p.read_bytes())): print('❌ 賽果檔之後又改過，停',m); return 3
    if M.get('ledger'):
        days=json.loads(board.read_text())['domains']['au']['days']
        if any(days.get(d)!=v for d,v in M['ledger'].items()): print('❌ ROI 板嗰啲日子之後又改過，未郁任何嘢，停'); return 3
    for m,p in src.items(): atomic(arch/m/RS,p.read_bytes())
    drop={tuple(x) for x in M['added']}
    with I.results_csv_lock(csvp):
        fields,x=read_csv(csvp); y=[r for r in x if tuple(I.result_identity(r)) not in drop]; write_csv(csvp,fields,y)
    print('還原賽果檔',len(src),'；CSV 剔走',len(x)-len(y),'行')
    if M.get('ledger'): print('ROI 板',swap_days(W,board,M['ledger'],M['days'])); M.pop('ledger'); (bk/'manifest.json').write_text(json.dumps(M,ensure_ascii=False))
    print('⚠️ 如果更正清單已上線，要一齊退回，否則會少計 16 項'); return 0
if __name__=='__main__': sys.exit(main() or 0)
