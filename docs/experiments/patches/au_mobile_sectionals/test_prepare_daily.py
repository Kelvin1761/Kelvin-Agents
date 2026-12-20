import copy
from datetime import date,timedelta
import json
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

import daily_intervals as a
import prepare_daily as p

SHA='a'*64


def example():
    rows=[]
    for i in range(14):
        day=(date(2026,8,1)+timedelta(days=2*i)).isoformat()
        for j, label in enumerate(a.LABELS):
            for k,arm in enumerate(a.ARMS):
                rows.append({'target_day':day,'label':'target_'+label,'arm':arm,'n':10,
                    'clusters':2,'comparable_pairs':8,'train_rows':100+i,'train_days':5+i,
                    'sum_brier':float(i+j+k)/10,'sum_logloss':float(i+j+k)/5,
                    'concordant_pairs':float(k)/2})
    random.Random(3).shuffle(rows)
    return {'schema':'rq_dns_walk_v1','source_selection_sha256':SHA,'results':rows}


class PrepareTests(unittest.TestCase):
    def test_order_and_complete_matrix(self):
        data=example();mat=p.prepare(data,SHA)
        self.assertEqual((len(mat),len(mat[0])),(14,34))
        self.assertEqual(mat[0][:8],[10,8,0.,0.,0.,.1,.2,.5])
        self.assertEqual(mat[0][17:22],[10,8,.1,.2,0.])
        self.assertEqual(mat[-1][:5],[10,8,1.3,2.6,0.])
        self.assertEqual(a.check(mat).shape,(14,34))

    def test_wrong_source_schema_and_expected_format(self):
        data=example()
        for sha in ('a'*63,'A'*64,'b'*64,None):
            with self.assertRaises(ValueError):p.prepare(data,sha)
        data['schema']='rq_strict_walk_v1'
        with self.assertRaises(ValueError):p.prepare(data,SHA)

    def test_duplicate_missing_unknown_and_bad_date(self):
        data=example()
        bad=[]
        one=copy.deepcopy(data);one['results'].append(copy.deepcopy(one['results'][0]));bad.append(one)
        one=copy.deepcopy(data);one['results'].pop();bad.append(one)
        one=copy.deepcopy(data);one['results'][0]['arm']='new';bad.append(one)
        one=copy.deepcopy(data);one['results'][0]['label']='top2';bad.append(one)
        one=copy.deepcopy(data);one['results'][0]['target_day']='2026-8-1';bad.append(one)
        one=copy.deepcopy(data);one['results']=[r for r in one['results'] if r['target_day']!='2026-08-01'];bad.append(one)
        for item in bad:
            with self.assertRaises(ValueError):p.prepare(item,SHA)

    def test_denominators_invalid_or_inconsistent_rejected(self):
        data=example()
        for field,value in [('n',11),('clusters',3),('comparable_pairs',7),('train_rows',101),('train_days',6),
                            ('n',True),('clusters',11),('train_days',float('nan')),
                            ('sum_brier',float('nan')),('sum_logloss',-1),('concordant_pairs',.1)]:
            changed=copy.deepcopy(data)
            # Force a different value even if randomized original happens to match.
            original=changed['results'][0][field]
            changed['results'][0][field]=value if value!=original else value+1
            with self.subTest(field=field,value=value):
                with self.assertRaises(ValueError):p.prepare(changed,SHA)

    def test_cli_writes_only_matrix_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory(dir='/private/tmp') as td:
            source=Path(td)/'input.json';out=Path(td)/'matrix.json'
            source.write_text(json.dumps(example()))
            args=['prepare_daily','--input',str(source),'--expect-source-sha256',SHA,'--out',str(out)]
            with patch.object(sys,'argv',args):p.main()
            mat=json.loads(out.read_text())
            self.assertEqual((len(mat),len(mat[0])),(14,34))
            self.assertEqual(out.stat().st_mode & 0o777,0o600)
            with patch.object(sys,'argv',args):
                with self.assertRaises(FileExistsError):p.main()
            self.assertEqual(json.loads(out.read_text()),mat)

    def test_bad_input_never_produces_output(self):
        with tempfile.TemporaryDirectory(dir='/private/tmp') as td:
            source=Path(td)/'input.json';out=Path(td)/'matrix.json'
            source.write_text(json.dumps(example()))
            args=['prepare_daily','--input',str(source),'--expect-source-sha256','b'*64,'--out',str(out)]
            with patch.object(sys,'argv',args):
                with self.assertRaises(ValueError):p.main()
            self.assertFalse(out.exists())

if __name__=='__main__':unittest.main()
