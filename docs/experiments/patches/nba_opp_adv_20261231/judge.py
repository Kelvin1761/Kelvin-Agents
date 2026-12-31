"""EXP-20261231-02 判決（預先寫死；系統 Python 3.9）。用 pack.py 出嗰份（ROWS、TESTS、JOB_ARMS、OPEN、KNOWN_JOB 已填）封存登記。

  python3 judge.py <j1> <j2> …（次序 = JOB_ARMS）
每個參數係 pred.csv.gz，或者入面只有一個 pred.csv.gz 嘅資料夾。登記時用 colab_followup 嘅 `{result:<單號>}`／`{result}`，
佢會解析成嗰張單成功嗰個 attempt 資料夾（重試留低幾份都唔會撈錯）。

主判家族（功效之前寫死，唔准縮細）= FAMILY 五臂，Holm；功效 < 50% 冇開嘅臂當 p = 1（見 power.py／power.json）。
  每臂減同一張單嘅 base（新底 102 欄同行重練）。指標 = 大細機率 log-loss：三條線（重新校準 S 預計 × 0.7／1.0／1.3）平均，
  逐行再平均；比賽日 cluster bootstrap 10,000 次。
  過關：Holm 後單邊 p < 0.05、點估計 < 0、測試季（n 季）至少 n−1 季 < 0、四項冇一項 95% CI 成段 > 0、冇一項點估計 > +0.0005。
  明顯變差：95% CI 下界 > 0。其餘 = 分唔到。
只報：逐組拿走、已知正選（known）、平均值 MAE、上場時間 MAE、對手籃板實力頭尾兩成、對位籃板比頭尾兩成、正選轉換（今場正選 ≠ 上場）。
最尾一行「判決：…」。
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROWS = None                                                     # pack.py 填：{季: 球員場次數}（測試季）
TESTS = None                                                    # pack.py 填：測試季
JOB_ARMS = None                                                 # pack.py 填：{單: 臂}（唔包 base）
OPEN = None                                                     # pack.py 填：功效 ≥ 50% 開咗嘅主判臂
KNOWN_JOB = None                                                # pack.py 填：有 known 臂同 K 欄嘅單（冇就 None）
FAMILY = ('all', 'B', 'O', 'D', 'A')
C, DRAWS, SEED = 1e-4, 10000, 20261231
STATS = ('PTS', 'REB', 'AST', 'FG3M')
KEY = ['game_id', 'player_id', 'stat']


def find(p):
    path = Path(p).expanduser()
    if path.is_dir():
        hits = sorted(path.rglob('pred.csv.gz'))
        if len(hits) != 1:
            raise SystemExit(f'{path} 入面有 {len(hits)} 個 pred.csv.gz，唔判（用 {{result:單號}} 指去成功 attempt）')
        return hits[0]
    if not path.exists():
        raise SystemExit(f'{path} 唔存在，唔判')
    return path


def load(p, arms, known):
    g = pd.read_csv(find(p))
    arms = ('base', *arms)
    need = (['y', 'l0', 'l1', 'l2', 'MIN', 'date', 'season', 'stat', 'game_id', 'player_id', 'k_start1', 'k_oppreb', 'k_prebr']
            + (['k_now'] if known else [])
            + [f'p{j}_{a}' for j in range(3) for a in (*arms, 'S')] + [f'nll_{a}' for a in arms] + [f'mu_{a}' for a in arms] + [f'em_{a}' for a in arms])
    miss = [c for c in need if c not in g]
    if miss:
        raise SystemExit(f'{p} 缺欄 {miss[:5]}，唔判')
    num = [c for c in need if c not in ('date', 'stat')]
    if g.duplicated(KEY).any() or not np.isfinite(g[num].to_numpy(float)).all() or pd.to_datetime(g.date, errors='coerce').isna().any():
        raise SystemExit(f'{p} 有重複、缺值或者壞日期，唔判')
    P = g[[c for c in need if c[0] == 'p' and c[1].isdigit()]].to_numpy()
    if P.min() < -1e-6 or P.max() > 1 + 1e-6:
        raise SystemExit('機率越界，唔判')
    for a in (*arms, 'S'):
        g['ll_' + a] = sum(-np.where(g.y >= g[f'l{j}'], np.log(np.clip(g[f'p{j}_{a}'], C, 1 - C)), np.log(1 - np.clip(g[f'p{j}_{a}'], C, 1 - C)))
                           for j in range(3)) / 3
    for a in arms:
        g['ae_' + a] = (g['mu_' + a] - g.y).abs()
        g['me_' + a] = (g['em_' + a] - g.MIN).abs()
    return g.sort_values(KEY).reset_index(drop=True)


def combine(paths):
    jobs = {job: load(p, JOB_ARMS[job], job == KNOWN_JOB) for job, p in zip(JOB_ARMS, paths)}
    ref = jobs[next(iter(JOB_ARMS))]
    same = ['game_id', 'player_id', 'stat', 'date', 'season', 'y', 'l0', 'l1', 'l2', 'MIN']
    for job, g in jobs.items():
        if len(g) != len(ref) or not (g[same].to_numpy() == ref[same].to_numpy()).all():
            raise SystemExit(f'{job} 同第一張單行、答案或者線唔一樣，唔判')
    d = ref[same + ['k_start1', 'k_oppreb', 'k_prebr']].copy()
    if KNOWN_JOB:
        d['k_now'] = jobs[KNOWN_JOB].k_now.to_numpy()
    for job, g in jobs.items():
        for a in ('base', *JOB_ARMS[job]):
            name = a if a != 'base' else f'base_{job}'
            for m in ('ll', 'nll', 'ae', 'me'):
                d[f'{m}_{name}'] = g[f'{m}_{a}'].to_numpy()
    d['ll_S'] = ref['ll_S'].to_numpy()
    return d


def holm(p):
    order = sorted(range(len(p)), key=lambda i: p[i])
    adj, run = [0.] * len(p), 0.
    for r, i in enumerate(order):
        run = max(run, min(1., (len(p) - r) * p[i]))
        adj[i] = run
    return adj


def delta(d, x, draws=DRAWS):
    """x = 每行差（候選 − 對照）。按日加總，日 bootstrap（ratio of sums）。回傳 (點, 下, 上, 單邊 p〔改善〕)。"""
    s = pd.DataFrame(dict(v=np.asarray(x, float), day=d.date.to_numpy())).groupby('day').v.agg(['sum', 'count']).to_numpy()
    r = np.random.default_rng(SEED).integers(0, len(s), (draws, len(s)))
    b = s[r].sum(1)
    b = b[:, 0] / b[:, 1]
    return s[:, 0].sum() / s[:, 1].sum(), float(np.percentile(b, 2.5)), float(np.percentile(b, 97.5)), (1 + int((b >= 0).sum())) / (draws + 1)


def show(v):
    return f'{v[0]:+.5f} [{v[1]:+.5f},{v[2]:+.5f}]'


def diff(d, arm, job, m='ll'):
    return d[f'{m}_{arm}'] - d[f'{m}_base_{job}']


def judge_arm(d, arm, job):
    x = diff(d, arm, job)
    main = delta(d, x)
    S = {k: delta(g, x[g.index]) for k, g in d.groupby('season')}
    K = {k: delta(g, x[g.index]) for k, g in d.groupby('stat')}
    return main, S, K


def verdict_of(main, S, K, adj, n_tests):
    if adj < .05 and main[0] < 0 and sum(v[0] < 0 for v in S.values()) >= n_tests - 1 and all(v[1] <= 0 for v in K.values()) \
            and max(v[0] for v in K.values()) <= .0005:
        return '過關'
    if main[1] > 0:
        return '明顯變差'
    return '分唔到'


def family_p(raw):
    """raw = {開咗嘅臂: 單邊 p}；家族其餘當 1。回傳 {臂: Holm 後 p}。"""
    p = [raw.get(a, 1.) for a in FAMILY]
    return dict(zip(FAMILY, holm(p)))


def main(argv):
    smoke = '--smoke' in argv
    paths = [a for a in argv if a != '--smoke']
    if None in (TESTS, JOB_ARMS, OPEN) or (ROWS is None and not smoke):
        raise SystemExit('未填：用 pack.py 出嗰份 judge.py')
    if len(paths) != len(JOB_ARMS):
        raise SystemExit(__doc__)
    assert set(OPEN) <= set(FAMILY) and OPEN
    d = combine(paths)
    if not smoke:
        got = d.groupby(['season', 'stat']).size().to_dict()
        if got != {(s, k): n for s, n in ROWS.items() for k in STATS} or sorted(ROWS) != list(TESTS):
            raise SystemExit('唔齊測試季四項每個球員場次，唔判')
    job = {a: j for j, arms in JOB_ARMS.items() for a in arms}
    print(f'{len(d)} 行、{d.date.nunique()} 日、{d.game_id.nunique()} 場；測試季 {list(TESTS)}；平均大細 log-loss',
          {c[3:]: round(float(d[c].mean()), 5) for c in d if c.startswith('ll_')})
    jobs = list(JOB_ARMS)
    print('各單 base 一致性：最大 |Δnll|', {f'{jobs[0]}-{b}': float((d[f'nll_base_{jobs[0]}'] - d[f'nll_base_{b}']).abs().max()) for b in jobs[1:]})
    res = {a: judge_arm(d, a, job[a]) for a in OPEN}
    adj = family_p({a: res[a][0][3] for a in OPEN})
    out = {}
    print(f'主判家族 {"、".join(FAMILY)}（Holm，家族 {len(FAMILY)}）；冇開（功效 < 50%，當 p = 1）：{"、".join(a for a in FAMILY if a not in OPEN) or "冇"}')
    for a in OPEN:
        main_, S, K = res[a]
        out[a] = verdict_of(main_, S, K, adj[a], len(TESTS))
        print(f'主判 {a} − base：{show(main_)} 單邊 p={main_[3]:.4f} Holm={adj[a]:.4f} → {out[a]}')
        print('　逐季', ' '.join(f'{k}:{v[0]:+.5f}' for k, v in S.items()), '｜逐項', ' '.join(f'{k}:{show(v)}' for k, v in K.items()))
        print('　平均值 MAE', show(delta(d, diff(d, a, job[a], 'ae'))), '｜成個分佈 nll', show(delta(d, diff(d, a, job[a], 'nll'))))
    print('只報（唔判）：')
    for g in ('O', 'D', 'B', 'A'):                              # 正數 = 嗰組喺合併臂入面有用
        if f'no_{g}' in job and 'all' in job:
            x = diff(d, f'no_{g}', job[f'no_{g}']) - diff(d, 'all', job['all'])
            print(f'　拿走 {g}（no_{g} − all）', show(delta(d, x)))
    if 'known' in job and 'all' in job:
        print('　已知正選 − all（上限）', show(delta(d, diff(d, 'known', job['known']) - diff(d, 'all', job['all']))))
    m = d.drop_duplicates(['game_id', 'player_id'])
    print('　上場時間 MAE（分鐘）：', {a: show(delta(m, diff(m, a, job[a], 'me'))) for a in ('all', 'B', 'known') if a in job})
    print('次要子集（只報）：')
    q = d.groupby('season').k_oppreb.transform(lambda v: v.rank(pct=True))
    r = d.groupby('season').k_prebr.transform(lambda v: v.rank(pct=True))
    subsets = [('對手籃板實力頭尾兩成', (q <= .2) | (q > .8)), ('對位籃板比頭尾兩成', (r <= .2) | (r > .8))]
    if 'k_now' in d:
        subsets.append(('正選轉換（今場 ≠ 上場）', d.k_now != d.k_start1))
    show_arms = [a for a in ('all', 'B', 'O', 'known') if a in job]
    for name, mask in subsets:
        sub = d[mask]
        reb = sub[sub.stat == 'REB']
        print(f'　{name}：{len(sub)} 行', ' '.join(f'{a}:{show(delta(sub, diff(sub, a, job[a])))}' for a in show_arms),
              '｜淨 REB', ' '.join(f'{a}:{show(delta(reb, diff(reb, a, job[a])))}' for a in ('all', 'O') if a in job))
    passed = [a for a in OPEN if out[a] == '過關']
    worse = [a for a in OPEN if out[a] == '明顯變差']
    if smoke:
        print('試行，唔判')
    elif passed:
        print(f'判決：值得再驗（{"、".join(passed)} 過關；下一步：本機盈利尺對真盤口，再用未見過嘅 12 月確認）')
    elif worse:
        print(f'判決：REJECT（明顯變差：{"、".join(worse)}）')
    else:
        print('判決：樣本分唔到')


if __name__ == '__main__':
    main(sys.argv[1:])
