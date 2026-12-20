"""CPU control using the entire ordered joint, plus aggregate validation."""
import math
import numpy as np


def joint(p):
    """Compute every ordered probability, then add reverse orders."""
    p = np.asarray(p, dtype=float)
    assert (p > 0).all() and (p < 1).all()
    n = p.shape[1]
    offdiag = 1.0 - np.eye(n)
    remaining = p[:, None, :] * offdiag
    ordered = p[:, :, None] * remaining / remaining.sum(axis=2, keepdims=True)
    q = ordered + ordered.transpose(0, 2, 1)
    assert np.allclose(ordered.sum(axis=2), p, atol=1e-12, rtol=0)
    i, j = np.triu_indices(n, 1)
    return q[:, i, j]


def calculate(n, size=32768, seed=548):
    rng = np.random.default_rng(seed + n)
    moments = np.zeros((4, 5, 8), float)
    lo, hi = np.triu_indices(n, 1)
    for start in range(0, size, 512):
        scores = rng.normal(size=(min(size-start, 512), n))
        rate = np.exp(-np.sort(scores, axis=1))
        base = rate / rate.sum(axis=1, keepdims=True)
        mark = np.sign(rng.uniform(size=base.shape).argsort(axis=1) - n/2 + .5)
        centered = (mark - (mark*base).sum(1)[:, None]) / 2
        same = mark[:, lo] == mark[:, hi]
        pair = joint(base)
        masks = (np.ones_like(same), same, ~same, same[:, :1], ~same[:, :1])
        for i, value in enumerate((0, .25, .50, .75)):
            up = base * (1 + centered * value)
            down = 2 * base - up
            actual = (joint(up) + joint(down)) / 2
            assert np.allclose(actual.sum(1), 1, atol=1e-12, rtol=0)
            for j, mask in enumerate(masks):
                pred = pair[:, :mask.shape[1]][mask]
                expected = actual[:, :mask.shape[1]][mask]
                miss5 = expected < pred * .95
                miss8 = expected < pred * .92
                moments[i, j] += (len(pred), pred.sum(), expected.sum(),
                                  miss5.sum(), miss8.sum(), pred[miss5].sum(),
                                  pred[miss8].sum(), abs(expected-pred).sum())
    return moments


def verify(n, size, values):
    a = np.asarray(values)
    assert a.shape == (4,5,8) and np.isfinite(a).all() and a.min() >= 0
    assert np.all(a[:,0,0] == size * math.comb(n, 2))
    assert np.all(a[:,3:,0].sum(axis=1) == size)
    assert np.allclose(a[:,1:3].sum(axis=1), a[:,0], atol=1e-7, rtol=0)
    assert np.allclose(a[:,0,1:3], size, atol=1e-7, rtol=0)
    assert np.count_nonzero(a[0,:,3:]) == 0
    assert np.all(a[:,:,4] <= a[:,:,3]) and np.all(a[:,:,3] <= a[:,:,0])
    assert np.all(a[:,:,6] <= a[:,:,5]) and np.all(a[:,:,5] <= a[:,:,1]+1e-7)
    return a


if __name__ == '__main__':
    import json
    print('CPU_CONTROL', json.dumps({n: verify(n, 32768, calculate(n)).tolist() for n in (6,10,14)}, allow_nan=False))
