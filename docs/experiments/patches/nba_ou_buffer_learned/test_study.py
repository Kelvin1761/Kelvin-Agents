import numpy as np
import study


def sample():
    rng=np.random.default_rng(42)
    return [dict(day=f'2026-11-{day:02}', market=market, p=.5, z=float(z), raw=float(z), y=int(y))
            for day in range(1,16) for market in ('pts','reb','ast','fg3m')
            for z,y in zip(rng.normal(size=5), rng.binomial(1,.5,size=5))]


def test_future_outcomes_do_not_change_prior_predictions():
    rows=sample(); original,coef=study.walk(rows)
    changed=[dict(r,y=1-r['y']) if r['day'] >= '2026-11-14' else dict(r) for r in rows]
    other,coef2=study.walk(changed)
    assert [x for x in original if x[0] < '2026-11-14']==[x for x in other if x[0] < '2026-11-14']
    assert [x for x in coef if x[0] <= '2026-11-14']==[x for x in coef2 if x[0] <= '2026-11-14']


def test_nonnegative_coefficients_and_monotone_spline():
    rows=sample()
    assert np.all(study.fit(rows)[1:]>=0)
    t=study.fit(rows,spline=True)
    assert np.all(t[1:]>=0)
    assert np.all(np.diff(study.spline_basis(np.linspace(-4,4,100)) @ t[1:]) >= -1e-10)


def test_push_excluded():
    assert study.is_push(10,10.0)
    assert not study.is_push(10,10.5)
