import json,collections,math,pathlib,datetime
x=json.load(open('/private/tmp/nba_audit_dec18_results.json')); base=pathlib.Path.home()/'WongChoiData/Wong Choi NBA Analysis'; D=collections.defaultdict(list); coverage=collections.Counter();
def safe(p):
 try:return json.loads(p.read_text())
 except (OSError,ValueError):return {}
def add(k,hit,p=None):D[k].append((hit,p))
for typ in ('records','featured_records'):
 for row in x[typ]:
  day=row['day']; tag=row['game_tag']; snap=base/f'{day} NBA Analysis'/'_prediction_snapshots'/row['snapshot_id']; manifest=safe(snap/'manifest.json')
  if typ=='records' and (row.get('morning_update') or manifest.get('snapshot_role')!='production'):
   coverage['sgm_excluded_updated_or_nonproduction']+=1;continue
  if typ=='records' and row.get('tracking_kind')!='formal':coverage['sgm_excluded_research']+=1;continue
  coverage[typ+'_'+row['state']]+=1
  if row['state'] not in ('won','lost'):continue
  odds=safe(snap/f'Sportsbet_Odds_{tag}.json'); gl=odds.get('game_lines') or {}
  try:
   s=abs(float(gl['spread_away'])); spread='<5' if s<5 else '5–<10' if s<10 else '≥10'
  except (KeyError,TypeError,ValueError):spread='未知'
  sc=safe(snap/f'Game_{tag}_Full_Analysis.md.market_legs.json'); legs=sc.get('legs') or []
  for leg in row['legs']:
   if leg.get('state') not in ('won','lost'):continue
   market=(leg.get('market') or leg.get('stat') or '').lower(); market={'3pm':'fg3m','player pts':'pts','player reb':'reb','player ast':'ast','player 3pm':'fg3m'}.get(market,market)
   line=leg.get('line') if typ=='records' else math.ceil(leg['ou_line'])
   match=[v for v in legs if v.get('player')==leg.get('player') and v.get('market')==market and v.get('line')==line]
   ident=next((v.get('probability_model_id') for v in match if v.get('probability_model_id')),None) or 'unknown'
   if ':ms2m3:' in ident: ver='M3'
   elif ':ms2m2:' in ident:ver='M2'
   elif ':ms2:' in ident:ver='MS2'
   else:ver='其他／未知'
   phase=('C' if row.get('rule')=='banker-c-ms2-v1' else 'B2') if typ=='records' else ('11-30前' if day<'2026-11-30' else '11-30後')
   p=(leg.get('why') or {}).get('p_final') if typ=='records' else row.get('p_model')
   hit=leg['state']=='won';add((typ,phase,ver,'總計'),hit,p);add((typ,phase,ver,'讓分 '+spread),hit,p)
   if typ=='featured_records':add((typ,phase,ver,market+' '+str(leg.get('side'))),hit,p)
for key,v in sorted(D.items()):
 n=len(v);k=sum(a for a,b in v);z=1.95996398454;pp=k/n;den=1+z*z/n;mid=(pp+z*z/(2*n))/den;h=z*math.sqrt(pp*(1-pp)/n+z*z/(4*n*n))/den
 ps=[p for a,p in v if isinstance(p,(int,float)) and 0<=p<=1];print('|'.join(key),k,n,round(100*pp,1),round(100*(mid-h),1),round(100*(mid+h),1),'p',round(100*sum(ps)/len(ps),1) if ps else '-',len(ps))
print('COVERAGE',dict(coverage))
