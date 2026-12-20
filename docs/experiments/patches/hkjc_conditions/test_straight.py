import copy
import pytest
from straight import analyse


def race(day, no=1, course='C', distance=1000, winner=1):
    return {'date': day, 'race': no, 'venue': '沙田', 'track': 'Turf',
            'distance': distance, 'course': course, 'grade': 4,
            'runners': [{'id': 'A', 'n': 1, 'rank': 1, 'draw': 1, 'p': .5, 'finish': winner},
                        {'id': 'B', 'n': 2, 'rank': 2, 'draw': 8, 'p': .5, 'finish': 3-winner}]}


def test_prior_days_only_and_anonymous_output():
    a = race('2023-09-01')
    b = race('2023-09-01', 2)
    later = race('2023-09-02')
    out = analyse([later, b, a])
    assert out['daily'][0]['candidate_logloss_sum'] == pytest.approx(out['daily'][0]['baseline_logloss_sum'])
    assert out['daily'][1]['candidate_logloss_sum'] < out['daily'][1]['baseline_logloss_sum']
    assert 'A' not in str(out) and 'B' not in str(out)
    assert analyse([a, b])['daily'] == out['daily'][:1]


def test_missing_course_does_not_update_or_adjust():
    a = race('2023-09-01', course=None)
    b = race('2023-09-02', course=None)
    out = analyse([a, b])
    assert out['straight_missing_course_races'] == 2
    assert out['paired_straight']['candidate_logloss'] == pytest.approx(out['paired_straight']['baseline_logloss'])
    assert any(row['course'] == 'missing' for row in out['diagnostics'])


def test_control_and_warmup_not_training():
    warm = race('2023-08-31')
    for r in warm['runners']:
        r['p'] = None
    control = race('2023-09-01', distance=1200)
    current = race('2023-09-02')
    out = analyse([warm, control, current])
    assert len(out['daily']) == 1 and out['daily'][0]['date'] == '2023-09-02'
    assert out['paired_straight']['candidate_logloss'] == pytest.approx(out['paired_straight']['baseline_logloss'])
    assert any(row['cohort'] == 'control_1200' and row['season'] == 'overall' for row in out['diagnostics'])


def test_reject_duplicate_or_invalid_fields():
    a = race('2023-09-01')
    with pytest.raises(ValueError): analyse([a, copy.deepcopy(a)])
    b = copy.deepcopy(a); b['runners'][1]['id'] = 'A'
    with pytest.raises(ValueError): analyse([b])
    b = copy.deepcopy(a); b['runners'][0]['p'] = None
    with pytest.raises(ValueError): analyse([b])
    b = copy.deepcopy(a); b['date'] = '2023-02-30'
    with pytest.raises(ValueError): analyse([b])
