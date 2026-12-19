import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('universe_design', Path(__file__).with_name('audit.py'))
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


def evidence(match_id='a'):
    return {'match_id': match_id, 'event_id': 'event', 'raw_event_id': 'event',
            'participants': ['p1','p2'], 'raw_participants': ['p1','p2'],
            'raw_captured_at': '2026-11-01T10:00:00Z', 'decision_at': '2026-11-01T11:00:00Z',
            'start_at': '2026-11-01T12:00:00Z'}


def test_nonfeatured_missing_is_not_zero_return_or_full_coverage():
    result = a.synthetic_design(['a', 'b'], [evidence()])
    assert result['counts']['structurally_consistent'] == 1
    assert result['counts']['evidence_missing'] == 1
    assert result['selection_bias_resolved'] is False and result['screen_authorized'] is False


def test_duplicate_and_unsealed_id_fail_closed():
    with pytest.raises(ValueError, match='duplicate universe'):
        a.synthetic_design(['a','a'], [])
    with pytest.raises(ValueError, match='out-of-universe'):
        a.synthetic_design(['a'], [evidence('b')])
    with pytest.raises(ValueError, match='duplicate match'):
        a.synthetic_design(['a'], [evidence(), evidence()])


@pytest.mark.parametrize('field,value', [('raw_captured_at','2026-11-01T11:00:00Z'),
    ('decision_at','2026-11-01 11:00:00'), ('start_at','2026-12-01T00:00:00Z')])
def test_time_boundary_and_timezone_never_accepted(field,value):
    row = evidence(); row[field] = value
    assert a.synthetic_design(['a'], [row])['counts']['invalid_chronology'] == 1


def test_mismatch_and_duplicate_participants_fail():
    row = evidence(); row['raw_participants'] = ['p2','p1']
    assert a.synthetic_design(['a'], [row])['counts']['identity_unverified'] == 1
    row = evidence(); row['participants'] = row['raw_participants'] = ['p1','p1']
    assert a.synthetic_design(['a'], [row])['counts']['identity_unverified'] == 1
