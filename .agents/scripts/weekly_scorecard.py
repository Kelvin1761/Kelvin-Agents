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
import signal
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROTA = ('hkjc', 'au', 'nba', 'tennis', 'system', 'catchup', None)          # 星期一開始；星期日休息
NAMES = dict(hkjc='香港馬', au='澳洲馬', nba='NBA', tennis='網球', system='成個系統', catchup='補跑')
DOMAINS = ('hkjc', 'au', 'nba', 'tennis')
START_HOUR = 10                       # 資料健康 07:45、問題板同週一總結 09:30 之後
WEEK, TRAIL = 7, 28
TIME_LIMIT = 120                      # 秒；超過就由系統殺咗自己，唔可以阻住 Colab 隊列開工
BAD = ('error', 'warn', 'dead', 'failed')      # 同 data_health_daily 總結一樣；dormant（休季）唔算問題
TITLE_WORDS = dict(hkjc=('HKJC', '香港'), au=('澳洲',), nba=('NBA',), tennis=('網球',))
LIVE = '撤回監察'                      # 各 tracker 上咗線嘅監察一律用呢個字；「撤回對照」係紙上對照，唔算
# 覆盤 summary 入面：模型、市場、計分數量
LOSS = dict(hkjc=('model_logloss_top3', 'market_logloss_top3', 'races', '場'), au=('model_logloss_top3', 'market_logloss_top3', 'races', '場'),
            nba=('model_logloss_devig', 'market_logloss_devig', 'devig_legs', '條腿'), tennis=('model_logloss', 'market_logloss', 'market_props', '注'))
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
    except (OSError, ValueError):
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
    bad += [f"{s.get('source')}：{known.get(s.get('status'), '狀態不明')}" for s in sources if s.get('status') not in ('ok', 'dormant')]
    for key, label in (('field_alerts', '欄位檢查'), ('coverage_gaps', '覆蓋檢查')):
        box = d.get(key)
        if not isinstance(box, dict) or isinstance(box.get('error'), str):
            bad.append(f'{label}做唔到')
        elif isinstance(box.get(domain), dict) and box[domain].get('error'):
            bad.append(f'{label}做唔到')
        elif key == 'field_alerts':
            bad += [f"欄位 {a.get('field')}：{a.get('detail')}" for a in listed(box.get(domain))]
    bad += [f"{r.get('source')}：有警告" for r in listed(d.get('runtime_checks')) if r.get('domain') == domain and r.get('status') in BAD]
    bad += [f"排程 {j.get('label')}：{j.get('message')}" for j in listed(d.get('stale_jobs')) if str(j.get('label', '')).startswith(domain)]
    return bad, [f"{s.get('source')}：休季" for s in sources if s.get('status') == 'dormant']


def losses(control, domain, first, last):
    """[first, last] 覆盤日按數量加權嘅（模型 − 市場）損失差；正數＝輸俾市場。缺資料分開數，唔當冇賽事。"""
    model, market, count, _ = LOSS[domain]
    total = weight = 0
    out = dict(days=0, idle=0, absent=0, unreadable=0, unchecked=0, missing_races=0, unscored=0)
    for i in range((last - first).days + 1):
        name = (first + timedelta(days=i)).isoformat()
        path = next((p for p in (control / 'reviews' / domain / f'{name}.json',
                                 control / 'reviews/_archive' / domain / name[:7] / f'{name}.json') if p.exists()), None)
        if path is None:
            out['absent'] += 1
            continue
        doc = read(path)
        s, check = (doc.get('summary'), doc.get('reconciliation')) if isinstance(doc, dict) else (None, None)
        if not isinstance(s, dict) or not number(s.get(count)):
            out['unreadable'] += 1
            continue
        if not isinstance(check, dict) or check.get('ok') is not True:
            out['unchecked'] += 1
            lost = check.get('missing_races') if isinstance(check, dict) else None
            out['missing_races'] += lost if type(lost) is int else 0
        elif s[count] <= 0:
            out['idle'] += 1
        if s[count] > 0:
            if number(s.get(model)) and number(s.get(market)):
                total += (s[model] - s[market]) * s[count]
                weight += s[count]
                out['days'] += 1
            else:
                out['unscored'] += 1
    return dict(gap=total / weight if weight else None, n=weight, **out)


def market(control, domain, day):
    last = day - timedelta(days=1)
    now = losses(control, domain, day - timedelta(days=WEEK), last)
    before = losses(control, domain, day - timedelta(days=WEEK + TRAIL), day - timedelta(days=WEEK + 1))
    unit, enough = LOSS[domain][3], MIN_N[domain]
    line = lambda label, r: (f"{label}：樣本太少（{r['n']} {unit}）" if r['n'] < enough else      # noqa: E731
                             f"{label}：{'輸' if r['gap'] > 0 else '贏'}市場 {abs(r['gap']):.4f}（{r['days']} 日、{r['n']} {unit}）")
    lines, bad = [], []
    for label, r in (('近 7 日', now), ('之前 28 日', before)):
        lines.append(line(label, r))
        holes = [f"{r[k]} 日{text}" for k, text in (('unreadable', '讀唔到'), ('unchecked', '核對唔齊'), ('unscored', '冇計到準確度')) if r[k]]
        if holes:
            lines.append(f"{label}覆盤唔完整：{'、'.join(holes)}" + (f"（欠 {r['missing_races']} 場）" if r['missing_races'] else ''))
        if r['absent']:
            lines.append(f"{label}有 {r['absent']} 日冇覆盤檔（可能冇賽事）")
        if holes and r is now:
            bad.append('補返近 7 日唔完整嘅覆盤')
    if now['absent'] == WEEK:
        bad.append('近 7 日完全冇覆盤檔，要查')
    return dict(now=now, before=before), lines, bad


def clues(control, domain):
    """→ (顯示, 要跟進)。"""
    base = control / 'learning/dimension_checks' / f'{domain}_daily'
    rounds = [p for p in base.glob('*') if p.is_dir()]
    if not rounds:
        return ['未有逐維度體檢'], []
    paths = list(max(rounds, key=lambda p: p.stat().st_mtime).glob('[!_.]*.json'))
    rows = [r for r in map(read, paths) if isinstance(r, dict)]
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
    return bool(other) and isinstance(read(control / 'colab_queue/done' / f'{other}.json'), dict)


def colab(control, now, domain=None):
    """→ 跑緊排緊、近 168 小時完成同失敗嘅單。取消咗或者已重做嘅唔當失敗；讀唔到嘅要數出嚟。"""
    since, out = now.timestamp() - WEEK * 86400, dict(jobs=[], done=[], failed=[], broken=0)
    for state in ('running', 'pending', 'done', 'failed'):
        for path in sorted((control / 'colab_queue' / state).glob('*.json')):
            try:
                old = path.stat().st_mtime < since
            except FileNotFoundError:            # 隊列啱啱搬走咗
                continue
            if old and state in ('done', 'failed'):
                continue
            item = read(path)
            if not isinstance(item, dict):
                out['broken'] += path.exists()
                continue
            if domain not in (None, job_domain(item)):
                continue
            title = str(item.get('title') or item.get('id'))
            if state in ('running', 'pending'):
                out['jobs'].append(f"{'跑緊' if state == 'running' else '排緊'}：{title}")
            elif state == 'done' or not (item.get('cancelled') or redone(control, path.stem)):
                out[state].append(title)
    return out


def colab_todo(c):
    return ([f"重做 {len(c['failed'])} 張失敗嘅 Colab 單"] if c['failed'] else []) + ([f"{c['broken']} 張 Colab 單讀唔到"] if c['broken'] else [])


def shared():
    path = str(Path(__file__).resolve().parents[1] / 'skills/shared_wong_choi')
    if path not in sys.path:
        sys.path.append(path)
    import forward_board
    return forward_board


def forward(control, domain, now):
    """→ (顯示, 要跟進)；新唔新鮮、格式啱唔啱全部跟總板嗰套。"""
    d = shared().board(root=control / 'forward_tests', now=now.astimezone(timezone.utc))[domain]
    if d['missing']:
        return ['前向測試板讀唔到'], ['前向測試板讀唔到']
    by = lambda *s: [t for t in d['tests'] if t['status'] in s]                                  # noqa: E731
    lines = [f"新賽事驗證：{len(by('collecting'))} 個儲緊、{len(by('decided', 'stop'))} 個已有結果"]
    lines += [f"上咗線監察緊：{t['label']}（{'未計到' if t['count'] is None else t['count']}/{t['minimum']}）" for t in by('collecting', 'ready') if LIVE in t['label']]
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
        ['Colab', [f"近 7 日完成 {len(c['done'])} 張、失敗 {len(c['failed'])} 張",
                   *c['jobs'][:5], *([f"另外仲有 {len(c['jobs']) - 5} 張"] if len(c['jobs']) > 5 else [])]],
        ['改善有冇效', checks]], todo=todo)


def backup(now):
    """→ (顯示, 有冇問題)；新唔新鮮同還原演練跟 offsite_backup 自己嘅標準。"""
    import offsite_backup
    s = offsite_backup.status(now.astimezone(timezone.utc))
    if not s['configured'] or not s['last_success']:
        return ['目前目的地未有成功備份紀錄'], True
    lines = [f"最近一次成功：{s['age_hours']:.0f} 小時前{'' if s['fresh'] else '（過期）'}",
             '還原演練：' + {True: '通過', False: '失敗'}.get(s['last_drill_ok'], '未做過')]
    return lines, not s['fresh'] or s['last_drill_ok'] is not True


def system_card(control, now):
    d, boards = read(control / 'data_health/latest.json'), read(control / 'self_repair/boards.json')
    ok = isinstance(d, dict) and isinstance(d.get('stale_jobs'), list)
    jobs = [f"{j.get('label')}：{j.get('message')}" for j in listed(d['stale_jobs'])] if ok else ['排程健康讀唔到']
    if ok and d.get('date') != now.date().isoformat():
        jobs.insert(0, f"排程健康係 {d.get('date')} 嘅，今日未更新")
    rows = list(boards['boards'].values()) if isinstance(boards, dict) and isinstance(boards.get('boards'), dict) else []
    good = bool(rows) and all(isinstance(b, dict) and all(type(b.get(k)) is int for k in ('open', 'needs_kelvin', 'failed')) for b in rows)
    board = [f"{b.get('label')}：未解決 {b['open']}、等 Kelvin {b['needs_kelvin']}、修唔到 {b['failed']}" for b in rows] if good else ['問題板讀唔到']
    stuck = good and any(b['open'] or b['needs_kelvin'] or b['failed'] for b in rows)
    copies, stale = backup(now)
    c = colab(control, now)
    todo = (['查清有問題嘅排程'] if jobs else []) + ([] if good else ['問題板讀唔到']) + (['清返問題板未解決嘅項目'] if stuck else [])
    todo += (['異地備份要處理'] if stale else []) + colab_todo(c)
    return dict(ok=not todo, sections=[
        ['排程', jobs or ['冇發現問題']], ['問題板', board], ['異地備份', copies],
        ['Colab', [f"近 7 日完成 {len(c['done'])} 張、失敗 {len(c['failed'])} 張、未跑完 {len(c['jobs'])} 張"]]], todo=todo)


def catchup_card(control, now):
    """星期六：本週漏咗嗰幾日，用今日資料補睇一次；失敗單只列出嚟，重做要人決定。"""
    monday = now.date() - timedelta(days=now.weekday())
    missed = [ROTA[i] for i in range(5) if not isinstance(read(folder(control) / f'{monday + timedelta(days=i)}.json'), dict)]
    late = [(NAMES[w], system_card(control, now) if w == 'system' else domain_card(control, w, now)) for w in missed]
    c = colab(control, now)
    return dict(ok=not c['failed'] and not c['broken'] and all(card['ok'] for _, card in late), sections=[
        *[[f'補返{name}', card['todo'] or ['冇嘢要跟進']] for name, card in late],
        ['未跑完', c['jobs'][:10] + ([f"另外仲有 {len(c['jobs']) - 10} 張"] if len(c['jobs']) > 10 else []) or ['冇']],
        ['近 7 日失敗', c['failed'][:10] or ['冇']]],
        todo=colab_todo(c) + [f'{name}：{x}' for name, card in late for x in card['todo']])


def folder(control):
    return Path(control) / 'learning/weekly_scorecards'


def message(card, today):
    lines_of = lambda rows: '\n'.join(f'・{str(x)[:120]}' for x in rows[:6]) + (f'\n・另外仲有 {len(rows) - 6} 項' if len(rows) > 6 else '')      # noqa: E731
    late = '' if card['day'] == today else f"（{card['day']} 嗰張，遲咗送到）"
    body = '\n\n'.join(f'{title}\n{lines_of(rows)}' for title, rows in card['sections'])
    head, tail = f"📋 每週輪值：{card['name']}{late}\n\n要跟進\n{lines_of(card['todo']) or '・冇'}\n\n", '\n\n評分冇改。'
    room = 3500 - len(head) - len(tail)                     # Telegram 一條上限 4096 字
    return head + (body if len(body) <= room else body[:room - 20] + '\n…其餘睇 dashboard') + tail


def deliver(path, card, send, today):
    """先記「發送中」先發：中途斷咗就當結果不明，唔重發（可能已經送到），dashboard 照睇到張卡。"""
    if card.get('notify') == 'sending':
        atomic(path, {**card, 'notify': 'unknown'})
        return '結果不明'
    if card.get('notify') != 'pending':
        return None
    atomic(path, {**card, 'notify': 'sending'})
    ok = send(message(card, today))
    atomic(path, {**card, 'notify': 'sent' if ok else 'pending'})
    return '已發' if ok else '未發到，下次再試'


def step(control, send, now=None):
    control, now = Path(control), now or datetime.now(ZoneInfo('Australia/Sydney'))
    if now.hour < START_HOUR:
        return '未到時間'
    home = folder(control)
    home.mkdir(parents=True, exist_ok=True)
    with (home / '.lock').open('a') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return '另一個行緊'
        try:
            return _step(control, home, send, now)
        except Exception as exc:  # noqa: BLE001 - 喺鎖入面報錯，一日最多一次
            warn(home / '_warned.json', send, now.date().isoformat(), f'{type(exc).__name__}: {str(exc)[:200]}')
            raise


def warn(path, send, day, text):
    if (read(path) or {}).get('day') == day:
        return
    atomic(path, dict(day=day, error=text))                 # 先記低：寧願漏一次，唔好每半個鐘嗌一次
    if not send('⚠️ 每週輪值成績單出唔到\n' + text):
        path.unlink()


def _step(control, home, send, now):
    day, who, notes = now.date().isoformat(), focus(now.date()), []
    path = home / f'{day}.json'
    if who and not isinstance(read(path), dict):
        made = system_card(control, now) if who == 'system' else catchup_card(control, now) if who == 'catchup' else domain_card(control, who, now)
        atomic(path, dict(day=day, focus=who, name=NAMES[who], generated_at=now.isoformat(timespec='seconds'), notify='pending', **made))
        notes.append(f'寫好 {NAMES[who]}')
    for old in sorted(home.glob('????-??-??.json')):        # 之前日子未送到嘅，保留原本日期補發
        card = read(old)
        if isinstance(card, dict) and old.stem >= (now.date() - timedelta(days=WEEK)).isoformat():
            result = deliver(old, card, send, day)
            notes += [f'{old.stem} {result}'] if result else []
    return '；'.join(notes) or ('今日已出' if who else '星期日休息')


def atomic(path, obj):
    import colab_queue                  # 遲載入：隊列自己會 import 呢個檔攞輪值次序
    colab_queue.atomic(path, obj)


def main():
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(TIME_LIMIT)            # 用系統預設動作（即刻結束），通知卡住都阻唔到隊列
    import colab_queue
    control = Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData/WongChoiControl')
    try:
        print('每週輪值', step(control, colab_queue.notify))
        return 0
    except Exception as exc:  # noqa: BLE001 - 唔可以阻住隊列開工
        print('每週輪值出錯：', f'{type(exc).__name__}: {str(exc)[:200]}')
        return 1


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
