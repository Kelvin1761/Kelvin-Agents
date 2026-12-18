#!/usr/bin/env python3
"""Summarise the supplied leg-level audit CSV as Markdown; no other inputs."""
import collections
import csv
import math
from pathlib import Path

CSV = Path(__file__).with_name('legs.csv')


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def ratio(row):
    a, b = number(row['actual_min']), number(row['pre_avg_min_season'])
    return a / b if a is not None and b is not None and b > 0 else None


def bucket(row):
    v = ratio(row)
    return '未知' if v is None else '<0.8' if v < .8 else '0.8–1.2' if v <= 1.2 else '>1.2'


def star(row):
    return {'1': '明星', '0': '角色'}.get(row['is_star'], '未知')


def spread(row):
    v = number(row['pregame_spread'])
    return '未知' if v is None else '<5' if abs(v) < 5 else '5–<10' if abs(v) < 10 else '≥10'


def stats(rows, outcome='hit', probability='p_final'):
    settled = [r for r in rows if r[outcome] in ('0', '1')]
    n = len(settled)
    if not n:
        return '0/0 | — | — | —'
    k = sum(r[outcome] == '1' for r in settled)
    p = k / n
    z = 1.959963984540054
    d = 1 + z*z/n
    center = (p + z*z/(2*n))/d
    half = z*math.sqrt(p*(1-p)/n + z*z/(4*n*n))/d
    paired = [(int(r[outcome]), number(r.get(probability))) for r in settled]
    paired = [(h, v) for h, v in paired if v is not None and 0 <= v <= 1]
    if paired:
        avg = sum(v for _, v in paired)/len(paired)
        delta = sum(h for h, _ in paired)/len(paired) - avg
        prob = f'{avg:.1%} ({len(paired)}/{n}) | {delta*100:+.1f}pp'
    else:
        prob = '未知 | 未知'
    return f'{k}/{n} | {p:.1%} [{center-half:.1%}, {center+half:.1%}] | {prob}'


def table(title, groups):
    print(f'\n### {title}\n')
    print('| 分組 | 中／樣本 | 命中率 [95% Wilson] | 平均標示 p（有 p／已結算） | 實際−p |')
    print('|---|---:|---:|---:|---:|')
    for name, rows in groups:
        print(f'| {name.replace(chr(124), chr(92)+chr(124))} | {stats(rows)} |')


def main():
    with CSV.open(newline='', encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    slips = collections.defaultdict(list)
    for row in rows:
        slips[row['record_id']].append(row)
    print(f'讀入 {len(rows)} 腿、{len(slips)} 張；腿狀態：' + '、'.join(f'{k or "缺失"} {v}' for k, v in sorted(collections.Counter(r['hit'] for r in rows).items())) + '。')
    table('全部腿及來源、規則版本', [('全部', rows)] + [(f'來源 {s}', [r for r in rows if r['source_kind'] == s]) for s in sorted({r['source_kind'] for r in rows})] + [(f'規則版本 {s or "未知"}', [r for r in rows if r['model_version'] == s]) for s in sorted({r['model_version'] for r in rows})])
    groups = [(s, [r for r in rows if star(r) == s]) for s in ('明星', '角色', '未知')]
    groups += [(f'{s} × {f}', [r for r in rows if star(r) == s and r['family'] == f]) for s in ('明星', '角色', '未知') for f in sorted({r['family'] for r in rows})]
    table('明星／角色 × family', groups)
    table('分鐘比例分佈與命中', [(f'{s} / {b}（全部 {sum(star(r)==s and bucket(r)==b for r in rows)} 腿）', [r for r in rows if star(r)==s and bucket(r)==b]) for s in ('明星','角色','未知') for b in ('<0.8','0.8–1.2','>1.2','未知')])
    print('\n### 失手及 void／DNP 互斥計數\n')
    print('| 分組 | void／DNP | 失手且低分鐘 | 失手且分差 ≥20 | 其他失手 | 失手但資料不足 | 未結算／未知 |')
    print('|---|---:|---:|---:|---:|---:|---:|')
    for s in ('明星','角色','未知'):
        c=collections.Counter()
        for r in rows:
            if star(r)!=s: continue
            v=ratio(r); margin=number(r['final_margin']); mins=number(r['actual_min'])
            if r['hit']=='void' or mins == 0: c['void']+=1
            elif r['hit']=='0':
                if v is not None and v<.8: c['low']+=1
                elif v is None: c['unknown']+=1
                elif margin is None: c['unknown']+=1
                elif abs(margin)>=20: c['margin']+=1
                else: c['other']+=1
            elif r['hit']!='1': c['pending']+=1
        print(f'| {s} | {c["void"]} | {c["low"]} | {c["margin"]} | {c["other"]} | {c["unknown"]} | {c["pending"]} |')
    table('讓分 × 明星／角色：腿命中', [(f'{s} / {b}', [r for r in rows if star(r)==s and spread(r)==b]) for s in ('明星','角色','未知') for b in ('<5','5–<10','≥10','未知')])
    print('\n低分鐘比例（分母係有實際及賽前季均分鐘嘅全部腿，含 void；括號為有資料／全部）：\n')
    print('| 分組 | <0.8／有資料 | 比例 | 覆蓋 |\n|---|---:|---:|---:|')
    for s in ('明星','角色','未知'):
        for b in ('<5','5–<10','≥10','未知'):
            subset=[r for r in rows if star(r)==s and spread(r)==b]; known=[r for r in subset if ratio(r) is not None]; low=sum(ratio(r)<.8 for r in known)
            print(f'| {s} / {b} | {low}/{len(known)} | {low/len(known):.1%} | {len(known)}/{len(subset)} |' if known else f'| {s} / {b} | 0/0 | — | 0/{len(subset)} |')
    entries=[]
    for key, legs in slips.items():
        for field in ('sgm_hit','sgm_odds'):
            if len({r[field] for r in legs})!=1: raise ValueError(f'inconsistent {field}: {key}')
        kind='有角色腿' if any(star(r)=='角色' for r in legs) else '全明星腿' if all(star(r)=='明星' for r in legs) else '明星身份未知'
        entries.append({'hit':legs[0]['sgm_hit'], 'odds':legs[0]['sgm_odds'], 'kind':kind, 'p_final':''})
    table('整張 SGM', [('全部',entries)]+[(s,[r for r in entries if r['kind']==s]) for s in ('全明星腿','有角色腿','明星身份未知')])
    settled=[r for r in entries if r['hit'] in ('0','1')]; priced=[r for r in settled if number(r['odds']) is not None and number(r['odds'])>=1]
    profit=sum(number(r['odds'])-1 if r['hit']=='1' else -1 for r in priced)
    print(f'\nROI：{profit:+.2f}u / {len(priced)} 張 = {profit/len(priced):+.1%}；已結算 {len(settled)} 張，void {sum(r["hit"]=="void" for r in entries)} 張；賠率缺失或無效 {len(settled)-len(priced)} 張。')
    print('CSV 無整張標示聯合 p，校準未知；不能用腿 p 乘積代替。含部分 void 但整張已結算時，原 sgm_odds 未必係結算後賠率，ROI 需核對 ledger。')
    bins=collections.defaultdict(list)
    for r in rows:
        p=number(r['p_final'])
        key='未知／無效' if p is None or not 0<=p<=1 else f'{min(int(p*20),19)*5}–{min(int(p*20),19)*5+5}%'
        bins[key].append(r)
    table('腿 p 校準（5pp 一箱）', sorted(bins.items()))


if __name__ == '__main__':
    main()
