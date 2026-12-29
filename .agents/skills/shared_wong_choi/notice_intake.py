"""Best-effort intake of primary operational notices."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

SYDNEY = ZoneInfo('Australia/Sydney')
# 唔收：自動維修自己、人／AI 手寫、發佈同派工工具（嗰啲屬於開緊嗰個 session，自動去修會郁到人哋分支）、bot、
# 每週輪值例行成績單（rota_card；出卡失敗嘅警報寄件人係 weekly_scorecard，照收）。
EXCLUDED_SENDERS = ('self_repair', 'tell_kelvin', 'auto_approve_release', 'scoped_release', 'release_manager',
                    'central_wong_choi',
                    'codex_delegate', 'colab_queue', 'telegram_bot', 'pytest', 'rota_card')


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def record(text, *, sender, status):
    try:
        # Never let a test accidentally record in the production control directory.
        if os.environ.get('PYTEST_CURRENT_TEST') and not os.environ.get('WONGCHOI_CONTROL_STATE_ROOT'):
            return
        repo = str(Path(__file__).resolve().parents[3])
        if repo not in sys.path:
            sys.path.insert(0, repo)
        from wongchoi_paths import control_state_root
        now = datetime.now(SYDNEY)
        path = control_state_root() / 'notices' / (now.date().isoformat() + '.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        clean = re.sub(r'(?i)(?:bot)?\d{7,}:[A-Za-z0-9_-]{20,}', '[redacted]', str(text))
        clean = re.sub(r'(?i)(chat[_ -]?id|token)([\s=:]+)[^\s,;]+', r'\1\2[redacted]', clean)
        for key in ('WC_NOTIFY_TELEGRAM_TOKEN', 'WC_NOTIFY_TELEGRAM_CHAT', 'WC_NOTIFY_TELEGRAM_EXTRA'):
            for secret in re.split(r'[,;]', os.environ.get(key, '')):
                if secret.strip():
                    clean = clean.replace(secret.strip(), '[redacted]')
        with path.open('a', encoding='utf-8') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(json.dumps({'at': now.isoformat(), 'sender': str(sender), 'status': str(status),
                                'text': clean[:4000]}, ensure_ascii=False) + '\n')
    except Exception:
        pass


_HARD = r'失敗|出錯|錯誤|壞咗|Traceback|Error:|❌|🚨|🛑|要人睇|要人手|需要人工|人工檢查|唔會自動重試'


def is_error(text):
    text = str(text)
    if '唔使你跟進' in text:
        return False
    if re.search(_HARD, text, re.I):
        return True
    return '⚠' in text and not re.search(r'(?:release|發佈|發布|研究|進度).*(?:成功|完成)', text, re.I)


def fingerprint(sender, text):
    text = re.sub(r'\b[0-9a-f]{7,64}\b', '#', str(text), flags=re.I)
    text = re.sub(r'\d+', '#', text)
    text = re.sub(r'\s+', ' ', text).strip().lower()
    return hashlib.sha256((str(sender).lower() + '\n' + text).encode()).hexdigest()


def _load(path, default):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return default


DAILY_LIMIT = 4
# 首次「會自動重試」先觀察；重試用完或者明言要人睇就即收。
_WAITING = re.compile(r'自動重試')
_EXHAUSTED = re.compile(r'唔會自動|要人|用完|用盡|耗盡|唔會再|不會再|停止重試|人工|人手')


def _rows(control, now):
    """近兩日需要跟進嘅錯誤通知（時間序），同埋紀錄係咪完整讀到。"""
    rows, complete = [], True
    for day in (now.date() - timedelta(days=2), now.date() - timedelta(days=1), now.date()):
        path = Path(control) / 'notices' / (day.isoformat() + '.jsonl')
        if not path.exists():
            continue
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                row = json.loads(line)
                at = datetime.fromisoformat(row['at'])
                sender, message = row['sender'], row['text']
                if not (at.tzinfo and isinstance(sender, str) and sender and isinstance(message, str) and message):
                    raise ValueError('incomplete notice')
            except (ValueError, KeyError, TypeError, AttributeError):
                complete = False
                continue
            if (now - timedelta(days=2) <= at <= now and is_error(message)
                    and not any(name in sender.lower() for name in EXCLUDED_SENDERS)):
                rows.append((at, sender, message, fingerprint(sender, message)))
    return sorted(rows, key=lambda row: row[0]), complete


def _bundle(at, sender, message, fp):
    label = 'notice.' + sender
    return {'label': label, 'at': at if isinstance(at, str) else at.isoformat(), 'notice_text': message,
            'reason': 'primary 通知需要跟進',
            'cause': {'label': label, 'state': 'notified', 'exit': None, 'error': fp, 'message': message[:500]}}


def observations(control, now):
    """俾 verify_saved 用：上線之後同一通知再出現 = 冇修好。唔受入隊去重影響。
    第二個值 False = 有紀錄讀唔到，唔可以憑「冇再出現」判修好。"""
    rows, complete = _rows(control, now.astimezone(SYDNEY))
    return [_bundle(*row) for row in rows], complete


def waiting_quota(outcome):
    """所有模型都冇額度而停低：額度返嚟會再試。寫手答覆入面自己講 no quota 唔算。"""
    return outcome.get('status') == 'no_quota' or (
        outcome.get('status') == 'needs_opus' and (outcome.get('waiting_quota') is True or str(outcome.get('reason')).startswith(('no quota', 'no reviewer quota'))))


def retryable(outcome):
    """未真正有結果：冇額度、工具失蹤、超時或者派工中斷，唔可以當修唔到。"""
    reason = str(outcome.get('reason'))
    return outcome.get('status') == 'needs_opus' and (
        outcome.get('interrupted') is True or outcome.get('waiting_quota') is True or '唔喺 PATH' in reason or reason.startswith(('no quota', 'no reviewer quota')))


def done_marker(triage_path):
    return Path(triage_path).with_name(Path(triage_path).name[:-len('.triage.json')] + '.done')


def unfinished(root):
    """未有結果嘅通知單，最舊行先；唔限日數，所以積壓唔會靜靜消失。"""
    return [p for p in sorted(Path(root).glob('20*/notice-*.triage.json')) if not done_marker(p).exists()]


def intake(control, now):
    now = now.astimezone(SYDNEY)
    control = Path(control)
    root = control / 'self_repair'
    root.mkdir(parents=True, exist_ok=True)
    created, day = [], now.date().isoformat()
    with (root / 'notice.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state_path = root / 'notice-state.json'
        state = _load(state_path, {})
        handled, daily, pending = (state.setdefault(key, {}) for key in ('handled', 'daily', 'pending'))
        rows, _complete = _rows(control, now)
        for at, sender, message, fp in rows:
            previous = handled.get(fp)
            if fp in pending or previous and now - datetime.fromisoformat(previous) < timedelta(days=7):
                continue
            if _WAITING.search(message) and not _EXHAUSTED.search(message) and sum(
                    at - timedelta(hours=24) <= other[0] <= at and other[3] == fp for other in rows) < 2:
                continue
            pending[fp] = {'at': at.isoformat(), 'sender': sender, 'text': message}
        # 超額嘅留喺 pending 順延，唔會因為過咗掃描窗而消失。
        for fp in sorted(pending, key=lambda key: pending[key]['at'])[:max(0, DAILY_LIMIT - daily.get(day, 0))]:
            item = pending.pop(fp)
            path = root / day / ('notice-' + fp[:12] + '.json')
            _atomic(path, _bundle(item['at'], item['sender'], item['text'], fp))
            _atomic(path.with_name(path.stem + '.triage.json'), {'decision': 'unknown'})
            handled[fp] = now.isoformat()
            daily[day] = daily.get(day, 0) + 1
            created.append(str(path))
        _atomic(state_path, state)
    return created


_WORST = ('no_fix', 'ready', 'needs_opus', 'needs_kelvin')      # 同一事故喺幾個資料夾，後面嗰個為準


def _incidents(root, now=None):
    found = {}
    for folder in _WORST:
        for path in (root / folder).glob('20*-*.json'):
            try:
                recent = now is None or now.date() - datetime.fromisoformat(path.name[:10]).date() <= timedelta(days=10)
            except ValueError:
                continue
            # 要問 Kelvin 嘅唔計日數：摘要停過幾日都唔可以漏；報過嘅由 reported 去重
            item = _load(path, {}) if recent or folder == 'needs_kelvin' else {}
            if isinstance(item, dict) and item.get('incident_id') and not retryable(item):
                found[item['incident_id']] = item
    return found


def _packet(item):
    """事故嘅診斷包；一份舊包損壞唔可以令成個每日摘要停咗。"""
    try:
        data = _load(Path(str(item.get('bundle'))), {}) if item.get('bundle') else {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def daily_digest(control, now):
    """每日一條：只報上次摘要之後有新結果嘅事故，邊日收、邊日修好都唔會漏。"""
    now = now.astimezone(SYDNEY)
    if now.hour < 18:
        return False
    root = Path(control) / 'self_repair'
    root.mkdir(parents=True, exist_ok=True)
    day = now.date().isoformat()
    with (root / 'digest.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state_path = root / 'notice-digest-state.json'
        state = _load(state_path, {})
        if state.get('sent_day') == day:
            return False
        reported = state.get('reported', {})
        incidents = _incidents(root, now)
        kinds = {'saved': 'fixed', 'verified': 'fixed', 'no_fix': 'no_fix', 'needs_kelvin': 'kelvin',
                 'needs_opus': 'failed', 'regressed': 'failed', 'unconfirmed': 'failed'}
        fresh = {key: item for key, item in incidents.items()
                 if kinds.get(item.get('status')) and kinds[item['status']] != reported.get(key)}
        # A failed repair can be overtaken by a later successful scheduled run.
        # Keep the original incident intact; only suppress when the exact bundle
        # and a completed, current run both provide unambiguous timestamps.
        recovered = dict(state.get('recovered', {}))
        from shared_wong_choi import self_repair_worker
        scripts_dir = str(Path(__file__).resolve().parents[2] / 'scripts')
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import job_freshness
        for key, item in list(fresh.items()):
            if (item.get('status') != 'needs_opus'
                    or any(item.get(field) for field in ('saving_at', 'saving_pid', 'commit', 'commit_sha', 'verify_after'))):
                continue
            previous = recovered.get(key)
            if isinstance(previous, dict) and item.get('bundle_at') and previous.get('bundle_at') == item['bundle_at']:
                del fresh[key]
                continue
            packet = _packet(item)
            try:
                if (not item.get('bundle_at') or packet.get('at') != item['bundle_at']
                        or packet.get('label') != item.get('label')):
                    continue
                at = datetime.fromisoformat(item['bundle_at'])
                check = job_freshness.check(item['label'])
                completed = datetime.fromisoformat(check['completed_at'])
                started = datetime.fromisoformat(check['started_at'])
                if (at.tzinfo and started.tzinfo and completed.tzinfo
                        and at < started <= completed <= now
                        and self_repair_worker._healthy_run_after(lambda _: check, item['label'], at, ran=True)
                        == 'healthy run after release'):
                    recovered[key] = {'bundle_at': item['bundle_at'], 'completed_at': completed.isoformat()}
                    del fresh[key]
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
        if recovered != state.get('recovered', {}):
            state['recovered'] = recovered
            _atomic(state_path, state)
        # 板同 Opus inbox 各自持久跟進。只有 worker 真係分到 needs_kelvin 先入已有嘅收據路徑。
        def followed_elsewhere(item):
            return str(item.get('label', '')).startswith('notice.board.') or bool(_packet(item).get('opus_id'))

        fresh = {key: item for key, item in fresh.items()
                 if item.get('status') == 'needs_kelvin' or not followed_elsewhere(item)}
        decisions = [(key, item) for key, item in fresh.items()
                     if item.get('status') == 'needs_kelvin' and followed_elsewhere(item)]
        if decisions:
            fresh = dict(decisions[:5])  # 其餘照留喺原收據帳，下份摘要再交
        groups = {kind: [i for i in fresh.values() if kinds[i['status']] == kind]
                  for kind in ('fixed', 'no_fix', 'failed', 'kelvin')}
        # 處理完再壞，診斷包會換新時間；舊結果唔可以遮住新故障（舊格式冇時間就照當已知）
        known = {str(item.get('bundle')) for item in incidents.values()
                 if not item.get('bundle_at') or _packet(item).get('at') == item['bundle_at']}
        jobs = [p for p in (root / day).glob('*.triage.json') if not p.name.startswith('notice-')
                and _load(p, {}).get('decision') == 'unknown'
                and not _packet({'bundle': p.with_name(p.name[:-len('.triage.json')] + '.json')}).get('opus_id')
                and str(p.with_name(p.name[:-len('.triage.json')] + '.json')) not in known]
        waiting = (len(jobs) + sum(not p.name.startswith('notice-zboard-') for p in unfinished(root))
                   + sum(i.get('status') in ('ready', 'saving') and not followed_elsewhere(i) for i in incidents.values())
                   + len(_load(root / 'notice-state.json', {}).get('pending', {})))
        if not fresh and not waiting:
            return False
        lines = [f"🛠️ 自動跟進（上次摘要之後）：修好上線 {len(groups['fixed'])} 件，唔使處理 {len(groups['no_fix'])} 件，"
                 f"自動修唔到 {len(groups['failed'])} 件，需要你決定 {len(groups['kelvin'])} 件；仲有 {waiting} 件處理緊。"]
        def name(item):
            source = _packet(item).get('board_item')
            if source:
                return f"{source['domain']}・{source['title']}"
            return str(item.get('label', '通知')).replace('notice.', '')
        if groups['kelvin'] and not any(groups[k] for k in ('fixed', 'failed', 'no_fix')):
            lines = []
        lines += [f"✅ {name(i)}：{str(i.get('expected_result', ''))[:160]}" for i in groups['fixed']]
        lines += [f"・唔使處理 {name(i)}：{str(i.get('reason', '未提供原因'))[:160]}" for i in groups['no_fix']]
        lines += [f"・自動修唔到 {name(i)}：{str(i.get('reason', '未提供原因'))[:160]}" for i in groups['failed']]
        lines += [f"❓ {' '.join(name(i).split())[:52]}：可能掂到入分。要唔要開工查？答「查」或者「唔使」。" for i in groups['kelvin']]
        scripts = Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts'
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import racing_telegram
        result = racing_telegram.send_message('\n'.join(lines), audience='primary')
        if result.get('ok') and result.get('status') == 'sent':
            reported = {key: value for key, value in reported.items() if key in incidents}
            reported.update({key: kinds[item['status']] for key, item in fresh.items()})
            _atomic(state_path, {'sent_day': day, 'reported': reported, 'recovered': recovered})
            return True
    return False
