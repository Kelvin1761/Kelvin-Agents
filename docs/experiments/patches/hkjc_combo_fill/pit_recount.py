import csv,json,glob,re,os,collections
R=os.path.expanduser('~/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing')
C=R+'/HKJC_Race_Results_Database'
st=collections.Counter()
for s in('24_25','25_26'):
    for r in csv.DictReader(open(f'{C}/comprehensive_stats/{s}/general_pre_race_priors/jockey_trainer_combo_priors.csv',encoding='utf-8-sig')): st[r['Jockey'],r['Trainer']]+=int(r['Starts'])
runs=[]
for f in glob.glob(C+'/hkjc results 2026 27/*/full_day_results.json'):
    for x in json.load(open(f)).values():
        if isinstance(x,dict):
            for h in x.get('results') or []:
                runs.append((x['racedate'],h['jockey'],h['trainer']))   # 只用身份，唔讀名次／賠率
print('runs',len(runs))
def cnt(d): 
    c=collections.Counter(st)
    for a,j,t in runs:
        if a<d: c[j,t]+=1
    return c
clean=lambda s: re.sub(r'\s*\(.*?\)|\s','',s or '')
for folder in sorted(glob.glob(R+'/2026-1[012]-*_*')):
    d=os.path.basename(folder)[:10]
    if d not in('2026-10-11','2026-11-29','2026-12-02','2026-12-06','2026-12-09','2026-12-13','2026-12-16','2026-12-20'): continue
    c=cnt(d); tab=collections.Counter(); ex=[]
    for f in glob.glob(folder+'/Race_*_Logic.json'):
        for h in json.load(open(f)).get('horses',{}).values():
            pa=h.get('python_auto') or {}
            if not pa.get('feature_scores'): continue
            adj=pa.get('adjustments') or []
            if not adj:
                def w(o):
                    if isinstance(o,dict):
                        if o.get('factor'): adj.append(o)
                        for v in o.values(): w(v)
                    elif isinstance(o,list):
                        for v in o: w(v)
                w(pa)
            has=any(a.get('factor')=='騎練組合' for a in adj if isinstance(a,dict))
            j,t=clean(h.get('jockey')),clean(h.get('trainer')); n=c[j,t]
            k='<10' if n<10 else '10-39' if n<40 else '40+'
            tab[k,has]+=1
            if n>=10 and not has: ex.append((os.path.basename(f),h.get('horse_name'),j,t,n))
    print(d,dict(tab)); print('   ',ex[:8])
