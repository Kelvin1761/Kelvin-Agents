#!/usr/bin/env python3
"""Market ruler gap, dev-only odds and identical paired races."""
import json,sys
from pathlib import Path
import screen
sys.path.insert(0,str(screen.ROOT/'docs/experiments/patches/hkjc_benter_b1'))
import market_dev
import market_ruler as m
m._HK_ODDS=market_dev.odds()
b=m.load_hkjc(screen.BASE)
rb,sk=m.prepare(b,price_key='sp')
result={}
for arm in ('J','F','JF'):
 c=m.load_hkjc(screen.OUT/f'{arm}.jsonl'); rc,sc=m.prepare(c,price_key='sp'); cm={r['key']:r for r in rc}
 pairs=[(r,cm[r['key']]) for r in rb if r['key'] in cm and r['sig']==cm[r['key']]['sig']]
 B=[x for x,y in pairs]; C=[y for x,y in pairs]; gb=m.gap_to_market(B); gc=m.gap_to_market(C)
 vals=[None if x is None or y is None or not '2021-09-01'<=r['date']<='2024-07-31' else y-x for r,x,y in zip(B,gb,gc)]
 result[arm]={'paired_races':len(pairs),'skipped_base':sk,'skipped_candidate':sc,'gap_change':m.summarise(B,vals),'fit_failures':list(m.FIT_FAILURES)}
(screen.OUT/'market.json').write_text(json.dumps(result,indent=2)); print(json.dumps(result,indent=2))
