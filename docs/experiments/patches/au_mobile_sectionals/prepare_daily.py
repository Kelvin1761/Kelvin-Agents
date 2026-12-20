"""Convert validated aggregate DNS walk results to an anonymous daily matrix."""
from datetime import date
import argparse
import json
import math
import os
from pathlib import Path
import re

import daily_intervals as a


def _integer(value, name, *, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError('invalid '+name)
    try:
        if not math.isfinite(value): raise ValueError('invalid '+name)
    except OverflowError as e:
        raise ValueError('invalid '+name) from e
    return value


def _number(value, name):
    if type(value) not in (int,float):
        raise ValueError('invalid '+name)
    try:
        valid = math.isfinite(value)
    except OverflowError as e:
        raise ValueError('invalid '+name) from e
    if not valid or value < 0:
        raise ValueError('invalid '+name)
    return value


def prepare(data, expected_source_sha256):
    """Return date-free rows; input is a complete, validated walk aggregate."""
    def finite_tree(value):
        if isinstance(value,float) and not math.isfinite(value):
            raise ValueError('non-finite input')
        if isinstance(value,dict):
            for child in value.values(): finite_tree(child)
        elif isinstance(value,list):
            for child in value: finite_tree(child)
    finite_tree(data)
    if not isinstance(expected_source_sha256,str) or not re.fullmatch(r'[0-9a-f]{64}',expected_source_sha256):
        raise ValueError('expected source SHA must be lowercase SHA-256')
    if not isinstance(data,dict) or data.get('schema') != 'rq_dns_walk_v1':
        raise ValueError('unexpected walk schema')
    if data.get('source_selection_sha256') != expected_source_sha256:
        raise ValueError('source selection SHA mismatch')
    results=data.get('results')
    if not isinstance(results,list):
        raise ValueError('results must be a list')
    cells={}
    for item in results:
        if not isinstance(item,dict):
            raise ValueError('invalid result cell')
        try:
            day_text=item['target_day']
            if not isinstance(day_text,str) or date.fromisoformat(day_text).isoformat() != day_text:
                raise ValueError('invalid target date')
            label,arm=item['label'],item['arm']
            if label not in {'target_'+x for x in a.LABELS} or arm not in a.ARMS:
                raise ValueError('unexpected label or arm')
            key=(day_text,label,arm)
            if key in cells: raise ValueError('duplicate cell')
            for name in ('n','clusters','comparable_pairs','train_rows','train_days'):
                _integer(item[name],name,minimum=1 if name != 'comparable_pairs' else 0)
            if item['clusters'] > item['n']:
                raise ValueError('clusters exceed sample')
            for name in ('sum_brier','sum_logloss','concordant_pairs'):
                _number(item[name],name)
            cells[key]=item
        except (KeyError,TypeError,OverflowError) as exc:
            raise ValueError('missing or invalid result cell') from exc
    days=sorted({key[0] for key in cells})
    if len(days) != 14:
        raise ValueError('expected exactly 14 evaluation days')
    matrix=[]
    denominators=('n','clusters','comparable_pairs','train_rows','train_days')
    for day in days:
        row=[]
        for lab in a.LABELS:
            try:
                group=[cells[(day,'target_'+lab,arm)] for arm in a.ARMS]
            except KeyError as exc:
                raise ValueError('missing label/arm cell') from exc
            reference=group[0]
            if any(any(item[name] != reference[name] for name in denominators) for item in group[1:]):
                raise ValueError('inconsistent same-label denominators')
            row.extend((reference['n'],reference['comparable_pairs']))
            for item in group:
                row.extend((item['sum_brier'],item['sum_logloss'],item['concordant_pairs']))
        matrix.append(row)
    a.check(matrix)
    return matrix


def _private_tmp(path, *, existing):
    p=Path(path)
    root=Path('/private/tmp').resolve()
    if existing:
        result=p.resolve(strict=True)
        if not result.is_relative_to(root) or not result.is_file():
            raise ValueError('input must be a file under /private/tmp')
        return result
    parent=p.parent.resolve(strict=True)
    if not parent.is_relative_to(root): raise ValueError('output must be under /private/tmp')
    return parent/p.name


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True)
    parser.add_argument('--expect-source-sha256',required=True)
    parser.add_argument('--out',required=True)
    args=parser.parse_args()
    path=_private_tmp(args.input,existing=True)
    with path.open(encoding='utf-8') as f:
        data=json.load(f,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('invalid JSON constant')))
    matrix=prepare(data,args.expect_source_sha256)
    out=_private_tmp(args.out,existing=False)
    fd=os.open(out,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(matrix,f,ensure_ascii=False,allow_nan=False,separators=(',',':'))
    except BaseException:
        out.unlink(missing_ok=True)
        raise


if __name__=='__main__':main()
