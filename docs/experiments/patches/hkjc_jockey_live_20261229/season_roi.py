# -*- coding: utf-8 -*-
import csv,json,glob,os,re,collections,numpy as np
H=os.path.expanduser('~/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing/')
nm=lambda s:re.sub(r'\s|\(.*?\)','',s or '')
P=[];keys=collections.Counter();F=['form_score','speed_score','class_score','jockey_score','trainer_score','draw_score','distance_score','weight_score','formline_strength_score']
for m in sorted(glob.glob(H+'2026-09-*')+glob.glob(H+'2026-1[0-2]-*')):
    n=os.path.basename(m); g=glob.glob(m+'/*全日賽果.json')
    if n.startswith('2026-10-07') or not g: continue
    for k,r in json.load(open(g[0])).items():
        f=f'{m}/Race_{k}_Auto_Scoring.csv'
        if not os.path.exists(f) or not isinstance(r,dict) or not r.get('results'): continue
        res={str(x['horse_no']):x for x in r['results'] if re.match(r'\d+',str(x['pos']))}
        rows=[x for x in csv.DictReader(open(f,encoding='utf-8-sig')) if x['horse_number'] in res]
        rows.sort(key=lambda x:-float(x.get('official_ranking_score') or x['ability_score']))
        dv=r.get('dividends') or {}; keys.update(dv.keys()); pla={str(z['combination']):float(z['dividend_hkd_per_10'])/10 for z in dv.get('PLA') or dv.get('PLACE') or []}
        fm={c:np.mean([float(x[c]) for x in rows]) for c in F}
        for i,x in enumerate(rows[:2]):
            q=res[x['horse_number']]; pos=int(re.match(r'\d+',q['pos'])[0]); o=float(q['win_odds']); fav=1+sum(float(z['win_odds'])<o for z in res.values())
            P.append(dict(d=n[:10],v=n[11:],r=int(k),j=nm(q['jockey']),h=x['horse_name'],rk=i+1,pos=pos,o=o,fav=fav,w=(o if pos==1 else 0)-1,p=pla.get(x['horse_number'],0)-1 if pla else None,dif={c:float(x[c])-fm[c] for c in F}))
print(dict(keys)); rng=np.random.default_rng(1)
def show(t,S):
    if not S: return
    w=np.array([x['w'] for x in S]); p=np.array([x['p'] for x in S if x['p'] is not None]); ci=lambda a:np.percentile(rng.choice(a,(4000,len(a))).mean(1),[2.5,97.5])*100
    print(f"{t}: {len(S)}注 頭馬{sum(x['pos']==1 for x in S)} 第二{sum(x['pos']==2 for x in S)} 入位{np.mean([x['pos']<=3 for x in S]):.1%}｜獨贏ROI {w.mean()*100:+.1f}% [{ci(w)[0]:+.0f},{ci(w)[1]:+.0f}] {w.sum():+.1f}u"+(f"｜位置ROI {p.mean()*100:+.1f}% [{ci(p)[0]:+.0f},{ci(p)[1]:+.0f}] {p.sum():+.1f}u" if len(p) else '')+f"｜賠率中位 {np.median([x['o'] for x in S])} 熱門次序均 {np.mean([x['fav'] for x in S]):.1f}")
show('全部頭二選',P)
for j in('艾道拿','艾兆禮','奧爾民','潘頓','何澤堯','麥文堅','袁幸堯','田泰安'): show(j,[x for x in P if x['j']==j])
for j in('艾道拿','艾兆禮'):
    S=[x for x in P if x['j']==j]
    print(j,'點解上頭二（比同場平均高幾多）',{c[:-6]:round(np.mean([x['dif'][c] for x in S]),1) for c in F})
    show('  9–10月',[x for x in S if x['d']<'2026-11']); show('  11–12月',[x for x in S if x['d']>='2026-11']); show('  首選',[x for x in S if x['rk']==1]); show('  次選',[x for x in S if x['rk']==2])
print('全部頭二選平均',{c[:-6]:round(np.mean([x['dif'][c] for x in P]),1) for c in F})
