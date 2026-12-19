"""Chronology, pari-mutuel semantics and strict source contracts; synthetic only."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import preview_replay as r


def test_strict_source(tmp_path):
    p = tmp_path / 'not-dev'
    p.write_text('{}')
    with pytest.raises(ValueError, match='unexpected development'):
        r.load_pinned(p)


def test_paired_payout_includes_every_winning_qp():
    table = {(1, 2): 30, (1, 4): 15, (2, 4): 45}
    assert r.returns(table, [(1, 2), (1, 4), (2, 4)]) == 3.
    assert r.returns({(1, 2, 3): 60}, [(1, 3, 2), (1, 2, 3), (2, 3, 1)]) == 2.
    with pytest.raises(ValueError):
        r.returns(table, [(1, 2), (1, 2)])


def test_only_prior_month_is_read_even_when_labels_in_current_month_are_bad(monkeypatch):
    cutoff = '2022-09-01'
    pack = {('2022-07-10', 1): ({1: 5, 2: 4, 3: 3}, {'positions': {1: 2, 2: 1, 3: 3}, 'venue': 'X'}),
            (cutoff, 1): (None, None), ('2022-09-19', 1): (None, None)}
    def calibrate(rows, day, platform):
        assert platform == 'hkjc' and day == cutoff and [x['date'] for x in rows] == ['2022-07-10']
        return {'status': 'ok', 'fit_until': '2022-07-10', 'beta_win': .2}
    def lambdas(xs, beta):
        assert beta == .2 and len(xs) == 1 and xs[0]['order'] == [1, 0, 2]
        return .8, .7
    monkeypatch.setattr(r.model, 'params_before', calibrate)
    monkeypatch.setattr(r, 'fit_lambdas', lambdas)
    assert r.monthly_fit(pack, cutoff)[1]['fit_until'] == '2022-07-10'


def test_no_prices_used_or_current_month_calibration():
    before = '2022-07-15'
    fit = dict(lambda2=.8, lambda3=.7, fit_until=before)
    params = dict(a=.05, alpha=.08, gamma=1.0, beta_win=.1, fit_until=before)
    scores = {1: 50, 2: 47, 3: 49, 4: 42, 5: 40}
    legs = r.picks_before(scores, '2022-09-20', params, fit)
    assert list(legs) == ['QIN', 'QPL', 'TCE']
    assert all(len(rows) == 3 for rows in legs.values())
    assert legs['TCE'][0][0] == 1
    for market in ('QIN', 'QPL'):
        assert all(a < b for a, b in legs[market])
    fit['fit_until'] = '2022-09-01'
    with pytest.raises(ValueError, match='earlier month'):
        r.picks_before(scores, '2022-09-20', params, fit)


def test_partial_prices_keep_all_days_and_account_for_each_pool(monkeypatch):
    day = '2022-09-01'
    race = {'date': day, 'race': 1, 'picks': [1, 2, 3, 4, 5]}
    pack = {(day, 1): ({}, race)}
    days = ['2020-09-01', day, '2022-09-04']
    projected = {(day, 1): {'QIN': [(1, 2), (1, 3), (1, 4)],
                           'QPL': [(1, 2), (1, 3), (2, 3)], 'TCE': []}}
    def tables(*a):
        return {'QIN': {(2, 3): 100}, 'QPL': {(1, 2): 20, (1, 3): 40, (2, 3): 60}}
    monkeypatch.setattr(r.base, 'payout_tables', tables)
    report = r.evaluate(days, pack, projected, None, None)
    m = report['matrix']
    assert len(m) == 2 and m[1] == [0] * 18
    assert m[0] == pytest.approx([1, 0, 0, 1, 0, 1, 1, 4., 1.5, 1, 4., 1.2] + [0] * 6)
    assert report['counts']['unpriced_or_unmatched_TCE'] == 1
    assert report['counts']['three_banker_QIN'] == 1
    assert report['counts'].get('three_banker_QPL', 0) == 0
    assert report['summary']['all']['QPL']['three']['hits'] == 1
    with pytest.raises(ValueError):
        r.evaluate(days, pack, {}, None, None)
