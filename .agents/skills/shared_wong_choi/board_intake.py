"""將每日資料健康、問題板、改善空間、前向測試嘅問題自動交畀維修隊（K121）。

每日覆盤捉到嘅資料錯漏由 problem_board_triage 匯入問題板，所以經問題板跟。長期低填充欄位、舊 REJECT 同假設
由自學系統負責，呢度只計數。前向測試由 tracker 判決，呢度接證據異常同待人手核對項目。
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')
SYDNEY = ZoneInfo('Australia/Sydney')
DATA_TYPES = {'extraction_error', 'data_gap'}     # 新候選要全部係呢兩類先入維修隊
REPEAT_DAYS, REPEAT_MIN = 3, 3                    # 新候選近三日合共 ≥3 次先入維修隊


def _key(board, *parts):
    # Identifiers may themselves contain dates. Hash the complete identity so
    # dates do not leak into the public key without collapsing different tests.
    raw = '\0'.join(map(str, parts)).encode('utf-8')
    return board + '.' + hashlib.sha256(raw).hexdigest()


def _candidate_identity(row):
    from .problem_board_triage import normalize
    return row.get('normalized') or normalize(row.get('example') or '')


def _health_identity(alarm):
    if alarm.startswith('src:'):
        _, domain, source = alarm.split(':', 2)
        return domain, re.split(r'[\s（(]', source)[0]
    return (alarm.split(':', 2)[1] if alarm.startswith(('runtime:', 'field:')) else 'system'), alarm


def health_key(alarm):
    return _key('data_health', *_health_identity(alarm))


def health_results(control):
    """維修隊已經有處理結果嘅日期；排緊隊／未開工唔算。"""
    results = {}
    for incident, item in _incidents(Path(control) / 'self_repair'):
        if item['board'] == 'data_health' and incident.get('status') in (
                'ready', 'saving', 'saved', 'verified', 'no_fix', 'needs_kelvin', 'needs_opus', 'regressed', 'unconfirmed'):
            results[item['key']] = max(results.get(item['key'], ''), incident['incident_id'][:10])
    return results


def collect(control, now, extra_days=()):
    """Return items, per-board errors, source dates and watch-only counts; no writes."""
    root = Path(control)
    today = now.astimezone(SYDNEY).date()
    result = {'items': [], 'errors': {b: [] for b in ('data_health', 'problem_board', 'gaps', 'forward')},
              'source_dates': {}, 'watch_only': {'gaps': 0, 'problem_board': 0}}

    def read(path, board):
        try:
            with path.open(encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError('expected object')
            return data
        except (OSError, ValueError, UnicodeError) as exc:
            result['errors'][board].append(f'{path.relative_to(root)}: {type(exc).__name__}: {exc}')
            return None

    def add(board, domain, identity, title, evidence, first_seen, route='repair', **extra):
        # 同一個修正之後嘅復發只開一單；唔好畀上一次修正嘅 14 日冷卻期擋住。
        episode = extra.get('fixed_on')
        key = _key(board, domain, identity, episode) if episode else _key(board, domain, identity)
        result['items'].append({'key': key, 'board': board, 'domain': domain,
                                'title': title, 'identity': identity, 'evidence': evidence, 'route': route, 'first_seen': first_seen, **extra})

    health_path = root / 'data_health' / 'latest.json'
    health = read(health_path, 'data_health')
    state = read(root / 'data_health' / 'alert_state.json', 'data_health')
    if health is not None and state is not None:
        result['source_dates']['data_health'] = health.get('date')
        if state.get('date') and state['date'] != health.get('date'):
            result['errors']['data_health'].append('latest.json and alert_state dates disagree')
        opened = state.get('open')
        rows = health.get('sources')
        broken = {}                                     # 同一供應商幾項一齊壞 = 一件事，唔好開幾張單
        watched = {}                                    # 未到維修門檻（warn／開咗未夠兩日）：只喺板上跟，唔開單
        if not isinstance(opened, dict) or not isinstance(rows, list):
            result['errors']['data_health'].append('invalid sources or alert_state.open')
        elif not result['errors']['data_health']:
            for row in rows:
                if not isinstance(row, dict) or row.get('status') not in ('dead', 'error', 'warn'):
                    continue
                domain, source = row.get('domain'), row.get('source')
                if not isinstance(domain, str) or not isinstance(source, str):
                    result['errors']['data_health'].append('invalid source row')
                    continue
                first = opened.get(f'src:{domain}:{source}')
                if first is None:
                    continue
                try:
                    age = (today - date.fromisoformat(first)).days
                except (TypeError, ValueError):
                    result['errors']['data_health'].append(f'invalid first_seen: {domain}/{source}')
                    continue
                if age >= 0:
                    # 維修門檻照舊：dead／error 而且開咗 ≥2 日先入維修隊（Kelvin 2026-12-29：唔准放寬）
                    target = broken if row['status'] in ('dead', 'error') and age >= 2 else watched
                    target.setdefault(_health_identity(f'src:{domain}:{source}'), []).append(
                        (first, source, f'{source} {row["status"]} {row.get("error") or ""}'.strip()))
            # Telegram 唔再逐件發：其餘警報（欄位、排程、runtime 等）收落板上觀察，唔入維修隊；
            # 實驗記錄未入 main 要人手 merge，交 Opus 收件匣。
            for alarm, detail in (state.get('details') or {}).items():
                if alarm.startswith('src:') or alarm not in opened:
                    continue
                domain, identity = _health_identity(alarm)
                route = 'opus' if alarm == 'experiments:missing' else 'watch'
                add('data_health', domain, identity, str(detail), f'data_health/latest.json: {alarm}', opened[alarm],
                    route, alarm=alarm, path=str(health_path))
        for (domain, provider), group in broken.items():
            add('data_health', domain, provider, '、'.join(source for _, source, _ in group),
                'data_health/latest.json: ' + '；'.join(text for _, _, text in group), min(first for first, _, _ in group))
        for (domain, provider), group in watched.items():
            if (domain, provider) not in broken:            # 同一供應商已開單就唔重複
                add('data_health', domain, provider, '、'.join(source for _, source, _ in group),
                    'data_health/latest.json: ' + '；'.join(text for _, _, text in group),
                    min(first for first, _, _ in group), 'watch')

    if health is None and isinstance(state, dict) and 'check:daily_run' in (state.get('open') or {}):
        alarm = 'check:daily_run'
        add('data_health', 'system', alarm, state['details'][alarm], 'data_health/alert_state.json',
            state['open'][alarm], alarm=alarm)

    reg = read(root / 'bugs' / 'registry.json', 'problem_board')
    if reg is not None:
        bugs = reg.get('bugs')
        if not isinstance(bugs, list):
            result['errors']['problem_board'].append('invalid registry bugs')
        else:
            for bug in bugs:
                if not isinstance(bug, dict) or bug.get('status') not in ('open', 'hypothesis', 'fixed'):
                    continue
                counts = bug.get('daily_counts')
                if not isinstance(counts, dict):
                    result['errors']['problem_board'].append(f'invalid daily_counts: {bug.get("id")}')
                    continue
                try:
                    recent = [d for d, n in counts.items() if today - timedelta(days=6) <= date.fromisoformat(d) <= today and int(n) > 0]
                except (TypeError, ValueError):
                    result['errors']['problem_board'].append(f'invalid daily_counts: {bug.get("id")}')
                    continue
                if bug['status'] == 'hypothesis':       # 研究假設（包括「資料缺失但係設計」）由自學系統跟
                    result['watch_only']['problem_board'] += bool(recent)
                    continue
                fixed_on = str(bug.get('fixed_on') or '')
                if bug['status'] == 'fixed':            # 標咗已修之後先再出現 = 復發，一日都要跟
                    recent = [d for d in recent if fixed_on and d > fixed_on]
                elif len(recent) < 2:
                    continue
                if recent and bug.get('id') and bug.get('domain') and bug.get('title'):
                    add('problem_board', bug['domain'], bug['id'], bug['title'],
                        f'bugs/registry.json: {bug["id"]} {bug["status"]}; ' + ', '.join(sorted(recent)),
                        bug.get('first_seen') or min(recent), bug_status=bug['status'],
                        fixed_on=fixed_on if bug['status'] == 'fixed' else None)
    # Candidate identity uses the same normalization as the daily registry.
    from .problem_board_triage import LOOKBACK_DAYS, normalize
    candidates = {}
    daily_present = []
    days = [(today - timedelta(days=offset)).isoformat() for offset in range(LOOKBACK_DAYS + 1)]
    for day in dict.fromkeys([*days, *extra_days]):
        path = root / 'bugs' / 'daily' / f'{day}.json'
        present = path.exists()
        daily_present.append(present)
        daily = read(path, 'problem_board') if present or day in extra_days else None
        # intake 已讀取嘅版本同稍後清 marker 嘅版本要一致。
        if isinstance(extra_days, dict) and day in extra_days:
            try:
                handoff = json.loads(extra_days[day])
            except (ValueError, UnicodeError) as exc:
                result['errors']['problem_board'].append(f'bugs/intake/{day}.json: {exc}')
                handoff = None
            if isinstance(handoff, dict):
                daily = handoff
        if daily is None:
            continue
        result['source_dates']['problem_board'] = max(day, result['source_dates'].get('problem_board', ''))
        for bug in daily.get('matched', []):
            if (isinstance(bug, dict) and all(bug.get(k) for k in ('id', 'domain', 'title'))
                    and bug.get('status') == 'fixed' and bug.get('fixed_reappeared') is True
                    and not any(i['board'] == 'problem_board' and i['identity'] == bug['id'] for i in result['items'])):
                add('problem_board', bug['domain'], bug['id'], bug['title'],
                    f'{path.relative_to(root)}: 修咗但仲出現', day, bug_status='fixed', fixed_on=bug.get('fixed_on'))
        rows = daily.get('candidates')
        if not isinstance(rows, list):
            result['errors']['problem_board'].append(f'{path.relative_to(root)}: invalid candidates')
            continue
        for row in rows:
            if not isinstance(row, dict) or not row.get('domain') or not row.get('example'):
                result['watch_only']['problem_board'] += 1
                continue
            domain = row['domain']
            if domain not in DOMAINS:
                result['errors']['problem_board'].append(f'{path.relative_to(root)}: invalid domain')
                continue
            ident = _candidate_identity(row)
            try:
                count = int(row.get('count', 0))
                if count <= 0:
                    raise ValueError('non-positive count')
            except (TypeError, ValueError):
                result['errors']['problem_board'].append(f'{path.relative_to(root)}: invalid count')
                continue
            entry = candidates.setdefault((domain, ident), {'count': 0, 'recent': 0, 'title': row['example'], 'first': day,
                                                            'path': str(path), 'route': 'repair'})
            entry['count'] += count
            if day in days[:REPEAT_DAYS] or day in extra_days:   # 維修門檻照舊：近三日（或者交接日）合共 ≥3 次
                entry['recent'] += count
            entry['first'] = min(entry['first'], day)
            investigation = root / 'reviews' / domain / f'{day}.investigate.json'
            report = read(investigation, 'problem_board')
            cases = (report or {}).get('cases')
            if not isinstance(cases, list) or any(
                    not isinstance(case, dict) or not isinstance(case.get('findings_kept', []), list) for case in cases):
                entry['route'] = 'opus'
                if report is not None:
                    result['errors']['problem_board'].append(f'{investigation.relative_to(root)}: invalid findings')
                continue
            types = {finding.get('type') for case in cases
                     for finding in case.get('findings_kept', []) if isinstance(finding, dict)
                     and normalize(str(finding.get('claim') or finding.get('field') or '（無文字）')) == ident}
            if not types or not types <= DATA_TYPES:
                entry['route'] = 'opus'
    if not any(daily_present[:2]):
        result['errors']['problem_board'].append('bugs/daily: 最近兩日都缺檔')
    for (domain, ident), entry in candidates.items():
        # 未分類（冇調查／唔係純資料類）→ Opus 收件匣；資料類但次數未夠 → 板上觀察；夠次數 → 維修隊。
        route = 'watch' if entry['route'] == 'repair' and entry['recent'] < REPEAT_MIN else entry['route']
        add('problem_board', domain, 'candidate:' + ident, entry['title'],
            f"bugs/daily: 回看期 {entry['count']} 次", entry['first'], route, path=entry['path'])

    gap = read(root / 'learning' / 'gap_report.json', 'gaps')
    if gap is not None:
        result['source_dates']['gaps'] = gap.get('date')
        domains = gap.get('domains')
        if not isinstance(domains, dict):
            result['errors']['gaps'].append('invalid domains')
        else:
            for domain, payload in domains.items():
                if not isinstance(payload, dict) or not isinstance(payload.get('gaps'), list):
                    result['errors']['gaps'].append(f'invalid gaps for {domain}')
                    continue
                for entry in payload['gaps']:
                    if not isinstance(entry, dict):
                        result['errors']['gaps'].append(f'invalid gap for {domain}')
                        continue
                    why = str(entry.get('why') or '')
                    if '冇咗呢欄' in why or re.search(r'由\s+\S+\s+\d+(?:\.\d+)?%\s*跌到\s*\d+(?:\.\d+)?%', why):
                        field = str(entry.get('field') or '')
                        add('gaps', domain, f'{entry.get("source")}:{field}', field,
                            f'learning/gap_report.json: {why}', gap.get('date'))
                    else:
                        result['watch_only']['gaps'] += 1

    for domain in DOMAINS:
        path = root / 'forward_tests' / f'{domain}.json'
        forward = read(path, 'forward')
        if forward is None:
            continue
        result['source_dates'][f'forward.{domain}'] = forward.get('updated_at')
        if forward.get('domain') != domain or not isinstance(forward.get('tests'), list):
            result['errors']['forward'].append(f'forward_tests/{domain}.json: invalid board')
            continue
        for row in forward['tests']:
            if not isinstance(row, dict) or row.get('status') not in ('stalled', 'error', 'ready'):
                continue
            if not isinstance(row.get('key'), str) or not row['key']:
                result['errors']['forward'].append(f'forward_tests/{domain}.json: missing key')
                continue
            # Frozen verdict formats vary by tracker. Until explicitly bound and
            # validated, ready remains a Kelvin decision, never a guessed verdict.
            route = 'kelvin' if row['status'] == 'ready' else 'repair'
            add('forward', domain, row['key'], str(row.get('label') or row['key']),
                f'forward_tests/{domain}.json: {row["status"]} {row.get("note") or ""}',
                forward.get('updated_at'), route)
    return result


DAILY_LIMIT = 2                                 # 同通知隊分開計，額度緊都唔會一次過開晒
AGAIN_AFTER = timedelta(days=14)
LABEL = 'notice.board.'                         # 用通知單格式：排隊、重試、銷單、摘要全部沿用 notice_intake
BOARDS = {'data_health': '每日資料健康', 'problem_board': '每日問題板', 'gaps': '改善空間', 'forward': '前向測試'}


def _bundle(control, item, at):
    label = 'notice.' + item['key'].replace(item['board'], 'board.' + item['board'], 1)
    message = (f"{BOARDS[item['board']]}｜{item['domain']}：{item['title']}。{item['evidence']}"
               f"（檔案喺 {control}，只准讀；先核實係咪真問題，唔係就回報唔使修）")
    return {'label': label, 'at': at, 'notice_text': message, 'board_item': item, 'reason': '每日板有問題需要跟進',
            'cause': {'label': label, 'state': 'notified', 'exit': None, 'error': item['key'], 'message': message[:500]}}


def intake(control, now):
    """將要修嘅項目入維修隊（每日最多兩件，超額順延），再寫低每個板跟到邊。"""
    from shared_wong_choi import notice_intake
    now = now.astimezone(SYDNEY)
    control = Path(control)
    root = control / 'self_repair'
    root.mkdir(parents=True, exist_ok=True)
    day, created = now.date().isoformat(), []
    with (root / 'boards.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state_path = root / 'boards-state.json'
        state = notice_intake._load(state_path, {})
        pending, handled, daily = (state.setdefault(k, {}) for k in ('pending', 'handled', 'daily'))
        from shared_wong_choi import opus_inbox, problem_board_triage
        markers = {p.stem: p.read_bytes() for p in (control / 'bugs/intake').glob('????-??-??.json')}
        found = collect(control, now, extra_days=markers)
        for item in found['items']:
            if item['route'] == 'opus':
                cause = ('未能確認屬純資料故障，請覆核調查檔' if item['board'] == 'problem_board'
                         else '實驗記錄未入 origin/main，請核對 experiment_branches.missing 再 merge')
                opus_inbox.put(control, item['key'], item['domain'] + '・' + item['title'], cause, item['path'], now)
        live = {item['key']: item for item in found['items'] if item['route'] == 'repair'}
        review_only = {item['key'] for item in found['items'] if item['route'] == 'opus'}
        # 板上已經冇咗（好返或者轉咗路由）嘅收件匣項目收件；嗰塊板讀唔到就唔郁（覆核丙：唔好無限累積）
        opus_inbox.close_board_items(control, review_only,
                                     {b for b in ('problem_board', 'data_health') if not found['errors'][b]}, now)
        # 排緊隊而板上已經冇咗（好返，或者前向測試已夠數改由 Kelvin 決定）就收單；嗰份板讀唔到就唔好當好返
        for key, entry in list(pending.items()):
            if key in review_only or (key not in live and not _review_ticket(entry['item']) and _readable(found, entry['item'])
                    and (entry['item']['board'] not in ('gaps', 'data_health') or _clean_since(control, entry['item'], now) is not None
                         or _retired(control, entry['item']))):      # 已確認退役：收單，但唔當修好
                del pending[key]
        for path, item in _unfinished(root):
            if item['key'] in review_only or (item['key'] not in live and not _review_ticket(item) and _readable(found, item)
                    and (item['board'] not in ('gaps', 'data_health') or _clean_since(control, item, now) is not None or _retired(control, item))):
                retired = item['board'] == 'gaps' and _clean_since(control, item, now) is None
                notice_intake._atomic(notice_intake.done_marker(path),
                                      {'status': 'retired_confirmed' if retired else 'cleared_on_board'})
                handled.pop(item['key'], None)
        busy = {item['key'] for _, item in _unfinished(root)}
        busy |= {item['key'] for incident, item in _incidents(root) if incident.get('status') in ACTIVE}
        for key, item in live.items():
            last = handled.get(key)
            if key in busy:                                 # 仲跟緊（幾耐都好）就唔再開單
                continue
            if not last or now - datetime.fromisoformat(last) >= AGAIN_AFTER:
                pending.setdefault(key, {'at': now.isoformat()})['item'] = item
        for key in sorted(pending, key=lambda k: pending[k]['at'])[:max(0, DAILY_LIMIT - daily.get(day, 0))]:
            path = root / day / f"notice-zboard-{key.split('.')[-1][:16]}.json"      # z：同日真錯誤通知行先
            notice_intake._atomic(path, _bundle(control, pending.pop(key)['item'], now.isoformat()))
            notice_intake._atomic(path.with_name(path.stem + '.triage.json'), {'decision': 'unknown'})
            handled[key] = now.isoformat()
            daily[day] = daily.get(day, 0) + 1
            created.append(str(path))
        _close_bugs(control, root, state)
        notice_intake._atomic(state_path, state)
        notice_intake._atomic(root / 'boards.json', _status(root, found, pending, now))
        if markers and not found['errors']['problem_board']:
            with problem_board_triage.locked(control):
                for day, version in markers.items():
                    path = control / 'bugs/intake' / (day + '.json')
                    if path.read_bytes() == version:
                        path.unlink()
    return created


ACTIVE = ('ready', 'saving', 'saved', 'needs_kelvin')


def _review_ticket(item):
    return item['board'] == 'problem_board' and (item.get('bug_status') == 'fixed' or item['identity'].startswith('candidate:'))


def _readable(found, item):
    errors = found['errors'][item['board']]
    if item['board'] == 'forward':                          # 四個範疇四個檔，AU 唔使等 NBA 修好
        return not any(f"/{item['domain']}.json" in e for e in errors)
    return not errors


def _unfinished(root):
    from shared_wong_choi import notice_intake
    rows = ((p, _item({'label': LABEL, 'bundle': str(p.with_name(p.name[:-len('.triage.json')] + '.json'))}))
            for p in notice_intake.unfinished(root))
    return [(path, item) for path, item in rows if item]


def _incidents(root):
    """板嚟嘅全部事故，唔限日數（等上線可以等好耐）。"""
    from shared_wong_choi import notice_intake
    found = {}
    for folder in notice_intake._WORST:
        for path in sorted((root / folder).glob('20*-*.json')):
            record = notice_intake._load(path, {})
            item = _item(record) if isinstance(record, dict) else None
            if item and record.get('incident_id') and not notice_intake.retryable(record):
                found[record['incident_id']] = (record, item)
    return sorted(found.values(), key=lambda pair: pair[0]['incident_id'])


def _item(incident):
    """事故係由邊個板嚟；唔係板嚟嘅返 None。"""
    if not str(incident.get('label')).startswith(LABEL):
        return None
    try:
        item = json.loads(Path(incident['bundle']).read_text(encoding='utf-8'))['board_item']
        return item if item['board'] in BOARDS else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _close_bugs(control, root, state):
    """修好兼上咗線嘅 bug 自動喺問題板標記已修；一件事故只做一次，之後 Kelvin 改返開就聽佢。"""
    from shared_wong_choi import problem_board_triage as board
    closed = state.setdefault('closed', [])
    todo = {}
    for incident, item in _incidents(root):
        name = incident['incident_id']
        if (incident.get('status') in ('saved', 'verified') and incident.get('commit_sha') and name not in closed
                and item['board'] == 'problem_board' and item.get('bug_status')):
            todo[name] = (item, incident)     # 未入登記冊嘅 candidate 對唔到就冇嘢改
    if not todo:
        return
    with board.locked(control):
        data = board.registry(control)
        for item, incident in todo.values():
            # 翌日賽事嘅分析可能上線前已做好，所以由翌日之後先算復發
            day = (_parse(incident['verify_after']['saved_at']).astimezone(SYDNEY).date() + timedelta(days=1)).isoformat()
            for bug in data['bugs']:                        # 開單之後有人改過狀態就聽人講，唔覆蓋
                if bug['id'] == item['identity'] and bug['status'] == item['bug_status']:
                    bug.update(status='fixed', commit=incident['commit_sha'], fixed_on=day, reason=None)
        board.atomic_json(control / 'bugs/registry.json', data)
    closed.extend(todo)


def _again(control, incident, item, now):
    try:
        at = _last_seen(control, item, now)
        return at is not None and at > _parse(incident['verify_after']['saved_at'])
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return False


def _status(root, found, pending, now):
    boards = {board: {'label': label, 'open': 0, 'queued': 0, 'working': 0, 'fixed': 0, 'failed': 0, 'needs_kelvin': 0,
                      'watch_only': found['watch_only'].get(board, 0), 'errors': len(found['errors'][board]), 'items': []}
              for board, label in BOARDS.items()}
    progress = {}                                           # key → 一句狀態
    live = {item['key'] for item in found['items']}
    kinds = {'ready': ('working', '修好，等上線'), 'saving': ('working', '上線緊'), 'saved': ('fixed', '修好已上線，觀察緊'),
             'verified': ('fixed', '修好並核實'), 'no_fix': (None, '查過，唔使修'), 'needs_kelvin': ('needs_kelvin', '可能掂到入分，等你決定'),
             'needs_opus': ('failed', '自動修唔到'), 'regressed': ('failed', '修完又出現'), 'unconfirmed': ('failed', '上線後未核實到')}
    for incident, item in _incidents(root):
        recent = incident['incident_id'][:10] >= (now.date() - timedelta(days=7)).isoformat()
        if incident.get('status') in kinds and (recent or item['key'] in live or incident['status'] in ACTIVE):
            progress[item['key']] = (*kinds[incident['status']], item)
            if incident['status'] == 'verified' and item['key'] in live and _again(root.parent, incident, item, now):
                progress[item['key']] = ('failed', '修好之後又再見到，會再排期', item)
    for _, item in _unfinished(root):
        progress[item['key']] = ('queued', '排緊隊', item)
    for key, entry in pending.items():
        progress[key] = ('queued', '排緊隊', entry['item'])
    for item in found['items']:
        boards[item['board']]['open'] += 1
        if item['route'] == 'opus':
            progress[item['key']] = ('working', '等 Opus 核對調查類型' if item['board'] == 'problem_board'
                                     else '等 Opus 跟進', item)
        elif item['route'] == 'watch':
            boards[item['board']]['watch_only'] += 1
            progress.setdefault(item['key'], (None, '系統觀察緊，未到入維修隊門檻', item))
        elif item['route'] == 'kelvin':
            progress[item['key']] = ('needs_kelvin', '夠數，等你決定', item)
        else:
            progress.setdefault(item['key'], ('failed', '開過單但冇結果紀錄', item))
    for kind, text, item in progress.values():
        row = boards[item['board']]
        if kind:
            row[kind] += 1
        row['items'].append({'title': item['title'], 'domain': item['domain'], 'status_text': text})
    for row in boards.values():
        row['items'] = row['items'][:12]
    return {'checked_at': now.isoformat(), 'boards': boards}


def _parse(value):
    at = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if at.tzinfo is None:
        raise ValueError('timestamp must include timezone')
    return at


def _load(control, path):
    return json.loads((Path(control) / path).read_text(encoding='utf-8'))


def _race_day(day):
    """賽日 → 時間。分析多數前一晚已經做，所以由賽日前一日零時起計，上線前做好嘅分析唔會當復發或者好返。"""
    return datetime.combine(day, datetime.min.time(), SYDNEY) - timedelta(days=1)


def _measured_week(row, item):
    """嗰欄實際量度嘅星期由幾時開始。成個星期都喺上線之後，先可以話佢仲壞或者好返。"""
    year, week = (row.get('measured_weeks') or {}).get(item['identity'], row['week']).split('-W')
    return datetime.combine(date.fromisocalendar(int(year), int(week), 1), datetime.min.time(), SYDNEY)


def _last_seen(control, item, now):
    """上線後最近幾時仲見到同一個問題；見唔到就 None。唔睇登記冊標咗咩狀態，亦唔使再累積夠次數先算。"""
    if item['board'] == 'problem_board':
        hits = []
        if item.get('bug_status'):
            bug = next(b for b in _load(control, 'bugs/registry.json')['bugs'] if b['id'] == item['identity'])
            hits = [date.fromisoformat(d) for d, n in bug['daily_counts'].items() if int(n) > 0]
        else:
            for back in range(10):
                day = now.astimezone(SYDNEY).date() - timedelta(days=back)
                try:
                    rows = _load(control, f'bugs/daily/{day}.json')['candidates']
                except FileNotFoundError:
                    continue
                if any(r.get('domain') == item['domain'] and 'candidate:' + str(_candidate_identity(r)) == item['identity'] for r in rows):
                    hits.append(day)
        return _race_day(max(hits)) if hits else None
    if item['key'] not in {x['key'] for x in collect(control, now)['items'] if x['route'] == 'repair'}:
        return None
    if item['board'] == 'data_health':
        return _parse(_load(control, 'data_health/latest.json')['generated_at'])
    if item['board'] == 'gaps':
        return _measured_week(_load(control, 'learning/gap_report.json')['domains'][item['domain']], item)
    return _parse(_load(control, f"forward_tests/{item['domain']}.json")['updated_at'])


def observations(control, now):
    """俾上線後核實用：每件已上線嘅板事故，問題最近幾時仲見到。"""
    result = []
    for incident, item in _incidents(Path(control) / 'self_repair'):
        if incident.get('status') == 'saved':
            try:
                at = _last_seen(control, item, now)
            except (OSError, ValueError, KeyError, TypeError, StopIteration):
                continue                                    # 讀唔到就判唔到；freshness 一樣會判唔到，唔會當修好
            if at:
                result.append(_bundle(control, item, at.isoformat()))
    return result


def _finished(review):
    """成份調查做完，而且冇一單個案出錯（搵唔到場次都會寫 ok，淨係個案有 error）。"""
    return review.get('status') == 'ok' and all(isinstance(c, dict) and not c.get('error') for c in review.get('cases') or [])


def _retired(control, item):
    """呢欄已經喺已登記退役清單（改善空間報告隱藏）：唯一正面證據係報告列咗佢喺 known_retired_hidden。"""
    if item['board'] != 'gaps':
        return False
    try:
        row = _load(control, 'learning/gap_report.json')['domains'].get(item['domain']) or {}
        return item['identity'].split(':', 1)[-1] in (row.get('known_retired_hidden') or ())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def _clean_since(control, item, now):
    """最近一份成功、包含呢個範疇、而且真係見到好返嘅報告幾時出；未有就 None。"""
    board, domain = item['board'], item['domain']
    found = collect(control, now)
    if not _readable(found, item) or item['key'] in {x['key'] for x in found['items'] if x['route'] == 'repair'}:
        return None
    if board == 'data_health':
        report = _load(control, 'data_health/latest.json')
        if item.get('alarm'):
            observed = _load(control, 'data_health/alert_state.json').get('observed', {})
            return _parse(report['generated_at']) if observed.get(item['alarm']) == 'ok' else None
        rows = [r for r in report['sources'] if r.get('domain') == domain
                and re.split(r'[\s（(]', str(r.get('source')))[0] == item['identity']]
        if not rows or any(r.get('status') != 'ok' for r in rows):      # 休季／警告都唔算見到好返
            return None
        return _parse(report['generated_at'])
    if board == 'problem_board':
        if _load(control, 'bugs/last_run.json').get('status') != 'succeeded':
            return None
        for back in range(7):                               # 要有一個賽日：調查完整做完，之後問題板再讀過
            day = now.astimezone(SYDNEY).date() - timedelta(days=back)
            daily = Path(control) / f'bugs/daily/{day}.json'
            review = Path(control) / f'reviews/{domain}/{day}.investigate.json'
            if (daily.exists() and review.exists() and daily.stat().st_mtime >= review.stat().st_mtime
                    and domain not in _load(control, daily)['missing_domains']
                    and _finished(_load(control, review))):
                return _race_day(day)
        return None
    if board == 'gaps':
        report = _load(control, 'learning/gap_report.json')
        row = report['domains'].get(domain) or {}
        name = item['identity']                             # 清單會截短，所以要正面見到呢一欄量度過而且冇缺
        return _measured_week(row, item) if name in row.get('healthy', ()) else None
    report = _load(control, f'forward_tests/{domain}.json')
    present = any(isinstance(t, dict) and t.get('key') == item['identity'] for t in report['tests'])
    return _parse(report['updated_at']) if present else None


def freshness(control, label, now):
    """上線之後有新報告、而且真係見到好返，先可以判修好。"""
    root = Path(control) / 'self_repair'
    item = next((i for _, i in _incidents(root) if _bundle(control, i, '')['label'] == label), None)
    at = _clean_since(control, item, now) if item else None
    return {'registered': True, 'current_run_evidence': at is not None, 'state': 'succeeded' if at else 'unknown',
            'completed_at': at.isoformat() if at else None}


def digest_line(control):
    """每日摘要入面嗰一行。"""
    data = json.loads((Path(control) / 'self_repair' / 'boards.json').read_text(encoding='utf-8'))['boards']
    return '📋 ' + '；'.join(
        f"{row['label']} 未解決 {row['open']}（跟緊 {row['queued'] + row['working']}、等你 {row['needs_kelvin']}）" for row in data.values())
