#!/usr/bin/env python3
"""Descriptive season blocks with v5 calibration and day-bootstrap CI."""
import json, sys
from collections import defaultdict
from pathlib import Path
import numpy as np
import run as pre
sys.path.insert(0,str(pre.ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
import hkjc_replay_compare_v5 as v

def main(base,cand,out):
    pre.inspect(base); B=v.load(base); C=v.load(cand); keys=sorted(set(B)&set(C)); result={}
    for s in (2021,2022,2023):
        train=[k for k in B if v.season(B[k]['date'])<s]
        pb=v.fit([B[k] for k in train]); pc=v.fit([C[k] for k in train])
        day=defaultdict(list)
        for k in v.dev_scored_keys(B,keys):
            if v.season(B[k]['date'])!=s: continue
            lb,n=v.ll(B[k],pb); lc,_=v.ll(C[k],pc)
            day[B[k]['date']].append((lc-lb,n))
        sums=np.array([np.sum(day[d],axis=0) for d in sorted(day)])
        rng=np.random.default_rng(0); boot=[]
        for _ in range(2000):
            q=sums[rng.integers(0,len(sums),len(sums))].sum(axis=0); boot.append(q[0]/q[1])
        result[s]={'races':sum(len(x) for x in day.values()),'days':len(day),'delta':sums[:,0].sum()/sums[:,1].sum(),'ci95':np.percentile(boot,[2.5,97.5]).tolist()}
    Path(out).write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
if __name__=='__main__': main(*sys.argv[1:])
