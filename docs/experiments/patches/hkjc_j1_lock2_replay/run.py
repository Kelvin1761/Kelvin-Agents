"""EXP-20261212-05: paired dev-only replay of archived walk-forward J1."""
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing'))
from eval_metrics import race_metrics

ARCHIVE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/analysis/replay_all/v4')
LO, HI = '2020-09-01', '2024-07-31'
METRICS = ('top3_capture_at5', 'gold', 'good_positional', 'ndcg_at5', 'top2_hits', 'champion')
DATE = re.compile(r'"date"\s*:\s*"(\d{4}-\d\d-\d\d)"')


def load_dev(path):
    out = {}
    with path.open() as f:
        for line in f:
            m = DATE.search(line)
            if not m or not LO <= m.group(1) <= HI:
                continue
            x = json.loads(line)
            if 'horses' not in x:
                continue
            key = (x['meeting'], x['race'])
            if key in out:
                raise ValueError(f'duplicate race {key}')
            out[key] = x
    return out


def season(d):
    return int(d[:4]) - (int(d[5:7]) < 9)


def ranked(horses):
    return sorted(horses, key=lambda h: (-float(h['raw']), int(h['n'])))


def lock_order(base, joint):
    b = ranked(base)
    j = {h['n']: h for h in joint}
    if len(j) != len(joint) or set(j) != {h['n'] for h in b}:
        raise ValueError('runner mismatch')
    if len(b) < 3:
        return [h['n'] for h in b]
    mid = b[2:6]
    slots = [float(h['raw']) for h in mid]
    if (len(set(slots)) != len(slots) or float(b[1]['raw']) == slots[0]
            or (len(b) > 6 and float(b[6]['raw']) == slots[-1])):
        return [h['n'] for h in b]
    return [h['n'] for h in b[:2]] + sorted((h['n'] for h in mid), key=lambda n: (-float(j[n]['raw']), int(n))) + [h['n'] for h in b[6:]]


def values(picks, pos):
    m = race_metrics(picks, [n for n, p in pos.items() if p <= 3], actual_pos=pos)
    return np.array([float(m[k]) for k in METRICS])


def main():
    base, joint = load_dev(ARCHIVE / 'dist_D1.jsonl'), load_dev(ARCHIVE / 'joint_J1.jsonl')
    if set(base) != set(joint):
        raise ValueError('dev race sets differ')
    rows = []
    for key in sorted(base):
        b, j = base[key], joint[key]
        if b['date'] != j['date']:
            raise ValueError(f'date mismatch {key}')
        bh, jh = b['horses'], j['horses']
        if len({h['n'] for h in bh}) != len(bh):
            raise ValueError(f'duplicate runner {key}')
        if {h['n']: h['pos'] for h in bh} != {h['n']: h['pos'] for h in jh}:
            raise ValueError(f'outcomes mismatch {key}')
        pos = {h['n']: h['pos'] for h in bh if h['pos']}
        if sum(p <= 3 for p in pos.values()) < 3:
            continue
        bp = [h['n'] for h in ranked(bh)]
        lp = lock_order(bh, jh)
        jp = [h['n'] for h in ranked(jh)]
        bv, lv, jv = (values(p, pos) for p in (bp, lp, jp))
        assert lp[:2] == bp[:2] and lv[2] == bv[2] and lv[4] == bv[4] and lv[5] == bv[5]
        rows.append((key, b['date'], bv, lv, jv))
    if not rows:
        raise ValueError('no eligible races')
    days = sorted({r[1] for r in rows})
    dayidx = defaultdict(list)
    for i, r in enumerate(rows):
        dayidx[r[1]].append(i)
    arr = np.array([[r[2], r[3], r[4]] for r in rows])
    rng = np.random.default_rng(20261212)
    samples = []
    for _ in range(2000):
        idx = np.concatenate([dayidx[days[i]] for i in rng.integers(0, len(days), len(days))])
        dif = arr[idx, 1:, :] - arr[idx, :1, :]
        means = dif.mean(axis=0)
        means[:, 4:] = dif[:, :, 4:].sum(axis=0)
        samples.append(means)
    boot = np.asarray(samples)
    def summary(a, bs=None):
        result = {}
        for arm_i, name in enumerate(('lock2', 'full_j1'), 1):
            d = a[:, arm_i, :] - a[:, 0, :]
            point = d.mean(axis=0)
            point[4:] = d[:, 4:].sum(axis=0)
            entry = {}
            for i, metric in enumerate(METRICS):
                item = {'base': float(a[:, 0, i].sum() if i >= 4 else a[:, 0, i].mean()),
                        'candidate': float(a[:, arm_i, i].sum() if i >= 4 else a[:, arm_i, i].mean()),
                        'delta': float(point[i])}
                if bs is not None:
                    item['ci95'] = [float(v) for v in np.percentile(bs[:, arm_i - 1, i], [2.5, 97.5])]
                entry[metric] = item
            result[name] = entry
        return result
    overall = summary(arr, boot)
    assert overall['lock2']['good_positional']['delta'] == 0
    c, g = overall['lock2']['top3_capture_at5'], overall['lock2']['gold']
    verdict = ('SUPPORTS trial-live' if c['ci95'][0] > 0 and g['delta'] >= 0 else
               'CONTRADICTS' if c['delta'] <= 0 or g['ci95'][1] < 0 else 'INCONCLUSIVE')
    seasons = {}
    for s in sorted({season(r[1]) for r in rows}):
        idx = [i for i, r in enumerate(rows) if season(r[1]) == s]
        seasons[str(s)] = {'races': len(idx), 'days': len({rows[i][1] for i in idx}), 'metrics': summary(arr[idx])}
    result = {'window': [LO, HI], 'races': len(rows), 'race_days': len(days),
              'sample_sha256': hashlib.sha256('\n'.join(f'{r[0][0]}|{r[0][1]}' for r in rows).encode()).hexdigest(),
              'bootstrap': {'blocks': 'race-day', 'resamples': 2000, 'seed': 20261212, 'ci': 'percentile 95%'},
              'metric_units': 'rates and ndcg as fractions; top2_hits and champion as counts',
              'overall': overall, 'seasons': seasons, 'decision_rule': verdict}
    output = Path(__file__).with_name('result_dev.json')
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
