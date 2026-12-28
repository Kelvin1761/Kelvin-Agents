#!/usr/bin/env python3
"""每週輪值（Kelvin 2026-12-25，K185）：一香港、二澳洲、三 NBA、四網球、五系統、六補跑；當日主角出一張成績單。

掛喺 run_colab_queue.sh 開工之前，悉尼時間 10 點後每日出一次。只係讀各板已經寫好嘅檔嚟總結：唔重計機率、唔判 KEEP、
唔開實驗、唔改評分。讀唔到就照寫「讀唔到」，唔當冇事。輪值亦令 Colab 隊列喺同一優先級入面先跑當日主角（focus）。
"""
from __future__ import annotations

import fcntl
import importlib
import json
import math
import os
import re
import signal
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROTA = ('hkjc', 'au', 'nba', 'tennis', 'system', 'catchup', None)          # 星期一開始；星期日休息
NAMES = dict(hkjc='香港馬', au='澳洲馬', nba='NBA', tennis='網球', system='成個系統', catchup='補跑')
DOMAINS = ('hkjc', 'au', 'nba', 'tennis')
START_HOUR = 10                       # 資料健康 07:45、問題板同週一總結 09:30 之後
WEEK, TRAIL = 7, 28
BOARD_HOURS = 26                      # 自動維修隊每半個鐘更新一次問題板；過咗一日就唔可以當最新
TIME_LIMIT = 120                      # 秒；超過就由系統殺咗自己，唔可以阻住 Colab 隊列開工
FIELD_DOMAINS = ('nba', 'tennis')         # 欄位同覆蓋檢查只有呢兩個旺財有（賽馬喺「來源」入面）
BAD = ('error', 'warn', 'dead', 'failed')      # 同 data_health_daily 總結一樣；dormant（休季）唔算問題
TITLE_WORDS = dict(hkjc=('HKJC', '香港'), au=('澳洲',), nba=('NBA',), tennis=('網球',))
# 各 tracker 上咗線嘅監察嘅寫法（逐個標籤對過）；「撤回對照」「rollback 對照」係紙上對照，唔算
LIVE = re.compile(r'(?:撤回|退回|rollback)\s*監察|自動回退|試上線|實驗性上線|(?<!未)上線後|(?<!未)上線版', re.I)
LIVE_KEYS = {'featured_v3_points'}      # 標籤冇寫明，但正式卡已經用緊、輸咗會建議退回（nba_forward_tracker）
LAG = dict(tennis=2)                  # 網球 18:00 先覆盤昨日，朝早出卡嗰陣最新只有前日；其他旺財出卡前已覆盤到昨日
# 覆盤 summary 入面：模型、市場、計分數量、單位、當日有冇賽果（NBA／網球有賽果但冇市場價，要當缺資料，唔係冇賽事）
LOSS = dict(hkjc=('model_logloss_top3', 'market_logloss_top3', 'market_races', '場', 'races'), au=('model_logloss_top3', 'market_logloss_top3', 'market_races', '場', 'races'),
            nba=('model_logloss_devig', 'market_logloss_devig', 'devig_legs', '條腿', 'legs'), tennis=('model_logloss', 'market_logloss', 'market_props', '注', 'props'))
FIELD = dict(hkjc=12, au=10)            # 賽馬損失係逐匹平均，所以按有市場價嘅匹數加權；舊覆盤檔冇寫匹數，用全部場數 × 呢個約數估
MIN_N = dict(hkjc=20, au=50, nba=200, tennis=50)      # 少過呢個數只寫樣本太少，唔報升跌


def focus(day):
    return ROTA[day.weekday()]


def job_domain(item):
    """隊列單屬於邊個旺財：先信登記欄位，再睇編號，最後睇標題；認唔到或者似多過一個就 None。"""
    if not isinstance(item, dict):
        return None
    args = item.get('args')
    named = args.get('domain') if isinstance(args, dict) else None
    if isinstance(named, str) and named in DOMAINS:
        return named
    parts, title = str(item.get('id', '')).split('-'), str(item.get('title', ''))
    for found in ({d for d in DOMAINS if d in parts}, {d for d, words in TITLE_WORDS.items() if any(w in title for w in words)}):
        if len(found) == 1:
            return found.pop()
    return None


def queue_order(item, day):
    """優先級照舊行先；同級先跑當日主角，再照編號。"""
    who = focus(day)
    return -item['priority'], not (who in DOMAINS and job_domain(item) == who), item['id']


def read(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return None


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def listed(x):
    return [r for r in x if isinstance(r, dict)] if isinstance(x, list) else []


def health(control, domain, day):
    """→ (問題, 資料)。有警告、檢查本身出錯同冇紀錄都算問題；休季只列出嚟。"""
    d = read(control / 'data_health/latest.json')
    if not isinstance(d, dict) or not isinstance(d.get('sources'), list):
        return ['資料健康讀唔到'], []
    bad = [] if d.get('date') == day.isoformat() else [f"資料健康係 {d.get('date')} 嘅，今日未更新"]
    sources = [s for s in listed(d['sources']) if s.get('domain') == domain]
    if not sources:
        bad.append('冇呢個旺財嘅資料來源紀錄')
    known = {'ok': '', 'dormant': '', 'dead': '停咗', 'warn': '有警告', 'error': '檢查出錯', 'failed': '檢查出錯'}
    bad += [f"{s.get('source')}：{known.get(str(s.get('status')), '狀態不明')}" for s in sources if s.get('status') not in ('ok', 'dormant')]
    for key, label in (('field_alerts', '欄位檢查'), ('coverage_gaps', '覆蓋檢查')):
        box = d.get(key)
        if not isinstance(box, dict) or isinstance(box.get('error'), str):
            bad.append(f'{label}做唔到')
        elif isinstance(box.get(domain), dict) and box[domain].get('error'):
            bad.append(f'{label}做唔到')
        elif domain in FIELD_DOMAINS and not isinstance(box.get(domain), list if key == 'field_alerts' else dict):
            bad.append(f'{label}冇紀錄')
        elif key == 'field_alerts':
            bad += [f"欄位 {a.get('field')}：{a.get('detail')}" for a in listed(box.get(domain))]
    bad += [f'{label}冇紀錄' for key, label in (('runtime_checks', '運行檢查'), ('stale_jobs', '排程檢查')) if not isinstance(d.get(key), list)]
    bad += [f"{r.get('source')}：有警告" for r in listed(d.get('runtime_checks')) if r.get('domain') == domain and r.get('status') in BAD]
    bad += [f"排程 {j.get('label')}：{j.get('message')}" for j in listed(d.get('stale_jobs')) if str(j.get('label', '')).startswith(domain)]
    return bad, [f"{s.get('source')}：休季" for s in sources if s.get('status') == 'dormant']


def losses(control, domain, first, last):
    """[first, last] 覆盤日按計分數量（賽馬＝匹數）加權嘅（模型 − 市場）損失差；正數＝輸俾市場。缺資料分開數，唔當冇賽事。"""
    model, market, count, _, base = LOSS[domain]
    total = weight = n = 0
    out = dict(estimated=0, days=0, idle=0, absent=0, unreadable=0, unchecked=0, missing_races=0, unscored=0)
    for i in range((last - first).days + 1):
        name = (first + timedelta(days=i)).isoformat()
        path = next((p for p in (control / 'reviews' / domain / f'{name}.json',
                                 control / 'reviews/_archive' / domain / name[:7] / f'{name}.json') if p.exists()), None)
        if path is None:
            out['absent'] += 1
            continue
        doc = read(path)
        s, check = (doc.get('summary'), doc.get('reconciliation')) if isinstance(doc, dict) else (None, None)
        old = domain in FIELD and isinstance(s, dict) and count not in s and number(s.get(base))
        if old:
            s = {**s, count: s[base], 'market_horses': s[base] * FIELD[domain]}
        size = 'market_horses' if domain in FIELD else count
        if not isinstance(s, dict) or doc.get('date') != name or doc.get('platform' if domain in ('au', 'hkjc') else 'domain') != domain or not all(number(s.get(k)) for k in (count, base, size)):
            out['unreadable'] += 1
            continue
        if not isinstance(check, dict) or check.get('ok') is not True:
            out['unchecked'] += 1
            lost = check.get('missing_races') if isinstance(check, dict) else None
            out['missing_races'] += lost if type(lost) is int else 0
        elif s[base] <= 0:
            out['idle'] += 1
        if s[base] > 0:
            if s[count] > 0 and s[size] > 0 and number(s.get(model)) and number(s.get(market)):
                total += (s[model] - s[market]) * s[size]
                weight += s[size]
                n += s[count]
                out['days'] += 1
                out['estimated'] += old
            else:
                out['unscored'] += 1
    return dict(gap=total / weight if weight else None, n=n, **out)


def market(control, domain, day):
    last = day - timedelta(days=LAG.get(domain, 1))
    first = last - timedelta(days=WEEK - 1)
    windows = dict(now=(first, last), before=(first - timedelta(days=TRAIL), first - timedelta(days=1)))
    now, before = (losses(control, domain, *windows[k]) for k in ('now', 'before'))
    unit, enough = LOSS[domain][3], MIN_N[domain]
    line = lambda label, r: (f"{label}：樣本太少（{r['n']} {unit}{'，數量係估算' if r['estimated'] else ''}）" if r['n'] < enough else      # noqa: E731
                             f"{label}：{'輸市場 ' if r['gap'] > 0 else '贏市場 ' if r['gap'] < 0 else '同市場打和 '}{abs(r['gap']):.4f}（{r['days']} 日、{r['n']} {unit}{'，數量係估算' if r['estimated'] else ''}）")
    lines, bad = [], []
    for label, r in (('近 7 日', now), ('之前 28 日', before)):
        a, b = windows['now' if r is now else 'before']
        lines.append(line(f'{label}（{a:%m-%d} 至 {b:%m-%d}）', r))
        holes = [f"{r[k]} 日{text}" for k, text in (('unreadable', '讀唔到'), ('unchecked', '核對唔齊'), ('unscored', '冇計到準確度')) if r[k]]
        if holes:
            lines.append(f"{label}覆盤唔完整：{'、'.join(holes)}" + (f"（欠 {r['missing_races']} 場）" if r['missing_races'] else ''))
        if r['absent']:
            lines.append(f"{label}有 {r['absent']} 日冇覆盤檔（可能冇賽事）")
        if holes and r is now:
            bad.append('補返近 7 日唔完整嘅覆盤')
    if now['absent'] == WEEK:
        bad.append('近 7 日完全冇覆盤檔，要查')
    lines.append('只係每日結果嘅粗略平均，唔係判決')
    return dict(now=now, before=before), lines, bad


def clues(control, domain):
    """→ (顯示, 要跟進)。"""
    base = control / 'learning/dimension_checks' / f'{domain}_daily'
    rounds = [p for p in base.glob('*') if p.is_dir()]
    if not rounds:
        return ['未有逐維度體檢'], []
    paths = list(max(rounds, key=lambda p: p.stat().st_mtime).glob('[!_.]*.json'))
    rows = [r for r in map(read, paths) if isinstance(r, dict) and r.get('label') and r.get('status')]
    if not paths:
        return ['逐維度體檢未有結果'], []
    found = [r for r in rows if r.get('status') == 'candidate']
    failed = [str(r.get('label')) for r in rows if r.get('status') == 'failed' and not redone(control, r.get('job'))]
    total = max([r['total'] for r in rows if type(r.get('total')) is int], default=len(rows))
    lines = [f'逐維度體檢 {len(rows)}/{total}；有線索（未確認）：' + ('、'.join(str(r.get('label')) for r in found) or '暫時冇')]
    bad = [f"逐維度體檢要重做：{'、'.join(failed)}"] if failed else []
    if len(rows) < len(paths):
        bad.append(f'{len(paths) - len(rows)} 個維度結果讀唔到')
    return lines + bad, bad


def redone(control, ident):
    """失敗單寫明 superseded_by，而嗰張真係完成咗，先當已經重做；標題一樣唔算。"""
    item = read(control / 'colab_queue/failed' / f'{ident}.json')
    other = item.get('superseded_by') if isinstance(item, dict) else None
    done = read(control / 'colab_queue/done' / f'{other}.json') if other else None
    return isinstance(done, dict) and done.get('id') == other


def colab(control, now, domain=None):
    root = control / 'colab_queue'
    if not root.exists():
        return dict(jobs=[], done=[], failed=[], broken=0, estimated=False, failed_estimated=False)
    # 隊列所有狀態搬遷同入隊都用呢把鎖，掃描期間保持一致。
    import colab_queue
    queue = colab_queue.Queue.__new__(colab_queue.Queue)
    queue.root = root
    with queue.add_lock():
        return _colab_snapshot(control, now, domain)


def _colab_snapshot(control, now, domain=None):
    """→ 跑緊排緊、近 168 小時完成同失敗嘅單。取消咗或者已重做嘅唔當失敗；讀唔到嘅要數出嚟。"""
    since, out = now.timestamp() - WEEK * 86400, dict(jobs=[], done=[], failed=[], broken=0, estimated=False, failed_estimated=False)
    seen = set()
    for state in ('done', 'failed', 'running', 'pending'):
        for path in sorted((control / 'colab_queue' / state).glob('*.json')):
            try:
                stamp = path.stat().st_mtime
            except FileNotFoundError:            # 隊列啱啱搬走咗
                continue
            item = read(path)
            import colab_queue
            if (not isinstance(item, dict) or not isinstance(item.get('id'), str) or not item['id']
                    or (state == 'pending' and colab_queue.job_problem(path, item))):
                out['broken'] += path.exists()
                continue
            if state in ('done', 'failed'):
                finished = item.get('finished_at')
                estimated = not (type(finished) in (int, float) and math.isfinite(finished))
                stamp = stamp if estimated else finished
                if not since <= stamp <= now.timestamp():
                    continue
            if item['id'] in seen:
                continue
            seen.add(item['id'])
            if domain not in (None, job_domain(item)):
                continue
            if state in ('done', 'failed'):
                out['estimated'] |= estimated
                if state == 'failed' and not (item.get('cancelled') or redone(control, path.stem)):
                    out['failed_estimated'] |= estimated
            title = str(item.get('title') or item.get('id'))
            if state in ('running', 'pending'):
                out['jobs'].append(f"{'跑緊' if state == 'running' else '排緊'}：{title}")
            elif state == 'done' or not (item.get('cancelled') or redone(control, path.stem)):
                out[state].append(title)
    return out


def colab_todo(c):
    return ([f"重做 {len(c['failed'])} 張失敗嘅 Colab 單"] if c['failed'] else []) + ([f"{c['broken']} 張 Colab 單讀唔到"] if c['broken'] else [])


def shared(name):
    path = str(Path(__file__).resolve().parents[1] / 'skills/shared_wong_choi')
    if path not in sys.path:
        sys.path.append(path)
    return importlib.import_module(name)


def forward(control, domain, now):
    """→ (顯示, 要跟進)；新唔新鮮、格式啱唔啱全部跟總板嗰套。"""
    d = shared('forward_board').board(root=control / 'forward_tests', now=now.astimezone(timezone.utc))[domain]
    if d['missing']:
        return ['前向測試板讀唔到'], ['前向測試板讀唔到']
    by = lambda *s: [t for t in d['tests'] if t['status'] in s]                                  # noqa: E731
    lines = [f"新賽事驗證：{len(by('collecting'))} 個儲緊、{len(by('decided'))} 個已有判決、{len(by('stop'))} 個已停止"]
    for t in by('stop'):                                # 有預先登記判決兼夠數先叫唔過；其他可能係提早停或者冇樣本
        failed = t.get('verdict') and None not in (t['count'], t['minimum']) and t['count'] >= t['minimum']
        lines.append(f"{'夠數唔過' if failed else '已停止'}：{t['label']}" + (f"（{t['note']}）" if t['note'] and not failed else ''))
    lines += [f"上咗線監察緊：{t['label']}（{'未計到' if t['count'] is None else t['count']}/{t['minimum']}）" for t in by('collecting', 'ready') if t.get('key') in LIVE_KEYS or LIVE.search(t['label'])]
    bad = [f"前向測試板 {d['age_hours']:.0f} 小時冇更新"] if d['stale'] else []
    bad += [f"前向測試停咗或者出錯：{'、'.join(t['label'] for t in by('stalled', 'error'))}"] if by('stalled', 'error') else []
    wait = [f"{t['label']}（{t['count']}/{t['minimum']}）" for t in by('ready')]
    return lines + bad, bad + ([f"夠數要判：{'、'.join(wait)}"] if wait else [])


def domain_card(control, domain, now):
    day = now.date()
    issues, info = health(control, domain, day)
    gap, gap_lines, gap_todo = market(control, domain, day)
    c = colab(control, now, domain)
    (clue_lines, clue_todo), (checks, check_todo) = clues(control, domain), forward(control, domain, now)
    todo = (['查清資料同排程問題'] if issues else []) + gap_todo + clue_todo + colab_todo(c) + check_todo
    if not c['jobs']:
        todo.append('Colab 冇單排緊，要補新題目')
    return dict(ok=not todo, gap=gap, sections=[
        ['資料健康', (issues or ['冇發現問題']) + info],
        ['同市場差距', gap_lines],
        ['線索', clue_lines],
        ['Colab', [f"近 7 日完成 {len(c['done'])} 張、失敗 {len(c['failed'])} 張" + ('（舊紀錄時間估算）' if c['estimated'] else ''),
                   *c['jobs'][:5], *([f"另外仲有 {len(c['jobs']) - 5} 張"] if len(c['jobs']) > 5 else [])]],
        ['改善有冇效', checks]], todo=todo)


def backup(now):
    """→ (顯示, 有冇問題)；新唔新鮮同還原演練跟 offsite_backup 自己嘅標準。"""
    import offsite_backup
    try:
        s = offsite_backup.status(now.astimezone(timezone.utc))
    except Exception as exc:  # noqa: BLE001 - 狀態檔壞咗照出卡，寫明讀唔到，唔好拖住其他旺財補卡
        return [f'備份狀態讀唔到（{type(exc).__name__}）'], True
    if not s['configured'] or not s['last_success']:
        return ['目前目的地未有成功備份紀錄'], True
    drill, overdue = {True: '通過', False: '失敗'}.get(s['last_drill_ok'], '未做過'), s.get('drill_overdue')
    if s['last_drill_ok'] is not None:        # 有演練紀錄先問逾期；None／欄位冇 = 核對唔到，當有問題
        drill += {True: '（逾期，未按時演練）', False: ''}.get(overdue, '（有冇逾期未能核對）')
    lines = [f"最近一次成功：{s['age_hours']:.0f} 小時前{'' if s['fresh'] else '（過期）'}",
             '還原演練：' + drill]
    return lines, not s['fresh'] or s['last_drill_ok'] is not True or overdue is not False


def system_card(control, now):
    d, boards = read(control / 'data_health/latest.json'), read(control / 'self_repair/boards.json')
    ok = isinstance(d, dict) and isinstance(d.get('stale_jobs'), list)
    jobs = [f"{j.get('label')}：{j.get('message')}" for j in listed(d['stale_jobs'])] if ok else ['排程健康讀唔到']
    if ok and d.get('date') != now.date().isoformat():
        jobs.insert(0, f"排程健康係 {d.get('date')} 嘅，今日未更新")
    box = boards.get('boards') if isinstance(boards, dict) else None
    rows = list(box.values()) if isinstance(box, dict) else []
    good = isinstance(box, dict) and set(shared('board_intake').BOARDS) <= set(box) and all(
        isinstance(b, dict) and all(type(b.get(k)) is int for k in ('open', 'needs_kelvin', 'failed', 'errors')) for b in rows)
    try:
        age = (now - datetime.fromisoformat(str(boards['checked_at']))).total_seconds() / 3600 if good else 0
    except (KeyError, TypeError, ValueError):
        good = False
    board = [f"{b.get('label')}：未解決 {b['open']}、等 Kelvin {b['needs_kelvin']}、修唔到 {b['failed']}" for b in rows] if good else ['問題板讀唔到']
    if good and age > BOARD_HOURS:
        board.insert(0, f'問題板 {age:.0f} 小時冇更新')
    if good and any(b['errors'] for b in rows):
        board.insert(0, '問題板有部分檢查出錯')
    late = good and (age > BOARD_HOURS or any(b['errors'] for b in rows))
    stuck = good and any(b['open'] or b['needs_kelvin'] or b['failed'] for b in rows)
    copies, stale = backup(now)
    c = colab(control, now)
    todo = (['查清有問題嘅排程'] if jobs else []) + ([] if good else ['問題板讀唔到']) + (['問題板未更新或者檢查出錯'] if late else []) + (['清返問題板未解決嘅項目'] if stuck else [])
    todo += (['異地備份要處理'] if stale else []) + colab_todo(c)
    return dict(ok=not todo, sections=[
        ['排程', jobs or ['冇發現問題']], ['問題板', board], ['異地備份', copies],
        ['Colab', [f"近 7 日完成 {len(c['done'])} 張、失敗 {len(c['failed'])} 張、未跑完 {len(c['jobs'])} 張" + ('（舊紀錄時間估算）' if c['estimated'] else '')]]], todo=todo)


def catchup_card(control, now, scheduled=None):
    """星期六：本週漏咗嗰幾日，用今日資料補睇一次；失敗單只列出嚟，重做要人決定。"""
    week_day = scheduled or now.date()
    monday = week_day - timedelta(days=week_day.weekday())
    missed, locked = [], []
    for i in range(5):
        try:
            if not valid(folder(control) / f'{monday + timedelta(days=i)}.json'):
                missed.append(ROTA[i])
        except OSError:                                     # 有張卡但讀唔到：唔當冇出過，照列出嚟跟進
            locked.append(f'{NAMES[ROTA[i]]}成績單讀唔到')
    late = []
    for w in missed:
        try:
            late.append((NAMES[w], system_card(control, now) if w == 'system' else domain_card(control, w, now)))
        except Exception as exc:                            # 一個旺財壞唔好拖冧成張補睇卡；寫入跟進
            locked.append(f'{NAMES[w]}補睇出唔到（{type(exc).__name__}）')
    c = colab(control, now)
    return dict(ok=not c['failed'] and not c['broken'] and not locked and all(card['ok'] for _, card in late), sections=[
        *[[f'補返{name}', card['todo'] or ['冇嘢要跟進']] for name, card in late],
        *[[f'{name}：{title}', rows] for name, card in late for title, rows in card['sections'] if title in ('同市場差距', '線索', '改善有冇效')],
        ['未跑完', c['jobs'][:10] + ([f"另外仲有 {len(c['jobs']) - 10} 張"] if len(c['jobs']) > 10 else []) or ['冇']],
        ['近 7 日失敗', (['舊紀錄時間估算'] if c['failed_estimated'] else []) + (c['failed'][:10] or ['冇'])]],
        todo=locked + colab_todo(c) + [f'{name}：{x}' for name, card in late for x in card['todo']])


CARD_SENDER = 'rota_card'                # 例行成績單會寫「失敗 0 張」，notice_intake 見到呢個寄件人唔當事故；出卡失敗用另一個寄件人，照入維修隊
# 確定冇送到：對方拒收，或者 URLError（發送途中先斷嘅除外：斷線、對方關閉、逾時可能已經送到）
UNSENT = re.compile(r'^URLError: .*handshake operation timed out|^HTTPError: HTTP Error 4\d\d|^URLError: (?!.*(?:Errno (?:32|35|54|60)\]|timed out|EOF|reset|closed))')
ALERT_SENDER = 'weekly_scorecard'
NOTIFY = ('pending', 'sending', 'sent', 'unknown')


def folder(control):
    return Path(control) / 'learning/weekly_scorecards'


def shallow(x, left=20):
    """成績單只有幾層；疊得深嘅係壞檔。自己數，唔靠各版本 Python 寫檔嗰陣喺唔同深度先爆。"""
    if not isinstance(x, (dict, list)):
        return True
    return left > 0 and all(shallow(v, left - 1) for v in (x.values() if isinstance(x, dict) else x))


def valid(path):
    """成績單齊全先返回；唔存在或者內容壞咗返 None。讀檔出錯（例如冇權限）照拋，唔好當冇而重出一張。"""
    try:
        card = json.loads(path.read_text(encoding='utf-8'))
        if not shallow(card):
            return None
        json.dumps(card, ensure_ascii=False).encode('utf-8')    # 之後要寫得返出去；壞字元都當壞卡
    except (FileNotFoundError, ValueError, RecursionError):
        return None
    ok = isinstance(card, dict) and card.get('day') == path.stem and isinstance(card.get('name'), str) and card.get('notify') in NOTIFY
    ok = ok and isinstance(card.get('todo'), list) and isinstance(card.get('sections'), list)
    return card if ok and all(isinstance(s, list) and len(s) == 2 and isinstance(s[1], list) for s in card['sections']) else None


def message(card, today):
    lines_of = lambda rows: '\n'.join(f'・{str(x)[:120]}' for x in rows[:6]) + (f'\n・另外仲有 {len(rows) - 6} 項' if len(rows) > 6 else '')      # noqa: E731
    late = '' if card['day'] == today else f"（{card['day']} 嗰張，遲咗送到）"
    body = '\n\n'.join(f'{title}\n{lines_of(rows)}' for title, rows in card['sections'])
    rebuilt = f"\n補建於 {card['generated_at']}；資料截至補建時間" if card.get('rebuilt') else ''
    head, tail = f"📋 每週輪值：{card['name']}{late}{rebuilt}\n\n要跟進\n{lines_of(card['todo']) or '・冇'}\n\n", '\n\n評分冇改。'
    room = 3500 - len(head) - len(tail)                     # Telegram 一條上限 4096 字
    return head + (body if len(body) <= room else body[:room - 20] + '\n…其餘睇 dashboard') + tail


def deliver(path, card, send, today):
    """先記「發送中」先發：中途斷咗就當結果不明，唔重發（可能已經送到），dashboard 照睇到張卡。"""
    if card.get('notify') == 'sending':
        atomic(path, {**card, 'notify': 'unknown'})
        return '結果不明'
    if card.get('notify') != 'pending':
        return None
    text = message(card, today)          # 砌好先記「發送中」，砌唔到就唔會誤當發過
    atomic(path, {**card, 'notify': 'sending'})
    state = send(text)
    atomic(path, {**card, 'notify': state})
    return dict(sent='已發', pending='未發到，下次再試').get(state, '結果不明')


def post(text, sender=CARD_SENDER):
    """發一次 → sent／pending（確定冇送到，下一轉再發）／unknown（可能送到咗，唔重發）。"""
    import colab_queue  # noqa: F401 - 佢會加好共用工具嘅路徑
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/shared_racing/scripts'))
    import racing_telegram as telegram
    keep = telegram.NOTICE_SENDER, telegram.SEND_ATTEMPTS
    telegram.NOTICE_SENDER, telegram.SEND_ATTEMPTS = sender, 1      # 只試一次，錯誤先講得準有冇送到；重試交畀下一轉
    try:
        r = telegram.send_message(text, audience='primary')
    finally:
        telegram.NOTICE_SENDER, telegram.SEND_ATTEMPTS = keep
    if r.get('status') == 'sent' and r.get('ok'):
        return 'sent'
    if r.get('status') in ('not_configured', 'disabled', 'config_error', 'rejected'):
        return 'pending'
    return 'unknown'


def post_alert(text):
    return post(text, sender=ALERT_SENDER)


def step(control, send, alert, now=None):
    """send 發成績單、alert 發出卡失敗警報；兩樣都返 sent／pending／unknown。"""
    control, now = Path(control), now or datetime.now(ZoneInfo('Australia/Sydney'))
    home = folder(control)
    try:
        home.mkdir(parents=True, exist_ok=True)
        lock = (home / '.lock').open('a')
    except OSError as exc:
        alert(f'⚠️ 每週輪值成績單出唔到\n{type(exc).__name__}: {str(exc)[:200]}')
        raise
    with lock as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return '另一個行緊'
        today, unfinished = now.date().isoformat(), home / '_unfinished.json'
        try:
            warning = home / '_warned.json'
            pending_warning = read(warning)
            if isinstance(pending_warning, dict) and pending_warning.get('notify') == 'pending':
                send_warning(warning, pending_warning, alert)
            stopped = unfinished_rounds(unfinished, today)
            atomic(unfinished, dict(day=today, rounds=stopped + 1))      # 做完先刪；超時俾系統殺咗就會留低
            if stopped >= 2:                                             # 一次可能只係熄機
                warn(home / '_warned.json', alert, today, f'連續 {stopped} 轉未做完就停咗（每轉上限 {TIME_LIMIT} 秒）')
            return _step(control, home, send, now)
        except Exception as exc:  # noqa: BLE001 - 喺鎖入面報錯，一日最多一次
            warn(home / '_warned.json', alert, today, f'{type(exc).__name__}: {str(exc)[:200]}')
            raise
        finally:
            unfinished.unlink(missing_ok=True)


def unfinished_rounds(path, day):
    last = read(path)
    return last['rounds'] if isinstance(last, dict) and last.get('day') == day and type(last.get('rounds')) is int else 0


def send_warning(path, record, alert):
    atomic(path, {**record, 'notify': 'unknown'})
    state = alert('⚠️ 每週輪值成績單出唔到\n' + record['error'])
    atomic(path, {**record, 'notify': state})


def warn(path, alert, day, text):
    last = read(path)
    if isinstance(last, dict) and (last.get('day') == day or last.get('notify') == 'pending'):
        return
    record = dict(day=day, error=text, notify='pending')
    try:
        atomic(path, record)
    except OSError:
        alert('⚠️ 每週輪值成績單出唔到\n' + text)
        raise
    send_warning(path, record, alert)


def _step(control, home, send, now):
    today = now.date().isoformat()
    today_path = home / f'{today}.json'
    today_marker = home / f'{today}.missing'
    if now.hour >= START_HOUR and focus(now.date()) and not today_marker.exists():
        try:
            if not valid(today_path):
                atomic(today_marker, {'day': today})
        except OSError:
            pass  # 下面照舊先補發其他卡，再報今日卡讀唔到
    markers = sorted(home.glob('????-??-??.missing'))
    candidates = [p for p in markers if p.stem < today]
    if now.hour >= START_HOUR and focus(now.date()):
        candidates.append(None)
    notes, failure = [], None
    for candidate in candidates:
        day = candidate.stem if candidate else today
        who = focus(date.fromisoformat(day)) if candidate or now.hour >= START_HOUR else None
        marker = home / f'{day}.missing'
        path = home / f'{day}.json'
        spoiled = path.with_suffix('.json.broken')
        if who:
            try:
                if valid(path):
                    marker.unlink(missing_ok=True)
                    who = None
            except OSError as exc:                              # 今日張卡讀唔到：唔重出，照補發其他，最後先報錯
                who, failure = None, exc
        if who:
            broken = path.exists() or spoiled.exists()          # 壞咗嘅可能之前已經發過（包括上次重出到一半斷咗）：重出一張，但唔再發
            try:
                atomic(marker, {'day': day})
                made = system_card(control, now) if who == 'system' else catchup_card(control, now, date.fromisoformat(day)) if who == 'catchup' else domain_card(control, who, now)
                if path.exists():
                    os.replace(path, spoiled)
                atomic(path, dict(day=day, focus=who, name=NAMES[who], generated_at=now.isoformat(timespec='seconds'),
                                  notify='unknown' if broken else 'pending', rebuilt=day != today, **made))
                marker.unlink(missing_ok=True)
                notes.append(f'寫好 {NAMES[who]}')
            except Exception as exc:  # noqa: BLE001 - 今日出唔到，都要補發之前嗰啲先報錯
                failure = failure or exc
    oldest, tried = (now.date() - timedelta(days=WEEK)).isoformat(), []

    def once(text):
        tried.append(1)                                     # 真係交咗去發先用名額；寫唔到「發送中」嗰張唔算
        return send(text)
    # 舊卡先補發；一轉最多發一張，其餘半個鐘後下一轉再發，保留原本日期
    for old in sorted(home.glob('????-??-??.json')):
        try:
            card = valid(old)
            if not card or card['notify'] not in ('pending', 'sending'):
                continue
            if old.stem < oldest:
                atomic(old, {**card, 'notify': 'unknown'})  # 過期唔再發，dashboard 會寫明未確認送到
            elif card['notify'] == 'sending' or not tried:
                notes.append(f'{old.stem} {deliver(old, card, once, today)}')
        except (OSError, ValueError, RecursionError) as exc:                            # 一張讀寫唔到唔可以拖住其他；過咗期嗰啲唔使日日嗌
            failure = failure or (exc if old.stem >= oldest else None)
    if failure:
        raise failure
    return '；'.join(notes) or ('未到時間' if now.hour < START_HOUR else '今日已出' if focus(now.date()) else '星期日休息')


def atomic(path, obj):
    import colab_queue                  # 遲載入：隊列自己會 import 呢個檔攞輪值次序
    colab_queue.atomic(path, obj)


def main(args=()):
    if args:                            # 冇任何參數；唔好當冇事照跑照發訊息
        print('用法：weekly_scorecard.py（冇參數；一行就會真跑，可能發 Telegram）。唔識：', ' '.join(args))
        return 0 if args[0] in ('-h', '--help') else 2
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(TIME_LIMIT)            # 用系統預設動作（即刻結束），通知卡住都阻唔到隊列
    import colab_queue
    control = Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData/WongChoiControl')
    try:
        print('每週輪值', step(control, post, post_alert))
        return 0
    except Exception as exc:  # noqa: BLE001 - 唔可以阻住隊列開工
        print('每週輪值出錯：', f'{type(exc).__name__}: {str(exc)[:200]}')
        return 1


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main(sys.argv[1:]))
