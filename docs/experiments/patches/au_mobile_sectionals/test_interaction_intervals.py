import ast
import contextlib
import copy
from datetime import date,timedelta
import io
import itertools
import json
import random
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import daily_intervals as a
import interaction_intervals as m

S='a'*64;C='b'*64


def example():
    rows=[]
    for i in range(14):
        day=(date(2026,8,1)+timedelta(days=i*2)).isoformat()
        for label in m.LABELS:
            for k,arm in enumerate(m.ARMS):
                rows.append({'target_day':day,'label':label,'arm':arm,'n':10,'clusters':2,
                    'comparable_pairs':8,'train_rows':100+i,'train_days':5+i,
                    'interaction_constant_train':False,'sum_brier':1.+k*.1+i*.01,
                    'sum_logloss':2.+k*.2+i*.01,'concordant_pairs':4.+k*.5})
    random.Random(8).shuffle(rows)
    return {'schema':'rq_first_middle_interaction_exploratory_v1','source_selection_sha256':S,
            'selection_capture_sha256':C,'capture_digest_status':'matched_expected','results':rows}


class IntervalsTests(unittest.TestCase):
    def test_matrix_order_and_canonical_validation(self):
        matrix=m.matrix_from_aggregate(example(),S,C)
        self.assertEqual((len(matrix),len(matrix[0])),(14,16))
        self.assertEqual(matrix[0][:8],[10,8,1.,2.,4.,1.1,2.2,4.5])
        self.assertEqual(matrix[0][8:],matrix[0][:8])
        self.assertEqual(m.check_matrix(matrix).shape,(14,16))

    def test_reject_corruption_and_wrong_sha(self):
        data=example()
        for change in (
            lambda d:d.update(source_selection_sha256='c'*64),
            lambda d:d.update(selection_capture_sha256='c'*64),
            lambda d:d.update(capture_digest_status='measured_unverified'),
            lambda d:d['results'].pop(),
            lambda d:d['results'].append(copy.deepcopy(d['results'][0])),
            lambda d:d['results'][0].update(n=11),
            lambda d:d['results'][0].update(sum_brier=float('nan')),
            lambda d:d['results'][0].update(concordant_pairs=.1),
            lambda d:d['results'][0].update(interaction_constant_train='false'),
        ):
            item=copy.deepcopy(data);change(item)
            with self.assertRaises(ValueError):m.matrix_from_aggregate(item,S,C)
        for digest in ('A'*64,'a'*63,None):
            with self.assertRaises(ValueError):m.matrix_from_aggregate(data,digest,C)

    def test_exact_draw_indices_full_and_clipped(self):
        days=4;block=3
        drawn=np.vstack(list(m.draw_chunks(days,block,7)))
        expected=[]
        for origins in itertools.product(range(days),repeat=2):
            expected.append([(origin+j)%days for origin in origins for j in range(block)][:days])
        np.testing.assert_array_equal(drawn,np.asarray(expected))
        self.assertEqual(sum(len(x) for x in m.draw_chunks(14,3)),14**5)
        self.assertEqual(sum(len(x) for x in m.draw_chunks(14,5)),14**3)

    def test_exact_sum_matches_bruteforce_and_gpu_route(self):
        matrix=np.asarray(m.matrix_from_aggregate(example(),S,C)[:4])
        calls=[];actual=a.sum_indices
        def fake(arr,indices,*,gpu=False):
            calls.append(gpu)
            return actual(arr,indices,gpu=False)
        with patch.object(a,'sum_indices',side_effect=fake):
            out=m.exact(matrix,3,gpu=True,chunk_size=3)
        self.assertTrue(all(calls));self.assertEqual(out['draws'],16)
        samples=[]
        for origins in itertools.product(range(4),repeat=2):
            indices=[(origin+j)%4 for origin in origins for j in range(3)][:4]
            total=matrix[indices].sum(axis=0)
            samples.append((total[5]-total[2])/total[0])
        rec=out['records'][0]
        np.testing.assert_allclose(rec['range'],np.quantile(samples,[.025,.975]))
        self.assertEqual(rec['valid_draws'],16)

    def test_daily_intervals_default_cpu_parity(self):
        matrix=[]
        for row in m.matrix_from_aggregate(example(),S,C):
            expanded=[]
            for offset in (0,8):
                block=row[offset:offset+8]
                expanded.extend(block[:2]+block[2:5]+block[5:8]+block[2:5]*3)
            matrix.append(expanded)
        data=a.check(matrix)
        with patch.object(a,'DRAWS',1000):
            indices=a.draws(len(data))
            old=np.stack([(indices==i).sum(axis=1) for i in range(len(data))],axis=1)@data
            new=a.resample(matrix)
        np.testing.assert_array_equal(old,new)

    def test_kernel_has_only_numeric_data_and_no_io(self):
        matrix=m.matrix_from_aggregate(example(),S,C)
        code=m.render_kernel(matrix,gpu=False)
        tree=ast.parse(code)
        self.assertNotIn(S,code);self.assertNotIn(C,code);self.assertNotIn('2026-',code)
        forbidden={'open','exec','eval','__import__','input'}
        calls=[x for x in ast.walk(tree) if isinstance(x,ast.Call) and isinstance(x.func,ast.Name)]
        self.assertFalse(any(x.func.id in forbidden for x in calls))
        self.assertNotIn('socket',code);self.assertNotIn('requests',code)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            exec(compile(tree,'<synthetic-kernel>','exec'),{})
        result=json.loads(out.getvalue())
        self.assertEqual([x['draws'] for x in result['blocks']],[14**5,14**3])
        self.assertEqual(result['blocks'],m.summarize(matrix)['blocks'])

    def test_two_outputs_do_not_leave_partial_file_on_reservation_failure(self):
        with tempfile.TemporaryDirectory(dir='/private/tmp') as td:
            first=Path(td)/'result.json';existing=Path(td)/'kernel.py'
            existing.write_text('keep')
            with self.assertRaises(FileExistsError):m._outputs([(first,'result'),(existing,'kernel')])
            self.assertFalse(first.exists())
            self.assertEqual(existing.read_text(),'keep')
            with self.assertRaises(ValueError):m._outputs([(first,'a'),(first,'b')])
            self.assertFalse(first.exists())

if __name__=='__main__':unittest.main()
