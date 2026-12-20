import itertools
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paired_class_order as order


def test_top_rated_outside_pair_is_common_even_when_another_runner_wins():
    f = [dict(n=n, rank=n, finish=5-n) for n in range(1, 5)]
    e = dict(date="2022-12-03", runners=list(reversed(f)))
    result = order.row(e, f[2], f[3])
    assert result["control"]["first"] and result["target"]["second"]
    assert not result["control"]["pair_three"] and not result["target"]["pair_two"]
    with pytest.raises(ValueError):
        order.row(e, f[0], f[0])
    with pytest.raises(ValueError):
        order.row(dict(e, runners=f[:2]), f[0], f[1])


def test_enumerate_all_permutations_and_shared_payout_events():
    rows = []
    for orderings in itertools.permutations(range(1, 5)):
        f = [dict(n=i+1, rank=i+1, finish=pos) for i, pos in enumerate(orderings)]
        rows.append(order.row(dict(date="2023-11-10", runners=f), f[0], f[2]))
    summary = order.summary(rows)["results"]
    assert summary["pair_two"]["target"] == 4 and summary["pair_two"]["both"] == 0
    assert summary["pair_three"]["control"] == 12 and summary["pair_three"]["both"] == 6
    assert summary["first_three"]["target"] == 18 and summary["first_three"]["both"] == 12
    assert summary["target_two_partner_three"]["target"] == 8
    assert all(r["difference"] == 0 for r in summary.values())
