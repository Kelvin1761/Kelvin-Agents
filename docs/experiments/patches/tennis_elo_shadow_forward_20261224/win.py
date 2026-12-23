import sys,json,math,sqlite3
from collections import defaultdict,Counter
src=open(__import__('pathlib').Path(__file__).with_name('tune_elo_backbone_4a3b667b.py')).read()
# 只攞純函數，唔行舊 import
import re
ns=dict(json=json,math=math,sqlite3=sqlite3,defaultdict=defaultdict); exec("import random\n"+"\n".join(l for l in src.split("\n") if re.match(r"^(BOOTSTRAP|SEED|HOLDOUT_START|N_BOOT)[A-Z_]* *=",l)),ns)
i=src.index('_HOLDOUT_SQL = """'); exec(src[i:src.index('"""',i+20)+3],ns)
for k in ("BOOTSTRAP_SEED","BOOTSTRAP_RESAMPLES","HOLDOUT_START"):
    m=re.search(rf"^{k} *(?::[^=]*)?= *(.+)$",src,re.M); ns[k]=eval(m[1].split("#")[0]) if m else {"BOOTSTRAP_SEED":20260826,"BOOTSTRAP_RESAMPLES":4000}[k]
print({k:ns[k] for k in ("BOOTSTRAP_SEED","BOOTSTRAP_RESAMPLES","HOLDOUT_START")})
def grab(n):
    i=src.index(f"def {n}("); j=src.find("\n\n\n",i); exec(compile("from __future__ import annotations\n"+src[i:j],n,"exec"),ns)
for n in ("paired_delta","load_holdout","_print_holdout","run_shadow_report"): grab(n)
ns['run_shadow_report']('/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db',sys.argv[1])
rows=ns['load_holdout']('/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db'); print(len(rows),Counter(str(r['match_date'])[:7] for r in rows))
import numpy as np
ns['HOLDOUT_START']='2026-10-09'; rows=ns['load_holdout']('/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db')
R=[]; miss=0
for r in rows:
    m=(json.loads(r['pricing_json'])['pricing'])['model']; s=m.get('shadow') or {}
    if s.get('player_a_probability') is None: miss+=1; continue
    R.append((r['match_date'],r['stored_pa'],float(s['player_a_probability']),r['market_pa'],r['y']))
d=np.array([x[0] for x in R]); p,q,k,y=(np.array([x[i] for x in R],float) for i in (1,2,3,4))
ll=lambda z:-(y*np.log(z)+(1-y)*np.log(1-z)); D=ll(q)-ll(p)
def ci(D,g):
    u=np.unique(g,return_inverse=True)[1]; t=np.bincount(u,D); n=np.bincount(u); i=np.random.default_rng(1).integers(0,len(n),(10000,len(n))); b=t[i].sum(1)/n[i].sum(1); return round(D.mean(),5),np.quantile(b,[.025,.975]).round(5)
print('冇影子',miss,'有',len(R),'日數',len(set(d)),'按日聚類',ci(D,d))
for m in sorted({x[:7] for x in d}): z=np.char.startswith(d.astype(str),m); print(m,z.sum(),D[z].mean().round(5),'Brier',((q-y)**2-(p-y)**2)[z].mean().round(5))
print('平均郁',abs(p-q).mean().round(4),'P95',np.quantile(abs(p-q),.95).round(3),'換邊',((p>.5)!=(q>.5)).mean().round(3)); f=(p>.5)!=(q>.5); print('換邊嘅場',f.sum(),'正式中',((p>.5)==y)[f].mean().round(3),'新版中',((q>.5)==y)[f].mean().round(3)); print('全部揀中',((p>.5)==y).mean().round(4),((q>.5)==y).mean().round(4))
g=(np.log(k/(1-k)))
def fit(X):
    b=np.zeros(X.shape[1])
    for _ in range(40): e=1/(1+np.exp(-X@b)); b+=np.linalg.solve((X*(e*(1-e))[:,None]).T@X,X.T@(y-e))
    return b
L=lambda z:np.log(z/(1-z)); print('市場以外比重 正式',fit(np.column_stack([L(p),g])).round(3),'新版',fit(np.column_stack([L(q),g])).round(3))
