"""Historical books, EXP-20270101-03. By default only development is scored."""
from __future__ import annotations

import os
for variable in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","VECLIB_MAXIMUM_THREADS","MKL_NUM_THREADS"):
    os.environ[variable] = "1"

import argparse
import json
import math
import signal
import sys
from collections import defaultdict
from statistics import NormalDist

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logit

import sources as s
from tennis_wc.model.market import devig

sys.path.insert(0,str(s.PATCHES / "nba_mix_20261226"))
sys.path.insert(0,str(s.ROOT / ".agents/skills/shared_wong_choi"))
from holm import holm
from mix_data import boot

SEED = 20270101
DEV = s.HERE / "dev.json"


def interval(days, values):
    if not len(values):
        return {"n":0, "days":0, "mean":None, "ci95":None}
    r = boot(days,values,draws=4000,seed=SEED)
    return {"n":r["n"], "days":r["days"], "mean":r["delta"], "ci95":r["ci95"]}


def cluster_se(days, values):
    _, inv = np.unique(days, return_inverse=True)
    totals = np.bincount(inv,values-np.mean(values))
    n = len(totals)
    if n < 2:
        return None
    return math.sqrt(n/(n-1)*sum(totals**2))/len(values)


def loss(z,y):
    return np.logaddexp(0., (1-2*y)*z)


def fit(x,y):
    def objective(w):
        z = x @ w
        return np.mean(loss(z,y)), x.T @ (expit(z)-y) / len(y)
    fit_result = minimize(objective,np.zeros(x.shape[1]),jac=True,method="BFGS",options={"gtol":1e-9})
    if not fit_result.success and np.linalg.norm(fit_result.jac) > 1e-7:
        raise ValueError(f"logistic fit failed: {fit_result.message}")
    if np.linalg.matrix_rank(x) != x.shape[1] or not np.all(np.isfinite(fit_result.x)):
        raise ValueError("unidentified Benter fit")
    return fit_result.x


def forward(days,x,y,width):
    periods = np.array([str(d)[:width] for d in days])
    mix = np.full(len(y),np.nan)
    market_cal = mix.copy()
    for period in sorted(set(periods))[1:]:
        train, test = periods < period, periods == period
        mix[test] = x[test] @ fit(x[train],y[train])
        market_cal[test] = x[test,1:] @ fit(x[train,1:],y[train])
    return np.isfinite(mix),mix,market_cal


def band(d):
    # Decimal pp boundaries are inclusive on the left, even after subtraction.
    return int(np.searchsorted([.025,.05,.10],round(d,14),side="right"))


def verdict(ci):
    return "過關" if ci[1] < 0 else "明顯變差" if ci[0] > 0 else "分唔到"


def power(days,effects,n_future):
    se = cluster_se(days,effects)
    if not se or not n_future:
        return None
    se *= math.sqrt(len(days)/n_future)
    normal = NormalDist()
    critical = normal.inv_cdf(.975)
    return dict(n_dev=len(days),n_future=n_future,effect=float(np.mean(effects)),projected_se=se,
                pass_probability=normal.cdf(-np.mean(effects)/se-critical),
                minimum_gain_80pct=se*(critical+normal.inv_cdf(.8)))


def strata(days, rows, side_market, gap, pref):
    groups = defaultdict(list)
    for i,r in enumerate(rows):
        for k in ("tour","tier","surface"):
            groups[k+"/"+r[k]].append(i)
        side = ("equal-model-market" if pref[i] == 0 else
                "favourite" if side_market[i] > .5 else "underdog" if side_market[i] < .5 else "pickem")
        groups["preference/"+side].append(i)
    result, ps = {}, {}
    for k, ix in sorted(groups.items()):
        g = gap[ix]
        result[k] = interval(days[ix],g)
        se = cluster_se(days[ix],g)
        if se and se > 0:
            ps[k] = math.erfc(abs(np.mean(g)/se)/math.sqrt(2))
    for k, decision in holm(ps).items():
        result[k].update(decision)
    return result


def summary(rows,market,n_future,frozen=None):
    paired = []
    for r in rows:
        price = s.primary(r["quotes"])[1] if market=="primary" else r["quotes"][market]
        if price is not None:
            paired.append((r,devig(*price)))
    if not paired:
        raise ValueError(f"empty market {market}")
    rows,prob = zip(*paired)
    prob = np.array(prob)
    days = np.array([r["day"] for r in rows])
    y = np.array([r["y"] for r in rows])
    z = np.array([r["a"] for r in rows])
    old = np.array([r["p"] for r in rows])
    x = np.column_stack([z,logit(prob)])
    ml, pl, market_loss = loss(z,y), loss(old,y), loss(x[:,1],y)
    gap = ml-market_loss
    out = dict(n=len(rows),days=len(set(days)), first=min(days),last=max(days),
               ll=dict(A=float(ml.mean()),P=float(pl.mean()),market=float(market_loss.mean())),
               A_minus_market=interval(days,gap),P_minus_market=interval(days,pl-market_loss))
    if frozen is None:
        annual_effect = None
        for label,width in (("annual",4),("monthly_sensitivity",7)):
            mask,mix,cal = forward(days,x,y,width)
            effect = loss(mix[mask],y[mask])-market_loss[mask]
            increments = loss(mix[mask],y[mask])-loss(cal[mask],y[mask])
            out[label] = dict(vs_market=interval(days[mask],effect),
                              vs_recalibrated_market=interval(days[mask],increments),
                              test_periods=sorted({d[:width] for d in days[mask]}))
            if mask.any() and annual_effect is None:
                annual_effect = (label,power(days[mask],effect,n_future))
        out["power"] = annual_effect
        out["coefficients"] = list(fit(x,y))
    else:
        delta = loss(x @ frozen,y)-market_loss
        out["frozen_vs_market"] = interval(days,delta)
        out["verdict"] = verdict(out["frozen_vs_market"]["ci95"])

    a = expit(z)
    pref = np.sign(a-prob)
    bets_a = pref > 0
    side_market = np.where(bets_a,prob,1-prob)
    side_a = np.where(bets_a,a,1-a)
    hits = np.where(bets_a,y,1-y)
    bins = np.array([band(d) for d in abs(a-prob)])
    out["ties"] = int(np.sum(pref == 0))
    out["bands"] = []
    for k in range(4):
        mask = (bins == k) & (pref != 0)
        line = {name:interval(days[mask],values[mask]) for name,values in
                (("A",side_a),("market",side_market),("hit",hits),("gap",gap))}
        for book in ("Max","B365"):
            bet_days,profit = [],[]
            for i in np.flatnonzero(mask):
                quotes = rows[i]["quotes"][book]
                if quotes is not None:
                    price = quotes[0 if bets_a[i] else 1]
                    profit.append(price*hits[i]-1)
                    bet_days.append(days[i])
            line[book] = interval(bet_days,profit)
        out["bands"].append(line)
    if market == "primary":
        out["strata"] = strata(days,rows,side_market,gap,pref)
    return out


def authorize(window,approved):
    if window == "holdout" and not approved:
        raise SystemExit("holdout requires --i-am-orchestrator")


def claim(path):
    with path.open("x") as handle:
        handle.write("EXP-20270101-03 holdout opening\n")


def encoded(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+"\n"


def run(window, approved):
    authorize(window,approved)
    scripts = {p.name:s.sha(p) for p in (s.HERE/"study.py",s.HERE/"sources.py")}
    if window == "dev":
        rows,dev_cov,dev_files,audit = s.collect("dev",score=True)
        _,coverage,book_files,_ = s.collect("holdout",score=False)
        reports = {}
        for market in ("primary","B365"):
            n = sum(c[market] for c in coverage.values())
            reports[market] = summary(rows,market,n)
        out = dict(dev=reports,dev_coverage=dev_cov,holdout_coverage=coverage,audit=audit,
                   dev_files=dev_files,holdout_files=book_files,scripts=scripts)
        result = encoded(out)
        if DEV.exists() and DEV.read_text() != result:
            raise ValueError("development freeze differs from existing dev.json")
        if not DEV.exists():
            with DEV.open("x") as f:
                f.write(result)
        print("開發期結果、凍結係數及驗證配對覆蓋",DEV)
    else:
        pre = json.loads(DEV.read_text())
        if pre["scripts"] != scripts:
            raise ValueError("frozen code changed")
        claim(s.HERE/"holdout-opened.txt")
        rows,coverage,files,_ = s.collect(window,score=True,orchestrator=approved)
        if files != pre["holdout_files"] or coverage != pre["holdout_coverage"]:
            raise ValueError("validation linkage or source drift")
        out = {m:summary(rows,m,None,frozen=pre["dev"][m]["coefficients"]) for m in ("primary","B365")}
        print(encoded(out))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window",required=True,choices=["dev","holdout"])
    parser.add_argument("--i-am-orchestrator",action="store_true")
    args = parser.parse_args()
    signal.alarm(65)
    run(args.window,args.i_am_orchestrator)
