import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_proposer as proposer

BORN = '2026-12-10T00:30:00+08:00'


def test_mapping_prefers_current_and_binds_bytes(tmp_path):
    path = tmp_path / 'calibration.json'
    raw = json.dumps({'status': 'ok', 'beta_win': .2, 'fit_until': '2026-12-09',
                      'reference_all_models': {'status': 'ok', 'beta_win': .1, 'fit_until': '2026-12-08'}}).encode()
    path.write_bytes(raw)
    mapping = proposer.hkjc_prob_mapping(path, BORN)
    assert mapping == {'source': 'model_probability.v1', 'beta_win': .2, 'beta_source': 'current_model',
                       'calibration_sha256': hashlib.sha256(raw).hexdigest(), 'fit_until': '2026-12-09'}


def test_mapping_fallback_and_hong_kong_date(tmp_path):
    path = tmp_path / 'calibration.json'
    path.write_text(json.dumps({'status': 'insufficient', 'reference_all_models':
                                {'status': 'ok', 'beta_win': .1455, 'fit_until': '2026-12-09'}}))
    result = proposer.hkjc_prob_mapping(path, '2026-12-09T16:30:00+00:00')
    assert result['beta_source'] == 'reference_all_models'
    assert result['beta_win'] == .1455
    with pytest.raises(ValueError):
        proposer.hkjc_prob_mapping(path, '2026-12-09T15:30:00+00:00')


def test_invalid_and_legacy_mapping_fail_closed(tmp_path):
    with pytest.raises(ValueError, match='needs_resign'):
        proposer.validate_hkjc_prob_mapping(None, BORN)
    path = tmp_path / 'calibration.json'
    for calibration in ({'status': 'insufficient'},
                        {'status': 'ok', 'beta_win': None, 'fit_until': '2026-12-09'},
                        {'status': 'ok', 'beta_win': -1, 'fit_until': '2026-12-09'}):
        path.write_text(json.dumps(calibration))
        with pytest.raises(ValueError):
            proposer.hkjc_prob_mapping(path, BORN)
