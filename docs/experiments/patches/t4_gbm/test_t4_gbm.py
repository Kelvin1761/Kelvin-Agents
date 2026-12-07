import json
from pathlib import Path

import pandas as pd
import pytest

import build_dataset as b
import train_gbm as t


def test_hkjc_filter_and_complete_race(tmp_path):
    def race(day):
        return {'arm': 'x', 'date': day, 'meeting': day, 'race': 1, 'field': 4,
                'horses': [{'n': i, 'pos': i, 'raw': 60, 'f': {'form': i}, 'm': {}} for i in range(1, 5)]}
    p = tmp_path / 'replay.jsonl'
    p.write_text('\n'.join(json.dumps(race(d)) for d in ['2020-08-31', '2020-09-01', '2024-07-31', '2024-09-01']))
    rows, end = b.hkjc_rows(p)
    assert {x['date'] for x in rows} == {'2020-09-01', '2024-07-31'}
    assert end == '2024-07-31'


def test_output_and_training_reject_post_boundary(tmp_path):
    rows = [{'race_key': f'R{day}', 'date': day, 'horse_number': i,
             'finish_pos': i, 'sp': None, 'engine_score': 60, 'leaf__f': i}
            for day in ['2020-09-01', '2021-09-01'] for i in range(1, 5)]
    path = b.write_dataset(rows, '2024-07-31', tmp_path / 'data.parquet', 'hkjc')
    data, features = t.prepare(t.read_input(path))
    assert features == ['leaf__f']
    assert len(list(t.folds(data))) == 1
    rows[0]['date'] = '2024-09-01'
    with pytest.raises(AssertionError):
        b.write_dataset(rows, '2024-07-31', tmp_path / 'bad.parquet', 'hkjc')
    data.loc[0, 'date'] = pd.Timestamp('2024-09-01')
    with pytest.raises(ValueError):
        t.prepare(data)


def test_day_bootstrap_paired_and_reproducible():
    baseline = {'race_nll': [{'race_key': 'a', 'date': '2020-01-01', 'good': 0},
                             {'race_key': 'b', 'date': '2020-01-01', 'good': 1},
                             {'race_key': 'c', 'date': '2020-01-02', 'good': 0}]}
    challenger = {'race_nll': [dict(x, good=1) for x in baseline['race_nll']]}
    result = t.good_day_bootstrap(baseline, challenger)
    assert result == t.good_day_bootstrap(baseline, challenger)
    assert result['difference'] == pytest.approx(2 / 3)
    assert result['ci95'] == [0.5, 1.0]
    assert result['replicates'] == 1000
    with pytest.raises(ValueError):
        t.good_day_bootstrap(baseline, {'race_nll': challenger['race_nll'][:-1]})


def test_au_evaluator_split_exports_every_dev_horse_only(tmp_path, monkeypatch, capsys):
    races = []
    for day in range(1, 21):
        races.append({'date': f'2020-01-{day:02d}', 'meeting': 'm', 'race': 1,
                      'rows': [{'n': i, 'pos': i, 'features': {'form': i},
                                'sp': i + 1, 'bsp': i + 2} for i in range(1, 5)]})
    path = tmp_path / 'corpus.json'
    path.write_text(json.dumps({'races': races}))
    monkeypatch.setattr(b, 'default_scorer', lambda h: h['features']['form'])
    result, end = b.au_rows(path)
    assert end == '2020-01-17'
    assert len(result) == 68
    assert all(r['date'] <= end for r in result)
    assert result[0]['bsp'] == 3
    output = b.write_dataset(result, end, tmp_path / 'dev.csv.gz', 'au')
    assert pd.read_csv(output)['date'].max() == end
    report = capsys.readouterr().out
    assert 'evaluator_dev_races=17' in report and 'holdout_races=3' in report
    assert '2020-01-18..2020-01-20' in report
    races[0]['date'] = None
    path.write_text(json.dumps({'races': races}))
    with pytest.raises(ValueError, match='must have dates'):
        b.au_rows(path)

def test_metrics_market_pairing():
    df = pd.DataFrame([{'race_key': 'r', 'date': pd.Timestamp('2022-01-01'),
                        'horse_number': i, 'finish_pos': i, 'sp': i + 1.0}
                       for i in range(1, 5)])
    result = t.metrics(df, [4, 3, 2, 1])
    assert result['top1'] == 1 and result['good_positional'] == 1
    assert result['market_paired_races'] == 1
    assert result['mean_race_nll'] > 0
    df.loc[0, 'sp'] = None
    assert t.metrics(df, [4, 3, 2, 1])['market_paired_races'] == 0


def test_ndcg_ranker_configuration_and_groups(monkeypatch):
    import sys
    import types
    seen = {}
    class Ranker:
        def __init__(self, **kwargs):
            seen['params'] = kwargs
        def fit(self, x, y, group, verbose):
            seen['labels'] = list(y)
            seen['groups'] = list(group)
        def predict(self, x):
            return [0.0] * len(x)
    monkeypatch.setitem(sys.modules, 'xgboost', types.SimpleNamespace(XGBRanker=Ranker))
    x = pd.DataFrame({'leaf__a': [1, 2, 3, 4]})
    prediction, device, warning = t.fit_predict('xgboost_ndcg', x, [3, 2, 1, 0], [4], x, False)
    assert seen['params']['objective'] == 'rank:ndcg'
    assert seen['params']['lambdarank_pair_method'] == 'topk'
    assert seen['params']['device'] == 'cpu'
    assert seen['labels'] == [3, 2, 1, 0] and seen['groups'] == [4]
    assert len(prediction) == 4 and device == 'cpu' and warning is None
