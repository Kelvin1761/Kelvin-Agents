"""EXP-20261223-06：四個太慢嘅 HKJC forward 改用 dev 四季逐季重擬合。
用法：build.py <pack2/corpus> <base.jsonl> <out 目錄>"""
import collections
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression

ROOT = Path(__file__).resolve().parents[4]
for p in ('hkjc_wong_choi_auto/scripts', 'hkjc_reflector/scripts', 'hkjc_daily_auto'):
    sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing' / p))
sys.path.insert(0, str(ROOT / 'docs/experiments/patches'))
import hkjc_purton_rival as pr  # noqa: E402
import hkjc_replay_compare_v5 as v5  # noqa: E402
import hkjc_screen_purton_rival as screen  # noqa: E402
from hkjc_racing_engine import barrier_trial, performance_figure as pf  # noqa: E402
from hkjc_racing_engine.visitor import is_foreign  # noqa: E402

corpus, base, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
hk = corpus / 'hk_dev_racing'
out.mkdir(parents=True, exist_ok=True)
rows = [json.loads(line) for line in base.open(encoding='utf-8')]
assert max(x['date'] for x in rows) < '2024-08-01'
R = pf.load_results(hk)
assert R.date.max() < '2024-08-01'
trials = json.loads((hk / 'HKJC_Sections/barrier_trials.json').read_text(encoding='utf-8'))
runs = pr.tag_runs(pr.load_runs(hk, [hk / '_research_old_season_results']))
assert max(r['date'] for r in runs) < '2024-08-01'
rides = collections.defaultdict(list)          # 只收跑完嘅仗；用嘅時候嚴格早過今仗
for r in runs:
    rides[r['horse']].append((r['date'], r['jockey']))


def card(x):
    files = list((corpus / 'replay' / x['meeting']).glob(f"* Race {x['race']} 排位表.md"))
    assert len(files) == 1, (x['meeting'], x['race'])
    info, horses, cur = {}, collections.defaultdict(dict), None
    for line in files[0].read_text(encoding='utf-8').splitlines():
        if m := re.match(r'^([^:：]+?)\s*[:：]\s*(.*)$', line):
            k, v = m.group(1), m.group(2).strip()
            if k == '馬號':
                cur = int(v)
            (info if cur is None else horses[cur])[k] = v
    return info, horses


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def rival_flags(x, code, jockeys):
    """賽前版：今場邊個騎由排位表攞（跑唔跑得完都算），上仗騎師由嚴格早過今日嘅紀錄攞。"""
    if pr.PURTON not in jockeys:
        return [0.] * len(code)
    prev = [next((j for d, j in reversed(rides.get(k, [])) if d < x['date']), None) for k in code]
    return [float(p == pr.PURTON and j != pr.PURTON) for p, j in zip(prev, jockeys)]


def features(x):
    info, cards = card(x)
    hs = x['horses']
    c = [cards.get(h['n'], {}) for h in hs]
    code = [d.get('烙號') or '' for d in c]
    w, rt = [num(d.get('負磅')) for d in c], [num(d.get('評分')) for d in c]
    F = {}
    # 資格同 forward arm 一樣：全場有評分、有負磅、冇外隊馬、冇未評分馬。
    eligible = (len(cards) == len(hs) and all(v is not None and math.isfinite(v) for v in w + rt)
                and not any(is_foreign({'horse_code': k, 'import_category': d.get('進口類別')}) for k, d in zip(code, c)))
    if re.search('[一二三]級賽', info.get('班次', '')) and eligible:
        tab = pf.figures_as_of(x['date'], R)
        fig = [pf.figure_w(tab.get(k), a) for k, a in zip(code, w)]
        have = [f for f in fig if f is not None]
        mf = sum(have) / len(have) if have else 0.0
        F['GR'] = [[((r - np.mean(rt)) - (a - np.mean(w))) / 10 * (.5 if f is not None and f < mf else 1.)]
                   for r, a, f in zip(rt, w, fig)]
    if x['awt']:
        tab = pf.figures_as_of(x['date'], R)
        seg = pf.segment_figures(x['date'])['awt']
        gap = [pf.segment_gap(tab.get(k), seg.get(k), a) if a is not None else None for k, a in zip(code, w)]
        F['AF'] = [[g['gap'], 1.] if g else [0., 0.] for g in gap]
    if any(h['debut'] for h in hs):
        z = []
        for h, k in zip(hs, code):
            t = barrier_trial.last_trial_figure(k, x['date'], trials) if h['debut'] else None
            z.append([t[1] - barrier_trial.MU if t and t[1] is not None else 0.])
        F['TT'] = z
    flag = rival_flags(x, code, [pr._clean_jockey(d.get('騎師')) for d in c])
    if any(flag):
        F['PR'] = [[f] for f in flag]
    return {k: np.array(a) - np.mean(a, axis=0) for k, a in F.items()}


feats = [features(x) for x in rows]
DIM = {'GR': 1, 'AF': 2, 'TT': 1, 'PR': 1}


def fit(name, before):
    X, Y = [], []
    for x, f in zip(rows, feats):
        if v5.season(x['date']) >= before:
            continue
        raw = np.array([h['raw'] for h in x['horses']])
        z = f.get(name, np.zeros((len(raw), DIM[name])))
        for a, b, h in zip(raw - raw.mean(), z, x['horses']):
            if h['pos']:
                X.append([a, *b])
                Y.append(h['pos'] <= 3)
    X = np.array(X)
    sd = X.std(0)
    assert (sd > 0).all(), name
    k = LogisticRegression(C=1e6, max_iter=20000).fit(X / sd, Y).coef_[0] / sd
    return k[1:] / k[0]


for name in DIM:
    beta = {s: (np.array([-.5]) if name == 'PR' else fit(name, s)) for s in (2021, 2022, 2023)}
    touched = [(x, f) for x, f in zip(rows, feats) if name in f and np.abs(f[name]).max() > 1e-9]
    print(name, 'β', {s: np.round(b, 2).tolist() for s, b in beta.items()}, '有郁場數', len(touched),
          '計分季', sum(v5.season(x['date']) >= 2021 for x, _ in touched))
    with (out / f'{name}.jsonl').open('w', encoding='utf-8') as fh:
        for x, f in zip(rows, feats):
            b, y = beta.get(v5.season(x['date'])), dict(x, arm=name)
            if b is not None and name in f:
                y['horses'] = [dict(h, raw=round(h['raw'] + float(a), 4)) for h, a in zip(x['horses'], f[name] @ b)]
                y['picks'] = [h['n'] for h in sorted(y['horses'], key=lambda h: -h['raw'])]
            fh.write(json.dumps(y, ensure_ascii=False) + '\n')

rank = {(x['date'], x['race'], str(n)): i for x in rows for i, n in enumerate(x['picks'])}
S = [dict(r, plc=r['pos'] <= 3, mband=min(rank[k] // 2, 5)) for r in runs
     if r['pos'] and (k := (r['date'], r['race'], r['horse_no'])) in rank]
print('PR 過篩：case', sum(r['purton_rival'] for r in S), '模型鏡頭 %.2fpp' % screen.gap(S, 'mband'),
      'CI %.2f, %.2f' % screen.boot(S, lambda s: screen.gap(s, 'mband')))
