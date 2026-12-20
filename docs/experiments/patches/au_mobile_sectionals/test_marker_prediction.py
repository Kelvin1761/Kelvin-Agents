from collections import Counter
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dns_outcomes import finished_tree, mark_dns
from test_strict_walk import fixture
from test_prior_outcomes import obs
from strict_outcomes import strict_pairs
from marker_prediction import markers, eligible, split, walk, TAILS, CAPTURE


def dataset():
    data = fixture(7)
    data.update(schema='rq_dns_outcomes_v1', selection_capture_sha256=CAPTURE,
                capture_digest_status='matched_expected')
    for r in data["rows"]:
        r.update(prior_markers={str(k): .1 for k in TAILS}, prior_distance_m=1250)
    return data


def test_geometry_and_dns_and_small_fields():
    tree = finished_tree()
    h = tree.findall('./Horses/HorseSummary')
    assert markers(tree, 900)["1"] == {'400': 0., '600': 0., '800': 0.}
    mark_dns(h[0])
    assert "1" not in markers(tree, 900)
    assert markers(tree, 900)["2"] == {'400': 0., '600': 0., '800': 0.}
    mark_dns(h[1])
    assert markers(tree, 900)["3"] == {}


def test_pair_uses_only_prior_measurement():
    before = obs('2026-11-01', '2026-11-02T00:00:00+00:00', Counter())
    after = obs('2026-11-05', '2026-11-05T14:00:00+00:00', Counter())
    for r in before:
        r['prior_markers'] = {'600': .07}
    for r in after:
        r['prior_markers'] = {'600': .42}
    q = {r['event']: (True, 3, {}) for r in before+after}
    selected = strict_pairs(before+after, q, b'test', Counter())
    assert len(selected) == 3
    assert all(r["prior_markers"] == {'600': .07} for r in selected)


def test_one_marker_unavailable_does_not_remove_other_cohorts():
    data = dataset()
    data['rows'][0]['prior_markers'].pop('800')
    assert len(eligible(data, 800)) == 139 and len(eligible(data, 400)) == 140
    data['selection_capture_sha256'] = '0'*64
    with pytest.raises(ValueError):
        eligible(data, 400)


def test_label_not_available_on_train_date_is_excluded():
    rows = eligible(dataset(), 600)
    rows[0]['target_outcome_capture_utc'] = '2026-08-15T01:00:00+00:00'
    training, future = split(rows, '2026-08-15')
    assert len(training) == 99 and rows[0] not in training and len(future) == 20


def test_all_arms_same_controls_and_zero_delta_for_constant_column():
    result = walk(dataset())
    assert len(result['summary']) == 16
    assert all(d['days'] == 2 and d['n'] == 40 and abs(d['brier_delta']) < 1e-12
               for d in result['summary'])
    assert len(result['daily']) == 2 and all(len(r) == 48 for r in result['daily'])


@pytest.mark.parametrize('change', [float('inf'), -.99e8, True])
def test_invalid_relative(change):
    data = dataset()
    data['rows'][0]['prior_markers']['400'] = change
    with pytest.raises(ValueError):
        eligible(data, 400)


@pytest.mark.parametrize('kind', ['small', 'label', 'nan', 'score', 'digest', 'width'])
def test_anonymous_matrix_validation(kind):
    from marker_brier_blocks import verify
    groups = [614]*8 + [604]*4 + [502]*4
    values = [[v for q in groups for v in (q//14 + int(i < q%14), 5., 6.)] for i in range(14)]
    if kind == 'small':
        values[0][0] = 6
    elif kind == 'label':
        values[0][0] = 'name'
    elif kind == 'nan':
        values[1][1] = float('nan')
    elif kind == 'score':
        values[1][1] = -2.
    elif kind == 'width':
        values[1].append(1)
    with pytest.raises(ValueError, match="wrong release" if kind == 'digest' else None):
        verify(values)
