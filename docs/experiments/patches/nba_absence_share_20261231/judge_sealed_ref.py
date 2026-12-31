"""EXP-20261231-01（第二版）判決（預先寫死；系統 Python 3.9，只用標準庫；只讀結果）。

  judge.py main <p1 pred.csv.gz> <p1 summary.json> [--smoke]
      主判：L − base（同一張單、同一批行、同一條線），過盤 log-loss，按比賽日 bootstrap 2,000 次，Holm 家族 = FAMILY（固定）。
  judge.py ablation <p2 pred.csv.gz> <p2 summary.json> [<p1 pred.csv.gz> <p1 summary.json>]
      只報：L1、L2、UB；有 p1 就另報「L1 − L」「L2 − L」「UB − L」（跨單，差中差；p1 冇嗰臂就明寫無法比較）。
  judge.py profit <lines 資料夾>
      本機盈利尺（只報）：資料夾入面 lines_<臂>.csv（EXP-48 lines.py 輸出，L 一定要用真 21:00 名單版特徵），一定要有 lines_base.csv。
      各臂 dev 窗嘅線集合一定要一模一樣，否則唔判。賠率唔准上 Colab。

最尾一行一定係「判決：…」（試行除外）。三種：過關（值得再驗）／REJECT（明顯變差）／樣本分唔到。
"""
import csv
import glob
import gzip
import json
import math
import os
import random
import sys
from collections import defaultdict
from datetime import date as Date
from operator import mul

EXPECT = {2022: 20439, 2023: 20086, 2024: 20000, 2025: 20201, 2026: 20753}    # 每季每項球員場次（同 EXP-47 一樣嘅行）
STATS = ('PTS', 'REB', 'AST', 'FG3M')
# Holm 家族：預先固定，唔准睇完任何結果（包括功效代理）之後縮細；家族入面冇訓練到嘅臂當 p = 1（覆核甲 2）。
FAMILY = ('L',)
P1_ARMS, P2_ARMS = ('base', 'L'), ('base', 'L1', 'L2', 'UB')      # 訓練清單同校正家族分開
CROSS = (('L1', 'L'), ('L2', 'L'), ('UB', 'L'))                  # 跨單差中差：(p2 臂, p1 臂)
FLAGS = ('vac', 'big', 'ret', 'ubnew')
SEED, DRAWS, C = 20261231, 2000, 1e-4
STAT_MAX = .0005                                  # 逐項點估計唔准差過 +0.0005（同 EXP-47／EXP-25-01）
NAME = dict(L='L 21:00 名單版預計空出份額', L1='L1 只分鐘同組別（只報）', L2='L2 上一場缺陣、F/C 合組（只報）',
            UB='UB 上限版（賽後名單，只報）', base='base')
HOLD = {'2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'}
PROFIT_WINDOW, WARM, EDGE = ('2026-10-21', '2026-11-30'), 10, .02


def opener(path):
    return gzip.open(path, 'rt', encoding='utf-8', newline='') if path.endswith('.gz') else open(path, encoding='utf-8', newline='')


def die(msg):
    print(msg)
    sys.exit(2)


# ── 讀預測 ──────────────────────────────────────────────────────
class Acc:
    def __init__(self):
        self.s = defaultdict(lambda: defaultdict(float))    # (metric, scope, arm) -> day -> sum
        self.n = defaultdict(lambda: defaultdict(int))      # (metric, scope) -> day -> count
        self.days = set()
        self.per = defaultdict(int)
        self.keys = {}
        self.arms = []


def ll3(r, arm):
    y, tot = int(r['y']), 0.
    for j in range(3):
        p = float(r[f'p{j}_{arm}'])
        if not (-1e-6 <= p <= 1 + 1e-6):
            die('機率越界或者缺值，唔判')
        p = min(max(p, C), 1 - C)
        tot += -math.log(p) if y >= int(r[f'l{j}']) else -math.log(1 - p)
    return tot / 3


def season_of(d):
    """同 train.py 一樣：9 月或之後算下一季；2020-07-01 至 10-31 疫情季尾算 2020。"""
    if '2020-07-01' <= d <= '2020-10-31':
        return 2020
    x = Date.fromisoformat(d)
    return x.year + (x.month >= 9)


def check_row(r):
    """一行嘅完整性（EXP-47 原判官有嘅檢查）：有效日期、ID 係整數、季份同日期對得上、項目啱。"""
    d = r['date']
    try:
        if len(d) != 10 or Date.fromisoformat(d).isoformat() != d:
            raise ValueError
        ok = int(r['season']) == season_of(d) and r['game_id'].isdigit() and r['player_id'].isdigit() and r['stat'] in STATS
        int(r['y'])
    except (ValueError, TypeError, AttributeError):
        ok = False
    if not ok:
        die(f'日期、季份、ID 或者項目唔啱，唔判：{r.get("game_id")} {r.get("player_id")} {d}')


def read(path, smoke):
    acc = Acc()
    pg = defaultdict(int)
    meta = {}
    with opener(path) as fh:
        rd = csv.DictReader(fh)
        cols = rd.fieldnames or []
        acc.arms = sorted(c[3:] for c in cols if c.startswith('p0_'))
        need = {'game_id', 'date', 'player_id', 'season', 'stat', 'y', 'MIN', 'l0', 'l1', 'l2', *FLAGS}
        need |= {f'{k}_{a}' for a in acc.arms for k in ('p0', 'p1', 'p2', 'mu', 'nll', 'em')}
        if 'base' not in acc.arms or need - set(cols):
            die(f'欄唔齊，唔判：{sorted(need - set(cols))[:5]}')
        for r in rd:
            check_row(r)
            key = (r['game_id'], r['player_id'], r['stat'])
            if key in acc.keys:
                die('有重複，唔判')
            acc.keys[key] = '|'.join((r['date'], r['y'], r['l0'], r['l1'], r['l2'], *(r[k] for k in FLAGS)))
            d, s, T, y = r['date'], r['stat'], int(r['season']), int(r['y'])
            g = (r['game_id'], r['player_id'])
            if meta.setdefault(g, (d, T, r['MIN'], *(r[k] for k in FLAGS))) != (d, T, r['MIN'], *(r[k] for k in FLAGS)):
                die('同一球員場次四項日期、季份、分鐘或者子集旗唔一致，唔判')
            acc.days.add(d)
            acc.per[T, s] += 1
            pg[g] += 1
            scopes = ['all', 'stat:' + s, f'season:{T}'] + [k for k in FLAGS if r[k] == '1']
            for sc in scopes:
                acc.n['ll', sc][d] += 1
            acc.n['nll', 'all'][d] += 1
            acc.n['mae', 'all'][d] += 1
            acc.n['mae', 'stat:' + s][d] += 1
            if s == 'PTS':
                acc.n['min', 'all'][d] += 1
            for a in acc.arms:
                v = ll3(r, a)
                for sc in scopes:
                    acc.s['ll', sc, a][d] += v
                nll, mu, em = float(r['nll_' + a]), float(r['mu_' + a]), float(r['em_' + a])
                if not all(math.isfinite(x) for x in (v, nll, mu, em)):
                    die('有缺值，唔判')
                acc.s['nll', 'all', a][d] += nll
                e = abs(mu - y)
                acc.s['mae', 'all', a][d] += e
                acc.s['mae', 'stat:' + s, a][d] += e
                if s == 'PTS':
                    acc.s['min', 'all', a][d] += abs(em - int(r['MIN']))
    if any(v != 4 for v in pg.values()):
        die('有球員場次四項唔齊，唔判')
    if not smoke and dict(acc.per) != {(T, s): n for T, n in EXPECT.items() for s in STATS}:
        die(f'唔齊五季四項每個球員場次，唔判：{dict(sorted(acc.per.items()))}')
    return acc


# ── bootstrap（按比賽日；同一組重抽權重用晒所有比較）────────────────
def weights(days):
    rng, n, out = random.Random(SEED), len(days), []
    for _ in range(DRAWS):
        w = [0] * n
        for _ in range(n):
            w[rng.randrange(n)] += 1
        out.append(w)
    return out


def pct(v, q):
    if not v:
        return float('nan')
    i = (len(v) - 1) * q / 100
    lo = int(math.floor(i))
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (i - lo)


def boot(num, den, W):
    tot = sum(den)
    if not tot:
        return None
    out = []
    for w in W:
        d = sum(map(mul, w, den))
        if d:
            out.append(sum(map(mul, w, num)) / d)
    out.sort()
    return dict(d=sum(num) / tot, lo=pct(out, 2.5), hi=pct(out, 97.5), p=(1 + sum(x >= 0 for x in out)) / (1 + len(out)), n=tot)


def series(acc, metric, scope, arm, days):
    s = acc.s[metric, scope, arm]
    return [s.get(d, 0.) for d in days]


def delta(acc, metric, scope, arm, ref, days, W):
    a, b = series(acc, metric, scope, arm, days), series(acc, metric, scope, ref, days)
    n = acc.n[metric, scope]
    return boot([x - y for x, y in zip(a, b)], [n.get(d, 0) for d in days], W)


def point(acc, metric, scope, arm, ref):
    n = sum(acc.n[metric, scope].values())
    return (sum(acc.s[metric, scope, arm].values()) - sum(acc.s[metric, scope, ref].values())) / n if n else float('nan')


def holm(ps):
    order, adj, run = sorted(ps, key=lambda a: (ps[a], a)), {}, 0.
    for i, a in enumerate(order):
        run = max(run, min(1., (len(order) - i) * ps[a]))
        adj[a] = run
    return adj


def family_adjust(raw):
    """Holm 永遠用成個 FAMILY：家族入面未訓練／未開嘅臂 p = 1，唔准縮細家族；家族以外嘅臂唔收。"""
    if set(raw) - set(FAMILY):
        die(f'家族以外嘅臂唔准入 Holm：{sorted(set(raw) - set(FAMILY))}')
    adj = holm({a: raw.get(a, 1.) for a in FAMILY})
    assert set(adj) == set(FAMILY)
    return adj


def show(v):
    return '—' if v is None else f"{v['d']:+.5f} [{v['lo']:+.5f}, {v['hi']:+.5f}]"


def classify(main, seasons, stats, adj_p):
    """過關：整體 95% CI 上界 < 0、Holm 調整後 p < 0.05、五季至少四季負、四項冇一項顯著變差又冇一項點估計 > +0.0005。
    明顯變差：整體 CI 下界 > 0。其餘：分唔到。"""
    if main['lo'] > 0:
        return 'WORSE'
    if (main['hi'] < 0 and adj_p < .05 and sum(v < 0 for v in seasons.values()) >= 4
            and all(v['lo'] <= 0 and v['d'] <= STAT_MAX for v in stats.values())):
        return 'PASS'
    return 'UNRESOLVED'


LABEL = dict(PASS='過關', WORSE='REJECT（明顯變差）', UNRESOLVED='樣本分唔到')


def report_arm(acc, arm, days, W, adj_p=None):
    main = delta(acc, 'll', 'all', arm, 'base', days, W)
    seasons = {T: point(acc, 'll', f'season:{T}', arm, 'base') for T in sorted({T for T, _ in acc.per})}
    stats = {s: delta(acc, 'll', 'stat:' + s, arm, 'base', days, W) for s in STATS}
    print(f'【{NAME.get(arm, arm)}】過盤 log-loss − base：{show(main)}；單邊 p {main["p"]:.4f}' + ('' if adj_p is None else f'，Holm {adj_p:.4f}'))
    print('　逐季（點估計）：' + '、'.join(f'{T} {v:+.5f}' for T, v in seasons.items()))
    print('　逐項：' + '、'.join(f'{s} {show(v)}' for s, v in stats.items()))
    print('　整個分佈 nll：' + show(delta(acc, 'nll', 'all', arm, 'base', days, W)))
    print('　期望值 MAE：' + show(delta(acc, 'mae', 'all', arm, 'base', days, W)) + '｜' +
          '、'.join(f'{s} {show(delta(acc, "mae", "stat:" + s, arm, "base", days, W))}' for s in STATS))
    print('　上場時間 MAE（分鐘）：' + show(delta(acc, 'min', 'all', arm, 'base', days, W)))
    for sc, lab in (('vac', 'L 預計空出 ≥12 分鐘'), ('big', 'L 預計空出出手負荷 ≥15%'), ('ret', 'L 變化項 ≤ −12 分鐘（上一場缺陣、預計返嚟）'),
                    ('ubnew', '今場新缺陣（賽後先知）')):
        n = sum(acc.n['ll', sc].values())
        print(f'　子集 {lab}（{n} 行）：' + show(delta(acc, 'll', sc, arm, 'base', days, W)))
    return main, seasons, stats


def main_mode(argv):
    smoke = '--smoke' in argv
    pred, summary = [a for a in argv if a != '--smoke'][:2]
    meta = json.load(open(summary, encoding='utf-8'))
    acc = read(pred, smoke)
    if sorted(acc.arms) != sorted(P1_ARMS) and not smoke:
        die(f'主判單要齊 {list(P1_ARMS)}，收到 {acc.arms}，唔判')
    if not smoke and meta.get('part') != 'p1':
        die('summary 唔係 p1，唔判')
    days = sorted(acc.days)
    W = weights(days)
    print(f'{len(acc.keys)} 行、{len(days)} 日；臂 {acc.arms}；裝置 {meta.get("device")}、xgboost {meta.get("xgboost")}、{meta.get("seconds", 0) / 3600:.1f} 個鐘')
    print('平均過盤 log-loss：' + '、'.join(f'{a} {sum(acc.s["ll", "all", a].values()) / sum(acc.n["ll", "all"].values()):.5f}' for a in acc.arms))
    aa = delta(acc, 'll', 'all', 'base', 'base', days, W)
    if aa['d'] != 0 or classify(aa, {T: 0. for T in EXPECT}, {}, 1.) == 'PASS':
        die('A/A（base 對自己）唔係零或者判咗過關：把尺壞咗，唔判')
    fam = [a for a in FAMILY if a in acc.arms]
    adj = family_adjust({a: delta(acc, 'll', 'all', a, 'base', days, W)['p'] for a in fam})
    verdict = {}
    for a in fam:
        m, se, st = report_arm(acc, a, days, W, adj[a])
        verdict[a] = classify(m, se, st, adj[a])
        print(f'　→ {NAME[a]}：{LABEL[verdict[a]]}')
    if smoke:
        print('試行，唔判')
        return
    ok = [a for a in FAMILY if verdict[a] == 'PASS']
    bad = [a for a in FAMILY if verdict[a] == 'WORSE']
    mid = [a for a in FAMILY if verdict[a] == 'UNRESOLVED']
    if ok:
        extra = f'；明顯變差：{"、".join(bad)}' if bad else ''
        print(f'判決：值得再驗（過關：{"、".join(ok)}{extra}；下一步最終模型同本機真 21:00 名單版真盤口盈利尺，評分冇改）')
    elif not mid:
        print(f'判決：REJECT（明顯變差：{"、".join(bad)}）')
    else:
        extra = f'；明顯變差：{"、".join(bad)}' if bad else ''
        print(f'判決：樣本分唔到（分唔到：{"、".join(mid)}{extra}）')


def ablation_mode(argv):
    pred, summary = argv[:2]
    meta = json.load(open(summary, encoding='utf-8'))
    acc = read(pred, False)
    if sorted(acc.arms) != sorted(P2_ARMS) or meta.get('part') != 'p2':
        die('唔係 p2 結果，唔判')
    days = sorted(acc.days)
    W = weights(days)
    print(f'{len(acc.keys)} 行、{len(days)} 日；只報，唔入主判')
    res = {}
    for a in P2_ARMS[1:]:
        m, se, st = report_arm(acc, a, days, W)
        res[a] = classify(m, se, st, m['p'])                   # 只報，唔做 Holm
        print(f'　→ {NAME[a]}（只報，冇 Holm）：{LABEL[res[a]]}')
    if len(argv) >= 4:
        if json.load(open(argv[3], encoding='utf-8')).get('part') != 'p1':
            die('第三、四個參數唔係 p1 結果，唔做跨單比較')
        one = read(argv[2], False)
        if one.keys != acc.keys:
            die('p1、p2 行／線唔一樣，唔做跨單比較')
        days1 = sorted(one.days | acc.days)
        W1 = weights(days1)
        n = acc.n['ll', 'all']
        for a, ref, why in cross_pairs(one.arms, acc.arms):
            if why:
                print(f'　跨單差中差：({a} − base₂) − ({ref} − base₁)：無法比較（{why}）')
                continue
            mine = [x - y for x, y in zip(series(acc, 'll', 'all', a, days1), series(acc, 'll', 'all', 'base', days1))]
            own = [x - y for x, y in zip(series(one, 'll', 'all', ref, days1), series(one, 'll', 'all', 'base', days1))]
            print(f'　跨單差中差：({a} − base₂) − ({ref} − base₁)：' + show(boot([x - y for x, y in zip(mine, own)], [n.get(d, 0) for d in days1], W1)))
    else:
        print('　（冇 p1 結果：跨單差中差冇做）')
    print('判決：只報（消融同上限臂；主判睇 p1）')


def cross_pairs(arms1, arms2):
    """只比較兩張單都有訓練嘅臂；缺嘅明寫原因（覆核甲 4：唔再固定攞 V 出 KeyError）。"""
    out = []
    for a, ref in CROSS:
        why = '；'.join(x for x in (f'p1 冇 {ref}' if ref not in arms1 else '', f'p2 冇 {a}' if a not in arms2 else '',
                                     'p1 冇 base' if 'base' not in arms1 else '') if x)
        out.append((a, ref, why))
    return out


# ── 盈利尺（本機）─────────────────────────────────────────────
def sg(z):
    return 1 / (1 + math.exp(-z)) if z >= 0 else math.exp(z) / (1 + math.exp(z))


def lg(p):
    p = min(max(p, .01), .99)
    return math.log(p / (1 - p))


def solve(H, g):
    n = len(g)
    M = [row[:] + [g[i]] for i, row in enumerate(H)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        for r in range(n):
            if r != c and M[c][c]:
                f = M[r][c] / M[c][c]
                M[r] = [x - f * y for x, y in zip(M[r], M[c])]
    return [M[i][n] / M[i][i] for i in range(n)]


def fit(X, y):
    """邏輯迴歸最大概似（同 EXP-48 profit.py 一樣嘅目標；牛頓法，起點 [0, 1, 0…]）。"""
    d = len(X[0])
    w = [0., 1.] + [0.] * (d - 2)
    for _ in range(50):
        g, H = [0.] * d, [[1e-9 * (i == j) for j in range(d)] for i in range(d)]
        for x, t in zip(X, y):
            p = sg(sum(a * b for a, b in zip(w, x)))
            r, s = p - t, p * (1 - p)
            for i in range(d):
                g[i] += r * x[i]
                for j in range(d):
                    H[i][j] += s * x[i] * x[j]
        step = solve(H, g)
        w = [a - b for a, b in zip(w, step)]
        if max(abs(v) for v in step) < 1e-9:
            break
    return w


def ll1(p, y):
    p = min(max(p, 1e-12), 1 - 1e-12)
    return -math.log(p if y == 1 else 1 - p)


def profit_mode(argv):
    files = sorted(glob.glob(os.path.join(argv[0], 'lines_*.csv')))
    data = {}
    for f in files:
        arm = os.path.basename(f)[6:-4]
        with open(f, encoding='utf-8', newline='') as fh:
            rows = {}
            for r in csv.DictReader(fh):
                k = (r['date'], r['game'], r['player'], r['stat'], r['line'])
                if k in rows:
                    die(f'{arm} 有重複線，唔判')
                rows[k] = r
        data[arm] = rows
    if 'base' not in data or len(data) < 2:
        die('要 lines_base.csv 同最少一個臂')
    if any(k[0] > PROFIT_WINDOW[1] for v in data.values() for k in v):
        die('有 12 月或之後嘅線：唔判（確認段唔准喺呢度睇）')
    sets = {a: {k for k in v if PROFIT_WINDOW[0] <= k[0] <= PROFIT_WINDOW[1] and k[0] not in HOLD} for a, v in data.items()}
    for a, v in sets.items():
        print(f'{a}：dev 窗 {len(v)} 條線；同 base 差 {len(v ^ sets["base"])} 條')
    if any(v != sets['base'] for v in sets.values()):
        die('各臂 dev 窗嘅線集合唔一樣（漏砌、中斷或者特徵表唔同一批行），唔判（覆核甲 3）')
    keys = sorted(sets['base'])
    for k in keys:
        if len({(data[a][k]['over'], data[a][k]['under'], data[a][k]['y']) for a in data}) != 1:
            die('同一條線價或者結果唔一樣，唔判')
    b = data['base']
    q = [(1 / float(b[k]['over'])) / (1 / float(b[k]['over']) + 1 / float(b[k]['under'])) for k in keys]
    y = [int(b[k]['y']) for k in keys]
    day = [k[0] for k in keys]
    lq = [lg(v) for v in q]
    days = sorted(set(day))
    if len(days) <= WARM:
        die('日子唔夠')
    start = days[WARM]
    judged = [i for i, d in enumerate(day) if d >= start]
    jd = sorted({day[i] for i in judged})
    W = weights(jd)

    def walk(cols):
        out = {}
        for d in jd:
            tr = [i for i, x in enumerate(day) if x < d]
            w = fit([[1.] + [c[i] for c in cols] for i in tr], [y[i] for i in tr])
            for i, x in enumerate(day):
                if x == d:
                    out[i] = sg(sum(a * v for a, v in zip(w, [1.] + [c[i] for c in cols])))
        return out, w

    def by_day(vals):
        s, n = defaultdict(float), defaultdict(int)
        for i, v in vals:
            s[day[i]] += v
            n[day[i]] += 1
        return [s.get(d, 0.) for d in jd], [n.get(d, 0) for d in jd]

    market, _ = walk([lq])
    P = {}
    for a in data:
        dm = [lg(float(data[a][k]['m'])) - lq[i] for i, k in enumerate(keys)]
        P[a], w = walk([lq, dm])
        print(f'{a}：最後係數 {[round(v, 3) for v in w]}')
    print(f'判 {len(judged)} 條線、{len(jd)} 日（頭 {WARM} 日只擬合）')
    for a in data:
        num, den = by_day((i, ll1(P[a][i], y[i]) - ll1(market[i], y[i])) for i in judged)
        line = f'【{a}】模型＋市場 − 去水市場：{show(boot(num, den, W))}'
        if a != 'base':
            num, den = by_day((i, ll1(P[a][i], y[i]) - ll1(P['base'][i], y[i])) for i in judged)
            line += f'｜減 base：{show(boot(num, den, W))}'
        print(line)
        best = {}
        for i in judged:
            k, p = keys[i], P[a][i]
            o, u = float(b[k]['over']), float(b[k]['under'])
            ev = (p * o - 1, (1 - p) * u - 1)
            side = 0 if ev[0] >= ev[1] else 1
            if ev[side] < EDGE:
                continue
            g = (k[0], k[1], k[2])
            if g not in best or ev[side] > best[g][0]:
                hit = y[i] if side == 0 else 1 - y[i]
                best[g] = (ev[side], i, hit, ((o if side == 0 else u) - 1) if hit else -1.)
        picks = list(best.values())
        if not picks:
            print('　冇一注達 EV 2%')
            continue
        num, den = by_day((i, pnl) for _, i, _, pnl in picks)
        hits, _ = by_day((i, h) for _, i, h, _ in picks)
        r, h = boot(num, den, W), boot(hits, den, W)
        print(f'　揀邊：{len(picks)} 注、中 {sum(x[2] for x in picks)}（命中 {h["d"]:.1%} [{h["lo"]:.1%}, {h["hi"]:.1%}]）、'
              f'{sum(x[3] for x in picks):+.1f}u、ROI {r["d"]:+.1%} [{r["lo"]:+.1%}, {r["hi"]:+.1%}]')
    print('判決：只報（盈利尺；賠率只喺本機）')


if __name__ == '__main__':
    if len(sys.argv) < 3 or sys.argv[1] not in ('main', 'ablation', 'profit'):
        die(__doc__)
    {'main': main_mode, 'ablation': ablation_mode, 'profit': profit_mode}[sys.argv[1]](sys.argv[2:])
