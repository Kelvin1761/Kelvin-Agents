import sys,json,re,hashlib,csv,collections
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
sys.path.insert(0,str(Path.cwd()/'.agents/skills/shared_racing/race_reflector/scripts'))
from unified_reflector_core import select_prerace_snapshot
from wongchoi_paths import SnapshotArchiveOffline
root=Path('/Users/imac/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing'); db=root/'HKJC_Race_Results_Database/hkjc results 2026 27'; out=Path('/private/tmp/racing-stage0b'); stats=collections.Counter();weights=collections.Counter();draw=collections.Counter();compression=collections.Counter(); exclusions=collections.Counter(); details=[]
for p in sorted(root.glob('2026-*_*')):
 d=p.name[:10]
 if not ('2026-09-01'<=d<='2026-12-07'):continue
 rf=db/d/'full_day_results.json'
 if not rf.is_file(): exclusions['no_result_day']+=1;continue
 try:snap,created,post=select_prerace_snapshot(p,'hkjc')
 except (SnapshotArchiveOffline,OSError):exclusions['snapshot_offline']+=1;continue
 if not snap:exclusions['no_qualifying_prerace_snapshot']+=1;continue
 mf=json.loads((snap/'manifest.json').read_text()); hashes={x['name']:x['sha256'] for x in mf.get('files',[])}
 results=json.loads(rf.read_text());stats['meetings']+=1
 for rn,race in results.items():
  cards=list(snap.glob(f'* Race {rn} 排位表.md'));logic=snap/f'Race_{rn}_Logic.json'
  if len(cards)!=1 or not logic.is_file():exclusions['missing_card_or_logic']+=1;continue
  card=cards[0];b=card.read_bytes()
  if hashes.get(card.name)!=hashlib.sha256(b).hexdigest() or hashes.get(logic.name)!=hashlib.sha256(logic.read_bytes()).hexdigest():exclusions['hash_missing_or_mismatch']+=1;continue
  txt=b.decode();blocks=re.findall(r'^馬號:\s*(\d+)\s*\n(.*?)(?=^馬號:\s*\d+\s*$|\Z)',txt,re.M|re.S)
  def val(s,k):
   m=re.search(r'^'+k+r':[ \t]*([^\n]*)',s,re.M);return m.group(1).strip() if m else ''
  c={n:{'name':val(x,'馬名'),'code':val(x,'烙號'),'weight':val(x,'負磅'),'draw':val(x,'檔位')} for n,x in blocks}
  rr=race.get('results',[]);start={str(x['horse_no']):x for x in rr if re.fullmatch(r'\d+',str(x.get('draw','')).strip()) and re.fullmatch(r'\d+',str(x.get('actual_wt','')).strip()) and str(x.get('pos','')).strip().upper() not in ('WV','WD','SCR','VOID')}
  if not c or not start or len(c)!=len(blocks):exclusions['invalid_roster']+=1;continue
  common=set(c)&set(start); mismatch=[]
  for n in common:
   h=start[n]['horse_name']; code=re.search(r'\(([A-Z]\d+)\)',h); name=re.sub(r'\s*\([A-Z]\d+\)\s*$','',h).strip()
   if (c[n]['code'] and code and c[n]['code']!=code.group(1)) or c[n]['name']!=name:mismatch.append(n)
  if mismatch:exclusions['identity_conflict_race']+=1;continue
  stats['races']+=1; stats['card_runners']+=len(c);stats['actual_runners']+=len(start); stats['missing_card']+=len(set(start)-set(c));stats['card_not_started']+=len(set(c)-set(start));stats['races_different']+=set(c)!=set(start)
  for n in common:
   a=c[n]; z=start[n]
   try:weights[int(z['actual_wt'])-int(a['weight'])]+=1
   except ValueError:stats['weight_missing']+=1
   try:
    before=int(a['draw']);after=int(z['draw']);draw[after-before]+=1
    withdrawn=[int(c[x]['draw']) for x in set(c)-set(start) if c[x]['draw'].isdigit()]
    compressed=before-sum(v<before for v in withdrawn)
    compression[compressed-before]+=1
    stats['draw_compression_mismatch']+=after!=compressed
    stats['draw_compared']+=1
   except ValueError:stats['draw_missing']+=1
  details.append({'date':d,'race':rn,'snapshot':str(snap),'created':created.isoformat(),'first_post':post.isoformat(),'card':len(c),'started':len(start),'not_started':len(set(c)-set(start)),'missing_from_card':len(set(start)-set(c))})
with (out/'hk_coverage.csv').open('w',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(details[0]));w.writeheader();w.writerows(details)
print(json.dumps({'stats':stats,'weight_actual_minus_announced_lb':dict(sorted(weights.items())),'draw_result_minus_card':dict(sorted(draw.items())),'inferred_compacted_slot_minus_card':dict(sorted(compression.items())),'exclusions':exclusions},ensure_ascii=False,indent=2))
