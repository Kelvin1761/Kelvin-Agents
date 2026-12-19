"""Exploratory audit only. No filesystem or network reads from racing data."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import model_priority_audit as A  # noqa: E402


def test_order_projection_pools_inversions_and_respects_exact_ties():
    model = np.array([.3, .4, .2, .1])
    market = np.array([.1, .1, .7, .1])
    out = A.preserve_order(model, market)
    assert np.allclose(out, [.3, .3, .3, .1])
    tie = A.preserve_order([.5, .2, .2, .1], [.3, .1, .5, .1])
    assert tie[1] == tie[2]
    assert np.allclose(A.preserve_order(model, model), model)


def test_joint_probabilities_preserve_ranked_and_model_marginals():
    rng = np.random.default_rng(802)
    for size in (4, 8, 14, 22):
        for _ in range(15):
            m = rng.dirichlet(np.ones(size))
            p = rng.dirichlet(np.ones(size))
            generated = A.distributions(m, p)
            new, joint = generated["partner"]
            assert np.array_equal(new, m)
            assert np.allclose(joint.sum(axis=1), m)
            assert joint[0, 1] == pytest.approx(m[0] * (
                .6 * m[1]/(1-m[0]) + .4 * p[1]/(1-p[0])))
            assert np.all(np.diff(generated["ranked"][0][np.argsort(-m)]) <= 1e-15)
            for win, ordered in generated.values():
                assert not np.diag(ordered).any()
                assert np.triu(ordered + ordered.T, 1).sum() == pytest.approx(1)
                assert np.allclose(ordered.sum(axis=1), win)
            for k in ("partner", "ranked"):
                assert A.evaluate(m, p, 0, 1)[k][4] == 0


def test_banker_always_original_leader_and_no_payout_claim():
    # A strong model margin can outweigh a very short quote. Both
    # directions must be included even though we only compare one fixed anchor.
    strong = A.evaluate([.4, .35, .15, .1], [.01, .03, .94, .02], 0, 2)
    assert strong["partner"][2] == 0 and strong["partner"][3] == 0
    m = [.42, .26, .22, .10]
    p = [.16, .06, .74, .04]
    report = A.evaluate(m, p, 0, 2)
    reverse = A.evaluate(m, p, 2, 0)
    assert report["model"][2] == 0 and report["partner"][2] == 1
    assert report["partner"][3] == 1 and report["ranked"][3] == 0
    assert report["partner"][1] == report["model"][1]
    for k in A.METHODS:
        assert report[k][0] == reverse[k][0]
        assert report[k][2] == reverse[k][2]
    assert A.contrasts(report)[-1] == 1
    assert A.contrasts(report)[5] == 1
    assert np.allclose(A.contrasts(A.evaluate(m, m, 0, 2))[:-1], 0)


@pytest.mark.parametrize("bad", [[.4, .4, .2], [1, 0, 0], [np.nan, .3, .2],
                                  [.1, .2, .4], [.7, .3], [.7, -.1, .4]])
def test_invalid_inputs_never_silently_override_model(bad):
    with pytest.raises(ValueError):
        A.evaluate(bad, [.5, .4, .1], 0, 1)


def test_changed_paired_set_is_rejected(monkeypatch):
    def fake(*args, observe):
        observe("2026-11-19", [.4, .3, .2, .1], [.3, .2, .4, .1], 1, 2)
        return {"price_index_sha256": A.PRICE_INDEX, "days": 1, "paired_races": 1}
    monkeypatch.setattr(A, "paired_replay", fake)
    with pytest.raises(ValueError, match="changed"):
        A.run(None, None, None)


def test_cloud_allowlist_checks_counts_pairing_and_rejects_extra_fields(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[4] /
                                   "docs/experiments/patches/market_priority"))
    import paired_resample as B
    data = [[.1, .4, -.2, .1, 0, 1, -1, 28] for _ in range(86)]
    data[-1][-1] = 42
    assert B.daily_totals(data) == data
    for bad in (data[:-1], data+[data[0]], [data[0]+["name"]]+data[1:]):
        with pytest.raises(ValueError):
            B.daily_totals(bad)
    for i, v in ((0, False), (0, "0"), (1, .7), (3, np.inf), (4, np.nan),
                 (5, .1), (6, -50), (7, 27)):
        sample = [row[:] for row in data]
        sample[0][i] = v
        with pytest.raises(ValueError):
            B.daily_totals(sample)
