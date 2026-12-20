"""Exploratory daily walk-forward of anonymous EXP-51 data; no row output."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
import argparse
import json
import math
import os
from pathlib import Path
import re
from zoneinfo import ZoneInfo

import numpy as np

from rq_split_quality import START, END

SOURCE_SHA = '6cdb5eb21072f6e3780ec6c4eb41f04477a3d4ede8517c3e3e7f8902ef707fd4'
ZONE = ZoneInfo('Australia/Sydney')
BASE = ('prior_rank', 'prior_relative_time')
STAGES = ('prior_first_relative', 'prior_middle_relative', 'prior_late_relative')
ARMS = {'baseline': (), 'first': (STAGES[0],), 'middle': (STAGES[1],),
        'late': (STAGES[2],), 'all_three': STAGES}
LABELS = ('target_top2', 'target_top3')


def capture_day(value):
    try:
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if t.utcoffset() is None:
            raise ValueError('naive timestamp')
        return t.astimezone(ZONE).date()
    except (TypeError, AttributeError, OverflowError, ValueError) as e:
        raise ValueError('invalid capture timestamp') from e


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('non-finite or invalid number')
    return float(value)


def validate(data, *, dns=False):
    schema = 'rq_dns_outcomes_v1' if dns else 'rq_strict_outcomes_exploratory_v1'
    def finite_tree(value):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError('non-finite input')
        if isinstance(value, dict):
            for item in value.values(): finite_tree(item)
        elif isinstance(value, list):
            for item in value: finite_tree(item)
    finite_tree(data)
    if not isinstance(data,dict) or data.get('schema') != schema or data.get('source_selection_sha256') != SOURCE_SHA:
        raise ValueError('unexpected schema or source selection')
    rows = data.get('rows')
    if not isinstance(rows,list):
        raise ValueError('rows must be list')
    groups = defaultdict(list)
    for r in rows:
        if not isinstance(r,dict): raise ValueError('invalid row')
        try:
            day = date.fromisoformat(r['target_day'])
            if day.isoformat() != r['target_day']: raise ValueError('noncanonical date')
            cluster = r['event_cluster_id']
            if not isinstance(cluster,str) or not re.fullmatch(r'[0-9a-f]{32}', cluster): raise ValueError('invalid cluster')
            gap = r['days_between']
            if type(gap) is not int or gap <= 0:
                raise ValueError('invalid prior interval')
            prior = day - timedelta(days=gap)
            captured = capture_day(r['prior_source_capture_utc'])
            if not START <= prior.isoformat() < day.isoformat() <= END:
                raise ValueError('outside source interval')
            if not prior <= captured < day or capture_day(r['target_outcome_capture_utc']) < day:
                raise ValueError('incoherent capture')
            for field in STAGES: number(r[field])
            for field in BASE:
                if r[field] is not None: number(r[field])
            if r['prior_rank'] is not None and (isinstance(r['prior_rank'],bool) or not isinstance(r['prior_rank'],int) or r['prior_rank'] <= 0):
                raise ValueError('invalid prior rank')
            if any(type(r[k]) is not bool for k in LABELS) or (r['target_top2'] and not r['target_top3']):
                raise ValueError('invalid label')
            for field in ('target_verified_finishers','paired_in_target_event'):
                if isinstance(r[field],bool) or not isinstance(r[field],int) or r[field] < 1: raise ValueError('invalid size')
        except (KeyError,TypeError,OverflowError) as e:
            raise ValueError('missing or invalid row field') from e
        groups[cluster].append(r)
    for group in groups.values():
        n = len(group)
        if len({r['target_day'] for r in group}) != 1 or len({r['target_outcome_capture_utc'] for r in group}) != 1:
            raise ValueError('inconsistent cluster identity')
        if any(r['paired_in_target_event'] != n or r['target_verified_finishers'] < n or r['target_verified_finishers'] < 3 for r in group):
            raise ValueError('inconsistent cluster size')
        if len({r['target_verified_finishers'] for r in group}) != 1:
            raise ValueError('inconsistent finisher count')
        available = group[0]['target_verified_finishers']
        first_two = sum(r['target_top2'] for r in group)
        first_three = sum(r['target_top3'] for r in group)
        # A partial field cannot contain more finishers from any band
        # (1-2, 3, 4+) than there were in the full verified result.
        if first_two > 2 or first_three - first_two > 1 or n - first_three > available - 3:
            raise ValueError('invalid cluster label counts')
    counts = data.get('counts')
    if not isinstance(counts,dict) or counts.get('paired') != len(rows) or counts.get('target_event_clusters') != len(groups) or counts.get('target_days') != len({r['target_day'] for r in rows}):
        raise ValueError('aggregate count mismatch')
    return rows


def features(rows, columns):
    return np.asarray([[math.log1p(r['prior_rank']), r['prior_relative_time']] + [r[k] for k in columns] for r in rows], dtype=float)


def fit_predict(train, y, test):
    """Newton minimization of summed NLL + 1/2 ||beta||²; no intercept penalty."""
    mean, scale = train.mean(axis=0), train.std(axis=0, ddof=0)
    scale = np.where(scale == 0, 1.0, scale)
    x = np.column_stack((np.ones(len(train)), (train-mean)/scale))
    z = np.column_stack((np.ones(len(test)), (test-mean)/scale))
    if not np.isfinite(x).all() or not np.isfinite(z).all():
        raise ValueError('non-finite standardized features')
    penalty = np.r_[0., np.ones(x.shape[1]-1)]
    beta = np.zeros(x.shape[1])
    def loss(b):
        v=x@b
        return float(np.logaddexp(0,v).sum() - y@v + .5*np.dot(penalty*b,b))
    for _ in range(100):
        v = x@beta
        p = np.exp(-np.logaddexp(0, -v))
        grad = x.T@(p-y)+penalty*beta
        if np.max(np.abs(grad)) <= 1e-8:
            break
        hess = x.T@((p*(1-p))[:,None]*x) + np.diag(penalty)
        try: step = np.linalg.solve(hess,grad)
        except np.linalg.LinAlgError as e: raise ValueError('singular logistic Hessian') from e
        before=loss(beta)
        # Close to the optimum the predicted decrease can be smaller than
        # the rounding error of the summed loss. Never stop on step size.
        # Accept a full step in this case only at the original gradient tolerance.
        if math.isfinite(before) and 0 <= float(grad@step) <= 8*math.ulp(before):
            full=beta-step
            if abs(loss(full)-before) <= 8*math.ulp(before):
                full_p=np.exp(-np.logaddexp(0, -(x@full)))
                if np.max(np.abs(x.T@(full_p-y)+penalty*full)) <= 1e-8:
                    beta=full
                    break
        for k in range(50):
            candidate=beta-step*(.5**k)
            if loss(candidate) <= before - 1e-4*(.5**k)*float(grad@step):
                beta=candidate
                break
        else: raise ValueError('logistic line search failed')
    else: raise ValueError('logistic failed to converge')
    logits=z@beta
    if not np.isfinite(logits).all(): raise ValueError('invalid predictions')
    return np.exp(-np.logaddexp(0,-logits)), logits


def compare(rows, probs, label):
    groups=defaultdict(list)
    for r,p in zip(rows,probs): groups[r['event_cluster_id']].append((r[label],float(p)))
    pairs=0; concordant=0.
    for entries in groups.values():
        yes=[p for y,p in entries if y]; no=[p for y,p in entries if not y]
        for a in yes:
            for b in no:
                pairs+=1; concordant += 1.0 if a>b else .5 if a==b else 0.
    return pairs,concordant


def walk(data, *, dns=False):
    all_rows=validate(data, dns=dns)
    rows=[r for r in all_rows if all(r[k] is not None for k in BASE)]
    days=sorted({date.fromisoformat(r['target_day']) for r in rows})
    results=[]; skipped=Counter()
    for day in days:
        test=[r for r in rows if date.fromisoformat(r['target_day']) == day]
        train=[r for r in rows if date.fromisoformat(r['target_day']) < day and capture_day(r['target_outcome_capture_utc']) < day]
        if len(train)<80 or len({r['target_day'] for r in train})<5:
            skipped['insufficient_training_rows_or_days']+=1;continue
        for label in LABELS:
            y=np.asarray([r[label] for r in train],dtype=float)
            if len(set(y)) != 2:
                skipped[label+'_one_training_class']+=1;continue
            truth=np.asarray([r[label] for r in test],dtype=float)
            for arm, columns in ARMS.items():
                p, logits=fit_predict(features(train,columns), y, features(test,columns))
                pairs,concordant=compare(test,logits,label)
                results.append({'target_day':day.isoformat(),'label':label,'arm':arm,'n':len(test),
                                'clusters':len({r['event_cluster_id'] for r in test}),
                                'sum_brier':float(np.square(p-truth).sum()),
                                'sum_logloss':float((np.logaddexp(0,logits)-truth*logits).sum()),
                                'comparable_pairs':pairs,'concordant_pairs':concordant,
                                'train_rows':len(train),'train_days':len({r['target_day'] for r in train})})
    return {'schema':'rq_dns_walk_v1' if dns else 'rq_strict_walk_v1','source_selection_sha256':SOURCE_SHA,
            'input_rows':len(all_rows),'complete_cohort_rows':len(rows),
            'skipped':dict(sorted(skipped.items())),'results':results}


def isolated_new_file(path, data):
    p=Path(path); parent=p.parent.resolve(strict=True)
    if not parent.is_relative_to(Path('/private/tmp').resolve()): raise ValueError('output must be under /private/tmp')
    target=parent/p.name
    fd=os.open(target, os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0), 0o600)
    try:
        with os.fdopen(fd,'w') as f: json.dump(data,f,sort_keys=True,allow_nan=False,separators=(',',':'))
    except BaseException:
        target.unlink(missing_ok=True);raise


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',required=True); p.add_argument('--out',required=True)
    p.add_argument('--dns', action='store_true', help='EXP-55 sensitivity only, refuses EXP-51 input')
    a=p.parse_args()
    source=Path(a.input).resolve(strict=True)
    if not source.is_relative_to(Path('/private/tmp').resolve()): raise ValueError('input must be under /private/tmp')
    with source.open() as f: data=json.load(f,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid JSON number')))
    result=walk(data, dns=a.dns)
    isolated_new_file(a.out,result)
    print(json.dumps({'schema':result['schema'],'input_rows':result['input_rows'],
                      'complete_cohort_rows':result['complete_cohort_rows'],'result_rows':len(result['results']),
                      'skipped':result['skipped']},sort_keys=True))

if __name__=='__main__':main()
