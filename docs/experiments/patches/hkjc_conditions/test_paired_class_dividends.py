from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paired_class_dividends as lab


def field(n=7):
    return dict(runners=[dict(n=x, rank=x) for x in reversed(range(1, n + 1))])


def test_interchange_uses_same_first_remaining_partner_and_same_three_legs():
    e = field()
    a, b = lab.tickets(e, {"n": 1}, {"n": 4})
    assert a["QIN"] == [(1, 2)] and b["QPL"] == [(2, 4)]
    assert len(a["TCE"]) == len(b["TCE"]) == 6
    assert set(a["TCE"]) == {(x, y, z) for x, y in ((1, 2), (2, 1)) for z in (3, 5, 6)}
    assert set(b["TCE"]) == {(x, y, z) for x, y in ((4, 2), (2, 4)) for z in (3, 5, 6)}
    assert lab.pay([[a, b]], "TCE", {(2, 1, 6): 120}) == {"target": 2, "control": 0}


def test_each_race_costs_one_regardless_of_number_of_pairs_and_simultaneous_hits():
    e = field()
    cards = [lab.tickets(e, {"n": a}, {"n": b}) for a, b in ((2, 3), (4, 5))]
    table = {(1, 2): 22, (1, 3): 50, (2, 3): 120}
    assert lab.pay(cards, "QPL", table) == {"target": 1.1, "control": 2.5}
    with pytest.raises(ValueError):
        lab.pay([lab.tickets(field(5), {"n": 1}, {"n": 2})], "TCE", {})
    with pytest.raises(ValueError):
        lab.tickets(e, {"n": 2}, {"n": 2})


def test_remove_whole_races_including_their_stakes():
    stats = lab.describe([dict(target=v, control=0, pairs=1) for v in (2., 0., 9., 4.)])
    assert stats["target"]["roi"] == [2.75, 1., 0.]
    assert stats["control"]["roi"] == [-1., -1., -1.]
    assert lab.describe([])["target"]["roi"] == [None] * 3
