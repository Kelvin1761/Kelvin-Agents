import numpy as np
import rank_vs_text as rt


def rec(d, sec):
    return [d, 0, 'X', 1200, '好', sec]


def test_figure_uses_earlier_days_only():
    t = {f'A{i:03d}': [rec(f'2020-01-{1+i%28:02d}', 70 + i % 3)] for i in range(60)}
    t['B001'] = [rec('2020-03-01', 69.)]
    a = rt.figures(t); t['C001'] = [rec('2020-03-01', 50.), rec('2020-04-01', 40.)]
    b = rt.figures(t)
    assert a[('B001', '2020-03-01')] == b[('B001', '2020-03-01')] > 0
    assert ('A000', '2020-01-01') not in a


def test_permutation_keeps_who_has_a_comment_and_debut_status():
    rows = [{'horses': [{'debut': d} for d in (1, 1, 0, 0, 0)]}]
    tr = [[{'k': 1}, {'k': 2}, {'k': 3}, None, {'k': 5}]]
    for s in range(9):
        o, = rt.permute(rows, tr, np.random.default_rng(s))
        assert o[3] is None and {o[0]['k'], o[1]['k']} == {1, 2} and {o[2]['k'], o[4]['k']} == {3, 5}


def test_no_trial_is_neutral():
    assert rt.numbers({'debut': True}, None, None) == [0.] * 8
