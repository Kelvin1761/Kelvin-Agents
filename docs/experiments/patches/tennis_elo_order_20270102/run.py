#!/usr/bin/env python3
"""EXP-20270102-18（I621 第一步）：網球 Elo 賽事內次序（①）同 TE 縮寫撞名（②）對正式 A 嘅影響。

    python3 run.py count   TABLE [--te-players FILE] [--db DB]
    python3 run.py dev2023 TABLE [--te-players FILE] [--db DB]

- TABLE = 身份修正後重砌嘅 A 輸入表（tennis-refreeze-20261229/after/table.csv）；場次嘅主體／對手同現庫唔同嘅剔走並計數。
  （凍結訓練表係修正前嘅庫砌，同現庫對唔返，所以接線閘改為：重建評分對返現庫存低嘅 v2 評分。）
- 全部只用 2023-12-31 或之前：Elo 只讀嗰陣之前嘅賽果，表只留嗰陣之前嘅行；2024 之後嘅行即刻略過，唔保留。
- count 唔睇賽果；dev2023 過咗功效閘先另外讀 y 欄（讀表嗰陣 y 欄原文唔解析、唔保留）。
- 庫一律 mode=ro；評分全部喺記憶體由頭重建，唔改庫、唔改正式 code。A 用凍結模型（ml_alone.load），係數唔郁。
- ①、②分開兩臂，各自對現行（B0）比，唔同時郁。
"""
from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from contextlib import closing
from multiprocessing import Pool
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'tennis_mlalone_20261227'))
import vs_production as V  # noqa: E402  （import 時已經將 tennis-wong-choi/src 放入 sys.path）
from tennis_wc.model import ml_alone as M  # noqa: E402
from tennis_wc.model.elo_builder import ELO_PROVIDERS, _normalise_surface  # noqa: E402
from tennis_wc.model.elo_calibration import elo_k_factor  # noqa: E402
from tennis_wc.model.features.elo import elo_probability  # noqa: E402
from tennis_wc.model.features.ml_inputs import _g7, _logit4, round_order  # noqa: E402
from tennis_wc.model.history import active_clause  # noqa: E402
from tennis_wc.sources.ingest_tennisexplorer_history import PROVIDER_NAME as TE  # noqa: E402

CUTOFF = '2023-12-31'
TABLE_SHA = 'be8af89fc2b245887f7c8c119bf04f0025b2bbc113abf57af3a7d5c0d7cb2703'   # 身份修正後輸入表
DELTA_STAR = 5e-4          # 實際門檻：每場 log-loss 0.0005（A 對現行公式優勢約 0.0078 嘅 1/15）
PARITY_MIN = .99           # B0 重建對返現庫 v2 評分嘅最低比例，唔夠就唔判
Z95, Z80 = 1.959963984540054, 0.8416212335729143
SRC, EV, RND, W, L, DAY, SURF = range(7)


# ---------- 讀庫（只攞要用嘅欄） ----------

def elo_rows(conn):
    """同 elo_builder 同一條 SQL（同一來源、同一排序），加輪次同賽事編號，截 CUTOFF。"""
    cols = {r[1] for r in conn.execute('PRAGMA table_info(player_match_history)')}
    order = 'COALESCE(source_match_ref,provider_match_id)' if 'source_match_ref' in cols else 'provider_match_id'
    q = ','.join('?' * len(ELO_PROVIDERS))
    return conn.execute(f"""SELECT source_provider, tournament_external_id, round, player_id, opponent_id, match_date, surface
        FROM player_match_history WHERE source_provider IN ({q}) AND won = 1 AND {active_clause()} AND match_date <= ?
        ORDER BY match_date, {order}""", (*ELO_PROVIDERS, CUTOFF)).fetchall()


def read_y(table):
    """過咗功效閘先叫：{場次: y 原文}，只收 CUTOFF 或之前。"""
    with open(table, newline='', encoding='utf-8') as f:
        rd = csv.reader(f)
        head = next(rd)
        m, d, y = (head.index(c) for c in ('match_id', 'date', 'y'))
        return {int(r[m]): r[y] for r in rd if r[d] <= CUTOFF}


def targets(conn, table, model):
    """表 CUTOFF 或之前、正式 A 會用嘅行 → (行（冇 y）, 主體／對手／日期／聚類鍵, 剔走計數)。"""
    rows, drop = {}, Counter()
    with open(table, newline='', encoding='utf-8') as f:
        rd = csv.reader(f)
        head = next(rd)
        keep = [(i, c) for i, c in enumerate(head) if c != 'y']
        d = head.index('date')
        for raw in rd:
            if raw[d] > CUTOFF:
                continue
            r = {c: raw[i] for i, c in keep}
            mid = int(r['match_id'])
            if mid in rows:
                raise ValueError(f'重複場次 {mid}')
            if r['tour'] not in model['tours'] or r['tier'] not in model['tiers'] or not r['surface'].strip():
                drop['正式A唔收（場地／級別）'] += 1          # 同 ml_alone.apply 一樣
            else:
                rows[mid] = r
    info = {}
    for mid, me, other, day, src, ev in conn.execute(
            "SELECT id, player_id, opponent_id, match_date, source_provider, tournament_external_id FROM player_match_history "
            "WHERE match_date <= ? AND source_provider IN ('jeff_sackmann','tennismylife_history')", (CUTOFF,)):
        if mid in rows and day == rows[mid]['date']:
            a, b = V.match_sides(mid, me, other)
            if (a, b) == (int(rows[mid]['subject_id']), int(rows[mid]['other_id'])):
                info[mid] = (a, b, day, (src, ev or f'#{mid}', day))
    drop['身份或日期同現庫唔同'] = len(rows) - len(info)
    return {m: r for m, r in rows.items() if m in info}, info, dict(drop)


def parity(conn, log):
    """重建評分對現庫 player_elo_history_v2（同一日期範圍）：幾多行一樣。"""
    same = total = 0
    for pid, day, surface, rating in conn.execute(
            'SELECT player_id, as_of_date, surface, rating FROM player_elo_history_v2 WHERE as_of_date <= ?', (CUTOFF,)):
        days, vals = log.get((pid, surface), ((), ()))
        i = bisect.bisect_left(days, day)
        same += i < len(days) and days[i] == day and abs(vals[i] - rating) < 1e-6
        total += 1
    return same, total, sum(len(d) for d, _ in log.values())


# ---------- 兩個修法（淨係郁記憶體入面嘅 list） ----------

def reorder(rows):
    """①：同一來源＋賽事編號＋日期 = 一個賽事；照輪次（Q1→R128→F）重排，只喺原本嗰幾個位之間調，
    所以唔同賽事嘅穿插唔變。有一場輪次缺（或者冇賽事編號）就成個賽事保持原次序並計數。"""
    groups, cache = defaultdict(list), {}
    for i, r in enumerate(rows):
        groups[(r[SRC], r[EV], r[DAY])].append(i)
    out, st = list(rows), Counter()
    for (_, ev, _), idx in groups.items():
        st['賽事'] += 1
        if not ev:
            st['冇賽事編號_保持'] += 1
            st['冇賽事編號_行'] += len(idx)
            continue
        key = [cache.setdefault(rows[i][RND], round_order(rows[i][RND])) for i in idx]
        if min(key) < 0:
            st['輪次缺_保持原次序'] += 1
            st['輪次缺_行'] += len(idx)
            continue
        new = [i for _, i in sorted(zip(key, idx))]
        if new != idx:
            st['改咗次序'] += 1
            st['改咗次序_賽事總行'] += len(idx)
            st['改咗次序_實際移位行'] += sum(a != b for a, b in zip(idx, new))
            st['原本完全由後輪寫起'] += int(key[0] > key[-1] and all(a >= b for a, b in zip(key, key[1:])))
            for pos, j in zip(idx, new):
                out[pos] = rows[j]
    return out, dict(st)


def drop_te(rows, players):
    """②：分唔開真人，最少嘅修法係撞名編號嘅 TE 行唔入 Elo（其他來源照用）。"""
    keep = [r for r in rows if not (r[SRC] == TE and (r[W] in players or r[L] in players))]
    return keep, dict(TE行_截數前=sum(r[SRC] == TE for r in rows), 剔走TE行=len(rows) - len(keep), 撞名編號=len(players))


# ---------- Elo v2（同 elo_builder 同一條數，喺記憶體做） ----------

def build(rows):
    """逐場更新；記「賽後」評分，同日最後一場為準（= player_elo_history_v2）。"""
    overall, surf, n, ns, log = defaultdict(lambda: 1500.), {}, Counter(), Counter(), {}

    def put(key, day, value):
        days, vals = log.setdefault(key, ([], []))
        if days and days[-1] == day:
            vals[-1] = value
        else:
            days.append(day)
            vals.append(value)

    for r in rows:
        w, l_, s, day = int(r[W]), int(r[L]), _normalise_surface(r[SURF]), r[DAY]
        pw, pl = overall[w], overall[l_]
        e = elo_probability(pw, pl)
        overall[w] = pw + elo_k_factor(n[w]) * (1 - e)
        overall[l_] = pl - elo_k_factor(n[l_]) * (1 - e)
        put((w, ''), day, overall[w])
        put((l_, ''), day, overall[l_])
        if s:
            a, b = surf.get((w, s), pw), surf.get((l_, s), pl)
            q = elo_probability(a, b)
            surf[(w, s)] = a + elo_k_factor(ns[(w, s)]) * (1 - q)
            surf[(l_, s)] = b - elo_k_factor(ns[(l_, s)]) * (1 - q)
            ns[(w, s)] += 1
            ns[(l_, s)] += 1
            put((w, s), day, surf[(w, s)])
            put((l_, s), day, surf[(l_, s)])
        n[w] += 1
        n[l_] += 1
    return log


def sod(log, pid, day, surface=''):
    """= elo_history.start_of_day_rating：嚴格早過 day 嘅最後一個；場地冇就用整體。"""
    days, vals = log.get((pid, surface), ((), ()))
    i = bisect.bisect_left(days, day)
    if i:
        return vals[i - 1]
    return sod(log, pid, day) if surface else None


def a_inputs(log, rows, info):
    """= ml_inputs.v2_probabilities ＋ table_row 嘅 _g7(_logit4())；只換兩項評分，其他欄照訓練表。"""
    out = {}
    for mid, r in rows.items():
        a, b, day, _ = info[mid]
        surface = str(r['surface'] or '')
        o = [sod(log, x, day) for x in (a, b)]
        if None in o:
            out[mid] = None
            continue
        s = [sod(log, x, day, surface) for x in (a, b)]
        out[mid] = {**r, 'z_rating_surface': _g7(_logit4(elo_probability(*s))),
                    'z_rating_overall': _g7(_logit4(elo_probability(*o)))}
    return out


# ---------- A 分數：輸入變咗但冇跨過任何分割點 = 分數逐位不變 ----------

def thresholds(model):
    found = defaultdict(list)
    stack = list(model['trees'])
    while stack:
        node = stack.pop()
        if 'leaf_value' not in node:
            found[node['split_feature']].append(float(node['threshold']))
            stack += (node['left_child'], node['right_child'])
    return {k: sorted(v) for k, v in found.items()}


def unchanged(T, model, x0, x1):
    """保守判斷：True = 兩個輸入喺每棵樹（正反兩個方向）都行同一條路。NaN／近零（missing 規則）一律當有變。"""
    for c, (u, v) in enumerate(zip(x0, x1)):
        if u == v or (u != u and v != v):
            continue
        t = T.get(c)
        if t is None:
            continue
        for p, q in ((u, v), (-u, -v)) if model['diff'][model['columns'][c]] else ((u, v),):
            if p != p or q != q or min(abs(p), abs(q)) <= 1e-35:
                return False
            if bisect.bisect_left(t, min(p, q)) < bisect.bisect_left(t, max(p, q)):   # 有分割點喺 [lo, hi)
                return False
    return True


def _score(job):
    mid, x0, x1 = job
    model = M.load()[0]
    return mid, None if x0 is None else M.score(x0, model), M.score(x1, model)


def scores(model, T, base, arm, memo):
    """{場次: None（A 不變）或 (z_B0, z_改後)}；兩邊都要有 v2（正式缺 v2 就退返舊公式，唔入比較）。"""
    res, st, todo = {}, Counter(), []
    for mid, r0 in base.items():
        r1 = arm[mid]
        if r0 is None or r1 is None:
            st['冇v2_B0' if r0 is None else '冇v2_改後'] += 1
            st['覆蓋有變'] += int((r0 is None) != (r1 is None))
            continue
        x0, x1 = M.features(r0, model), M.features(r1, model)
        if x0 == x1 or all(u == v or (u != u and v != v) for u, v in zip(x0, x1)):
            res[mid] = None
            continue
        st['A輸入有變'] += 1
        if unchanged(T, model, x0, x1):
            res[mid] = None
            continue
        todo.append((mid, None if mid in memo else x0, x1))
    with Pool(4) as pool:
        for mid, z0, z1 in pool.imap_unordered(_score, todo, chunksize=200):
            z0 = memo.setdefault(mid, z0)
            res[mid] = (z0, z1) if z0 != z1 else None
    return res, dict(st)


# ---------- 統計 ----------

def sig(z):
    return 1 / (1 + math.exp(-z))


def spread(values):
    a = np.abs(np.asarray(values, float))
    if not len(a):
        return dict(n=0)
    return dict(n=int(len(a)), p50=float(np.percentile(a, 50)), p90=float(np.percentile(a, 90)),
                p99=float(np.percentile(a, 99)), max=float(a.max()))


def change_report(base, arm, res):
    """count：A 輸入同 A 機率變幾多（唔掂 y）。"""
    both = [m for m in res]
    d_over = [arm[m]['z_rating_overall'] - base[m]['z_rating_overall'] for m in both]
    d_surf = [arm[m]['z_rating_surface'] - base[m]['z_rating_surface'] for m in both]
    pairs = [v for v in res.values() if v is not None]
    dp = [sig(b) - sig(a) for a, b in pairs]
    return dict(比較場數=len(both),
                z_rating_overall變=spread([d for d in d_over if d]), z_rating_surface變=spread([d for d in d_surf if d]),
                A機率變=spread([d for d in dp if d]),
                A機率變_過半個百分點=sum(abs(d) > .005 for d in dp), A機率變_過一個百分點=sum(abs(d) > .01 for d in dp),
                A睇好邊個掉轉=sum(a * b < 0 for a, b in pairs))


def power(res):
    """唔用 y：假設真勝率 = 兩版 A 平均，逐場 Δ 嘅變異 p(1−p)(d1−d0)²；上限 = 每場最大可能 |Δ| 平均。"""
    N, var, bound = len(res), 0., 0.
    for v in res.values():
        if v is None:
            continue
        z0, z1 = v
        d1, d0 = V.loss(1, z1) - V.loss(1, z0), V.loss(0, z1) - V.loss(0, z0)
        p = sig((z0 + z1) / 2)
        var += p * (1 - p) * (d1 - d0) ** 2
        bound += max(abs(d1), abs(d0))
    se = math.sqrt(var) / N
    return dict(se_null=se, mde_80=(Z95 + Z80) * se, 上限=bound / N, 門檻=DELTA_STAR)


def cluster_ci(deltas, groups):
    """平均 Δ，按賽事聚類嘅 sandwich 標準誤（G/(G−1) 校正），95% CI。"""
    N = len(deltas)
    mean = math.fsum(deltas) / N
    S, n = defaultdict(float), Counter()
    for g, d in zip(groups, deltas):
        S[g] += d
        n[g] += 1
    G = len(S)
    se = math.sqrt(math.fsum((S[g] - n[g] * mean) ** 2 for g in S) * G / (G - 1)) / N if G > 1 else math.nan
    return dict(delta=mean, se=se, lo=mean - Z95 * se, hi=mean + Z95 * se, rows=N, clusters=G)


def verdict(st):
    if st['hi'] < 0:
        return '修正令 A 準咗'
    if st['lo'] > 0:
        return '修正令 A 差咗'
    return '分唔到'


def judge(res, info, get_y):
    pw = power(res)
    if pw['上限'] < DELTA_STAR:
        return dict(功效=pw, 判決='唔計：影響上限細過實際門檻（點都唔會有實際分別），冇讀 y')
    if pw['mde_80'] > DELTA_STAR:
        return dict(功效=pw, 判決='唔計：功效不足（80% 最細可量度差 > 門檻），冇讀 y')
    mids, ys = list(res), get_y()
    y = {m: float(ys[m]) for m in mids}
    if any(v not in (0., 1.) for v in y.values()):
        raise ValueError('y 唔係 0／1')
    delta = [0. if res[m] is None else V.loss(y[m], res[m][1]) - V.loss(y[m], res[m][0]) for m in mids]
    main = cluster_ci(delta, [info[m][3] for m in mids])
    moved = [i for i, m in enumerate(mids) if res[m] is not None]
    side = cluster_ci([delta[i] for i in moved], [info[mids[i]][3] for i in moved]) if len(moved) > 1 else None
    return dict(功效=pw, 主指標_全部場=main, 次要_A有變嘅場=side, 判決=verdict(main))


# ---------- 主程式 ----------

def read_players(path):
    out = set()
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        head = line.split(',')[0].strip()
        if head.isdigit():
            out.add(int(head))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=('count', 'dev2023'))
    ap.add_argument('table', type=Path)
    ap.add_argument('--te-players', type=Path, help='審計清單：第一欄 = 撞名球員編號（178 個）')
    ap.add_argument('--db', type=Path, default=V.DB)
    opts = ap.parse_args(argv)
    model, why = M.load()
    if model is None:
        raise SystemExit(f'A 模型讀唔到：{why}')
    if hashlib.sha256(opts.table.read_bytes()).hexdigest() != TABLE_SHA:
        raise SystemExit('輸入表唔係登記嗰份')
    with closing(V.readonly(opts.db)) as conn:
        rows = elo_rows(conn)
        table, info, drop = targets(conn, opts.table, model)
        log0 = build(rows)
        same, total, built = parity(conn, log0)
    base = a_inputs(log0, table, info)
    report = dict(mode=opts.mode, cutoff=CUTOFF, elo行=len(rows), 表行=len(table), 剔走=drop,
                  B0重建=dict(現庫評分行=total, 一樣=same, 重建行=built))
    if same < PARITY_MIN * max(total, built):
        print(json.dumps(report, ensure_ascii=False, indent=1))
        raise SystemExit('B0 重建對唔返現庫 v2 評分，唔判')

    arms = {'①賽事內次序': reorder(rows)}
    if opts.te_players:
        arms['②TE撞名'] = drop_te(rows, read_players(opts.te_players))
    else:
        report['②TE撞名'] = '未提供 --te-players 清單，唔計'
    T, memo = thresholds(model), {}
    for name, (arm_rows, st) in arms.items():
        if arm_rows == rows:
            report[name] = dict(資料=st, 結果='Elo 輸入冇一行改變，A 輸入唔會變；呢期量唔到，唔判')
            continue
        arm = a_inputs(build(arm_rows), table, info)
        res, cnt = scores(model, T, base, arm, memo)
        out = dict(資料=st, 計數=cnt, 變化=change_report(base, arm, res), 功效=power(res))
        if opts.mode == 'dev2023':
            out.update(judge(res, info, lambda: read_y(opts.table)))
        report[name] = out
        print(name, '完成', flush=True)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return report


if __name__ == '__main__':
    main()
