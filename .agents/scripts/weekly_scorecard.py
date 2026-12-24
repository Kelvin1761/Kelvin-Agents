#!/usr/bin/env python3
"""每週輪值（Kelvin 2026-12-25，K185）：一香港、二澳洲、三 NBA、四網球、五系統、六補跑；當日主角出一張成績單。

掛喺 run_colab_queue.sh 開工之前，悉尼時間 10 點後每日出一次。只係讀各板已經寫好嘅檔嚟總結：唔重計機率、唔判 KEEP、
唔開實驗、唔改評分。讀唔到就照寫「讀唔到」，唔當冇事。輪值亦令 Colab 隊列喺同一優先級入面先跑當日主角（focus）。
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROTA = ('hkjc', 'au', 'nba', 'tennis', 'system', 'catchup', None)          # 星期一開始；星期日休息
NAMES = dict(hkjc='香港馬', au='澳洲馬', nba='NBA', tennis='網球', system='成個系統', catchup='補跑')
DOMAINS = ('hkjc', 'au', 'nba', 'tennis')
START_HOUR = 10                       # 資料健康 07:45、問題板同週一總結 09:30 之後
WEEK, TRAIL = 7, 28
# 覆盤 summary 入面：模型、市場、計分數量
LOSS = dict(hkjc=('model_logloss_top3', 'market_logloss_top3', 'races', '場'), au=('model_logloss_top3', 'market_logloss_top3', 'races', '場'),
            nba=('model_logloss_devig', 'market_logloss_devig', 'devig_legs', '條腿'), tennis=('model_logloss', 'market_logloss', 'market_props', '注'))
MIN_N = dict(hkjc=20, au=50, nba=200, tennis=50)      # 少過呢個數只寫樣本太少，唔報升跌


def focus(day):
    return ROTA[day.weekday()]


def job_domain(item):
    """隊列單屬於邊個旺財；認唔到就 None。"""
    named = (item.get('args') or {}).get('domain')
    head = str(item.get('id', '')).split('-')[0]
    return named if named in DOMAINS else head if head in DOMAINS else None


def queue_order(item, day):
    """優先級照舊行先；同級先跑當日主角，再照編號。"""
    who = focus(day)
    return -item['priority'], not (who in DOMAINS and job_domain(item) == who), item['id']


def read(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def health(control, domain, day):
    d = read(control / 'data_health/latest.json')
    if not isinstance(d, dict) or not isinstance(d.get('sources'), list):
        return False, ['資料健康讀唔到']
    lines = [f"{s.get('source')}：{'停咗' if s.get('status') == 'dead' else '有警告'}" for s in d['sources']
             if s.get('domain') == domain and s.get('status') != 'ok']
    lines += [f"欄位 {a.get('field')}：{a.get('detail')}" for a in (d.get('field_alerts') or {}).get(domain) or []]
    lines += [f"{r.get('source')}：有警告" for r in d.get('runtime_checks') or [] if r.get('domain') == domain and r.get('status') != 'ok']
    lines += [f"排程 {j.get('label')}：{j.get('message')}" for j in d.get('stale_jobs') or [] if str(j.get('label', '')).startswith(domain)]
    if d.get('date') != day.isoformat():
        return False, [f"資料健康係 {d.get('date')} 嘅，今日未更新", *lines]
    return not lines, lines


def losses(control, domain, first, last):
    """[first, last] 覆盤日按數量加權嘅（模型 − 市場）損失差；正數＝輸俾市場。"""
    model, market, count, _ = LOSS[domain]
    total = weight = days = bad = 0
    folders = [control / 'reviews' / domain, *(control / 'reviews/_archive' / domain).glob('????-??')]
    files = {p.stem: p for f in reversed(folders) for p in f.glob('????-??-??.json')}       # 原目錄優先
    for name, path in files.items():
        if not first.isoformat() <= name <= last.isoformat():
            continue
        s = (read(path) or {}).get('summary')
        if not isinstance(s, dict):
            bad += 1
            continue
        if number(s.get(count)) and s[count] > 0 and number(s.get(model)) and number(s.get(market)):
            total += (s[model] - s[market]) * s[count]
            weight += s[count]
            days += 1
    return dict(gap=total / weight if weight else None, n=weight, days=days, unreadable=bad)


def market(control, domain, day):
    last = day - timedelta(days=1)
    now = losses(control, domain, day - timedelta(days=WEEK), last)
    before = losses(control, domain, day - timedelta(days=WEEK + TRAIL), day - timedelta(days=WEEK + 1))
    unit, enough = LOSS[domain][3], MIN_N[domain]
    line = lambda label, r: (f"{label}：樣本太少（{r['n']} {unit}）" if r['n'] < enough else      # noqa: E731
                             f"{label}：{'輸' if r['gap'] > 0 else '贏'}市場 {abs(r['gap']):.4f}（{r['days']} 日、{r['n']} {unit}）")
    lines = [line('近 7 日', now), line('之前 28 日', before)]
    if now['unreadable'] + before['unreadable']:
        lines.append(f"{now['unreadable'] + before['unreadable']} 日覆盤讀唔到，冇計入")
    return dict(now=now, before=before), lines


def clues(control, domain):
    base = control / 'learning/dimension_checks' / f'{domain}_daily'
    rounds = [p for p in base.glob('*') if p.is_dir()]
    if not rounds:
        return ['未有逐維度體檢']
    rows = [r for r in map(read, max(rounds, key=lambda p: p.stat().st_mtime).glob('[!_.]*.json')) if isinstance(r, dict)]
    found = [r for r in rows if r.get('status') == 'candidate']
    failed = [str(r.get('label')) for r in rows if r.get('status') == 'failed']
    total = max([r['total'] for r in rows if type(r.get('total')) is int], default=len(rows))
    lines = [f'逐維度體檢 {len(rows)}/{total}；有線索（未確認）：' + ('、'.join(str(r.get('label')) for r in found) or '暫時冇')]
    return lines + ([f"跑唔到、要重做：{'、'.join(failed)}"] if failed else [])


def queued(control, domain=None):
    out = []
    for state in ('running', 'pending'):
        for path in sorted((control / 'colab_queue' / state).glob('*.json')):
            item = read(path)
            if isinstance(item, dict) and domain in (None, job_domain(item)):
                out.append(('跑緊' if state == 'running' else '排緊', str(item.get('title') or item.get('id'))))
    return out


def finished(control, day, domain=None):
    """近 7 日完成同失敗嘅單；重試後同名單已經做完嘅，唔再當失敗。"""
    since = time.mktime((day - timedelta(days=WEEK)).timetuple())
    out = dict(done=[], failed=[])
    for state in out:
        for path in (control / 'colab_queue' / state).glob('*.json'):
            if path.stat().st_mtime < since:
                continue
            item = read(path)
            if isinstance(item, dict) and domain in (None, job_domain(item)):
                out[state].append(str(item.get('title') or item.get('id')))
    out['failed'] = sorted(set(out['failed']) - set(out['done']))
    return out


def forward(control, domain):
    d = read(control / 'forward_tests' / f'{domain}.json')
    if not isinstance(d, dict) or not isinstance(d.get('tests'), list):
        return ['前向測試板讀唔到'], []
    by = lambda *s: [t for t in d['tests'] if t.get('status') in s]                              # noqa: E731
    wait = [f"{t.get('label')}（{t.get('count')}/{t.get('minimum')}）" for t in by('ready')]
    broken = [str(t.get('label')) for t in by('stalled', 'error')]
    lines = [f"新賽事驗證：{len(by('collecting'))} 個儲緊、{len(by('decided', 'stop'))} 個已有結果"]
    live = [t for t in by('collecting', 'ready') if '撤回' in f"{t.get('label')}{t.get('note')}"]
    lines += [f"上咗線監察緊：{t.get('label')}（{'未計到' if t.get('count') is None else t['count']}/{t.get('minimum')}）" for t in live]
    return lines + ([f"停咗或者出錯：{'、'.join(broken)}"] if broken else []), wait


def domain_card(control, domain, day):
    ok, issues = health(control, domain, day)
    gap, gap_lines = market(control, domain, day)
    jobs, past = queued(control, domain), finished(control, day, domain)
    checks, wait = forward(control, domain)
    todo = []
    if issues:
        todo.append('查清資料同排程問題')
    if past['failed']:
        todo.append(f"重做 {len(past['failed'])} 張失敗嘅 Colab 單")
    if wait:
        todo.append('夠數要判：' + '、'.join(wait))
    if not jobs:
        todo.append('Colab 冇單排緊，要補新題目')
    return dict(ok=ok, gap=gap, sections=[
        ['資料健康', issues or ['冇發現問題']],
        ['同市場差距', gap_lines],
        ['線索', clues(control, domain)],
        ['Colab', [f"近 7 日完成 {len(past['done'])} 張、失敗 {len(past['failed'])} 張",
                   *(f'{state}：{title}' for state, title in jobs[:6]), *([f'另外仲有 {len(jobs) - 6} 張'] if len(jobs) > 6 else [])]],
        ['改善有冇效', checks]], todo=todo)


def system_card(control, day):
    d, boards, backup = (read(control / p) for p in ('data_health/latest.json', 'self_repair/boards.json', 'offsite_backup_state.json'))
    jobs = [f"{j.get('label')}：{j.get('message')}" for j in d.get('stale_jobs') or []] if isinstance(d, dict) else ['排程健康讀唔到']
    if isinstance(d, dict) and d.get('date') != day.isoformat():
        jobs.insert(0, f"排程健康係 {d.get('date')} 嘅，今日未更新")
    board = [f"{b.get('label')}：未解決 {b.get('open')}、等 Kelvin {b.get('needs_kelvin')}、修唔到 {b.get('failed')}"
             for b in boards['boards'].values()] if isinstance(boards, dict) and isinstance(boards.get('boards'), dict) else ['問題板讀唔到']
    stamps = [m[1] for g in (backup.get('generations') or [] if isinstance(backup, dict) else []) if (m := re.match(r'(\d{8}T\d{6})Z', str(g)))]
    age = (datetime.now(ZoneInfo('UTC')) - datetime.strptime(max(stamps), '%Y%m%dT%H%M%S').replace(tzinfo=ZoneInfo('UTC'))).days if stamps else None
    past = finished(control, day)
    todo = (['查清有問題嘅排程'] if jobs else []) + (['備份過期或者讀唔到'] if age is None or age > 2 else [])
    todo += [f"重做 {len(past['failed'])} 張失敗嘅 Colab 單"] if past['failed'] else []
    return dict(ok=not jobs and age is not None and age <= 2, sections=[
        ['排程', jobs or ['冇發現問題']], ['問題板', board],
        ['異地備份', ['讀唔到備份記錄' if age is None else f'最新一份 {age} 日前']],
        ['Colab', [f"近 7 日完成 {len(past['done'])} 張、失敗 {len(past['failed'])} 張、排緊 {len(queued(control))} 張"]]], todo=todo)


def catchup_card(control, day):
    monday = day - timedelta(days=day.weekday())
    missed = [NAMES[ROTA[i]] for i in range(5) if not (folder(control) / f'{(monday + timedelta(days=i)).isoformat()}.json').exists()]
    jobs, past = queued(control), finished(control, day)
    todo = ([f"補返未出嘅成績單：{'、'.join(missed)}"] if missed else []) + ([f"重做 {len(past['failed'])} 張失敗嘅 Colab 單"] if past['failed'] else [])
    return dict(ok=not todo, sections=[
        ['未跑完', [f'{state}：{title}' for state, title in jobs[:10]] + ([f'另外仲有 {len(jobs) - 10} 張'] if len(jobs) > 10 else []) or ['冇']],
        ['近 7 日失敗', past['failed'][:10] or ['冇']]], todo=todo)


def folder(control):
    return Path(control) / 'learning/weekly_scorecards'


def message(card):
    body = '\n'.join(f"\n{title}\n" + '\n'.join(f'・{str(x)[:160]}' for x in lines[:7])
                     + (f'\n・另外仲有 {len(lines) - 7} 項' if len(lines) > 7 else '') for title, lines in card['sections'])
    todo = '\n'.join(f'・{x}' for x in card['todo']) or '・冇'
    return f"📋 今日主角：{card['name']}\n{body}\n\n要跟進\n{todo}\n\n評分冇改。"


def step(control, send, now=None):
    control, now = Path(control), now or datetime.now(ZoneInfo('Australia/Sydney'))
    day, who = now.date(), focus(now.date())
    if who is None:
        return '星期日休息'
    if now.hour < START_HOUR:
        return '未到時間'
    home = folder(control)
    home.mkdir(parents=True, exist_ok=True)
    with (home / '.lock').open('a') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return '另一個行緊'
        path = home / f'{day.isoformat()}.json'
        card = read(path)
        if not isinstance(card, dict):
            made = system_card(control, day) if who == 'system' else catchup_card(control, day) if who == 'catchup' else domain_card(control, who, day)
            card = dict(day=day.isoformat(), focus=who, name=NAMES[who], generated_at=now.isoformat(timespec='seconds'), notified=False, **made)
            atomic(path, card)
        if card.get('notified'):
            return '今日已出'
        if not send(message(card)):
            return '已寫好，通知未發到'
        atomic(path, {**card, 'notified': True})
        return f"已出 {card['name']}"


def atomic(path, obj):
    import colab_queue                  # 遲載入：隊列自己會 import 呢個檔攞輪值次序
    colab_queue.atomic(path, obj)


def main():
    import colab_queue
    control = Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData/WongChoiControl')
    try:
        print('每週輪值', step(control, colab_queue.notify))
        return 0
    except Exception as exc:  # noqa: BLE001 - 唔可以阻住隊列開工，但一定要有人知
        text, day = f'{type(exc).__name__}: {str(exc)[:200]}', colab_queue.today()
        print('每週輪值出錯：', text)
        warned = folder(control) / '_warned.json'
        if (read(warned) or {}).get('day') != day and colab_queue.notify('⚠️ 每週輪值成績單出唔到\n' + text):
            warned.parent.mkdir(parents=True, exist_ok=True)
            atomic(warned, dict(day=day))
        return 1


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
