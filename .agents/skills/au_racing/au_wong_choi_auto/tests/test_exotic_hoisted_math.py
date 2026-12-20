"""Synthetic equality checks against the pre-hoist implementations."""
from datetime import date
import itertools
import math
from pathlib import Path
import sys

import numpy as np
import pytest

REPO=Path(__file__).resolve().parents[5]
sys.path.insert(0,str(REPO/'.agents/skills/au_racing/au_wong_choi_auto/scripts'))
sys.path.insert(0,str(REPO/'.agents/skills/shared_racing/scripts'))
import au_exotic_probability as au
import exotic_probability as shared


def old_ipf(order, base, f, target, tol=1e-9, max_iter=10000):
    p = base.copy()
    for i in range(len(f)):
        if target[i] <= f[i] + 1e-12:
            p[(order[:, 0] != i) & np.any(order == i, axis=1)] = 0
        if target[i] >= 1 - 1e-12:
            p[~np.any(order == i, axis=1)] = 0
    if p.sum() <= 0: raise ValueError('empty IPF support')
    p /= p.sum()
    for _ in range(max_iter):
        for mask, desired in [(order[:, 0] == i, f[i]) for i in range(len(f))] + [(np.any(order == i, axis=1), target[i]) for i in range(len(f))]:
            current = p[mask].sum()
            if abs(current-desired) < 1e-14: continue
            if current <= 0 or current >= 1 or desired <= 0 or desired >= 1:
                raise ValueError('IPF boundary or zero mass')
            p[mask] *= desired / current
            p[~mask] *= (1 - desired) / (1 - current)
        win = np.bincount(order[:, 0], weights=p, minlength=len(f))
        top = np.bincount(order.ravel(), weights=np.repeat(p, order.shape[1]), minlength=len(f))
        if max(np.max(abs(win-f)), np.max(abs(top-target))) < tol: return p
    raise RuntimeError('IPF did not converge')


def old_probabilities(numbers, win, place, fit, meeting_date, *, place_k=None):
    if date.fromisoformat(fit['fit_until']) >= date.fromisoformat(meeting_date):
        raise ValueError('fit must be strictly prior')
    numbers=list(numbers);p=np.asarray(win,dtype=float);n=len(numbers)
    if (n<4 or len(set(numbers))!=n or p.shape!=(n,) or not np.all(np.isfinite(p))
            or np.any(p<=0) or not math.isclose(float(p.sum()),1,abs_tol=1e-9)):
        raise ValueError('invalid win probabilities')
    gs=[float(fit[f'lambda{i}']) for i in (2,3,4)]
    if not all(math.isfinite(x) and 0<=x<=2 for x in gs):raise ValueError('invalid lambdas')
    if place is not None and place_k not in (2,3):raise ValueError('place_k must identify the place market')
    order,weights=au.joint(p,gs[0],gs[1])
    if place is not None:
        top=np.asarray(place,dtype=float)
        if top.shape!=(n,) or not np.all(np.isfinite(top)) or np.any(top<0) or np.any(top>1):
            raise ValueError('invalid place probabilities')
        target=(au.project_top2 if place_k==2 else au.project_top3)(top,p)
        if place_k==2:
            pairs,base2=au.joint(p,gs[0]);adjusted=old_ipf(pairs,base2,p,target,tol=1e-11)
            weights*=np.repeat(adjusted/base2,n-2)
        else:weights=old_ipf(order,weights,p,target,tol=1e-11)
    result={'exacta':{},'trifecta':{},'first4':{},'quinella':{},'duet':{}}
    w4=p**gs[2]
    for row,value in zip(order,weights):
        a,b,c=map(int,row);triple=tuple(numbers[i] for i in row);pair=triple[:2]
        result['trifecta'][triple]=float(value)
        result['exacta'][pair]=result['exacta'].get(pair,0.)+float(value)
        for d in range(n):
            if d not in (a,b,c):
                result['first4'][triple+(numbers[d],)]=float(value*w4[d]/(w4.sum()-w4[a]-w4[b]-w4[c]))
        for indexes in itertools.combinations(sorted((a,b,c)),2):
            key=tuple(numbers[i] for i in indexes)
            result['duet'][key]=result['duet'].get(key,0.)+float(value)
    for a,b in itertools.combinations(numbers,2):
        result['quinella'][(a,b)]=result['exacta'][(a,b)]+result['exacta'][(b,a)]
    return result


FIT={'fit_until':'2026-11-19','lambda2':.8,'lambda3':.7,'lambda4':.6}


@pytest.mark.parametrize('n,kind',[(4,'uniform'),(8,'uniform'),(14,'random'),(20,'random')])
def test_full_distribution_old_vs_new(n,kind):
    p=np.ones(n) if kind=='uniform' else np.random.default_rng(n).uniform(.1,1,n)
    p/=p.sum();numbers=[str(i) for i in range(n,0,-1)]
    old=old_probabilities(numbers,p,None,FIT,'2026-11-20')
    new=au.probabilities(numbers,p,None,FIT,'2026-11-20')
    assert list(old)==list(new)
    for key in old:
        assert list(old[key])==list(new[key])
        np.testing.assert_array_equal(list(old[key].values()),list(new[key].values()))
        assert au.top_five(old[key])==au.top_five(new[key])


@pytest.mark.parametrize('n,k',[(4,2),(5,3),(8,2),(8,3)])
def test_ipf_and_place_adjustment_bitwise(n,k):
    p=np.arange(1,n+1,dtype=float);p/=p.sum()
    place=np.full(n,k/n)
    old=old_probabilities(list(range(n)),p,place,FIT,'2026-11-20',place_k=k)
    new=au.probabilities(list(range(n)),p,place,FIT,'2026-11-20',place_k=k)
    for key in old:
        assert list(old[key])==list(new[key])
        np.testing.assert_array_equal(list(old[key].values()),list(new[key].values()))


def test_ipf_boundary_and_zero_iterations_identical():
    p=np.full(4,.25);order,base=shared.joint(p,.8,.7)
    for target in (np.array([.25,1.,.75,1.]),np.full(4,.75)):
        for max_iter in (0,1,10000):
            def run(fn):
                try:return ('ok',fn(order,base,p,target,max_iter=max_iter))
                except Exception as exc:return (type(exc),str(exc))
            before,after=run(old_ipf),run(shared.ipf)
            assert before[0]==after[0]
            if before[0]=='ok':np.testing.assert_array_equal(before[1],after[1])
            else:assert before[1]==after[1]


def test_probabilities_exception_and_extreme_fp_behavior():
    fixtures=[([1,1,2,3],[.25]*4,None,FIT,'2026-11-20',None),
              ([1,2,3,4],[.25]*4,None,FIT,'2026-11-19',None),
              ([1,2,3,4],[.25]*4,[1.,1.,1.,1.],FIT,'2026-11-20',3),
              ([1,2,3,4],[1e-200,1e-200,1e-200,1.],None,FIT,'2026-11-20',None)]
    for numbers,p,place,fit,day,k in fixtures:
        def run(fn):
            try:
                with np.errstate(all='raise'):
                    return ('ok',fn(numbers,p,place,fit,day,place_k=k))
            except Exception as exc:return (type(exc),str(exc))
        before,after=run(old_probabilities),run(au.probabilities)
        assert before[0]==after[0]
        if before[0]=='ok':assert before[1]==after[1]
        else:assert before[1]==after[1]


def test_shared_ticket_preview_caller_identical(monkeypatch):
    import ticket_preview

    numbers = [1, 2, 3, 4, 5, 6]
    win = np.array([.3, .25, .18, .12, .09, .06])
    top = np.full(6, .5)
    fit = {'fit_until': '2026-11-19', 'lambda2': .8, 'lambda3': .7}
    monkeypatch.setattr(ticket_preview, 'ipf', old_ipf)
    before = ticket_preview.distribution(numbers, win, top, fit, '2026-11-20')
    monkeypatch.setattr(ticket_preview, 'ipf', shared.ipf)
    after = ticket_preview.distribution(numbers, win, top, fit, '2026-11-20')
    assert list(before) == list(after)
    for pool in before:
        assert list(before[pool].items()) == list(after[pool].items())
