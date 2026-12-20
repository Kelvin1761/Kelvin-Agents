"""Independent CPU reference: condition on the number of common-shock days."""
import json
import math
import numpy as np


def mass(n, p):
    if p == 0 or p == 1:
        return np.eye(1, n+1, int(p*n)).ravel()
    return np.array([math.comb(n, k)*p**k*(1-p)**(n-k) for k in range(n+1)])


def mixture(odds, common, days=64, width=8):
    p = 1 / odds
    result = np.zeros(days*width+1)
    for j, weight in enumerate(mass(days, common/100)):
        if not weight:
            continue
        conditional = np.zeros(j*width+1)
        conditional[::width] = mass(j, p)
        independent = mass((days-j)*width, p)
        result += weight * np.convolve(conditional, independent)
    assert abs(result.sum()-1) < 1e-10
    return result


def validate(report):
    assert (report["copies"], report["draws"], report["batch"]) == (131072,4095,256)
    expected = {(odds, level) for odds in (2,5,20) for level in (0,10,35)}
    seen = set()
    for row in report["rows"]:
        odds, shared = row["odds"], row["common"]
        assert (odds, shared) not in seen and (odds, shared) in expected
        seen.add((odds, shared))
        law = mixture(odds, shared)
        naive = mass(512, 1/odds)
        upper = np.cumsum(law[::-1])[::-1]
        cut = [[int(np.count_nonzero(np.cumsum(dist[::-1])[::-1] > alpha))
                for alpha in (0.01, 0.05)] for dist in (naive, law)]
        assert row['thresholds'] == cut
        actual = [float(upper[k]) if k<len(law) else 0. for pair in cut for k in pair]
        assert len(row["exact"]) == 4 and len(row["rates"]) == len(row["se"]) == 6
        assert all(0 <= y <= 1 for y in row["rates"] + row["se"])
        assert all(abs(x-y) < 1e-10 for x,y in zip(row["exact"], actual))
        for i,p in enumerate(actual):
            assert abs(p-row["rates"][i]) <= 6*row["se"][i] + 1/report['copies']
        if odds == 2:
            for i,level in enumerate((0.01, 0.05),4):
                assert row["rates"][i] <= level+6*row["se"][i]
    assert seen == expected
    return len(seen)


if __name__ == '__main__':
    import sys
    from pathlib import Path
    log = Path(sys.argv[1])
    if log.is_symlink() or not 0 < log.stat().st_size < 1_000_000:
        raise ValueError("unexpected output")
    lines = log.read_text().splitlines()
    payload, = [line[len("CLUSTER_NULL "):] for line in lines if line.startswith("CLUSTER_NULL ")]
    report = json.loads(payload)
    print("verified", validate(report))
    for row in report["rows"]:
        print(row['odds'], row['common'], *(round(v * 100, 3) for v in row["exact"] + row["rates"][4:] + row["se"][4:]))
