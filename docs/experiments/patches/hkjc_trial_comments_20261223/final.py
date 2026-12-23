#!/usr/bin/env python3
"""EXP-20261223-10：試閘名次＋時間 R2 嘅可執行凍結流程（dev 重判 → 凍結 → holdout 套用）。

固定規則（開 holdout 之前寫低）：
- 時間標準：逐日更新；同日先計晒數字先加入歷史；同日入歷史次序 = 烙號、完成時間；最近 600 筆中位數；同（場地、路程、狀況）< 30 筆退（場地、路程），再唔夠 = 時間項 0；差距封頂慢 3 秒。
- 選課：賽前 3–45 日、上仗之後、最近一日；同日兩課放棄；評語空白 = 當冇試閘（同研究版一樣，dev 有 86 次）；缺時間保留名次、分母。
- 名次 = 官方頁組內排列次序（平頭可能同走位數字唔同）。
"""
import argparse, collections, datetime as dt, hashlib, json, os, statistics
from pathlib import Path

import numpy as np

import fit
import parse
from fit import pack, usable
from rank_vs_text import walk
from run import choose_trial, racecard

COLS = ['名次', '時間', '有試閘', '名次×初出', '時間×初出', '有試閘×初出']


def figures(table, until):
    days = collections.defaultdict(list)
    for c, v in table.items():
        for e in v:
            if len(e) >= 6 and e[0] <= until:
                days[e[0]].append((c, e[5], tuple(e[2:5])))
    hist, out = collections.defaultdict(list), {}
    for d in sorted(days):
        today = sorted(days[d])
        for c, sec, key in today:
            h = hist[key] if len(hist[key]) >= 30 else hist[key[:2]]
            if len(h) >= 30:
                m = statistics.median(h[-600:]); out[(c, d)] = (m - min(sec, m + 3)) / (key[1] / 1000)
        for c, sec, key in today:
            hist[key].append(sec); hist[key[:2]].append(sec)
    return out


def load(files, corpus, trials):
    rows = []
    for f in files:
        for line in open(f, encoding='utf-8'):
            r = json.loads(line)
            if 'horses' not in r:
                continue
            card, = (corpus / r['meeting']).glob(f'* Race {r["race"]} 排位表.md'); ids = racecard(card); r['trial'], r['codes'] = [], []
            for h in r['horses']:
                _, code, days = ids[int(h['n'])]; last = None
                if not code:
                    raise ValueError(f'缺烙號 {r["meeting"]} {r["race"]} {h["n"]}')
                if not h['debut']:
                    gap = int(days) if days and days.isdigit() and int(days) > 0 else 0
                    last = (dt.date.fromisoformat(r['date']) - dt.timedelta(days=gap)).isoformat()
                t = choose_trial(trials.get(code, []), r['date'], last)
                r['trial'].append(t if t and t['comment'].strip() else None); r['codes'].append(code)
            rows.append(r)
    keys = [(r['meeting'], r['race']) for r in rows]
    if len(set(keys)) != len(keys):
        raise ValueError('重複場次')
    return sorted(rows, key=lambda r: (r['date'], r['meeting'], int(r['race'])))


def matrix(rows, tf):
    out = []
    for r in rows:
        x = []
        for h, t, c in zip(r['horses'], r['trial'], r['codes']):
            b = [(t['order'] - 1) / max(t['field'] - 1, 1), tf.get((c, t['day']), 0.), 1.] if t else [0.] * 3
            x.append(b + [v * bool(h['debut']) for v in b])
        out.append(np.array(x))
    return out


def apply(rows, xs, points):
    out = []
    for r, x in zip(rows, xs):
        order = {n: j for j, n in enumerate(r['picks'])}
        hs = [{**h, 'raw': round(h['raw'] + float(v @ points), 6)} for h, v in zip(r['horses'], x)]
        out.append({**{k: v for k, v in r.items() if k not in ('trial', 'codes')}, 'horses': hs,
                    'picks': [h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], order.get(h['n'], 99)))]})
    return out


def dump(rows, path):
    with open(path, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps({k: v for k, v in r.items() if k not in ('trial', 'codes')}, ensure_ascii=False) + '\n')


MARK = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-surface-credit-20261222/trialtxt/HOLDOUT_OPENED_EXP-20261223-10.json')  # 跨 worktree 固定位置


def main():
    p = argparse.ArgumentParser()
    p.add_argument('mode', choices=['dev', 'holdout'])
    for a in ('pages', 'table', 'corpus', 'out', 'frozen'):
        p.add_argument('--' + a, required=True)
    p.add_argument('--base', nargs='+', required=True)
    a = p.parse_args()
    if a.mode == 'holdout' and json.loads(MARK.read_text())['token'] != os.environ.get('WC_HOLDOUT_TOKEN'):
        raise SystemExit('確認窗只可以由 confirm.py open 生成')
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    until = {'dev': '2024-07-31', 'holdout': '2026-07-31'}[a.mode]
    trials = collections.defaultdict(list)
    for t in parse.load(a.pages, until):
        trials[t['code']].append(t)
    rows = load(a.base, Path(a.corpus), trials); xs = matrix(rows, figures(json.load(open(a.table))['trials'], until))
    if not all(r['date'] <= until for r in rows):
        raise ValueError('日期超出窗')
    print(a.mode, len(rows), '場', sum(len(r['horses']) for r in rows), '匹；有試閘', sum(t is not None for r in rows for t in r['trial']))
    if a.mode == 'dev':
        res, ll = walk([{k: v for k, v in r.items() if k != 'codes'} for r in rows], xs, 'r2'); print('條件似然增益', round(ll, 3)); dump(res, out / 'walk_dev.jsonl')
        ok = [i for i, r in enumerate(rows) if usable(r)]; beta = float(fit.fit(pack(rows, xs, ok))[0]); w = fit.fit(pack(rows, xs, ok, beta))
        frozen = {'columns': COLS, 'points': [round(float(v / beta), 6) for v in w], 'beta': beta, 'races': len(ok), 'fit_until': until,
                  'base_sha256': [hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in a.base]}
        Path(a.frozen).write_text(json.dumps(frozen, ensure_ascii=False, indent=1) + '\n'); print(frozen['points'])
        dump(apply(rows, xs, np.array(frozen['points'])), out / 'cand_dev.jsonl'); dump(rows, out / 'base_dev.jsonl')
        return
    frozen = json.load(open(a.frozen)); dev = [json.loads(l) for l in open(out / 'base_dev.jsonl')]; cd = [json.loads(l) for l in open(out / 'cand_dev.jsonl')]
    if min(r['date'] for r in rows) <= max(r['date'] for r in dev):
        raise ValueError('holdout 同 dev 重疊')
    dump(dev + rows, out / 'base_all.jsonl'); dump(cd + apply(rows, xs, np.array(frozen['points'])), out / 'cand_all.jsonl')


if __name__ == '__main__':
    main()
