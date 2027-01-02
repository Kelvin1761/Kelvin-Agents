#!/usr/bin/env python3
"""EXP-待定 NBA 球員大細「訓練時避免同莊家一齊錯」（Hubáček & Šír 2020 式損失）。預先登記草稿用嘅研究腳本。
本機跑、純 Python 3.9（唔使 numpy）；賠率唔准上雲端。

  python3 decorr.py power --lines <lines.csv> [--sims 100]
      只印誤差大細（SE）同功效。模擬賽果 y ~ Bernoulli(去水市場)；真 y 只核格式，唔會用。
      唔印任何方向、平均值或者點估計。
  python3 decorr.py judge --lines <lines.csv> --ledger <lines.py 用嗰個 ledger 資料夾>
      用真賽果，印結果同判決。power 建議停就唔好跑。--ledger 只讀窗內檔嘅時間戳，
      做「只用快照前已有價」敏感度（只報，唔改判決）；CSV 每場都要喺 ledger 搵到快照同報價時間，缺一即停。
  退出碼：0＝正常；2＝停（資料／擬合問題，包括讀檔錯誤同 ledger 欄位錯誤）；3＝power 建議停（功效不足或者統計量退化）。

輸入限制：p 嘅特徵用咗同期缺陣機率表（見 CONTAM），呢個係有同期資訊污染嘅探索，就算過關都只可以開紙上前向。

輸入 lines.csv：EXP-48 `nba_model_profit_20261224/lines.py ... dev` 嘅輸出格式（一條 .5 線一行）
  date（悉尼日）, game, player, stat（PTS/REB/AST/FG3M）, line（x.5）, over, under（同一刻雙邊價＝落注價）, m（現有模型 P(大)）, y（1＝大）
  多咗嘅欄（例如 p_final）唔理。注意：CSV 嘅 `m` 係**模型**機率；本檔入面市場機率叫 q。

模型（每個臂一樣，只差 γ）：t = σ(a + b·logit p)，p = CSV `m`。
損失（每條線，t、q 都係 P(大)，r = y）：(t−r)² + γ(t−r)(q−r) = (t − r̃)² − γ²(q−r)²/4，r̃ = r − (γ/2)(q − r)
  → 等於對「推離市場錯誤方向」嘅目標 r̃ 做非線性最小二乘；用 Gauss–Newton（Levenberg 阻尼）。
逐日向前：悉尼日排序，頭 WARM 日只擬合；第 d 日只用 d 之前嘅日子擬合。臂 = γ 0（對照）、0.5、1.0。
落注（每臂同一規則）：每條線兩邊 EV = t×價 − 1 或 (1−t)×價 − 1；EV ≥ 2% 先考慮；每日每場每球員最多一注（揀 EV 最高）；平注 1u。
"""
import argparse
import csv
import glob
import hashlib
import json
import math
import os
import random
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import NormalDist

WINDOW = ('2026-10-21', '2026-11-30')                      # 悉尼日；賽果 dev 只到 11-30，12 月唔准讀
HOLD_SYD = frozenset({'2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'})
HOLD_US = frozenset({'2026-10-28', '2026-10-29', '2026-10-31', '2026-11-01', '2026-11-02', '2026-11-03'})
COLS = ('date', 'game', 'player', 'stat', 'line', 'over', 'under', 'm', 'y')
STATS = frozenset({'PTS', 'REB', 'AST', 'FG3M'})
GAMMAS = (0.5, 1.0)                                          # 預先定，唔准睇結果再加減
ARMS = (0.0,) + GAMMAS
WARM, EDGE = 10, 0.02
SEED, DRAWS = 20270102, 2000
Z_FAMILY = NormalDist().inv_cdf(1 - 0.05 / 2 / len(GAMMAS))  # 兩個 γ Bonferroni → 97.5% 雙邊，z ≈ 2.241
ROI_EFFECT, LL_EFFECT, POWER_STOP = 0.05, 0.0005, 0.5
MIN_BETS, MIN_BET_DAYS, MAX_BAD_DRAWS = 30, 5, 0.01
EPS = 1e-4
PHI = NormalDist().cdf
CONTAM = ('輸入限制：p（CSV `m`）嘅特徵用咗 nba_absence_share_20261231 缺陣機率表 P_OUT，嗰張表用美國日 11-04 至 12-07 '
          '實際上陣狀態估算，有同期缺陣資訊污染，逐日向前擬合消除唔到，影響幅度未量；'
          '呢個係探索，就算過關都只可以開紙上前向，唔可以話證實')


class Stop(Exception):
    pass


def lg(p):
    p = min(max(p, EPS), 1 - EPS)
    return math.log(p / (1 - p))


def sg(z):
    if z >= 0:
        return 1 / (1 + math.exp(-z))
    e = math.exp(z)
    return e / (1 + e)


def ll(p, y):
    p = min(max(p, EPS), 1 - EPS)
    return -math.log(p if y else 1 - p)


def devig(over, under):
    """雙邊 proportional 去水：P(大)。"""
    a, b = 1 / over, 1 / under
    return a / (a + b)


def excluded(d):
    """悉尼日 d 本身係留底日，或者佢對應嘅美國日（d − 1）係留底日 → 剔。"""
    us = (date.fromisoformat(d) - timedelta(days=1)).isoformat()
    return d in HOLD_SYD or us in HOLD_US


def file_sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for block in iter(lambda: fh.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def _num(text, what, i):
    try:
        x = float(text)
    except (TypeError, ValueError):
        raise Stop(f'第 {i} 行 {what} 唔係數字：{text!r}')
    if not math.isfinite(x):
        raise Stop(f'第 {i} 行 {what} 唔係有限數：{text!r}')
    return x


def load(path):
    """→ (行, 剔走嘅留底日計數)。窗外即停；留底日喺讀任何其他欄之前剔走。"""
    rows, dropped, seen, seen2 = [], Counter(), set(), set()
    with open(path, newline='', encoding='utf-8') as fh:
        rd = csv.DictReader(fh)
        lack = [c for c in COLS if c not in (rd.fieldnames or [])]
        if lack:
            raise Stop(f'欄唔齊：{lack}')
        for i, r in enumerate(rd, 2):
            d = (r.get('date') or '').strip()
            try:
                ok = date.fromisoformat(d).isoformat() == d
            except ValueError:
                ok = False
            if not ok:
                raise Stop(f'第 {i} 行日期唔啱：{d!r}')
            if not WINDOW[0] <= d <= WINDOW[1]:
                raise Stop(f'第 {i} 行 {d} 喺窗外（只准悉尼 {WINDOW[0]} 至 {WINDOW[1]}）：停，唔再讀落去')
            if excluded(d):
                dropped[d] += 1
                continue
            blank = [c for c in COLS if r.get(c) is None or not str(r[c]).strip()]
            if blank:
                raise Stop(f'第 {i} 行缺值：{blank}')
            stat = r['stat'].strip()
            if stat not in STATS:
                raise Stop(f'第 {i} 行項目唔識：{stat!r}')
            line = _num(r['line'], 'line', i)
            if line <= 0 or line % 1 != .5:
                raise Stop(f'第 {i} 行唔係 .5 線：{line}')
            over, under, p = _num(r['over'], 'over', i), _num(r['under'], 'under', i), _num(r['m'], 'm', i)
            if not (over > 1 and under > 1):
                raise Stop(f'第 {i} 行價唔啱：{over} / {under}')
            if not 0 < p < 1:
                raise Stop(f'第 {i} 行模型機率唔喺 (0,1)：{p}')
            y = r['y'].strip()
            if y not in ('0', '1'):
                raise Stop(f'第 {i} 行 y 唔係 0／1：{y!r}')
            game, player = r['game'].strip(), r['player'].strip()
            key, key2 = (d, game, player, stat, line), (d, player, stat, line)
            if key in seen or key2 in seen2:
                raise Stop(f'第 {i} 行重複鍵：{key}')
            seen.add(key)
            seen2.add(key2)
            # p 有同期缺陣資訊污染（CONTAM）：唔係賽前完全可知
            rows.append(dict(d=d, g=game, pl=player, s=stat, line=line, o=over, u=under, p=p,
                             q=devig(over, under), x=lg(p), y=int(y)))
    if not rows:
        raise Stop('剔咗留底日之後冇行')
    rows.sort(key=lambda r: (r['d'], r['g'], r['pl'], r['s'], r['line']))
    return rows, dropped


def late_games(ledger, need):
    """照 lines.py:35–53 規則搵「快照前冇兩邊盤、用咗之後第一對報價」嘅場。→ ({(悉尼日, game_tag)}, 讀咗幾多個檔)。
    只開窗內、非留底日嘅檔；只用 model_obs／price_obs 嘅時間戳，結算行跳過唔用。
    need＝CSV 嘅 {(悉尼日, game)}：每場都要有快照同兩邊報價時間證據（缺日檔都算缺），缺一即停。"""
    late, have, n = set(), set(), 0
    for f in sorted(glob.glob(os.path.join(ledger, '2026-*.jsonl'))):
        day = f[-16:-6]
        if not WINDOW[0] <= day <= WINDOW[1]:
            continue
        try:
            if excluded(day):
                continue
        except ValueError:
            raise Stop(f'ledger 檔名日期唔啱：{os.path.basename(f)}')
        n += 1
        snap, times = {}, defaultdict(set)
        with open(f, encoding='utf-8') as fh:
            for i, text in enumerate(fh, 1):
                if not text.strip():
                    continue
                try:
                    r = json.loads(text)
                except ValueError:
                    raise Stop(f'{os.path.basename(f)} 第 {i} 行唔係 JSON')
                kind = r.get('row_type')
                if kind == 'settlement' or r.get('post_tip') or r.get('tip_unknown') or r.get('late_write'):
                    continue
                if kind == 'model_obs' and r.get('snapshot_role') == 'production' and r.get('odds_captured_at'):
                    g = r['game_tag']
                    if g not in snap or r['recorded_at'] < snap[g][0]:
                        snap[g] = (r['recorded_at'], r['odds_captured_at'])
                elif (kind == 'price_obs' and r.get('price_source') == 'ou_two_way' and r.get('side') == 'over'
                      and r.get('price') and r.get('complement_price')):
                    times[r['game_tag']].add(r['captured_at'])
        for g, (_, cap) in snap.items():
            if times[g]:
                have.add((day, g))
                if not any(c <= cap for c in times[g]):
                    late.add((day, g))
    if not n:
        raise Stop(f'--ledger {ledger} 冇窗內 jsonl')
    miss = sorted(set(need) - have)
    if miss:
        raise Stop(f'ledger 缺 {len(miss)} 場嘅快照或者報價時間證據（例如 {miss[:3]}），判斷唔到有冇用較後報價')
    return late, n


def fit_layer(xs, qs, ys, gamma, start=(0.0, 1.0), iters=200):
    """min Σ (σ(a + b·x) − r̃)²，r̃ = y − (γ/2)(q − y)。Gauss–Newton＋Levenberg 阻尼。"""
    tg = [y - 0.5 * gamma * (q - y) for q, y in zip(qs, ys)]

    def obj(a, b):
        return math.fsum((sg(a + b * x) - r) ** 2 for x, r in zip(xs, tg))

    a, b = start
    cur, lam = obj(a, b), 1e-3
    for _ in range(iters):
        g0 = g1 = h00 = h01 = h11 = 0.0
        for x, r in zip(xs, tg):
            t = sg(a + b * x)
            s = t * (1 - t)
            e, j = (t - r) * s, s * s
            g0 += e
            g1 += e * x
            h00 += j
            h01 += j * x
            h11 += j * x * x
        if h00 <= 0 or h11 <= 0:
            raise Stop(f'γ={gamma} 層擬合退化（冇斜率資訊）')
        while True:
            A, D = h00 * (1 + lam), h11 * (1 + lam)
            det = A * D - h01 * h01
            da, db = -(D * g0 - h01 * g1) / det, -(A * g1 - h01 * g0) / det
            new = obj(a + da, b + db)
            if new <= cur:
                break
            lam *= 10
            if lam > 1e12:                                     # 冇方向再落得低：已到最低
                return a, b
        a, b, cur = a + da, b + db, new
        lam = max(lam / 10, 1e-9)
        if max(abs(da), abs(db)) < 1e-8:
            return a, b
    raise Stop(f'γ={gamma} 層擬合 {iters} 步未收斂')


def forward(rows, ys):
    """逐日向前。→ (判決日, {日: 行號}, {γ: [t 或 None]}, {γ: 最後係數})。第 d 日嘅 t 只用 d 之前嘅 ys。"""
    days = sorted({r['d'] for r in rows})
    if len(days) <= WARM:
        raise Stop(f'得 {len(days)} 日，唔夠 {WARM} 日熱身')
    idx = defaultdict(list)
    for i, r in enumerate(rows):
        idx[r['d']].append(i)
    T = {g: [None] * len(rows) for g in ARMS}
    W = {g: (0.0, 1.0) for g in ARMS}
    train = [i for d in days[:WARM] for i in idx[d]]
    for d in days[WARM:]:
        xs, qs, yy = [rows[i]['x'] for i in train], [rows[i]['q'] for i in train], [ys[i] for i in train]
        for g in ARMS:
            W[g] = fit_layer(xs, qs, yy, g, W[g])
            a, b = W[g]
            for i in idx[d]:
                T[g][i] = sg(a + b * rows[i]['x'])
        train += idx[d]
    return days[WARM:], idx, T, W


def pick(rows, day_idx, t):
    """揀注只睇 t 同價（唔睇 y）。→ [(行號, 1 買大／0 買細, 價)]，每場每球員最多一注。"""
    best = {}
    for i in day_idx:
        r = rows[i]
        k = (r['g'], r['pl'])
        for side, prob, price in ((1, t[i], r['o']), (0, 1 - t[i], r['u'])):
            ev = prob * price - 1
            if ev >= EDGE and (k not in best or ev > best[k][0]):
                best[k] = (ev, i, side, price)
    return [(i, side, price) for _, i, side, price in best.values()]


def day_table(rows, ys, judged, idx, T):
    """{日: {γ: (盈虧, 注數, 中, Σ[ll(t) − ll(q)], 線數)}}。"""
    out = {}
    for d in judged:
        cell = {}
        for g in ARMS:
            t = T[g]
            lsum = math.fsum(ll(t[i], ys[i]) - ll(rows[i]['q'], ys[i]) for i in idx[d])
            bets = pick(rows, idx[d], t)
            pl = math.fsum((price - 1) if ys[i] == side else -1.0 for i, side, price in bets)
            hit = sum(ys[i] == side for i, side, _ in bets)
            cell[g] = (pl, len(bets), hit, lsum, len(idx[d]))
        out[d] = cell
    return out


def agg(cells):
    return {g: [math.fsum(c[g][j] for c in cells) for j in range(5)] for g in ARMS}


def roi(S, g):
    return S[g][0] / S[g][1] if S[g][1] else None


def lld(S, g):
    return S[g][3] / S[g][4]


def diffs(S):
    """{γ: (每注回報差 ROI_γ − ROI_0 或 None, 兩模型 log-loss 差 ll(t_γ) − ll(t_0))}。
    第二項市場項完全抵消，只係兩個模型嘅準確度差，唔係市場以外增量；對市場嘅比較睇每臂 lld。"""
    out = {}
    for g in GAMMAS:
        r1, r0 = roi(S, g), roi(S, 0.0)
        out[g] = (None if r1 is None or r0 is None else r1 - r0, lld(S, g) - lld(S, 0.0))
    return out


def pct(sorted_vals, f):
    n = len(sorted_vals)
    return sorted_vals[min(n - 1, max(0, int(round(f * (n - 1)))))]


# ── power：只印 SE 同功效 ──────────────────────────────────────────
POWER_KEYS = ('se_roi_diff', 'se_ll_diff', 'power_roi', 'power_ll', 'sims_no_bets')


def degenerate(se):
    """SE＝0（例如三臂一直揀同一注）或者估唔到（有效模擬 < 2）→ 統計量退化，功效當 0，唔當滿功效。"""
    return not 0 < se < float('inf')


def power(rows, sims):
    """模擬 y ~ Bernoulli(q)（市場準＝虛無），成條流程（擬合、揀注、計數）照跑，攞統計量喺模擬之間嘅標準差做 SE。
    永遠唔用真 y。回傳只有 SE、功效、零注模擬次數。"""
    rng = random.Random(SEED)
    roi_d, ll_d = {g: [] for g in GAMMAS}, {g: [] for g in GAMMAS}
    no_bets = Counter()
    for _ in range(sims):
        ys = [1 if rng.random() < r['q'] else 0 for r in rows]
        judged, idx, T, _ = forward(rows, ys)
        S = agg(list(day_table(rows, ys, judged, idx, T).values()))
        for g, (rd, ld) in diffs(S).items():
            if rd is None:
                no_bets[g] += 1
            else:
                roi_d[g].append(rd)
            ll_d[g].append(ld)
    res = {}
    for g in GAMMAS:
        se_r = statistics.stdev(roi_d[g]) if len(roi_d[g]) > 1 else float('inf')
        se_l = statistics.stdev(ll_d[g]) if len(ll_d[g]) > 1 else float('inf')
        p_r = 0.0 if degenerate(se_r) else PHI(ROI_EFFECT / se_r - Z_FAMILY)
        p_l = 0.0 if degenerate(se_l) else PHI(LL_EFFECT / se_l - Z_FAMILY) + PHI(-LL_EFFECT / se_l - Z_FAMILY)
        res[g] = dict(se_roi_diff=se_r, se_ll_diff=se_l, power_roi=p_r, power_ll=p_l, sims_no_bets=no_bets[g])
    return res


def power_stop(res):
    return max(res[g]['power_roi'] for g in GAMMAS) < POWER_STOP


def power_text(rows, dropped, sha, sims):
    res = power(rows, sims)
    days = sorted({r['d'] for r in rows})
    out = [f'輸入 sha256 {sha}',
           f'{len(rows)} 條線、{len(days)} 日（判決日 {max(0, len(days) - WARM)}，頭 {WARM} 日只擬合）；剔留底日 {dict(sorted(dropped.items()))}',
           f'模擬 {sims} 次（y ~ 去水市場），seed {SEED}；家族 z = {Z_FAMILY:.3f}（兩個 γ，97.5% 雙邊）',
           CONTAM]
    bad = '（統計量退化，功效當 0）'
    for g in GAMMAS:
        r = res[g]
        out.append(f'γ={g:g} 對 γ=0：每注回報差 SE {r["se_roi_diff"]:.4f}{bad if degenerate(r["se_roi_diff"]) else ""}，'
                   f'偵測 +{ROI_EFFECT:.0%} 功效 {r["power_roi"]:.1%}；'
                   f'兩模型 log-loss 差 SE {r["se_ll_diff"]:.5f}{bad if degenerate(r["se_ll_diff"]) else ""}，'
                   f'偵測 ±{LL_EFFECT} 功效 {r["power_ll"]:.1%}'
                   + (f'；{r["sims_no_bets"]} 次模擬有臂零注' if r['sims_no_bets'] else ''))
    best = max(res[g]['power_roi'] for g in GAMMAS)
    out.append(f'建議：停（每注回報差功效最高 {best:.1%} < {POWER_STOP:.0%}），唔跑 judge；退出碼 3' if power_stop(res)
               else f'建議：可以跑 judge（每注回報差功效最高 {best:.1%}）')
    return out, res


# ── judge：印結果 ─────────────────────────────────────────────────
def judge_core(rows, verdict=True):
    """→ (輸出行, {γ: 判決}, 判決日)。verdict=False（敏感度）唔印「→ 判決」。"""
    ys = [r['y'] for r in rows]
    judged, idx, T, W = forward(rows, ys)
    table = day_table(rows, ys, judged, idx, T)
    S = agg(list(table.values()))
    D = diffs(S)
    rng = random.Random(SEED)
    cells = [table[d] for d in sorted(table)]
    draws = [agg(rng.choices(cells, k=len(cells))) for _ in range(DRAWS)]
    lo95, hi95 = 0.025, 0.975
    lof, hif = 0.05 / 2 / len(GAMMAS), 1 - 0.05 / 2 / len(GAMMAS)
    fmt = lambda v, a, b, k=4: f'{v:+.{k}f} [{a:+.{k}f}, {b:+.{k}f}]'
    out = [f'{len(rows)} 條線；判決 {sum(len(idx[d]) for d in judged)} 條、{len(judged)} 日（頭 {WARM} 日只擬合）']
    bet_days = {g: sum(c[g][1] > 0 for c in cells) for g in ARMS}
    for g in ARMS:
        r = roi(S, g)
        rs = sorted(v for v in (roi(x, g) for x in draws) if v is not None)
        ls = sorted(lld(x, g) for x in draws)
        rtxt = '零注' if r is None else f'ROI {fmt(r, pct(rs, lo95), pct(rs, hi95), 3)}'
        out.append(f'γ={g:g}：{int(S[g][1])} 注（{bet_days[g]} 日有注）、中 {int(S[g][2])}、{rtxt}；'
                   f'對去水市場 log-loss 差 ll(t) − ll(q)（負＝好過市場）{fmt(lld(S, g), pct(ls, lo95), pct(ls, hi95), 5)}；'
                   f'最後係數 a={W[g][0]:+.4f} b={W[g][1]:.4f}')
    verdicts = {}
    for g in GAMMAS:
        rd, ld = D[g]
        rs = sorted(v for v in (diffs(x)[g][0] for x in draws) if v is not None)
        bad = DRAWS - len(rs)
        ls = sorted(diffs(x)[g][1] for x in draws)
        ltxt = f'兩模型 log-loss 差 ll(t_γ) − ll(t_0)（負＝γ 較準；唔係市場以外增量）{fmt(ld, pct(ls, lof), pct(ls, hif), 5)}'
        few = min(S[g][1], S[0.0][1]) < MIN_BETS or min(bet_days[g], bet_days[0.0]) < MIN_BET_DAYS
        if rd is None or few or bad > MAX_BAD_DRAWS * DRAWS:
            v = '分唔到（注數或者有注日唔夠）'
            out.append(f'γ={g:g} 對 γ=0：每注回報差 {"無定義" if rd is None else f"{rd:+.4f}"}（注數／有注日唔夠，唔計 CI）；{ltxt}')
        else:
            a, b = pct(rs, lof), pct(rs, hif)
            v = '值得開紙上前向' if a > 0 else '明顯變差' if b < 0 else '分唔到'
            out.append(f'γ={g:g} 對 γ=0：每注回報差 {fmt(rd, a, b)}（{bad} 次重抽有臂零注，剔走）；{ltxt}'
                       + (f' → {v}' if verdict else ''))
        verdicts[g] = v
    return out, verdicts, set(judged)


def judge_text(rows, dropped, sha, ledger):
    late, nfiles = late_games(ledger, {(r['d'], r['g']) for r in rows})   # ledger 有問題喺印任何結果之前停
    body, verdicts, judged = judge_core(rows)
    body[0] += f'；剔留底日 {dict(sorted(dropped.items()))}'
    out = [f'輸入 sha256 {sha}', CONTAM, body[0],
           f'按悉尼比賽日重抽 {DRAWS} 次，seed {SEED}；臂內 95%，γ 對 γ=0 用兩個 γ Bonferroni 97.5%'] + body[1:]
    hit = {(r['d'], r['g']) for r in rows} & late
    keep = [r for r in rows if (r['d'], r['g']) not in late]
    n_judged = sum((r['d'], r['g']) in late and r['d'] in judged for r in rows)
    out.append(f'敏感度（只報，唔改判決）：只用快照前已有價，剔走 {len(hit)} 場快照前冇兩邊盤、用咗較後報價嘅場'
               f'（{len(rows) - len(keep)} 條線，其中判決日 {n_judged} 條；讀 ledger {nfiles} 個窗內檔）')
    try:
        sens, _, _ = judge_core(keep, verdict=False)
        out += ['  敏感度 ' + x for x in sens]
    except Stop as e:
        out.append(f'  敏感度算唔到：{e}')
    good = [g for g in GAMMAS if verdicts[g] == '值得開紙上前向']
    out.append('判決：' + (f'值得開紙上前向（γ={",".join(f"{g:g}" for g in good)}；輸入有同期缺陣資訊污染嘅探索、重用過嘅 dev 窗，'
                          '只可以開紙上前向，唔可以話證實，唔係上線，要另行登記）' if good
                          else '明顯變差' if all(verdicts[g] == '明顯變差' for g in GAMMAS)
                          else '分唔到'))
    return out, verdicts


def main(argv=None):
    ap = argparse.ArgumentParser(description='NBA 大細 decorrelation 損失（EXP-待定）')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('power')
    p.add_argument('--lines', required=True)
    p.add_argument('--sims', type=int, default=100)
    j = sub.add_parser('judge')
    j.add_argument('--lines', required=True)
    j.add_argument('--ledger', required=True)
    a = ap.parse_args(argv)
    code = 0
    try:
        rows, dropped = load(a.lines)
        sha = file_sha(a.lines)
        if a.cmd == 'power':
            if a.sims < 20:
                raise Stop('--sims 最少 20')
            text, res = power_text(rows, dropped, sha, a.sims)
            code = 3 if power_stop(res) else 0
        else:
            text, _ = judge_text(rows, dropped, sha, a.ledger)
    except Stop as e:
        print(f'停：{e}')
        return 2
    except (OSError, KeyError, ValueError) as e:                 # 讀檔錯誤、ledger 缺欄等都當資料問題停
        print(f'停：{type(e).__name__}：{e}')
        return 2
    print('\n'.join(text))
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
