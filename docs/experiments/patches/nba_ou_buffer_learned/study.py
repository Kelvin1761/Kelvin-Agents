"""Dev-only exploratory study. Never open a ledger outside the preregistered dates."""
import os
os.environ.update(OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1')
import contextlib, io, json, math
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logit
from scipy.interpolate import BSpline

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / 'nba_ou_review' / 'one_a_night.py'
ANALYZE = HERE.parent / 'nba_strategy' / 'analyze.py'
START, END = '2026-11-05', '2026-12-07'
SEED = 20261223
MARKETS = ('points', 'rebounds', 'assists', 'threes')


def is_push(actual, line):
    return actual == line


def load():
    # legs.py executes this exact shared loader prefix. Restrict BEFORE opening ledger.
    source = SOURCE.read_text().split("print('日',")[0]
    needle = "    day = led.stem; act = {}"
    assert source.count(needle) == 1
    source = source.replace(needle, "    day = led.stem\n    if not ('2026-11-05' <= day <= '2026-12-07'): continue\n    act = {}")
    ns = {'__file__': str(SOURCE), '__name__': '_dev_only_loader'}
    with contextlib.redirect_stdout(io.StringIO()):
        exec(compile(source, str(SOURCE), 'exec'), ns)
    # Load the existing helper definitions, not its CLI.
    an = {'__file__': str(ANALYZE), '__name__': '_analysis_helpers'}
    exec(compile(ANALYZE.read_text(), str(ANALYZE), 'exec'), an)
    from nba_engine import model
    rows, skipped = [], Counter(ns['skip'])
    grouped = defaultdict(list)
    for r in ns['rows']:
        if r['side'] == 'over':
            grouped[(r['day'], r['tag'], r['player'], r['market'])].append(r)
    for key, candidates in grouped.items():
        # Closest no-vig over probability to 50%; deterministic line tie-break.
        r = min(candidates, key=lambda x: (abs(x['p_fair'] - .5), x['ou_line']))
        skipped['alternative_lines'] += len(candidates)-1
        if is_push(r['actual'], r['ou_line']):
            skipped['push'] += 1; continue
        if r['buf'] is None:
            skipped['missing_projection'] += 1; continue
        mu = r['ou_line'] + r['buf']
        stat = an['_norm_market'](r['market'])
        sd = an['_nb_sd_for'](model, stat, mu)
        if not sd:
            skipped['missing_sd'] += 1; continue
        odds, side = ns['games'][(r['day'], r['tag'])]
        ratio = ns['signed_buffer'](r, side['legs'], require_ratio=True) is not None
        rows.append(dict(day=r['day'], market=stat, z=r['buf']/sd, raw=r['buf'],
                         y=int(r['actual'] > r['ou_line']), p=r['p_fair'],
                         over=r['price'], under=r['other_price'], ratio=ratio, model_over=r['p_model']))
    return rows, dict(skipped)


def spline_basis(z):
    # Integrals of nonnegative quadratic B-splines: cubic monotone I-spline basis.
    knots = np.array([-4., -4., -4., -2., -1., 0., 1., 2., 4., 4., 4.])
    x = np.clip(np.asarray(z), -4., 4.)
    n = len(knots)-3
    return np.column_stack([(lambda f: f(x)-f(-4.))(BSpline(knots, np.eye(n)[i], 2, extrapolate=False).antiderivative()) for i in range(n)])


def fit(rows, lam=1., feature='z', separate=True, spline=False):
    p = np.clip(np.array([r['p'] for r in rows]), 1e-5, 1-1e-5)
    y = np.array([r['y'] for r in rows]); z = np.array([r[feature] for r in rows])
    cats = np.array([('pts','reb','ast','fg3m').index(r['market']) for r in rows])
    # Nonnegative category slopes; penalty is deviations from their mean.
    X = np.column_stack([z * (cats == k) for k in range(4)]) if separate else z[:,None]
    if spline:
        X = spline_basis(z)
    offset = logit(p)
    def objective(t):
        eta = offset + t[0] + X @ t[1:]
        penalty = lam*np.sum((t[1:]-np.mean(t[1:]))**2) if separate and not spline else lam*np.sum(t[1:]**2)*.01
        return np.logaddexp(0, eta).sum()-y@eta+penalty
    res = minimize(objective, np.zeros(X.shape[1]+1), method='L-BFGS-B', bounds=[(None,None)]+[(0,None)]*X.shape[1], options={'maxiter':100})
    if not res.success: raise RuntimeError('fit failed: '+str(res.message))
    return res.x


def predict(rows,t,feature='z',separate=True,spline=False):
    z=np.array([r[feature] for r in rows]); p=np.clip([r['p'] for r in rows],1e-5,1-1e-5)
    if spline: X=spline_basis(z)
    elif separate: X=np.column_stack([z*np.array([r['market']==k for r in rows]) for k in ('pts','reb','ast','fg3m')])
    else: X=z[:,None]
    return expit(logit(p)+t[0]+X@t[1:])


def walk(rows, feature='z', separate=True, spline=False, select=True):
    days=sorted({r['day'] for r in rows}); out=[]; coeff=[]
    for day in days[10:]:
        tr=[r for r in rows if r['day']<day]; te=[r for r in rows if r['day']==day]
        if not te: continue
        # Inner forward validation on the final up-to-three training days.
        train_days=sorted({r['day'] for r in tr}); vals=train_days[-3:]
        scores=[]
        for lam in ([.1, 1., 10.] if select and separate and not spline else [1.]):
            loss=0.
            for vd in vals:
                a=[r for r in tr if r['day']<vd]; b=[r for r in tr if r['day']==vd]
                if not a: continue
                prob=np.clip(predict(b,fit(a,lam,feature,separate,spline),feature,separate,spline),1e-8,1-1e-8)
                yy=np.array([r['y'] for r in b]); loss+=float(np.sum(-yy*np.log(prob)-(1-yy)*np.log1p(-prob)))
            scores.append((loss,lam))
        lam=min(scores)[1]; t=fit(tr,lam,feature,separate,spline)
        null=fit(tr,1.,feature,False,False).copy(); null[1]=0
        # Null intercept must be fitted with slope fixed at zero.
        off=logit(np.clip([r['p'] for r in tr],1e-5,1-1e-5)); yy=np.array([r['y'] for r in tr])
        a=minimize(lambda x: np.logaddexp(0,off+x[0]).sum()-yy@(off+x[0]),[0.],method='BFGS').x[0]
        pp=predict(te,t,feature,separate,spline); qq=expit(logit(np.clip([r['p'] for r in te],1e-5,1-1e-5))+a)
        for r,p,q in zip(te,pp,qq):
            y=r['y']; p=np.clip(p,1e-8,1-1e-8); q=np.clip(q,1e-8,1-1e-8)
            out.append((day, float(-y*np.log(p)-(1-y)*np.log1p(-p)+y*np.log(q)+(1-y)*np.log1p(-q))))
        coeff.append((day,t.tolist(),lam))
    return out,coeff


def summary(out, draws=10000):
    groups=defaultdict(list)
    for day,x in out: groups[day].append(x)
    days=sorted(groups); sums=np.array([sum(groups[d]) for d in days]); counts=np.array([len(groups[d]) for d in days])
    if not days: return {'n':0,'days':0,'mean':None,'ci95':None}
    rng=np.random.default_rng(SEED); ix=rng.integers(0,len(days),(draws,len(days)))
    vals=sums[ix].sum(axis=1)/counts[ix].sum(axis=1)
    return {'n':int(sum(counts)), 'days':len(days), 'mean':float(sums.sum()/counts.sum()), 'ci95':np.quantile(vals,[.025,.975]).tolist()}


def descriptions(rows):
    out=[]
    for market in ('pts','reb','ast','fg3m'):
        for lo,hi,label in [(-float('inf'),0,'<0'),(0,.5,'0–0.5'),(.5,.9,'0.5–0.9'),(.9,1.5,'0.9–1.5'),(1.5,float('inf'),'≥1.5')]:
            # Direction = model probability, so signed buffer can be negative.
            selected=[]
            for r in rows:
                if r['market']!=market: continue
                # Source p_model is required for model direction; filled by load.
                direction=r['model_over'] >= .5
                signed=r['raw'] if direction else -r['raw']
                if lo<=signed<hi:
                    hit=r['y'] if direction else 1-r['y']; fair=r['p'] if direction else 1-r['p']; price=r['over'] if direction else r['under']
                    selected.append((hit,fair,hit*price-1))
            out.append({'market':market,'buffer':label,'n':len(selected),'hit':float(np.mean([x[0] for x in selected])) if selected else None,'fair':float(np.mean([x[1] for x in selected])) if selected else None,'roi':float(np.mean([x[2] for x in selected])) if selected else None})
    return out


def power(rows, repetitions=30):
    # Conditional independent Bernoulli simulation; preserves dates and observed covariates.
    rng=np.random.default_rng(SEED+1); result={}
    p=np.clip(np.array([r['p'] for r in rows]),1e-5,1-1e-5); z=np.array([r['z'] for r in rows])
    for b in (.1,.2,.3):
        n=0
        for i in range(repetitions):
            yy=rng.binomial(1,expit(logit(p)+b*z))
            simulated=[dict(r,y=int(y)) for r,y in zip(rows,yy)]
            o,_=walk(simulated)
            ci=summary(o)['ci95']
            n += ci is not None and ci[1]<0
        result[str(b)]={'passes':int(n),'simulations':repetitions,'power':n/repetitions}
        print('power',b,n,repetitions,flush=True)
    return result


def main():
    rows,skips=load(); counts=Counter(r['market'] for r in rows)
    print('日數',len({r['day'] for r in rows}),'線數',len(rows),'項目',dict(counts),'剔除',skips,flush=True)
    pw=power(rows)
    main_out,coef=walk(rows); first=summary(main_out)
    first['statistical_pass']=bool(first['ci95'] and first['ci95'][1]<0)
    first['verdict']=('underpowered_no_conclusion' if pw['0.2']['power']<.5 else ('pass' if first['statistical_pass'] else 'fail'))
    sensitivities={}
    ratio=[r for r in rows if r['ratio']]
    sensitivities['minutes_ratio_only']=summary(walk(ratio)[0])
    sensitivities['by_market']={m:summary(walk([r for r in rows if r['market']==m],separate=False)[0]) for m in ('pts','reb','ast','fg3m')}
    sensitivities['unscaled_buffer']=summary(walk(rows,feature='raw')[0])
    sensitivities['monotone_cubic']=summary(walk(rows,spline=True)[0])
    report={'sample':{'days':len({r['day'] for r in rows}),'lines':len(rows),'by_market':dict(counts),'excluded':skips},'power':pw,'first_stage':first,'last_training_coefficients':dict(zip(('pts','reb','ast','fg3m'),coef[-1][1][1:])),'sensitivities':sensitivities,'description':descriptions(rows),'second_stage':'not run' if not first['statistical_pass'] or pw['0.2']['power']<.5 else 'required_not_implemented','notes':['探索性研究；封存日期檔案未開啟','功效僅 30 次模擬，蒙地卡羅誤差大；假設各線賽果條件獨立，未模擬同日相關，功效可能高估','只有現成 sidecar 投影可用，缺失投影剔除','CI 為評估日聚類 percentile bootstrap；收縮由訓練日內向前驗證','沿用舊 loader 每日最早 production 快照；未獨立證實每場均為正式落注快照及賽前；主線只在已有可評分模型腿之中選，或遺漏更接近五五的原始盤。腿冇賽果按方向計、不可當線數。']}
    (HERE/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    lines=['# NBA 緩衝探索（只用 2026-11-05 至 12-07）','',f"樣本：{report['sample']['days']} 日、{len(rows)} 線；每項 {dict(counts)}；剔除 {skips}",'',f'功效：{pw}',f'第一關：{first}',f"各項斜率（最後評估日前訓練）：{report['last_training_coefficients']}",f'敏感度：{sensitivities}',f"第二關：{report['second_stage']}",'','| 項目 | 緩衝 | 線數 | 命中 | 去水市場 | 普通 ROI |','|---|---|---:|---:|---:|---:|']
    def fmt(v): return '—' if v is None else f'{v:.1%}'
    for d in report['description']:
        lines.append(f"| {d['market']} | {d['buffer']} | {d['n']} | {fmt(d['hit'])} | {fmt(d['fair'])} | {fmt(d['roi'])} |")
    lines.extend(['','限制：']+['- '+n for n in report['notes']])
    (HERE/'result.md').write_text('\n'.join(lines)+'\n')
    print('第一關', first, flush=True)
    if report['second_stage']=='required_not_implemented': raise RuntimeError('第二關符合條件但尚未實作；不可作完成報告')


if __name__=='__main__': main()
