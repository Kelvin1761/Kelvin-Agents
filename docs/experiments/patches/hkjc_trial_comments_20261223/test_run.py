import run


def row(day):
    return {'day': day, 'comment': '輕鬆'}


def test_trial_time_boundaries():
    assert run.choose_trial([row('2022-02-15')], '2022-02-15') is None
    assert run.choose_trial([row('2022-02-01')], '2022-02-15', '2022-02-02') is None
    assert run.choose_trial([row('2022-01-01')], '2022-02-16') is None
    assert run.choose_trial([row('2022-02-12')], '2022-02-15', '2022-02-01') == row('2022-02-12')


def test_future_does_not_change_past():
    old = [row('2022-02-10')]
    assert run.choose_trial(old, '2022-02-15') == run.choose_trial(old + [row('2022-02-20')], '2022-02-15')


def test_no_trial_preserves_raw():
    assert run.adjusted_raw(42.3, None, 100) == 42.3


def test_prior_seasons_only():
    assert run.previous_seasons(2022, ['2021-09-01', '2022-07-01', '2022-09-01', '2023-01-01']).tolist() == [True, True, False, False]


def test_ambiguous_same_day_fail_closed():
    assert run.choose_trial([row('2022-02-10'), row('2022-02-10')], '2022-02-15') is None
