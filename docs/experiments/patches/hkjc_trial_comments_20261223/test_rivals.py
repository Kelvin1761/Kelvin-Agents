import rivals


def race(d, order):
    return {'date': d, 'horses': [{'id': i, 'pos': p + 1} for p, i in enumerate(order)]}


G = [[{'code': c, 'day': '2021-02-01', 'order': j + 1} for j, c in enumerate(['X', 'A'])], [{'code': c, 'day': '2021-02-01', 'order': j + 1} for j, c in enumerate(['Y', 'D'])]]
PAST = [race('2021-01-01', 'ABCD'), race('2021-01-10', 'ABCD')]


def test_stronger_rival_gives_higher_quality_and_self_is_excluded():
    q = rivals.rival_strength(PAST, G)
    assert q[('X', '2021-02-01')] > 0 > q[('Y', '2021-02-01')] and q[('A', '2021-02-01')] == 0


def test_races_on_or_after_trial_day_are_ignored():
    later = PAST + [race('2021-02-01', 'DCBA'), race('2021-03-01', 'DCBA')]
    assert rivals.rival_strength(later, G) == rivals.rival_strength(PAST, G)


def test_group_split():
    assert [len(g) for g in rivals.groups(G[0] + G[1])] == [2, 2]
