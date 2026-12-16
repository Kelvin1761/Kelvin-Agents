#!/usr/bin/env python3
"""Run unmodified market ruler with an odds index built only from dev day files."""
import json, sys
from pathlib import Path
import run as pre
sys.path.insert(0, str(pre.ROOT / '.agents/skills/shared_racing/scripts'))
sys.path.insert(0, str(pre.ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
import market_ruler as m
import hkjc_history_replay_pit as pit

def odds():
    found, duplicate = {}, set()
    for path in sorted(pit.OLD_DIR.glob('*.json')):
        day=path.stem
        if not '2020-09-01' <= day <= '2024-07-31': continue
        data=json.loads(path.read_text(encoding='utf8'))
        for race_key,race in data.items():
            if not isinstance(race,dict): continue
            header=pit.bcs.race_header(race)
            for row in race.get('results',[]):
                r=pit.bcs.result_row(day,race_key,race,row,header)
                if r is None or any(r.get(k) is None for k in ('Odds','Rank','RaceNo')): continue
                try: k=(day,str(r['Venue']),int(r['RaceNo']),int(r['Rank'])); price=float(r['Odds'])
                except (ValueError,TypeError): continue
                if k in found: duplicate.add(k)
                found[k]=price
    for k in duplicate: found.pop(k,None)
    return found

def main(base,cand,out):
    pre.inspect(base)
    m._HK_ODDS=odds()
    b=m.load_hkjc(base); c=m.load_hkjc(cand)
    if any(not '2020-09-01'<=r['date']<='2024-07-31' for r in b+c): raise ValueError('outside dev')
    result={}
    for name,window in [('dev',('2020-09-01','2024-07-31')),('later_three_seasons',('2021-09-01','2024-07-31'))]:
        result[name]=m.evaluate(b,c,price_key='sp',since=m.SINCE.get('hkjc'),score_window=window)
    Path(out).write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__': main(*sys.argv[1:])
