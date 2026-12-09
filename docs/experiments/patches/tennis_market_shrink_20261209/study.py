# 注意：依賴嘅 tennis_wc.select.shrink_evidence（報價早過定價時間檢查）已隨 shadow 一齊剷走（Opus 2026-12-09）；重跑要喺分支 terra-tennis-shrink-20261209 第一個 r2 狀態還原。
import sqlite3,pathlib,json,collections,math
from tennis_wc.select.featured import _utc,FAMILIES
from tennis_wc.select.shrink_evidence import quote_before_price
from tennis_wc.pricing.families import family_for_market
p=pathlib.Path.home().joinpath('.wongchoi_tennis_db').read_text().strip(); c=sqlite3.connect(f'file:{p}?mode=ro',uri=True);c.row_factory=sqlite3.Row
rows=c.execute("select p.* from prop_tracker p join matches m on m.id=p.match_id where p.match_date between '2026-11-06' and '2026-11-30' and p.result_status in ('WON','LOST') and p.priced_at is not null and p.pricing_evidence_json is not null and p.is_point_in_time=1 and coalesce(m.fixture_status,'')!='DISPUTED'").fetchall()
cnt=collections.Counter(); used=[]
for r in rows:
 try:
  e=json.loads(r['pricing_evidence_json']); q=e['quote']; t=_utc(r['priced_at']); st=_utc(e['fixture']['start_time_utc']); qt=_utc(q['fetched_at']); fam=family_for_market(r['market_key'],r['feed_market_name']); o=float(q['odds']); fair=float(r['market_prob_fair']); model=float(r['model_prob_raw'])
  assert e['version']==1 and e['quote_status']=='OBSERVED' and quote_before_price(q['fetched_at'],r['priced_at'],e['fixture']['start_time_utc']) and o>1 and 0<fair<1 and 0<model<1 and fam in FAMILIES
  peers=c.execute('select * from market_odds_snapshots where raw_response_id=? and match_id=? and market_key=? and market_name=? and selection_name!=? and bookmaker=? and source_provider=?', (q['raw_response_id'],q['match_id'],q['market_key'],q['market_name'],q['selection_name'],q['bookmaker'],q['source_provider'])).fetchall()
  good=[]
  for x in peers:
   other=float(x['odds']); xt=_utc(x['fetched_at']); a=q['line']; b=x['line']; lineok=(a is None and b is None) or (a is not None and b is not None and (abs(float(a)+float(b))<1e-8 if 'handicap' in fam else abs(float(a)-float(b))<1e-8))
   if other>1 and lineok and xt and quote_before_price(x['fetched_at'],r['priced_at'],e['fixture']['start_time_utc']) and abs((1/o)/(1/o+1/other)-fair)<0.00011: good.append(x)
  if len(good)!=1: cnt['peer_'+str(len(good))]+=1;continue
  cnt['accepted']+=1; used.append((r, fam, o, fair, model))
 except (ValueError,KeyError,TypeError,AssertionError,OverflowError):cnt['bad']+=1
print('counts',cnt,'matches',len(set(r['match_id'] for r, *_ in used)))
for w in [i/10 for i in range(11)]:
 def trans(x,f):
  logit=lambda p:math.log(p/(1-p)); z=w*logit(x)+(1-w)*logit(f);return 1/(1+math.exp(-z))
 ps=[trans(x,f) for r,fam,o,f,x in used]; loss=sum(-math.log(p if r['result_status']=='WON' else 1-p) for p,(r,*_) in zip(ps,used))/len(used);print(w,loss)

# Descriptive grid; hypothetical one-pass selection, not a replay of publication.
import numpy as np
from tennis_wc.pricing.families import is_value_selection, value_profile_for_family
from tennis_wc.select.featured import meets_formal_profile, _live_quality
D=sorted(set(r['match_date'] for r, *_ in used)); folds=np.array_split(D,5)
print('folds', [(f[0],f[-1]) for f in folds])
Y=np.array([int(r['result_status']=='WON') for r, *_ in used]); M=np.array([m for r,fam,o,f,m in used]); F=np.array([f for r,fam,o,f,m in used]); O=np.array([o for r,fam,o,f,m in used]); match_ids=np.array([r['match_id'] for r,*_ in used]); days=np.array([r['match_date'] for r,*_ in used])
logit=lambda p:np.log(np.clip(p,0.0001,0.9999)/(1-np.clip(p,0.0001,0.9999)))
results={}
for i in range(11):
 w=i/10; p=1/(1+np.exp(-(w*logit(M)+(1-w)*logit(F)))); ll=-(Y*np.log(p)+(1-Y)*np.log(1-p)); bs=(p-Y)**2
 picks=[]
 for day in D:
  best={}
  for j,(r,fam,o,f,m) in enumerate(used):
   if r['match_date']!=day: continue
   edge=p[j]-f; ev=p[j]*o-1
   if is_value_selection(p[j],f,o,value_profile_for_family(fam)) and meets_formal_profile(r['market_key'],p[j],p[j],o,_live_quality(r['pricing_evidence_json']),edge,ev):
    k=(edge,ev,o); mid=r['match_id']
    if mid not in best or k>best[mid][0]: best[mid]=(k,j)
  picks.extend(j for _,j in sorted(best.values(),reverse=True)[:10])
 pnl=sum((O[j]-1 if Y[j] else -1) for j in picks)
 results[w]=(ll,bs,p,picks,pnl)
 print('grid',w,'ll',round(ll.mean(),6),'brier',round(bs.mean(),6),'gap_market',round(np.mean(abs(p-F)),6),'picks_proxy',len(picks),'pnl_proxy',round(pnl,3))
print('fold ll')
for fold in folds:
 mask=np.isin(days,fold)
 print(str(fold[0]),str(fold[-1]),int(mask.sum()),[round(results[i/10][0][mask].mean(),5) for i in range(11)])
for k in range(1,5):
 mask=np.isin(days,np.concatenate(folds[:k])); best=min((i/10 for i in range(11)),key=lambda w:(results[w][0][mask].mean(),-w))
 print('walk',k+1,'train_w',best,'test_ll',round(results[best][0][np.isin(days,folds[k])].mean(),6))
# Paired match-cluster percentile bootstrap for chosen w=0 vs baseline w=1.
rng=np.random.default_rng(20260826); ids=np.unique(match_ids); inv=np.searchsorted(ids,match_ids); n=np.bincount(inv); diffs=[]
for arr in (results[0.0][0]-results[1.0][0],results[0.0][1]-results[1.0][1]):
 sums=np.bincount(inv,weights=arr); boot=[]
 for _ in range(4000):
  ix=rng.integers(0,len(ids),len(ids)); boot.append(sums[ix].sum()/n[ix].sum())
 diffs.append((float(arr.mean()),*map(float,np.quantile(boot,[.025,.975]))))
print('paired chosen-minus-original LL,Brier',diffs)
counts=collections.Counter((r['match_date'],fam) for r,fam,*_ in used)
print('day_family',sorted((d,f,n) for (d,f),n in counts.items()))
# Compare selected strategies on the same resampled matches (proxy total P/L).
base_pick_pnl = np.zeros(len(ids))
for j in results[1.0][3]:
    base_pick_pnl[inv[j]] += O[j] - 1 if Y[j] else -1
rng = np.random.default_rng(20260826)
boot_pnl = []
for _ in range(4000):
    ix = rng.integers(0, len(ids), len(ids))
    boot_pnl.append(-base_pick_pnl[ix].sum())
print('paired proxy pnl chosen-minus-original', float(base_pick_pnl.sum() * -1),
      *map(float, np.quantile(boot_pnl, [.025, .975])))
