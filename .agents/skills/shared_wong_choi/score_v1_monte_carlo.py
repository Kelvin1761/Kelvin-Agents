"""Exploratory dev-only structure simulation; Colab input /content/dev.json."""
import copy
import json
import math
import os
import sys
import types
from collections import defaultdict
from pathlib import Path
from statistics import NormalDist
import numpy as np

sys.path.insert(0, '/content/repo/.agents/skills/shared_wong_choi')
# The simulation never invokes split/pack I/O; avoid importing machine-specific paths.
sys.modules['learning_split'] = types.ModuleType('learning_split')
import dev_judge


def run(pack, repetitions=200):
    rng=np.random.default_rng(20261215)
    source=pack['records']
    allowed={r['date'] for r in source}
    days=sorted(allowed)
    proposal={'domain':pack['domain'], 'field':'ability', 'condition':{}, 'comparator':{'op':'gt','value':'同場賽前中位數'}, 'direction':'model_under'}
    alpha=.0125
    output=[]
    for gamma in (0., -.05, .05, -.10, .10, -.20, .20):
        hits=0; infos=[]
        for rep in range(repetitions):
            # Common day shock and AR(1) drift induce within-day dependence and
            # serial dependence. Null is mean-zero marginal gamma, not symmetry.
            shocks={}; drift=0.
            for day in days:
                drift=.8*drift+rng.normal(0,.04)
                shocks[day]=drift+rng.normal(0,.12)
            records=copy.deepcopy(source)
            for race in records:
                rows=race['rows']; vals=[r.get('ability',r.get('raw')) for r in rows]
                if len(rows)<2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in vals): continue
                a=np.array(vals); z=(a-a.mean())/a.std() if a.std() else np.zeros(len(a))
                x=a>np.median(a)
                logits=.5*z+(gamma+shocks[race['date']])*x
                prob=np.exp(logits-logits.max()); prob/=prob.sum()
                winner=int(rng.choice(len(rows),p=prob))
                for i,row in enumerate(rows):
                    row['ability']=float(a[i]); row['pos']=1 if i==winner else 2
            fitted=dev_judge.walk_forward_probabilities(records,allowed_dates=allowed)
            candidates, pre=dev_judge.score_preflight(fitted,proposal,alpha)
            scores=defaultdict(float)
            for race,mask,m in candidates:
                w=next(i for i,row in enumerate(race['rows']) if row['pos']==1)
                scores[race['date']]+=int(mask[w])-m
            p=dev_judge.wild_score_pvalue([scores[d] for d in sorted(scores)],9999,20261215+rep)
            hits+=p<=alpha; infos.append(pre['information'])
        information=float(np.mean(infos)); rate=hits/repetitions
        theoretical=NormalDist().cdf(gamma*math.sqrt(information)-NormalDist().inv_cdf(1-alpha))
        output.append({'gamma':gamma,'repetitions':repetitions,'hits':hits,'empirical_rate':rate,'mc_se':math.sqrt(rate*(1-rate)/repetitions),'information_mean':information,'theoretical_independent':theoretical})
        print(json.dumps(output[-1]),flush=True)
    return output


if __name__=='__main__':
    path=Path(os.environ.get('DEV_PACK','/content/dev.json'))
    result=run(json.loads(path.read_text()),int(os.environ.get('REPETITIONS','200')))
    Path(os.environ.get('OUTPUT','/content/score-v1-mc.json')).write_text(json.dumps({'exploratory':True,'day_shock_sd':.12,'drift_ar':.8,'drift_innovation_sd':.04,'results':result},indent=2)+'\n')
