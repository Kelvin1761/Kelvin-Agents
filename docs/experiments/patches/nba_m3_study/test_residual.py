import importlib.util
from datetime import date, timedelta
from pathlib import Path

spec = importlib.util.spec_from_file_location('m3_residual', Path(__file__).with_name('residual.py'))
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)


def corpus_row(**kw):
    r = dict(gid='g1', pid='p1', team='AAA', day='2025-12-01', y=30.0, m_hl=28.0, m_season=27.0, m_l10=28.5, m_last=30.0,
             n=20, started_prev=True, start_share=0.8, spread=5.0, is_fav=True, rest=2, gap_last=2, missed_prev=False,
             pool_prev=0.0, pool_persist=0.0)
    r.update(kw)
    return r


def test_coefficient_lengths_match_feature_vectors():
    assert len(R.M2_COEF) == 23 and len(R.V2_COEF) == 20
    m2, v2 = R.predict(corpus_row())
    assert 20 < m2 < 40 and 20 < v2 < 40


def test_without_persistent_absence_m2_equals_v2_plus_small_terms():
    a = R.predict(corpus_row(pool_persist=0.0))
    b = R.predict(corpus_row(pool_persist=40.0))
    assert abs(a[1] - b[1]) < 1e-9           # v2 ignores pool_persist
    assert abs(a[0] - b[0]) > 0.1            # M2 reacts


def test_corpus_index_applies_m2_population():
    rows = [corpus_row(), corpus_row(pid='p2', m_hl=12.0), corpus_row(pid='p3', spread=None)]
    assert set(R.corpus_index(rows)) == {('g1', 'p1')}


def test_summarize_candidate_rule():
    import numpy as np
    edges = [date(2025, 11, 15), date(2025, 12, 15), date(2026, 1, 15)]
    rows = [{'day': date(2025, 11, 1) + timedelta(days=i * 4), 'spell': i % 12, 'res': 2.0 + (i % 3) * 0.1} for i in range(36)]
    out = R.summarize(rows, 'res', np.random.default_rng(1), edges)
    assert out['spells'] == 12 and out['candidate'] and out['ci'][0] > 0
    few = R.summarize([dict(r, spell=r['spell'] % 5) for r in rows], 'res', np.random.default_rng(1), edges)
    assert not few['candidate']              # < 10 spells


def test_day_boot_is_deterministic_for_seed():
    import numpy as np
    days = [date(2025, 11, 1) + timedelta(days=i % 7) for i in range(30)]
    a = R.day_boot(days, [1.0] * 30, [1.0] * 30, np.random.default_rng(3), reps=50)
    b = R.day_boot(days, [1.0] * 30, [1.0] * 30, np.random.default_rng(3), reps=50)
    assert (a == b).all() and abs(a.mean() - 1.0) < 1e-9
