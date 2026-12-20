"""Synthetic checks only, no access to production or development packs."""

import importlib.util
from collections import Counter
from pathlib import Path

import pytest


def load(name):
    spec = importlib.util.spec_from_file_location("paired_" + name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


a = load("aggregate")


def card(r=1, gap=8):
    return {
        "date": "day",
        "race": r,
        "venue": "ST",
        "picks": [1, 2, 3, 4, 5],
        "field": 5,
        "horses": [{"n": i, "raw": 100 - i + (gap - 1 if i == 1 else 0)} for i in range(1, 6)],
    }


def test_selection_earliest_before_eligibility_no_replacement(monkeypatch):
    monkeypatch.setattr(a.historic.scoring, "to_display_scale", float)
    cards, selected = a.rank_days([card(2, 9), card(1, 9), card(3, 8)])
    assert selected["day"] == 1
    counts = Counter()
    (row,) = a.aggregate(cards, selected, {"day": {2: ("B", {"WIN": {"leader": 100}})}}, counts)
    assert row[18:] == [0] * 6 and counts["largest_unsettled"] == 1


def test_incomplete_day_does_not_backfill(monkeypatch):
    monkeypatch.setattr(a.historic.scoring, "to_display_scale", float)
    for bad in [
        card(3),
        {**card(2), "venue": "HV"},
        {**card(2), "picks": [1, 1, 2, 3, 4]},
        {**card(2), "picks": [2, 1, 3, 4, 5]},
        {**card(2), "field": 7},
    ]:
        assert a.rank_days([card(), bad])[1]["day"] is None


def test_daily_returns_grouped_by_identical_settled_races():
    cards = {"day": [card(1), card(2)]}
    markets = {"QIN": {"banker": 2.5, "box": 1.0}, "WIN": {"leader": 3.2}}
    other = {"QIN": {"banker": 0.0, "box": 0.0}, "WIN": {"leader": 0.0}}
    counts = Counter()
    (row,) = a.aggregate(cards, {"day": 1}, {"day": {1: ("A", markets), 2: ("C", other)}}, counts)
    assert row[:3] == [2, 2.5, 1] and row[9:12] == [1, 2.5, 1]
    assert row[18:] == [1, 3.2, 1.6, 1, 1, 0.5]
    assert counts["complete_dates"] == 1
    (row,) = a.aggregate(cards, {"day": 1}, {"day": {1: ("A", markets)}}, counts)
    assert not any(row[18:]) and counts["largest_only_return"] == 3.2


def test_payout_arms_and_qpl_hits():
    picks = [1, 2, 3, 4, 5]
    for market, counts in (("QIN", (10, 4)), ("QPL", (10, 4)), ("TCE", (60, 12))):
        arms = a.historic.bets(market, picks)
        assert tuple(map(len, (arms["box"], arms["banker"]))) == counts
    assert sum(t in {(1, 2), (1, 3), (2, 3)} for t in a.historic.bets("QPL", picks)["banker"]) == 2


def test_no_unapproved_sample(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("[]")
    with pytest.raises(ValueError, match="wrong development"):
        a.run(p, tmp_path, tmp_path)


def test_absent_pool_is_never_zero(monkeypatch, tmp_path):
    race = {"date": "day", "race": 1, "finish": [1, 2, 3], "picks": [1, 2, 3, 4, 5]}
    with a.gzip.open(tmp_path / "day_1.html.gz", "wt") as f:
        f.write("not html")
    counts = Counter()
    assert a.settle(race, tmp_path, tmp_path, counts) == {} and counts["unmatched"] == 1
    monkeypatch.setattr(
        a.historic, "html_result", lambda *_: {"WIN": [{"combination": "1", "dividend_hkd_per_10": 21.0}]}
    )
    assert a.settle(race, tmp_path, tmp_path, counts) == {"WIN": {"leader": 2.1}}
    assert counts["unpriced_QPL"] == 1


def daily():
    def make(n):
        return [n, 2.0 * n, 1.0 * n] * 3 + [1, 2.0, 1.0] * 3 + [1, 2.0, 1.0, 1, 1.0, 0.5]

    return [make(8 if i < 169 else 7) for i in range(352)]


def test_anonymous_contract_rejects_extras_and_hidden_rows():
    p = load("paired_intervals")
    assert p.validate(daily()) == [2633] * 3 + [352] * 5
    for index, value in ((0, True), (1, float("nan")), (4, "private"), (10, 100), (21, 0), (23, 2.0)):
        matrix = daily()
        matrix[0][index] = value
        with pytest.raises(ValueError):
            p.validate(matrix)
    with pytest.raises(ValueError):
        p.validate(daily()[:-1])
    with pytest.raises(ValueError):
        p.validate([r + ["unexpected"] for r in daily()])


def test_analytic_constant_effect_both_block_sizes(monkeypatch):
    p = load("paired_intervals")
    monkeypatch.setitem(a.sys.modules, "paired_intervals", p)
    cpu = load("paired_local")
    out = cpu.run(daily(), draws=256)
    assert out["delta"] == [1.0] * 7 + [0.5]
    for b in ("1", "8"):
        assert out[b]["empty"] == [0] * 8
        assert out[b]["q"] == [[1.0] * 5] * 7 + [[0.5] * 5]
