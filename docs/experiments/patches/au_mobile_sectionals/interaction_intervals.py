"""Exact paired circular-block sensitivity of EXP-71 daily aggregates."""
from datetime import date
import argparse
import inspect
import json
import math
import os
from pathlib import Path
import re

import numpy as np
import daily_intervals as a

LABELS=('target_top2','target_top3')
ARMS=('all_three','first_middle_interaction')


def matrix_from_aggregate(data, expected_source_sha256, expected_capture_sha256):
    for value in (expected_source_sha256,expected_capture_sha256):
        if not isinstance(value,str) or not re.fullmatch(r'[0-9a-f]{64}',value):
            raise ValueError('expected SHA must be lowercase SHA-256')
    if not isinstance(data,dict) or data.get('schema') != 'rq_first_middle_interaction_exploratory_v1':
        raise ValueError('unexpected aggregate schema')
    if data.get('source_selection_sha256') != expected_source_sha256 or data.get('selection_capture_sha256') != expected_capture_sha256:
        raise ValueError('SHA mismatch')
    if data.get('capture_digest_status') != 'matched_expected':
        raise ValueError('capture digest was not matched')
    cells={}
    if not isinstance(data.get('results'),list):raise ValueError('results must be a list')
    for r in data['results']:
        try:
            day=r['target_day']; label=r['label']; arm=r['arm']
            if not isinstance(day,str) or date.fromisoformat(day).isoformat()!=day:
                raise ValueError('invalid date')
            if label not in LABELS or arm not in ARMS: raise ValueError('unknown arm or label')
            key=(day,label,arm)
            if key in cells: raise ValueError('duplicate cell')
            for name in ('n','clusters','comparable_pairs','train_rows','train_days'):
                v=r[name]
                if type(v) is not int or v < (0 if name=='comparable_pairs' else 1) or not math.isfinite(v):
                    raise ValueError('invalid denominator')
            if r['clusters']>r['n']:raise ValueError('too many clusters')
            for name in ('sum_brier','sum_logloss','concordant_pairs'):
                v=r[name]
                if type(v) not in (int,float) or not math.isfinite(v) or v<0:raise ValueError('invalid metric')
            if type(r['interaction_constant_train']) is not bool:raise ValueError('invalid constant flag')
            cells[key]=r
        except (KeyError,TypeError,OverflowError) as e:
            raise ValueError('invalid cell') from e
    days=sorted({key[0] for key in cells})
    if len(days)!=14:raise ValueError('expected 14 evaluation days')
    matrix=[]
    for day in days:
        row=[]
        for label in LABELS:
            try: base,inter=[cells[(day,label,arm)] for arm in ARMS]
            except KeyError as e:raise ValueError('missing label/arm') from e
            for field in ('n','clusters','comparable_pairs','train_rows','train_days','interaction_constant_train'):
                if base[field]!=inter[field]:raise ValueError('nonmatching arms')
            row.extend([base['n'],base['comparable_pairs']])
            for item in (base,inter):
                row.extend([item['sum_brier'],item['sum_logloss'],item['concordant_pairs']])
        matrix.append(row)
    check_matrix(matrix)
    return matrix


def check_matrix(matrix):
    if not isinstance(matrix,list) or len(matrix)!=14 or any(not isinstance(r,list) or len(r)!=16 for r in matrix):
        raise ValueError('expected 14x16 matrix')
    # Reuse the canonical EXP-55 validation without changing its defaults:
    # replicate the two arms to fill the three unused arm slots.
    expanded=[]
    for row in matrix:
        day=[]
        for offset in (0,8):
            base=row[offset:offset+8]
            day.extend(base[:2]+base[2:5]+base[5:8]+base[2:5]*3)
        expanded.append(day)
    a.check(expanded)
    return np.asarray(matrix,dtype=np.float64)


def draw_chunks(days, block, chunk_size=8192):
    if type(days) is not int or days<1 or type(block) is not int or block<1 or type(chunk_size) is not int or chunk_size<1:
        raise ValueError('invalid enumeration geometry')
    blocks=(days+block-1)//block
    total=days**blocks
    powers=np.asarray([days**p for p in range(blocks-1,-1,-1)],dtype=np.int64)
    for start in range(0,total,chunk_size):
        seq=np.arange(start,min(start+chunk_size,total),dtype=np.int64)
        origins=(seq[:,None]//powers)%days
        yield ((origins[:,:,None]+np.arange(block))%days).reshape(len(seq),-1)[:,:days]


def exact(data, block, *, gpu=False, chunk_size=8192):
    """All equally likely circular starts; linear percentiles match EXP-55."""
    days=len(data)
    total_draws=days**((days+block-1)//block)
    samples=np.empty((total_draws,6),dtype=np.float64)
    pos=0
    for indices in draw_chunks(days,block,chunk_size):
        sums=a.sum_indices(data,indices,gpu=gpu)
        for label in range(2):
            offset=label*8
            for metric in range(3):
                denom=sums[:,offset+(metric==2)]
                with np.errstate(divide='ignore',invalid='ignore'):
                    samples[pos:pos+len(indices),label*3+metric]=np.where(
                        denom>0,(sums[:,offset+5+metric]-sums[:,offset+2+metric])/denom,np.nan)
        pos+=len(indices)
    whole=data.sum(axis=0)
    records=[]
    for label in range(2):
        offset=label*8
        for metric,name in enumerate(('brier','logloss','concordance')):
            denom=whole[offset+(metric==2)]
            values=samples[:,label*3+metric]
            values=values[np.isfinite(values)]
            day_denoms=data[:,offset+(metric==2)]
            day_diffs=data[:,offset+5+metric]-data[:,offset+2+metric]
            valid=day_denoms>0
            better=(day_diffs>0) if metric==2 else (day_diffs<0)
            entry={'label':('top2','top3')[label],'metric':name,'valid_draws':len(values),
                   'n':int(denom),'days':int(valid.sum()),'better':int((valid & better).sum())}
            if denom>0:
                entry['baseline_mean']=float(whole[offset+2+metric]/denom)
                entry['interaction_mean']=float(whole[offset+5+metric]/denom)
                entry['delta']=float((whole[offset+5+metric]-whole[offset+2+metric])/denom)
            leave_denoms=denom-day_denoms
            leave_diffs=(whole[offset+5+metric]-whole[offset+2+metric])-day_diffs
            valid_leave=leave_denoms>0
            if valid_leave.any():
                ratios=leave_diffs[valid_leave]/leave_denoms[valid_leave]
                entry['leave']=[float(ratios.min()),float(ratios.max())]
            if len(values):entry['range']=[float(v) for v in np.quantile(values,[.025,.975])]
            records.append(entry)
    return {'days':days,'block':block,'draws':total_draws,'records':records}


def summarize(matrix,*,gpu=False):
    data=check_matrix(matrix)
    return {'schema':'rq_interaction_intervals_exact_v1','blocks':[exact(data,b,gpu=gpu) for b in (3,5)]}


def render_kernel(matrix,*,gpu=True):
    """Return standalone source with only anonymous numeric input; no I/O."""
    data=check_matrix(matrix)
    # Read our own function source only while generating; generated program has
    # no file access or external input. No source IDs, dates or digests included.
    funcs='\n\n'.join(inspect.getsource(fn) for fn in (a.sum_indices,draw_chunks,exact))
    funcs=funcs.replace('a.sum_indices(', 'sum_indices(')
    numbers=json.dumps(data.tolist(),allow_nan=False,separators=(',',':'))
    return ('import json\nimport numpy as np\n\n'+funcs+'\n\nMATRIX = np.asarray('+numbers+',dtype=np.float64)\n'
            +'RESULT = {"blocks": [exact(MATRIX,b,gpu=False) for b in (3,5)]}\n'
            +'if '+repr(bool(gpu))+':\n'
            +'    GPU = [exact(MATRIX,b,gpu=True) for b in (3,5)]\n'
            +'    differences = []\n'
            +'    for cpu, gpu in zip(RESULT["blocks"],GPU):\n'
            +'        for left,right in zip(cpu["records"],gpu["records"]):\n'
            +'            if left["valid_draws"] != right["valid_draws"]: raise ValueError("draw count mismatch")\n'
            +'            for key in ("delta","baseline_mean","interaction_mean","range","leave"):\n'
            +'                if key in left or key in right:\n'
            +'                    if key not in left or key not in right: raise ValueError("metric mismatch")\n'
            +'                    differences.extend(np.abs(np.asarray(left[key])-np.asarray(right[key])).reshape(-1).tolist())\n'
            +'    RESULT["gpu_blocks"] = GPU\n'
            +'    RESULT["max_abs_diff"] = max(differences,default=0.0)\n'
            +'print(json.dumps(RESULT,sort_keys=True,allow_nan=False,separators=(",",":")))\n')


def _outputs(items):
    targets=[]
    for path,contents in items:
        p=Path(path); parent=p.parent.resolve(strict=True)
        if not parent.is_relative_to(Path('/private/tmp').resolve()):raise ValueError('output must be in /private/tmp')
        targets.append((parent/p.name,contents))
    if len({path for path,_ in targets})!=len(targets):raise ValueError('output paths must differ')
    opened=[]
    try:
        for path,contents in targets:
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
            opened.append((path,fd,contents))
        for i,(path,fd,contents) in enumerate(opened):
            with os.fdopen(fd,'w',encoding='utf-8') as f:
                opened[i]=(path,None,contents)
                f.write(contents)
    except BaseException:
        for path,fd,_ in opened:
            if fd is not None:os.close(fd)
            path.unlink(missing_ok=True)
        raise


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',required=True);p.add_argument('--expect-source-sha256',required=True)
    p.add_argument('--expect-capture-sha256',required=True);p.add_argument('--out',required=True)
    p.add_argument('--kernel-out');p.add_argument('--gpu',action='store_true')
    args=p.parse_args()
    source=Path(args.input).resolve(strict=True)
    if not source.is_relative_to(Path('/private/tmp').resolve()):raise ValueError('input must be in /private/tmp')
    with source.open(encoding='utf-8') as f:data=json.load(f,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('invalid number')))
    matrix=matrix_from_aggregate(data,args.expect_source_sha256,args.expect_capture_sha256)
    result=summarize(matrix,gpu=args.gpu)
    kernel=render_kernel(matrix) if args.kernel_out else None
    items=[(args.out,json.dumps(result,sort_keys=True,allow_nan=False,separators=(',',':')))]
    if kernel is not None:items.append((args.kernel_out,kernel))
    _outputs(items)

if __name__=='__main__':main()
