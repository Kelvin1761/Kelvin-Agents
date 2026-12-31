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
import hashlib
import json
import math
import os
import random
import sys
from collections import Counter, defaultdict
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


# ── 盈利尺前置核對（只俾 profit 用；main／ablation 一行都冇掂）────────────────
# 流程：profit_run.py seal（寫 manifest.json → 覆核登記 sha）→ profit_run.py run（同一份特徵表出兩臂＋帳本預期線＋run.json）
#       → judge.py profit <夾> <manifest sha>。下面任何一樣唔啱：die（退出碼 2），喺印任何表現數字之前。
_HERE = os.path.dirname(os.path.abspath(__file__))
PROFIT_ARMS = P1_ARMS                                                        # 一定係 base 同 L，唔多唔少
PROFIT_DATA = ('list', 'feat', 'model_base', 'model_L', 'player_box')        # 真 21:00 名單、真名單版 feat.2027.csv、兩個 final pkl、box
PROFIT_CODE_PATH = dict(predict_py=os.path.join(_HERE, os.pardir, 'nba_model_profit_20261224', 'predict.py'),
                        lines_py=os.path.join(_HERE, os.pardir, 'nba_model_profit_20261224', 'lines.py'),
                        build_py=os.path.join(_HERE, 'build.py'), profit_run_py=os.path.join(_HERE, 'profit_run.py'), judge_py=os.path.join(_HERE, 'judge.py'))
PROFIT_OUT = ('pred27_base.npz', 'pred27_L.npz', 'lines_base.csv', 'lines_L.csv', 'expected.csv')
MISSING_OK = ('冇名單', '冇特徵', '冇賽果')                                   # 帳本預期但冇線，只准呢三類（逐類計數）；其他即停
KOUT_CUT = 20.                                                               # 已知缺陣上場時間分層：< 20／≥ 20 分鐘
LINE_COLS = ('date', 'game', 'player', 'stat', 'line', 'over', 'under', 'y', 'm')
EXP_COLS = ('date', 'game', 'player', 'name', 'stat', 'line', 'over', 'under', 'y', 'reason', 'kout')


def file_sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def dev_day(d):
    return PROFIT_WINDOW[0] <= d <= PROFIT_WINDOW[1] and d not in HOLD


def ledger_dev_files(folder):
    """帳本夾 dev 窗（悉尼日、剔留底日）逐日檔 {檔名: 路徑}。檔名一定係 YYYY-MM-DD.jsonl（lines.py 用檔名尾 16 字做日子）。
    12 月同留底日嘅檔唔讀、唔計 sha。"""
    if not os.path.isdir(str(folder)):
        die(f'帳本夾唔存在：{folder}，唔判')
    out = {}
    for f in sorted(glob.glob(os.path.join(folder, '2026-*.jsonl'))):
        name = os.path.basename(f)
        day = name[:-6]
        try:
            ok = len(name) == 16 and Date.fromisoformat(day).isoformat() == day
        except ValueError:
            ok = False
        if not ok:
            die(f'帳本檔名唔係 YYYY-MM-DD.jsonl：{name}，唔判')
        if dev_day(day):
            out[name] = f
    return out


def profit_manifest(folder, want):
    """核 <夾>/manifest.json：本身 sha = 登記值；窗、留底日、臂同登記一樣；五個資料輸入、四個程式、帳本 dev 逐日檔逐個 sha 一致。"""
    path = os.path.join(folder, 'manifest.json')
    if not os.path.isfile(path):
        die('冇 manifest.json，唔判')
    got = file_sha(path)
    if got != str(want).strip().lower():
        die(f'manifest.json sha256 {got} 同登記嘅唔一樣，唔判')
    try:
        with open(path, encoding='utf-8') as fh:
            man = json.load(fh)
        files, ledger, ldir = man['files'], man['ledger'], man['ledger_dir']
        ok = isinstance(files, dict) and isinstance(ledger, dict)
    except (ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        die('manifest.json 格式唔啱，唔判')
    if man.get('window') != list(PROFIT_WINDOW) or sorted(man.get('hold') or []) != sorted(HOLD) or man.get('arms') != list(PROFIT_ARMS):
        die('manifest 嘅窗、留底日或者臂同登記唔一樣，唔判')
    for k in PROFIT_DATA + tuple(PROFIT_CODE_PATH):
        e = files.get(k)
        if not isinstance(e, dict) or not os.path.isfile(str(e.get('path'))):
            die(f'manifest 冇 {k} 或者檔案唔見咗，唔判')
        if k in PROFIT_CODE_PATH and os.path.realpath(e['path']) != os.path.realpath(PROFIT_CODE_PATH[k]):
            die(f'manifest 嘅 {k} 唔係本 repo 嗰份（{e["path"]}），唔判')
        if file_sha(e['path']) != e.get('sha256'):
            die(f'{k} 嘅 sha256 同 manifest 唔夾（{e["path"]}），唔判')
    now = ledger_dev_files(ldir)
    if not ledger or set(now) != set(ledger):
        die(f'帳本 dev 窗逐日檔同 manifest 唔夾：多 {sorted(set(now) - set(ledger))[:3]}、少 {sorted(set(ledger) - set(now))[:3]}，唔判')
    for name, f in sorted(now.items()):
        if file_sha(f) != ledger[name]:
            die(f'帳本 {name} sha256 同 manifest 唔夾，唔判')
    return man


def profit_outputs(folder, man, want):
    """兩臂檔齊（唔多唔少）、run.json 係呢份 manifest 嘅完整結果、base 同 L 同一批行、輸出 sha 冇變、輸出唔舊過輸入。"""
    arms = sorted(os.path.basename(f)[6:-4] for f in glob.glob(os.path.join(folder, 'lines_*.csv')))
    if arms != sorted(PROFIT_ARMS):
        die(f'lines 臂唔啱（要齊 {list(PROFIT_ARMS)}、唔多唔少），收到 {arms}，唔判')
    for f in PROFIT_OUT + ('run.json',):
        if not os.path.isfile(os.path.join(folder, f)):
            die(f'缺 {f}（runner 未行完或者中斷），唔判')
    try:
        with open(os.path.join(folder, 'run.json'), encoding='utf-8') as fh:
            run = json.load(fh)
        outs = run['outputs']
        ok = (run['status'] == 'ok' and run['manifest_sha256'] == str(want).strip().lower()
              and run['feat_sha256'] == man['files']['feat']['sha256'] and isinstance(outs, dict)
              and run['rows']['base'] == run['rows']['L'] and bool(run['rows']['base']) and int(run['n_rows']) > 0)
    except (ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        die('run.json 唔係呢份 manifest 嘅完整結果，或者 base 同 L 唔係同一份特徵表同一批行，唔判')
    for f in PROFIT_OUT:
        if outs.get(f) != file_sha(os.path.join(folder, f)):
            die(f'{f} 同 run.json 記錄唔夾（行完之後改過或者換過），唔判')

    def t(p):
        return os.stat(p).st_mtime
    newest_in = max([t(os.path.join(folder, 'manifest.json'))] + [t(man['files'][k]['path']) for k in PROFIT_DATA]
                    + [t(os.path.join(man['ledger_dir'], n)) for n in man['ledger']])
    out = {f: t(os.path.join(folder, f)) for f in PROFIT_OUT + ('run.json',)}
    for f, v in out.items():
        if v < newest_in:
            die(f'{f} 舊過輸入（manifest 或者資料檔喺之後改過），唔判')
    for a in PROFIT_ARMS:
        if out[f'lines_{a}.csv'] < out[f'pred27_{a}.npz']:
            die(f'lines_{a}.csv 舊過 pred27_{a}.npz，唔判')
    if out['expected.csv'] < max(out[f'lines_{a}.csv'] for a in PROFIT_ARMS) or out['run.json'] < max(out[f] for f in PROFIT_OUT):
        die('expected.csv 或者 run.json 舊過其他輸出，唔判')
    return run


def profit_day(d, what):
    try:
        ok = len(d) == 10 and Date.fromisoformat(d).isoformat() == d
    except (ValueError, TypeError):
        ok = False
    if not ok:
        die(f'{what} 有壞日期 {d!r}，唔判')
    if d > PROFIT_WINDOW[1]:
        die(f'{what} 有 12 月或之後嘅線（{d}）：確認段唔准喺呢度睇，唔判')
    if d in HOLD:
        die(f'{what} 有留底日嘅線（{d}），唔判')
    if d < PROFIT_WINDOW[0]:
        die(f'{what} 有窗前嘅線（{d}），唔判')


def _num(v, what):
    try:
        x = float(v)
    except (TypeError, ValueError):
        x = float('nan')
    if not math.isfinite(x):
        die(f'{what} 有缺值或者唔係數字（{v!r}），唔判')
    return x


def profit_key(r, what):
    """(悉尼日, 場, 球員 id, 項目, 線)；線一定係 .5（帳本 ou_line，唔係向上取整嘅 line）。"""
    profit_day(r['date'], what)
    line = _num(r['line'], what)
    if line % 1 != .5 or not str(r['player']).isdigit() or r['stat'] not in STATS or not r['game']:
        die(f'{what} 有唔係 .5 嘅線、壞球員 id、壞項目或者冇場：{r["date"]} {r["game"]} {r["player"]} {r["stat"]} {r["line"]}，唔判')
    return r['date'], r['game'], str(int(r['player'])), r['stat'], f'{line:.1f}'


def _price_ok(r, what):
    o, u = _num(r['over'], what), _num(r['under'], what)
    if not (o > 1 and u > 1) or r['y'] not in ('0', '1'):
        die(f'{what} 有壞價或者壞結果，唔判')


def read_lines(path, arm):
    what = f'lines_{arm}.csv'
    rows = {}
    with open(path, encoding='utf-8', newline='') as fh:
        rd = csv.DictReader(fh)
        if set(LINE_COLS) - set(rd.fieldnames or []):
            die(f'{what} 欄唔齊，唔判')
        for r in rd:
            k = profit_key(r, what)
            if k in rows:
                die(f'{arm} 有重複線，唔判')
            _price_ok(r, what)
            if not 0 <= _num(r['m'], what) <= 1 + 1e-6:
                die(f'{what} 模型機率越界，唔判')
            rows[k] = r
    return rows


def read_expected(path):
    """runner 由帳本獨立計嘅預期線：reason = ok 嗰批係「應該有嘅 dev 線」；其餘係漏線原因，只准 MISSING_OK 三類。"""
    E, cats, bad = {}, Counter(), Counter()
    with open(path, encoding='utf-8', newline='') as fh:
        rd = csv.DictReader(fh)
        if set(EXP_COLS) - set(rd.fieldnames or []):
            die('expected.csv 欄唔齊，唔判')
        for r in rd:
            if r['reason'] != 'ok':
                profit_day(r['date'], 'expected.csv')
                (cats if r['reason'] in MISSING_OK else bad)[r['reason']] += 1
                continue
            k = profit_key(r, 'expected.csv')
            if k in E:
                die('expected.csv 有重複線，唔判')
            _price_ok(r, 'expected.csv')
            if _num(r['kout'], 'expected.csv') < 0:
                die('expected.csv 已知缺陣上場時間 < 0，唔判')
            E[k] = r
    if bad:
        die(f'帳本預期線有唔准嘅漏線類別 {dict(bad)}（只准 {"／".join(MISSING_OK)}），唔判')
    if not E:
        die('帳本預期線係零，唔判')
    return E, cats


def profit_report(data, E):
    """真正計數；全部結果先放入 out，計完先印（中途出錯就一個表現數字都唔會出）。"""
    out, keys = [], sorted(E)
    q = [(1 / float(E[k]['over'])) / (1 / float(E[k]['over']) + 1 / float(E[k]['under'])) for k in keys]
    y = [int(E[k]['y']) for k in keys]
    kout = [float(E[k]['kout']) for k in keys]
    day = [k[0] for k in keys]
    lq = [lg(v) for v in q]
    days = sorted(set(day))
    if len(days) <= WARM:
        die('日子唔夠，唔判')
    start = days[WARM]
    judged = [i for i, d in enumerate(day) if d >= start]
    jd = sorted({day[i] for i in judged})
    W = weights(jd)

    def walk(cols):
        res, w = {}, None
        for d in jd:
            tr = [i for i, x in enumerate(day) if x < d]
            w = fit([[1.] + [c[i] for c in cols] for i in tr], [y[i] for i in tr])
            if not all(math.isfinite(v) for v in w):
                die('擬合出咗非有限係數，唔判')
            for i, x in enumerate(day):
                if x == d:
                    res[i] = sg(sum(a * v for a, v in zip(w, [1.] + [c[i] for c in cols])))
        return res, w

    def by_day(vals):
        s, n = defaultdict(float), defaultdict(int)
        for i, v in vals:
            s[day[i]] += v
            n[day[i]] += 1
        return [s.get(d, 0.) for d in jd], [n.get(d, 0) for d in jd]

    market, _ = walk([lq])
    P = {}
    for a in PROFIT_ARMS:
        dm = [lg(float(data[a][k]['m'])) - lq[i] for i, k in enumerate(keys)]
        P[a], w = walk([lq, dm])
        out.append(f'{a}：最後係數 {[round(v, 3) for v in w]}')
    out.append(f'判 {len(judged)} 條線、{len(jd)} 日（頭 {WARM} 日只擬合）')
    for a in PROFIT_ARMS:
        num, den = by_day((i, ll1(P[a][i], y[i]) - ll1(market[i], y[i])) for i in judged)
        line = f'【{a}】模型＋市場 − 去水市場：{show(boot(num, den, W))}'
        if a != 'base':
            num, den = by_day((i, ll1(P[a][i], y[i]) - ll1(P['base'][i], y[i])) for i in judged)
            line += f'｜減 base：{show(boot(num, den, W))}'
        out.append(line)
        best = {}
        for i in judged:
            k, p = keys[i], P[a][i]
            o, u = float(E[k]['over']), float(E[k]['under'])
            ev = (p * o - 1, (1 - p) * u - 1)
            side = 0 if ev[0] >= ev[1] else 1
            if ev[side] < EDGE:
                continue
            g = (k[0], k[1], k[2])
            if g not in best or ev[side] > best[g][0]:
                hit = y[i] if side == 0 else 1 - y[i]
                best[g] = (ev[side], i, hit, ((o if side == 0 else u) - 1) if hit else -1., side, p if side == 0 else 1 - p)
        picks = list(best.values())
        if not picks:
            out.append('　冇一注達 EV 2%（四格分層都係 0 注）')
            continue
        num, den = by_day((x[1], x[3]) for x in picks)
        hits, _ = by_day((x[1], x[2]) for x in picks)
        r, h = boot(num, den, W), boot(hits, den, W)
        out.append(f'　揀邊：{len(picks)} 注、中 {sum(x[2] for x in picks)}（命中 {h["d"]:.1%} [{h["lo"]:.1%}, {h["hi"]:.1%}]）、'
                   f'{sum(x[3] for x in picks):+.1f}u、ROI {r["d"]:+.1%} [{r["lo"]:+.1%}, {r["hi"]:+.1%}]')
        out.append(f'　分層（只報；已知缺陣 = 21:00 名單 Out 嘅主力隊友平時上場時間合計，唔用賽後缺陣；按日 bootstrap 95%）：')
        for side, sname in ((1, '買細'), (0, '買大')):
            for big, lab in ((False, f'<{KOUT_CUT:g}'), (True, f'≥{KOUT_CUT:g}')):
                sub = [x for x in picks if x[4] == side and (kout[x[1]] >= KOUT_CUT) == big]
                head = f'　　{sname}×已知缺陣 {lab} 分鐘：'
                if not sub:
                    out.append(head + '0 注')
                    continue
                num, den = by_day((x[1], x[3]) for x in sub)
                hits, _ = by_day((x[1], x[2]) for x in sub)
                r, h = boot(num, den, W), boot(hits, den, W)
                out.append(head + f'{len(sub)} 注、模型估 {sum(x[5] for x in sub) / len(sub):.1%}、實中 {sum(x[2] for x in sub)}'
                                  f'（{h["d"]:.1%} [{h["lo"]:.1%}, {h["hi"]:.1%}]）、ROI {r["d"]:+.1%} [{r["lo"]:+.1%}, {r["hi"]:+.1%}]')
    return out


def profit_mode(argv):
    """盈利尺（本機，只報）。用法：judge.py profit <盈利尺夾> <manifest.json sha256>（夾由 profit_run.py seal／run 出）。
    判之前核：manifest sha、全部輸入 sha、帳本 dev 逐日檔、兩臂齊、run.json、輸出唔舊過輸入、冇 12 月／留底日／窗前線、
    兩臂線集合 = 帳本獨立計嘅預期線（漏線只准冇名單／冇特徵／冇賽果，逐類計數）、價同結果同帳本一樣。
    任何一樣唔啱或者計算出錯：退出碼 2，唔印任何表現數字。"""
    if len(argv) != 2:
        die('用法：judge.py profit <盈利尺夾> <manifest.json sha256>；唔判')
    folder, want = argv[0], argv[1].strip().lower()
    man = profit_manifest(folder, want)
    profit_outputs(folder, man, want)
    E, cats = read_expected(os.path.join(folder, 'expected.csv'))
    data = {a: read_lines(os.path.join(folder, f'lines_{a}.csv'), a) for a in PROFIT_ARMS}
    for a in PROFIT_ARMS:
        print(f'{a}：dev 窗 {len(data[a])} 條線；帳本預期 {len(E)} 條；漏 {len(E.keys() - data[a].keys())}、多 {len(data[a].keys() - E.keys())}')
    print('帳本預期但冇線（逐類）：' + '、'.join(f'{c} {cats.get(c, 0)}' for c in MISSING_OK))
    if any(data[a].keys() != E.keys() for a in PROFIT_ARMS):
        die('各臂 dev 窗嘅線集合唔一樣，或者同帳本預期線唔夾（漏砌、中斷或者特徵表唔同一批行），唔判（覆核甲 3）')
    for k, e in E.items():
        for a in PROFIT_ARMS:
            r = data[a][k]
            if abs(float(r['over']) - float(e['over'])) > 1e-9 or abs(float(r['under']) - float(e['under'])) > 1e-9 or r['y'] != e['y']:
                die('同一條線價或者結果同帳本唔一樣，唔判')
    try:
        out = profit_report(data, E)
    except (ArithmeticError, ValueError, KeyError, IndexError) as e:
        die(f'計算出錯，唔判：{e!r}')
    print('\n'.join(out))
    print('判決：只報（盈利尺；賠率只喺本機）')


if __name__ == '__main__':
    if len(sys.argv) < 3 or sys.argv[1] not in ('main', 'ablation', 'profit'):
        die(__doc__)
    {'main': main_mode, 'ablation': ablation_mode, 'profit': profit_mode}[sys.argv[1]](sys.argv[2:])
