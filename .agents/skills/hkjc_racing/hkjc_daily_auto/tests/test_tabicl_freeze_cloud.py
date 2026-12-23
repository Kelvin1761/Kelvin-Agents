import importlib.util
import json
from pathlib import Path
import sys
import types

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import hkjc_tabicl_cloud as cloud
import hkjc_tabicl_freeze as frozen


def test_feature_transform_matches_walk_forward_script():
    experiment = ROOT.parents[3] / 'docs/experiments/patches/hkjc_tabicl_20261222/run_tabicl.py'
    spec = importlib.util.spec_from_file_location('tabicl_experiment', experiment)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    frame = pd.DataFrame({'race': [1, 1, 2], 'raw': [40., 60., 30.], 'debut': [0., 1., 0.],
                          'f_form': [np.nan, 42., 30.], 'm_form': [12., 22., 10.],
                          'x_awt': [0., 0., 1.], 'x_rating': [10., 20., np.nan]})
    for group in ('F1', 'F2'):
        np.testing.assert_equal(cloud.feats(frame, group), mod.feats(frame, group))
    expected = np.array([[40, 0, np.nan, 12, 0, 10, -10, -.5, np.nan, -5, -5],
                         [60, 1, 42, 22, 0, 20, 10, .5, 0, 5, 5],
                         [30, 0, 30, 10, 1, np.nan, 0, 0, 0, 0, np.nan]], dtype=np.float32)
    np.testing.assert_equal(cloud.feats(frame, 'F2'), expected)


def test_cloud_prediction_and_provenance(tmp_path, monkeypatch):
    class Dummy:
        def __init__(self, **kw):
            assert kw == {'random_state': 0, 'n_estimators': 2}
        def fit(self, x, y):
            assert len(x) == 6 and list(y) == [1, 0, 1, 0, 1, 0]
        def predict_proba(self, x):
            return np.array([[.8, .2], [.4, .6]])
    monkeypatch.setitem(sys.modules, 'tabicl', types.SimpleNamespace(TabICLClassifier=Dummy))
    for i in range(3):
        pd.DataFrame({'date': ['2021-01-01'] * 2, 'n': [1, 2], 'pos': [1, 5],
                      'race': [i, i], 'raw': [40., 60.]}).to_csv(tmp_path / f'features_{i}.csv', index=False)
    pd.DataFrame({'date': ['2026-12-23'] * 2, 'n': [1, 2], 'race': [1, 1], 'raw': [40., 60.]}).to_csv(tmp_path / 'prerace.csv', index=False)
    cloud.main(tmp_path)
    out = pd.read_csv(tmp_path / 'pred.csv')
    assert list(out.columns) == ['race', 'n', 'p'] and out.p.tolist() == [.2, .6]
    meta = json.loads((tmp_path / 'pred_meta.json').read_text())
    assert meta['input_sha256'] == cloud.sha256(tmp_path / 'prerace.csv')
    assert meta['output_sha256'] == cloud.sha256(tmp_path / 'pred.csv')
    assert len(meta['model_sha256']) == 64
    d = pd.read_csv(tmp_path / 'prerace.csv').assign(pos=1)
    d.to_csv(tmp_path / 'prerace.csv', index=False)
    with pytest.raises(ValueError, match='columns'):
        cloud.main(tmp_path)


def test_frozen_resource_script_hash():
    resource = json.loads((ROOT / 'resources/hkjc_tabicl_frozen.json').read_text())
    assert resource['cloud_sha256'] == frozen.sha256(ROOT / 'hkjc_tabicl_cloud.py')
    assert 'pos' not in resource['input_columns']
    assert set(resource['training_sha256']) == {f'features_{i}.csv' for i in range(3)}


def test_live_cloud_jobs_pin_the_model_package():
    """冇鎖版本，套件一更新模型就會靜靜變（I45）。要升版就要重新驗過預測先改。"""
    repo = ROOT.parents[3]
    for path in (ROOT / 'hkjc_tabicl_paper.py', repo / '.agents/skills/au_racing/au_daily_auto/au_tabicl_paper.py'):
        text = path.read_text(encoding='utf-8')
        assert 'tabicl==2.2.1' in text and "['tabicl']" not in text and '["tabicl"]' not in text, path
