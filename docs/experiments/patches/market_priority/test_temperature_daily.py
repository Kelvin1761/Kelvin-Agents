import numpy as np
import pytest

from leader_only import metrics
from temperature_daily import GRID, ONE, ORDER, PRIOR, START, past_fit, simulate
from temperature_replay import ORDERED_ARMS, daily_loss, summarize


def test_day_28_uses_only_0_to_20_and_later_fit_has_same_embargo():
    losses = np.full((86, 21), 1.)
    original = past_fit(losses)
    assert list(original) == [ONE]*58
    for cutoff in (0, 20, 21, 28, 77, 78, 85):
        changed = losses.copy()
        changed[cutoff] += 100.
        changed[cutoff, 13] = 0.
        fit = past_fit(changed)
        assert [i+START for i in np.flatnonzero(fit != original)] == list(range(max(28, cutoff+8),86))
    assert ORDER[0] == ONE and ORDER[1] == ONE-1 and ORDER[2] == ONE+1


def test_matches_naive_refit_and_loss_sums():
    losses = np.random.default_rng(41).uniform(0, 8, size=(3, 86, 21))
    for slot, outcomes in enumerate(past_fit(losses)):
        for day, answer in enumerate(outcomes, START):
            score = losses[slot, :day-7].sum(0)+PRIOR
            assert answer == min(range(21), key=lambda i: (score[i],abs(i-ONE),i))
    assert GRID[ONE] == 1.
    for invalid in (None, np.full((86,21), -1.), np.zeros((28,21)),
                    np.full((86,21), np.nan), np.zeros((86,20))):
        with pytest.raises(ValueError):
            past_fit(invalid)


def test_temperature_one_reproduces_prior_study_and_unit_mass():
    model, market = [.4,.3,.2,.1], [.12,.53,.22,.13]
    sums = np.zeros((3,21,2))
    for a in range(4):
        for b in range(4):
            if a == b:
                continue
            grid = daily_loss(model, market, a, b)
            truth = metrics(model, market, a, b)
            assert np.allclose(grid[:, ONE, :], [truth[k][:2] for k in ORDERED_ARMS], atol=1e-11)
            sums += np.exp(-grid)
    assert np.allclose(sums[..., 0], 3) and np.allclose(sums[..., 1], 2)
    for pair in ((1,1),(True,2),(-1,1),(4,1)):
        with pytest.raises(ValueError):
            daily_loss(model,market,*pair)


def test_picks_do_not_depend_on_q_losses_and_exclude_warmup():
    n = [28]*85+[42]
    s = np.ones((86,3,21,2))
    expected = summarize(n, s)
    s[...,1] *= np.linspace(0,1e4,21)
    actual = summarize(n, s)
    assert actual['index_histogram'] == expected['index_histogram']
    assert actual['test_races'] == sum(n[28:]) and actual['test_days'] == 58
    assert all(row[ONE] == 58 for row in actual['index_histogram'])
    assert simulate(n, repetitions=2)['1.0']['n'] == sum(n[28:])
    with pytest.raises(ValueError):
        simulate([28]*86, repetitions=2)
