"""One explicitly chosen old-dev card: replay saved PIT legs, never read settlements."""
import argparse,collections,json,math
from pathlib import Path
from audit import DEV_END,cutoff,read,sha,timestamp
from shadow import shadow_leg

def replay(day,root,inject=False):
 if day>'2026-10-28': raise ValueError('outside conservative dev window')
 analysis=root/'Wong Choi NBA Analysis'/f'{day} NBA Analysis'; c=cutoff(day); chosen={}
 for path in sorted((analysis/'_prediction_snapshots').glob('*/manifest.json')):
  m=read(path) or {}; t=timestamp(m.get('created_at'))
  if not t or t>c or m.get('target_date')!=day: continue
  for tag in m.get('game_tags') or []:
   if tag not in chosen or t>chosen[tag][0]: chosen[tag]=(t,path.parent,m)
 pairs={}
 ledger=root/'NBA_Market_Eval'/'ledger'/f'{day}.jsonl'
 for line in ledger.open():
  row=json.loads(line)
  if row.get('row_type')!='price_obs' or row.get('market')!='pts' or row.get('price_source')!='ou_two_way' or row.get('side')!='over': continue
  t=timestamp(row.get('captured_at')); rec=timestamp(row.get('recorded_at')); tip=timestamp(row.get('tip_off'))
  if not t or not rec or not tip or max(t,rec)>c or max(t,rec)>=tip:continue
  try:
   k=(row['game_tag'],row['player'],float(row['ou_line'])); o=float(row['price']); u=float(row['complement_price'])
  except (TypeError,ValueError,KeyError): continue
  if k[2]%1!=.5 or o<=1 or u<=1:continue
  if k not in pairs or t>pairs[k][0]:pairs[k]=(t,o,u,row.get('source_sha256'))
 output=[]
 for (tag,name,line),(captured,o,u,price_sha) in sorted(pairs.items()):
  item={'game':tag,'player':name,'line':line,'over':o,'under':u,'p_final':None, 'p_season':None,'p_shots':None,'p_injury':None,'market_no_vig':(1/o)/((1/o)+(1/u)),'minutes_m3':None,'minutes_interval':None,'expected_attempts':None}
  if tag not in chosen:
   item.update({'missing_reasons':['no_cutoff_snapshot']}); output.append(item); continue
  t,path,m=chosen[tag]; sc=path/f'Game_{tag}_Full_Analysis.md.market_legs.json'; report=path/f'Game_{tag}_Full_Analysis.md'
  s=read(sc) or {}; pkg=read(path/f'nba_game_data_{tag}.json') or {}
  hashes={f.get('name'):f.get('sha256') for f in m.get('files',[]) if isinstance(f,dict)}
  if not sc.exists() or not report.exists() or hashes.get(sc.name)!=sha(sc) or s.get('report_sha256')!=sha(report):
   item.update({'missing_reasons':['sidecar_integrity_unverified']}); output.append(item); continue
  legs=[v for v in s.get('legs',[]) if v.get('market')=='pts' and v.get('player')==name and v.get('side')=='over' and v.get('line')==line+.5]
  if len(legs)!=1:
   item.update({'missing_reasons':['p_final_not_unique_or_missing']}); output.append(item); continue
  old=legs[0]; team=old.get('team'); roster=(pkg.get('players') or {}).get(team) or []
  found=[p for p in roster if p.get('name')==name and p.get('player_id') is not None]
  if len(found)!=1:
   item.update({'missing_reasons':['player_id_not_unique_or_missing']}); output.append(item); continue
  pid=str(found[0]['player_id'])
  # Historical package has no timestamped M3 prediction/interval; never reconstruct from future data.
  inputs=[{'player_id':str(p['player_id'])} for p in roster if p.get('player_id') is not None]
  base={'player_id':pid,'team':team,'line':line,'p_final':old.get('p_final'),'over':o,'under':u}
  events=([{'player_id':pid,'status':'out','observed_at':(c.replace(microsecond=1)).isoformat()}] if inject else [])
  result=shadow_leg(base,inputs,events,c.isoformat(),{},False)
  item.update(result); item.update({'game':tag,'player':name,'model_id':old.get('probability_model_id'),
       'sidecar_schema':s.get('schema_version'),'snapshot_created_at':t.isoformat(),'price_captured_at':captured.isoformat(), 'price_matches_snapshot':bool(price_sha and price_sha==hashes.get(f'Sportsbet_Odds_{tag}.json')), 'baseline_semantics':'matched_integer_milestone_not_necessarily_ou_price'})
  output.append(item)
 return output

def main():
 ap=argparse.ArgumentParser(); ap.add_argument('--date',default='2026-10-28'); ap.add_argument('--data-root',type=Path,default=Path.home()/'WongChoiData'); ap.add_argument('--out',type=Path,required=True); a=ap.parse_args()
 orig=replay(a.date,a.data_root); later=replay(a.date,a.data_root,True)
 if orig!=later:raise AssertionError('late injection changed replay output')
 a.out.write_text(json.dumps({'date':a.date,'cutoff_utc':cutoff(a.date).isoformat(),'late_message_equal':True,'rows':orig},ensure_ascii=False,indent=2)+'\n')
 print('rows',len(orig),'p_final',sum(r.get('p_final') is not None for r in orig),'market_no_vig',sum(r.get('market_no_vig') is not None for r in orig),'p_season',sum(r.get('p_season') is not None for r in orig),'late equal',orig==later)
 print('missing',dict(collections.Counter(x for r in orig for x in r.get('missing_reasons',[]))))
if __name__=='__main__':main()
