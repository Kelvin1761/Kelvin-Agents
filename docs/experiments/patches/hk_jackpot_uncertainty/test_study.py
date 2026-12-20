import pytest
from study import bootstrap, daily_counts, paired, DRAWS


def test_paired_categories_and_equal_unit_coverage():
    rows = [(True, False), (False, True), (True, True), (False, False)]
    assert daily_counts(rows) == [4, 1, 1, 1, 1]
    legs = [{'picks': [1, 2, 3, 4, 5, 6], 'finish': [2, 3, 6]}]
    assert paired(legs) == (False, False)
    legs[0]['finish'] = [1, 2, 6]
    assert paired(legs) == (False, True)
    legs[0]['finish'] = [1, 2, 3]
    assert paired(legs) == (True, True)
    with pytest.raises(ValueError): daily_counts([(1, False)])


def test_bootstrap_samples_whole_meetings_and_is_deterministic():
    # Two meetings with opposite outcomes; ratios in each resample must be
    # constructed from whole 10-event clusters, never individual independent legs.
    daily = [[10, 10, 0, 0, 0], [10, 0, 10, 0, 0], [0, 0, 0, 0, 0]]
    a = bootstrap(daily, draws=4096, seed=7, chunk=31)
    b = bootstrap(daily, draws=4096, seed=7, chunk=127)
    assert a == b and a['difference_box_minus_banker'] == 0
    assert a['bootstrap_ci95'] == [-1, 1]
    assert a['zero_denominator_draws'] > 0
    assert DRAWS >= 32000


def test_invalid_denominator_and_non_integer_rejected():
    with pytest.raises(ValueError): bootstrap([[1, 1, 1, 0, 0]])
    with pytest.raises(ValueError): bootstrap([[0, 0, 0, 0, 0]])
    with pytest.raises(ValueError): bootstrap([[1.0, 1, 0, 0, 0]])


def test_coverage_bias_denominator_uses_every_meeting():
    from study import coverage_by_season
    values = {'tt': [[1, 1, 0, 0, 0], [0, 0, 0, 0, 0]],
              'dt': [[2, 0, 1, 1, 0], [0, 0, 0, 0, 0]]}
    out = coverage_by_season(values, ['2022-11-01', '2023-01-01'])
    assert out == {'2022-2023': {'dev_meetings': 2, 'tt_meetings': 1, 'dt_meetings': 1, 'dt_events': 2}}
    with pytest.raises(ValueError): coverage_by_season(values, ['2022-11-01'])
