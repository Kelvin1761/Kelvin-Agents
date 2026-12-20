"""Fixed exploratory first×middle interaction; daily aggregates only."""
from collections import Counter
from datetime import date
import argparse
import json
from pathlib import Path
import re

import numpy as np
import strict_walk as w


def validate_capture(data, expected):
    if not isinstance(expected,str) or not re.fullmatch(r'[0-9a-f]{64}',expected):
        raise ValueError('expected capture digest must be lowercase SHA-256')
    if not isinstance(data,dict) or data.get('selection_capture_sha256') != expected:
        raise ValueError('capture selection digest mismatch')
    if data.get('capture_digest_status') not in ('matched_expected','measured_unverified'):
        raise ValueError('unknown capture digest status')


def design(train, test):
    """Baseline and interaction; center raw stages using training data only."""
    train_x=w.features(train,w.STAGES)
    test_x=w.features(test,w.STAGES)
    means=train_x[:,2:4].mean(axis=0)
    train_interaction=(train_x[:,2]-means[0])*(train_x[:,3]-means[1])
    test_interaction=(test_x[:,2]-means[0])*(test_x[:,3]-means[1])
    if not np.isfinite(train_interaction).all() or not np.isfinite(test_interaction).all():
        raise ValueError('non-finite interaction')
    return train_x,test_x,np.column_stack((train_x,train_interaction)),np.column_stack((test_x,test_interaction)),bool(np.all(train_interaction == train_interaction[0]))


def run(data, expected_capture_sha256):
    validate_capture(data,expected_capture_sha256)
    all_rows=w.validate(data,dns=True)
    rows=[r for r in all_rows if all(r[k] is not None for k in w.BASE)]
    days=sorted({date.fromisoformat(r['target_day']) for r in rows})
    skipped=Counter()
    results=[]
    for day in days:
        test=[r for r in rows if date.fromisoformat(r['target_day']) == day]
        train=[r for r in rows if date.fromisoformat(r['target_day']) < day
               and w.capture_day(r['target_outcome_capture_utc']) < day]
        train_days=len({r['target_day'] for r in train})
        if len(train)<80 or train_days<5:
            skipped['insufficient_training_rows_or_days']+=1
            continue
        x,z,xi,zi,constant=design(train,test)
        for label in w.LABELS:
            y=np.asarray([r[label] for r in train],dtype=float)
            if len(set(y)) != 2:
                skipped[label+'_one_training_class']+=1
                continue
            truth=np.asarray([r[label] for r in test],dtype=float)
            for arm,tr,te in (('all_three',x,z),('first_middle_interaction',xi,zi)):
                prob,logit=w.fit_predict(tr,y,te)
                pairs,concordant=w.compare(test,logit,label)
                results.append({'target_day':day.isoformat(),'label':label,'arm':arm,
                                'n':len(test),'clusters':len({r['event_cluster_id'] for r in test}),
                                'train_rows':len(train),'train_days':train_days,
                                'interaction_constant_train':constant,
                                'sum_brier':float(np.square(prob-truth).sum()),
                                'sum_logloss':float((np.logaddexp(0,logit)-truth*logit).sum()),
                                'comparable_pairs':pairs,'concordant_pairs':concordant})
    summary=[]
    for label in w.LABELS:
        baseline=[r for r in results if r['label']==label and r['arm']=='all_three']
        new=[r for r in results if r['label']==label and r['arm']=='first_middle_interaction']
        n=sum(r['n'] for r in baseline)
        pairs=sum(r['comparable_pairs'] for r in baseline)
        item={'label':label,'test_days':len(baseline),'n':n,'comparable_pairs':pairs}
        if n:
            item['mean_brier_delta']=(sum(r['sum_brier'] for r in new)-sum(r['sum_brier'] for r in baseline))/n
            item['mean_logloss_delta']=(sum(r['sum_logloss'] for r in new)-sum(r['sum_logloss'] for r in baseline))/n
        if pairs:
            item['concordance_delta']=(sum(r['concordant_pairs'] for r in new)-sum(r['concordant_pairs'] for r in baseline))/pairs
        summary.append(item)
    return {'schema':'rq_first_middle_interaction_exploratory_v1',
            'source_selection_sha256':data['source_selection_sha256'],
            'selection_capture_sha256':expected_capture_sha256,
            'capture_digest_status':data['capture_digest_status'],
            'input_rows':len(all_rows),'complete_cohort_rows':len(rows),
            'skipped':dict(sorted(skipped.items())),'results':results,'summary':summary,
            'limitations':['Exploratory specification after prior EXP-41 and EXP-55 aggregate results.',
                           'Capture digest match is not independent point-in-time proof.',
                           'Next observed accepted RQ event may not be the next actual start.',
                           'Not a comparison to the current live model.']}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',required=True)
    p.add_argument('--expect-capture-sha256',required=True)
    p.add_argument('--out',required=True)
    args=p.parse_args()
    source=Path(args.input).resolve(strict=True)
    if not source.is_relative_to(Path('/private/tmp').resolve()):
        raise ValueError('input must be under /private/tmp')
    with source.open(encoding='utf-8') as f:
        data=json.load(f,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('invalid JSON number')))
    w.isolated_new_file(args.out,run(data,args.expect_capture_sha256))

if __name__=='__main__':main()
