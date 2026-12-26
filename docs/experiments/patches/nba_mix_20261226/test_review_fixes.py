import numpy as np
import pytest
import mix_blend as blend
import mix_data as data
import mix_synth as synth
import mix_sgm as sgm
import run


def test_insufficient_days_candidates_are_unjudged():
    d = synth.legs(1, days=16, games=4, players=8, lines=(.8, -.8), signal=1, spread=.8)
    r, _ = blend.judge(d, min_days=100)
    assert all(c['passes'] is None and '唔判' in c['reading'] for c in r['candidates'].values())


def test_simulation_preserves_void_and_line_monotonicity():
    d = synth.legs(1, days=1, games=1, players=2, lines=(.8, -.8))
    d['outcome'][0] = 'void'
    out = synth.draw(d, 1, np.random.default_rng(4))
    assert out['outcome'][0] == 'void'
    for i in range(0, len(out['y']), 2):
        assert out['truth'][i] >= out['truth'][i+1]


def test_nonfinite_tolerance_rejected(tmp_path):
    path = tmp_path / "dev.csv"
    synth.write_legs(path, synth.legs(1, days=1, games=1, players=2))
    with pytest.raises(data.InputError, match="容差"):
        data.load_legs([(path, "dev")], tolerance=float("nan"))


def test_unapproved_confirmation_disabled():
    with pytest.raises(data.DecemberLocked):
        run.confirm(None, {})


def test_sparse_sgm_does_not_make_positive_verdict():
    pairs = []
    for i in range(105):
        arm = lambda ident, val: {'id':ident, 'state':'win', 'money':dict.fromkeys(sgm.FORMULAS, val), 'p_win_correlated':.5, 'p_win_independent':.5, 'price':2.0}
        pairs.append({'date':str(i % 15), 'current':arm('a',0), 'new':arm('b' if i < 4 else 'a',1 if i < 4 else 0)})
    report = sgm._report(pairs)
    assert report['informative_days'] == 4
    assert not sgm.has_evidence(report)


def test_formal_eval_window_cannot_be_changed(tmp_path):
    assert run.main(["blend", "--legs", str(tmp_path / "missing"), "--eval-from", "2026-11-10"]) == 2
