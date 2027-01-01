import numpy as np
import pandas as pd
import pytest
from scipy.optimize import check_grad

import local_data as data
import local_fit as fit
import local_study as study


def sample():
    keys = pd.DataFrame(
        dict(
            date="2024-07-31",
            race=3,
            meeting="2024-07-31_ShaTin",
            number=1,
            n=range(1, 6),
            id=list("ABCDE"),
            status=["1", "2", "3", "PU", "4"],
            sp=[3.0, 4.0, 9.0, 16.0, 6.0],
        )
    )
    frame = keys[data.KEY].assign(pos=np.nan, raw=60.0, x_field=5)
    replay = keys[data.RKEY].assign(formal=[61.0, 58.0, 70.0, 60.0, 61.0], official_pos=[1, 2, 3, 99, 4])
    return frame, keys, replay


def test_join_boundaries_status_and_rerun():
    f, k, r = sample()
    got, _ = data.pair(f, k, r, {i: "2024-07-31" for i in k.id})
    assert list(got.pos) == [1, 2, 3, 99, 4] and got.no_hk.all()
    again, _ = data.pair(f[::-1], k[::-1], r[::-1], {i: "2024-07-31" for i in k.id})
    pd.testing.assert_frame_equal(got, again)
    for bad in [
        k.assign(date="2024-08-01"),
        k.assign(meeting="2024-07-30_ShaTin"),
        k.assign(n=1),
        k.assign(id="X"),
        k.iloc[:-1],
    ]:
        with pytest.raises(ValueError):
            data.pair(f, bad, r, {})
    for bad in [r.iloc[:-1], r.assign(official_pos=3), r.assign(formal=np.nan)]:
        with pytest.raises(ValueError):
            data.pair(f, k, bad, dict.fromkeys(k.id))
    with pytest.raises(ValueError):
        data.pair(f, k, r, {})
    with pytest.raises(ValueError):
        data.pair(f.assign(pos=1), k, r, dict.fromkeys(k.id))


def test_common_exclusions():
    f, k, r = sample()
    good = pd.concat([k, k.assign(race=4, number=2)])
    ff = pd.concat([f, f.assign(race=4)])
    rr = pd.concat([r, r.assign(number=2)])
    for reason in ["missing_price", "top_three"]:
        changed = good.copy()
        replay = rr.copy()
        at = changed.race.eq(4) & changed.n.eq(2)
        if reason == "missing_price":
            changed.loc[at, "sp"] = np.nan
        else:
            changed.loc[at, "status"] = "1 平頭馬"
            replay.loc[replay.number.eq(2) & replay.n.eq(2), "official_pos"] = 1
        got, counts = data.pair(ff, changed, replay, dict.fromkeys(k.id))
        assert set(got.race) == {3} and counts[reason] == 1


def test_history_local_prior_and_same_day():
    runs = [
        dict(date="01/03/2023", venue_track="東京/草地", pos="2"),
        dict(date="01/04/2023", venue_track="沙田全天候", pos="WX"),
        dict(date="02/04/2023", venue_track='跑馬地草地"A"', pos="PU"),
    ]
    assert data.first_hk(runs) == "2023-04-02"
    assert data.first_hk(runs[:2]) is None


def test_scaling_uses_training_only():
    x = np.array([[1.0, np.nan, 7.0], [3.0, np.nan, np.nan]])
    tr, te = fit.standardize(x, np.array([[1000.0, 88.0, 9.0]]))
    assert np.isfinite(tr).all() and np.isfinite(te).all()
    assert tr[0, 0] == -1 and te[0, 0] == 998
    assert np.all(te[:, 1:3] == 0)


@pytest.mark.parametrize("arm", ["A0", "A1", "A2", "A3"])
def test_loss_and_gradient(arm):
    pos = np.array([3, 99, 2, 1, 4, 1, 2, 3, 4])
    group = np.repeat([10, 12], [5, 4])
    obj = fit.race_loss(arm, group, pos)
    x = np.random.default_rng(7).normal(size=9)
    assert check_grad(lambda a: obj(a)[0], lambda a: obj(a)[1], x) < 2e-6
    # At equal utilities, A0 and A1 have logistic loss log(2).
    expected = {"A0": np.log(2), "A1": np.log(2), "A2": np.log([5, 4, 3, 4, 3, 2]).mean(), "A3": np.log([5, 4]).mean()}
    assert obj(x * 0)[0] == pytest.approx(expected[arm])
    assert obj(-pos.astype(float))[0] < obj(pos.astype(float))[0] or arm == "A0"


def test_a4_preserves_exact_market_mass_and_no_debut_control():
    race = np.repeat([1, 2, 3], 4)
    q = np.tile([0.4, 0.3, 0.2, 0.1], 3)
    mask = np.array([True] * 4 + [False] * 4 + [True, False, False, True])
    a0 = np.tile([0.1, 0.2, 0.3, 0.4], 3)
    p = fit.allocate(race, q, mask, np.arange(12.0) / 4, a0)
    assert np.allclose(p[mask], q[mask]) and np.array_equal(p[4:8], a0[4:8])
    assert np.allclose(p.reshape(3, 4).sum(1), 1)
    assert np.isclose(p[-2] / p[-3], np.exp(0.25))


def test_draft_ci_sign_and_multiplicity():
    assert study.draft([-2, -1], 0.1) == "REJECT（明顯變差）"
    assert study.draft([-1, 2], 0.01) == "樣本分唔到"
    assert study.draft([0.1, 1], 0.08) == "正區間，未過 Holm"
    assert study.draft([0.1, 1], 0.02) == "值得再驗"


def seasons_sample():
    rng = np.random.default_rng(3)
    rows = []
    rid = 0
    for y in range(2020, 2024):
        for day in range(1, 11):
            for number in [1, 2]:
                rid += 1
                pos = rng.permutation([1, 2, 3, 4, 99])
                for n in range(5):
                    rows.append(
                        dict(
                            date=f"{y}-09-{day:02d}",
                            season=y,
                            race=rid,
                            number=number,
                            n=n + 1,
                            sp=3 + rng.random() * 10,
                            pos=int(pos[n]),
                            formal=rng.normal(),
                            no_hk=number == 2 and n == 4,
                            feature=rng.normal(),
                        )
                    )
    return pd.DataFrame(rows)


def test_chronological_end_to_end_and_future_label_invariance():
    frame = seasons_sample()
    scored, folds = study.stage_one(frame, ["feature"])
    evaluated, market = study.stage_two(scored)
    assert set(evaluated.season) == {2021, 2022, 2023}
    assert folds[2020]["train"]["last"] == "2020-09-07" and folds[2020]["test"]["first"] == "2020-09-08"
    for info in [*folds.values(), *market.values()]:
        assert info["train"]["last"] < info["test"]["first"]
    future = frame.copy()
    future.loc[future.season.eq(2023), "pos"] = future.loc[future.season.eq(2023), "pos"].replace({1: 3, 3: 1})
    changed, _ = study.stage_one(future, ["feature"])
    changed, _ = study.stage_two(changed)
    np.testing.assert_array_equal(evaluated.filter(regex="^p_"), changed.filter(regex="^p_"))
    # Today's prices cannot reach the first-stage fits.
    future["sp"] *= 1 + future.n / 2
    changed, _ = study.stage_one(future.assign(pos=frame.pos), ["feature"])
    np.testing.assert_array_equal(scored[list(study.ARMS)], changed[list(study.ARMS)])


def test_bootstrap_ratios_and_determinism():
    rows = pd.DataFrame(
        dict(
            race=[1, 2, 3, 4],
            season=[2021, 2021, 2022, 2023],
            date=["2021-09-01"] * 2 + ["2022-09-01", "2023-09-01"],
            field=[5, 8, 9, 12],
            no_hk_count=[0, 2, 0, 2],
            p_market=[0.22, 0.23, 0.12, 0.08],
        )
    )
    rows["log_field"] = np.log(rows.field)
    for arm in study.COMBINED:
        rows["p_combined_" + arm] = rows.p_market * 1.1
    e = study.evidence(rows)
    assert e == study.evidence(rows.iloc[::-1])
    absent = study.evidence(rows.assign(no_hk_count=0))["contrasts"]["A4-market"]
    assert absent["draft"] == "無干預" and absent["holm"] == 1
    for arm in study.CANDIDATES:
        stat = e["contrasts"][arm + "-market"]
        assert stat["dll"] == pytest.approx(np.log(1.1))
        assert stat["dr2"] == pytest.approx(np.log(1.1) / rows.log_field.mean())
        assert stat["dr2_ci"] == pytest.approx([stat["dr2"]] * 2)


def test_official_lower_placing_conflict_and_valid_tie():
    f, k, r = sample()
    f["x_field"] = 6
    f = pd.concat([f, f.iloc[[0]].assign(n=6)])
    k = pd.concat([k, k.iloc[[0]].assign(n=6, id="F", status="5")])
    r = pd.concat([r, r.iloc[[0]].assign(n=6, official_pos=5)])
    starts = dict.fromkeys(k.id)
    # Two independently confirmed sources can still have an impossible rank gap.
    invalid = k.copy()
    invalid.loc[invalid.n.eq(6), "status"] = "8"
    invalid_replay = r.copy()
    invalid_replay.loc[invalid_replay.n.eq(6), "official_pos"] = 8
    got, counts = data.pair(f, invalid, invalid_replay, starts)
    assert got.empty and counts["placing_conflict"] == 1
    k.loc[k.n.isin([5, 6]), "status"] = "4 平頭馬"
    r.loc[r.n.isin([5, 6]), "official_pos"] = 4
    got, counts = data.pair(f, k, r, starts)
    assert len(got) == 6 and not counts.get("placing_conflict")


def test_market_price_and_ranking_inputs_keep_runner_identity():
    from local_rulers import records

    f, k, r = sample()
    df, _ = data.pair(f, k, r, dict.fromkeys(k.id))
    df = df.assign(x_awt=0, A0=[2.0, 3.0, 4.0, 5.0, 6.0])
    market, ranked = records(df, "A0")
    assert ranked[0]["picks"] == [5, 4, 3, 2, 1]
    assert market[0]["rows"][3] == dict(name="4", pos=99, ability=5.0, sp=16.0)
    with pytest.raises(ValueError):
        records(df.assign(n=1), "A0")


def test_a4_no_intervention_without_fit_and_unestimable_mixed_field():
    frame = pd.DataFrame(
        dict(
            race=[1] * 5,
            pos=[3, 4, 1, 2, 99],
            A0=[1.0, 2.0, 4.0, 3.0, 0.0],
            logq=np.log([0.1, 0.2, 0.4, 0.2, 0.1]),
            no_hk=False,
        )
    )
    a0 = np.array([0.03, 0.21, 0.45, 0.26, 0.05])
    pred, weights = fit.debut_fit(frame, frame, a0)
    assert weights is None and np.array_equal(pred, a0)
    pred, weights = fit.debut_fit(frame, frame.assign(no_hk=True), a0)
    assert weights is None and np.allclose(pred, np.exp(frame.logq))
    with pytest.raises(ValueError, match="informative"):
        fit.debut_fit(frame, frame.assign(no_hk=[True, False, False, False, False]), a0)


def test_precision_retry_checks_original_gradient_and_loss():
    from local_rulers import verify_stationary

    def quadratic(w, races, use_model):
        return float(np.sum((w - 2) ** 2)) * len(races), 2 * (w - 2) * len(races)

    new, receipt = verify_stationary(quadratic, np.array([1.99999]), [1, 2], False)
    np.testing.assert_allclose(new, [2.0], atol=1e-10)
    assert receipt["gradient_after"] < 1e-7 < receipt["gradient_before"]

    def impossible(w, races, use_model):
        return 1.0, np.ones(1)

    with pytest.raises(ValueError, match="convergence"):
        verify_stationary(impossible, np.ones(1), [1], False)
