#!/usr/bin/env python3
"""Pre-registered dev-only price-blind selection and dividend settlement."""
import gzip, importlib.util, itertools, json, re, sys
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[4]
OUT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-exotic-paper-roi-20261216')
RAW = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/raw/results')
def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
ex = module('ex', ROOT/'docs/experiments/patches/hkjc_exotic_prob/run.py')
div = module('div', ROOT/'.agents/skills/hkjc_racing/hkjc_race_extractor/scripts/hkjc_exotic_dividends.py')

def select():
    races, rejects = ex.b2.load()
    fits = {x['date']: x for x in map(json.loads, (OUT.parent/'hkjc-exotic-prob-20261216/fits.jsonl').read_text().splitlines())}
    rows = []
    for r in races:
        if ex.b2.season(r['date']) < 2021: continue
        fit = fits[r['date']]
        if fit['fit_until'] >= r['date']: raise ValueError('future fit')
        ids = [int(x) for x in r['ids']]
        f = ex.mp.win_probs(r['x'], fit['beta_win'])
        target = ex.project_top3(ex.mp.top3_probs(r['x'], fit, 'hkjc'), f)
        order, b = ex.joint(f, fit['lambda2'], fit['lambda3'])
        p = ex.ipf(order, b, f, target)
        pairs = list(itertools.combinations(range(r['n']), 2))
        ranked = sorted(range(r['n']), key=lambda i: (-r['x'][i], ids[i]))
        baseline = [tuple(sorted((ids[a], ids[b]))) for a,b in itertools.combinations(ranked[:3], 2)]
        selections = {}
        for market in ('QIN','QPL'):
            values = []
            for a,b in pairs:
                mask = (((order[:,0]==a)&(order[:,1]==b))|((order[:,0]==b)&(order[:,1]==a))) if market == 'QIN' else (np.any(order==a,axis=1)&np.any(order==b,axis=1))
                values.append((float(p[mask].sum()), tuple(sorted((ids[a],ids[b])))))
            values.sort(key=lambda x:(-x[0],x[1]))
            selections[market] = {**{f'model{k}':[v[1] for v in values[:k]] for k in (1,3,5)}, 'rank2':[baseline[0]], 'rank3':baseline}
        rows.append(dict(date=r['date'], race=r['key'][1], actual=[ids[i] for i in r['order']], selections=selections))
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/'selections.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    print('selections frozen',len(rows),'rejects',dict(rejects),flush=True)

def settle():
    rows = [json.loads(x) for x in (OUT/'selections.jsonl').read_text().splitlines()]
    records = []; counts = defaultdict(Counter)
    for r in rows:
        season=str(ex.b2.season(r['date'])); path=RAW/f"{r['date']}_{r['race']}.html.gz"
        for market in ('QIN','QPL'): counts[(season,market)]['eligible']+=1
        try:
            with gzip.open(path,'rt',encoding='utf8') as h: pools=div.parse_html(h.read())
        except (OSError, UnicodeError, ValueError):
            for market in ('QIN','QPL'): counts[(season,market)]['missing_or_parse']+=1
            continue
        for market in ('QIN','QPL'):
            try:
                entries=pools[market]; payouts={}
                for entry in entries:
                    match=re.fullmatch(r'\s*(\d+)\s*[,\-–]\s*(\d+)\s*', entry['combination'])
                    if not match or not entry['dividend_hkd_per_10'] or entry['dividend_hkd_per_10'] <= 0: raise ValueError('nonstandard payout')
                    pair=tuple(sorted(map(int,match.groups())))
                    if pair in payouts: raise ValueError('duplicate')
                    payouts[pair]=entry['dividend_hkd_per_10']
                actual=r['actual']; expected={tuple(sorted(p)) for p in itertools.combinations(actual[:2] if market=='QIN' else actual,2)}
                if set(payouts)!=expected: raise ValueError('incomplete or nonstandard result')
            except (KeyError, ValueError, TypeError):
                counts[(season,market)]['nonstandard_or_missing_pool']+=1; continue
            counts[(season,market)]['settled']+=1
            for arm, bets in r['selections'][market].items():
                values=[payouts.get(tuple(pair),0) for pair in bets]
                records.append(dict(date=r['date'],season=season,market=market,arm=arm,bets=len(bets),hits=sum(v>0 for v in values),returns=sum(values)))
    rng=np.random.default_rng(20261216); summary={}
    for group in ('all','2021','2022','2023'):
        for market in ('QIN','QPL'):
            for arm in ('model1','model3','model5','rank2','rank3'):
                subset=[x for x in records if (group=='all' or x['season']==group) and x['market']==market and x['arm']==arm]
                days=defaultdict(lambda:np.zeros(2))
                for x in subset: days[x['date']]+= [x['bets']*10,x['returns']]
                a=np.array(list(days.values())); sample=a[rng.integers(0,len(a),(2000,len(a)))].sum(axis=1)
                stake=a[:,0].sum(); ret=a[:,1].sum()
                summary[f'{group}/{market}/{arm}']=dict(races=len(subset),days=len(a),bets=sum(x['bets'] for x in subset),hits=sum(x['hits'] for x in subset),roi=ret/stake-1,ci=np.percentile(sample[:,1]/sample[:,0]-1,[2.5,97.5]).tolist())
    (OUT/'settled.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in records))
    (OUT/'summary.json').write_text(json.dumps(dict(coverage={'/'.join(k):dict(v) for k,v in counts.items()},summary=summary),indent=2)+'\n')
    print(json.dumps(dict(coverage={'/'.join(k):dict(v) for k,v in counts.items()},summary=summary),indent=2),flush=True)

if __name__=='__main__':
    if sys.argv[1:] == ['select']: select()
    elif sys.argv[1:] == ['settle']: settle()
    else: raise SystemExit('use select then settle')
