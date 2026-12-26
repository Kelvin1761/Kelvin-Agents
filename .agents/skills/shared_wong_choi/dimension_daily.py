#!/usr/bin/env python3
"""每日自動揀一個評分維度，放入 Colab 隊列深入查；每個旺財各自一轉、各自一日一單。只出研究結果，永遠唔改評分。
（I10，EXP-20261224-01 香港馬；I11，EXP-20261224-32 澳洲馬；I12，EXP-20261224-34 NBA、EXP-20261224-37 網球）

掛喺 run_colab_queue.sh 開工之前（每 30 分鐘），每個旺財一日最多入一單，全部行完一轉就停。
一轉（round）嘅資料表、次序同門檻寫死喺 resources/dimension_daily_*.json；要開新一轉就換新表同改 round，
唔會自己重複挖同一批舊賽事。
"""
from __future__ import annotations

import fcntl
import hashlib
import inspect
import json
import math
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'scripts'))
import colab_queue  # noqa: E402

ROUNDS = tuple(HERE / 'resources' / n for n in ('dimension_daily_round.json', 'dimension_daily_au.json', 'dimension_daily_nba.json', 'dimension_daily_tennis.json'))
REMOTE = HERE / 'dimension_deep_remote.py'
OUTPUT = '/content/dimension.json'
START_HOUR, TIMEOUT = 6, 5400
MIN_ROWS, NULLS = 10000, 200
LABELS = dict(weight='比重', shape='分數形狀', venue='分場地／路程', interaction='同其他維度互相影響', unused='分數以外嘅馬匹資料')


class Offline(RuntimeError):
    """外置碟冇插：唔係壞咗，下一轉再試。"""


def folder(control, cfg):
    return Path(control) / f"learning/dimension_checks/{cfg.get('platform', 'hkjc')}_daily" / cfg['round']


def name(cfg):
    return cfg.get('name', '香港馬')


def labels(cfg):
    return {**LABELS, **cfg.get('labels', {})}


def program(cfg):
    """Colab 上面跑嘅整份程式；其他旺財喺共用計法後面接返自己嘅輸入定義，計法同判法得一份。"""
    text = REMOTE.read_text(encoding='utf-8')
    if 'overlay' not in cfg:
        return text
    head, tail = text.split("\n\nif __name__ == '__main__':")
    return head + '\n\n' + (HERE / cfg['overlay']).read_text(encoding='utf-8')


def read(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None


def judge(checks, alpha):
    """五條問題內 Holm；過關 = 改善顯著，而且好過 95% 打亂對照。"""
    order, blocked = sorted(checks, key=lambda k: checks[k]['p']), False
    for i, k in enumerate(order):
        blocked = blocked or not checks[k]['p'] < alpha / (len(order) - i)
        checks[k]['passes'] = bool(not blocked and checks[k]['delta'] < 0 and checks[k]['fake_better'] < .05)
    return [k for k in LABELS if checks[k]['passes']]


def message(cfg, row, done):
    total, label, names = len(cfg['order']), cfg['order'][row['dimension']], labels(cfg)
    if row['status'] == 'failed':
        body = f"❌ 今次跑唔到：{row['error']}\n跳過，排隊跑下一個維度。"
    elif row['passed']:
        body = ('🔎 有線索：' + '、'.join(names[k] for k in row['passed'])
                + '\n只係舊賽事入面嘅線索，有機會係撞彩；要再用引擎重跑同留底賽季確認，未過之前唔會改分。')
    else:
        body = f"五條問題（{'、'.join(names.values())}）都未證實有得改善。唔等於冇，只係呢批舊賽事量唔到。"
    tail = f"\n進度 {done}/{total}。評分冇改。"
    if done == total:
        tail = f"\n全部 {total} 個維度行完一轉，自動停低；有新引擎或者新賽季資料先開下一轉。評分冇改。"
    return f"🩺 {name(cfg)}每日維度深入查：{label}\n{body}{tail}"


def valid(data, dim):
    """結果檔要齊、要合理先可以判。"""
    if data['dimension'] != dim or set(data['checks']) != set(LABELS):
        raise ValueError('結果唔係呢個維度')
    if type(data['rows']) is not int or data['rows'] < MIN_ROWS or data['nulls'] != NULLS:
        raise ValueError('計分匹數或者對照次數唔夠')
    for c in data['checks'].values():
        v = [c[k] for k in ('delta', 'se', 'lo', 'hi', 'p', 'fake_better')]
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in v) or not (
                c['se'] > 0 and 0 < c['fake_better'] <= 1
                and all(math.isclose(c[k], x, rel_tol=1e-6, abs_tol=1e-9) for k, x in (
                    ('lo', c['delta'] - 1.96 * c['se']), ('hi', c['delta'] + 1.96 * c['se']),
                    ('p', math.erfc(-c['delta'] / c['se'] / math.sqrt(2)) / 2)))):       # 自己重計，唔信結果檔
            raise ValueError('結果數字唔合理')
    return data['checks']


def result(q, state, item, cfg, dim):
    row = dict(dimension=dim, label=cfg['order'][dim], round=cfg['round'], total=len(cfg['order']), engine=cfg['engine'], job=item['id'],
               finished=datetime.now(ZoneInfo('Australia/Sydney')).isoformat(timespec='seconds'), notified=False)
    if state == 'failed':
        return failed(row, item.get('error') or '輸出未齊')
    try:
        outputs = item.get('outputs') or []
        if len(outputs) != 1 or not q.outputs_ok(item, {'outputs': outputs}):
            raise ValueError('結果缺失或者指紋唔符')
        data = read(outputs[0]['path'])
        passed = judge(valid(data, dim), cfg['alpha'])
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
        return failed(row, exc)
    text = '有線索（' + '、'.join(labels(cfg)[k] for k in passed) + '），未確認' if passed else '五條問題都未證實有得改善'
    return {**data, **row, 'status': 'candidate' if passed else 'no_signal', 'passed': passed, 'conclusion': text}


def failed(row, why):
    return {**row, 'status': 'failed', 'passed': [], 'error': str(why)[:160], 'conclusion': '今次跑唔到，未有結果'}


def verified_inputs(cfg):
    base = Path(cfg['table'])
    if not base.is_dir():
        raise Offline('外置碟冇掛載')
    for name, sha in cfg['files'].items():
        if hashlib.sha256((base / name).read_bytes()).hexdigest() != sha:
            raise ValueError(f'輸入表 {name} 指紋唔符')
    return [str(base / name) for name in cfg['files']]


def enqueue(q, cfg, dim, ident):
    inputs = verified_inputs(cfg)
    script = Path(cfg['table']) / 'jobs' / f'{ident}.py'       # 抄一份定住，發佈換咗 code 都唔影響排緊嘅單
    script.parent.mkdir(exist_ok=True)
    script.write_text(f'JOB_DIMENSION = {dim!r}\n' + program(cfg), encoding='utf-8')
    job = dict(script=str(script), input=inputs, output=[OUTPUT], pip=['lightgbm'], timeout=TIMEOUT, holdout_after=cfg['last_day'],
               **({'domain': cfg['platform']} if 'platform' in cfg else {}))
    q.add(job, f"{name(cfg)}維度深入查：{cfg['order'][dim]}", 5, (TIMEOUT + 600) / 3600 * colab_queue.RATES['none'], 2, ident)


def seal(home, cfg):
    """一轉入面程式、門檻、次序、資料表唔准變；要變就開新一轉。"""
    sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
    now = dict(cfg=json.dumps(cfg, ensure_ascii=False), remote_sha256=sha(program(cfg).encode()),      # 文字比較，次序都計
               judge_sha256=sha((inspect.getsource(judge) + inspect.getsource(valid) + f'{MIN_ROWS} {NULLS}').encode()))
    old = read(home / '_round.json')
    if old is None:
        colab_queue.atomic(home / '_round.json', now)
    elif old != now:
        raise ValueError('規則或者計算程式中途改咗，要登記新一轉（改 round）')


def step(q, control, cfg, send, now=None):
    home = folder(control, cfg)
    home.mkdir(parents=True, exist_ok=True)
    with (home / '.lock').open('a') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return '另一個派工行緊'
        sealed = read(home / '_round.json')
        order = json.loads(sealed['cfg'])['order'] if sealed else {}
        if order and all((read(home / f'{d}.json') or {}).get('notified') for d in order):
            return '行完一轉'                       # 做完兼報完：之後改程式唔關呢轉事，唔好日日當出錯
        seal(home, cfg)
        return _step(q, home, cfg, send, now or datetime.now(ZoneInfo('Australia/Sydney')))


def _step(q, home, cfg, send, now):
    todo = []
    for dim in cfg['order']:
        path, ident = home / f'{dim}.json', f"dim-{cfg['round']}-{dim}"
        row = read(path)
        if row is None:
            state = next((s for s in colab_queue.STATES if (q.root / s / f'{ident}.json').exists()), None)
            if state in ('pending', 'running'):
                return f'{dim} {state}'
            if state is None:
                todo.append((dim, ident))
                continue
            row = result(q, state, read(q.root / state / f'{ident}.json'), cfg, dim)
            colab_queue.atomic(path, row)
        if not row['notified']:
            done = sum((home / f'{d}.json').exists() for d in cfg['order'])
            if send(message(cfg, row, done)):
                colab_queue.atomic(path, {**row, 'notified': True})
    if not todo:
        return '行完一轉'
    last = read(home / '_last.json') or {}
    if now.hour < START_HOUR or last.get('day') == now.date().isoformat():
        return '今日已派或者未到時間'
    dim, ident = todo[0]
    mark = home / '_last.json'
    colab_queue.atomic(mark, dict(day=now.date().isoformat(), dimension=dim))      # 先記日子：斷電最多漏一日，唔會一日派兩單
    try:
        enqueue(q, cfg, dim, ident)
    except Exception:
        mark.unlink()                                                              # 入唔到隊就今日再試
        raise
    return f'已入隊 {dim}'


def main():
    control = Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData/WongChoiControl')
    return max([one(path, control) for path in ROUNDS])       # 一個旺財壞咗唔可以阻住另一個


def one(path, control):
    who = path.stem
    warned = control / 'learning/dimension_checks' / f'_warned_{path.stem}.json'
    try:
        pending = read(warned) or {}
        if pending.get('pending') and colab_queue.notify(pending['message']):
            colab_queue.atomic(warned, {**pending, 'pending': False})
        cfg = json.loads(path.read_text(encoding='utf-8'))
        who = name(cfg)
        print('每日維度', who, step(colab_queue.Queue(), control, cfg, colab_queue.notify))
        return 0
    except Offline as exc:
        print('每日維度', who, exc)
        return 0
    except Exception as exc:  # noqa: BLE001 - 唔可以阻住隊列開工，但一定要有人知
        text, day = f'{type(exc).__name__}: {str(exc)[:200]}', colab_queue.today()
        print('每日維度出錯：', who, text)
        try:
            previous = read(warned) or {}
            if not isinstance(previous, dict):
                previous = {}
        except (ValueError, OSError):
            previous = {}
        if previous.get('day') != day:
            warned.parent.mkdir(parents=True, exist_ok=True)
            record = dict(day=day, pending=True, message=f'⚠️ {who}每日維度深入查出錯，今日未入到隊\n' + text)
            colab_queue.atomic(warned, record)
            if colab_queue.notify(record['message']):
                colab_queue.atomic(warned, {**record, 'pending': False})
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
