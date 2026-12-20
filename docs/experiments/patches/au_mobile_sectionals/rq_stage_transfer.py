"""Local verification for EXP-20261220-41. No targets other than split speeds."""
from collections import defaultdict
from pathlib import Path
import json
import numpy as np

from rq_early_repeat import _read_pairs
from rq_partial_resample import LABELS, validate

EXPECTED = {"verified_zips":118, "events":883, "valid_records":8172, "pairs":105,
            "horses":102, "next_days":18, "previous_days":16}


def matrix(pairs):
    rows = [tuple(prev["values"]) + tuple(after["values"]) for _,prev,after in pairs]
    x = np.asarray(rows, dtype=float).reshape((-1, 6))
    if not np.isfinite(x).all():
        raise ValueError("missing split")
    return x


def moments(pairs):
    days = defaultdict(list)
    for row in pairs:
        days[row[2]["day"]].append(row)
    out = []
    for day in sorted(days):
        x = matrix(days[day])
        out.append([len(x), *x.sum(0).tolist(), *(x.T @ x)[np.triu_indices(6)].tolist()])
    return out


def direct(pairs):
    x = matrix(pairs)
    result = []
    for t in range(3):
        z = np.column_stack([np.ones(len(x))]+[x[:,i] for i in range(3) if i != t])
        y = x[:,[t,t+3]]
        coef, _, rank, _ = np.linalg.lstsq(z, y, rcond=None)
        error = y-z@coef
        if rank != 3 or len(x) < 4 or min((error**2).sum(0)) <= 1e-14:
            result.append(None)
        else:
            result.append(float(np.corrcoef(error.T)[0,1]))
    return result


def conditional(sums):
    m = np.zeros((len(sums),6,6), dtype=float)
    i,j = np.triu_indices(6)
    m[:,i,j] = sums[:,7:]
    m[:,j,i] = sums[:,7:]
    s = sums[:,1:7]
    m -= s[:,:,None]*s[:,None,:]/sums[:,0,None,None]
    result = []
    for t in range(3):
        # Compare with GPU via independent inversion of the four-variable covariance.
        k = [t, t+3] + [a for a in range(3) if a != t]
        part = m[:,k][:,:,k]
        eig = np.linalg.eigvalsh(part)
        good = (eig[:,0]>1e-14) & (eig[:,0]>1e-12*eig[:,-1])
        precision = np.linalg.inv(part[good])
        output = np.full(len(sums), np.nan)
        output[good] = -precision[:,0,1]/np.sqrt(precision[:,0,0]*precision[:,1,1])
        result.append(output)
    return np.array(result).T


def cpu(rows):
    rng = np.random.default_rng(41122026)
    x = np.array(rows)
    out = {}
    for b in (1,3):
        ix = rng.multinomial(18//b,[1/18]*18,size=32768)
        samples = conditional(ix @ sum(np.roll(x, -i, axis=0) for i in range(b)))
        out[str(b)] = {k: {"quantiles":np.nanquantile(r,[.025,.5,.975]).tolist(),
                           "missing":int((~np.isfinite(r)).sum())}
                       for k,r in zip(LABELS,samples.T)}
    return out


def train_before(pairs, day):
    return [p for p in pairs if p[2]["day"] < day and p[2].get("capture_day")
            and p[2]["day"] <= p[2]["capture_day"] < day]


def forecast(train, past):
    # The API does not accept any later measurements for test observations.
    old = np.asarray(past, dtype=float)
    if old.ndim != 2 or old.shape[1] != 3 or not np.isfinite(old).all():
        raise ValueError("only three prior speeds per row")
    x = matrix(train)
    a = np.column_stack([np.ones(len(x)), x[:,:3]])
    if (len(x) < 20 or len({r[2]["day"] for r in train}) < 5
            or np.linalg.matrix_rank(a) != 4):
        return None
    test = np.column_stack([np.ones(len(old)),old])
    output = {"mean": np.zeros_like(old), "carry": old}
    for model in ("own","others","all"):
        values = []
        for t in range(3):
            idx = [0]+[i+1 for i in range(3) if model=="all" or (i==t)==(model=="own")]
            fit = np.linalg.lstsq(a[:,idx],x[:,t+3],rcond=None)[0]
            values.append(test[:,idx] @ fit)
        output[model] = np.column_stack(values)
    return output


def walk(pairs):
    days = sorted({p[2]["day"] for p in pairs})
    train_sizes, coverage = [], []
    delta = defaultdict(list)
    for day in days:
        train = train_before(pairs,day)
        test = [p for p in pairs if p[2]["day"] == day]
        output = forecast(train,[p[1]["values"] for p in test])
        if output is None:
            continue
        coverage.append(len(test))
        train_sizes.append(len(train))
        truth = np.asarray([p[2]["values"] for p in test])
        for name, value in output.items():
            delta[name].extend(value-truth)
    table = {}
    for name, rows in delta.items():
        err = np.array(rows)
        table[name] = {"mae":np.abs(err).mean(0).tolist(), "rmse":np.sqrt((err**2).mean(0)).tolist()}
    return {"eligible_days":len(days),"tested_days":len(coverage),"evaluated_pairs":sum(coverage),
            "skipped_pairs":len(pairs)-sum(coverage),"train_sizes":train_sizes,"errors":table}


def evaluate(archives):
    root = Path(archives)
    pairs, counts, _ = _read_pairs(root/"latest.json",root)
    if not all(counts[key]==n for key,n in EXPECTED.items()):
        raise ValueError("changed cohort")
    rows = moments(pairs)
    validate(rows)
    actual = direct(pairs)
    partial = conditional(np.sum(rows, axis=0)[None,:])[0]
    if not np.allclose(actual, partial, rtol=0, atol=1e-10):
        raise ValueError("conditional correlation mismatch")
    return rows, {"actual":actual, "cpu":cpu(rows), "walk":walk(pairs)}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--archives", required=True)
    parser.add_argument("--stats")
    options = parser.parse_args()
    measures, result = evaluate(options.archives)
    if options.stats:
        with Path(options.stats).open("x") as f:
            json.dump(measures,f,allow_nan=False,separators=(",",":"))
    print(json.dumps(result,allow_nan=False))
