#!/usr/bin/env python3
"""Daily triage of evidence-checked investigator findings; does not change models."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date, datetime
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from zoneinfo import ZoneInfo

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')
TYPES = {'extraction_error', 'data_gap', 'model_misuse'}
SEEDS = [
    ('AU-DATAGAP-NOISE', 'Facts 空 going 被誤報', r'(?=.*facts)(?=.*going)(?=.*(?:空|缺|missing|empty))', ['data_gap']),
    ('AU-FACTS-GOING', '步速圖缺地況', r'(?:going.*(?:空|缺|missing|empty)|(?:空|缺).*going|步速圖.*(?:地況|going))', []),
    ('AU-FORMLINE-TRIAL', '試閘 First Start 負名次', r'(?:試閘|first\s*start|負名次)', []),
    ('AU-CLASS-LABEL', '班次獎金標籤', r'(?=.*班次)(?=.*獎金)', []),
    ('AU-STRONG-RATIO-LABEL', '強組比例標籤', r'強組比例', []),
]

def root():
    return Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData/WongChoiControl')

def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix='.' + path.name, delete=False) as f:
            name = f.name
            json.dump(value, f, ensure_ascii=False, indent=2)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)

@contextmanager
def locked(base):
    directory = base / 'bugs'
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / '.registry.lock').open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield

def registry(base):
    path = base / 'bugs/registry.json'
    if path.exists():
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or not isinstance(data.get('bugs'), list):
            raise ValueError('registry.json 格式錯誤')
        return data
    data = {'version': 1, 'bugs': [dict(id=i, domain='au', title=t, regex=p, types=k,
            status='open', commit=None, reason=None, first_seen=None, last_seen=None,
            count=0, daily_counts={}) for i, t, p, k in SEEDS]}
    atomic_json(path, data)
    return data

def match_bug(bugs, domain, finding):
    # Match the claim and field, never quoted evidence: unrelated citations are common.
    content = ' '.join(str(finding.get(k) or '') for k in ('claim', 'field'))
    for bug in bugs:
        if bug['domain'] != domain or (bug.get('types') and finding['type'] not in bug['types']):
            continue
        if bug.get('regex') and re.search(bug['regex'], content, re.I):
            return bug
        if bug.get('keywords') and all(str(x).lower() in content.lower() for x in bug['keywords']):
            return bug
    return None

def normalize(s):
    s = re.sub(r'\d+(?:\.\d+)?|[０-９]+', '', s.lower())
    s = re.sub(r'[^\w\u3400-\u9fff]+', '', s, flags=re.UNICODE)
    return s or '（無文字）'

def read_findings(base, day):
    found, missing = [], []
    for domain in DOMAINS:
        path = base / 'reviews' / domain / (day + '.investigate.json')
        if not path.exists():
            missing.append(domain)
            continue
        data = json.loads(path.read_text(encoding='utf-8'))
        for case in data.get('cases', []):
            for item in case.get('findings_kept', []):
                if isinstance(item, dict) and item.get('type') in TYPES:
                    found.append((domain, item))
    return found, missing

def render(result, limit=10):
    lines = [f"每日問題板 {result['date']}：新發現 {result['total']} 條"]
    if result['missing_domains']:
        lines.append('未有調查檔：' + '、'.join(result['missing_domains']))
    lines.append('已知問題：')
    for bug in result['matched']:
        suffix = f"，未修 {bug['open_days']} 日" if bug['status'] == 'open' else ''
        if bug['status'] == 'fixed':
            suffix = '，🚩修咗但仲出現'
        lines.append(f"・{bug['id']} {bug['title']}：{bug['count']} 條（{bug['status']}{suffix}）")
    if not result['matched']:
        lines.append('・無')
    lines.append('未分類新候選：')
    for group in result['candidates'][:limit]:
        lines.append(f"・{group['domain']} {group['example']}：{group['count']} 條")
    if not result['candidates']:
        lines.append('・無')
    return '\n'.join(lines)

def run(day, base, telegram=False, force_telegram=False):
    day_date = date.fromisoformat(day)
    if day != day_date.isoformat():
        raise ValueError('日期必須為 YYYY-MM-DD')
    with locked(base):
        today = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
        heartbeat = base / 'bugs/last_run.json'
        started = datetime.now(ZoneInfo('Australia/Sydney')).isoformat()
        try:
            result = _run_locked(day, base, telegram, force_telegram)
        except Exception:
            if day == today:
                atomic_json(heartbeat, {'date': day, 'started_at': started,
                                        'completed_at': datetime.now(ZoneInfo('Australia/Sydney')).isoformat(), 'status': 'failed'})
            raise
        if day == today:
            atomic_json(heartbeat, {'date': day, 'started_at': started,
                                    'completed_at': datetime.now(ZoneInfo('Australia/Sydney')).isoformat(), 'status': 'succeeded'})
        return result

def _run_locked(day, base, telegram, force_telegram):
    day_date = date.fromisoformat(day)
    findings, missing = read_findings(base, day)
    data = registry(base)
    counts = Counter()
    groups = defaultdict(list)
    for domain, item in findings:
        bug = match_bug(data['bugs'], domain, item)
        if bug:
            counts[bug['id']] += 1
        else:
            claim = str(item.get('claim') or item.get('field') or '（無文字）')
            groups[(domain, normalize(claim))].append(claim)
    matched = []
    for bug in data['bugs']:
        # Reruns replace only available domains, keeping data from missing sources intact.
        if bug['domain'] not in missing:
            days = bug.setdefault('daily_counts', {})
            if counts[bug['id']]:
                days[day] = counts[bug['id']]
            else:
                days.pop(day, None)
            bug['count'] = sum(days.values())
            bug['first_seen'] = min(days, default=None)
            bug['last_seen'] = max(days, default=None)
        if counts[bug['id']]:
            age = max(0, (day_date - date.fromisoformat(bug['first_seen'])).days)
            matched.append(dict(id=bug['id'], title=bug['title'], status=bug['status'],
                                count=counts[bug['id']], open_days=age,
                                fixed_reappeared=bug['status'] == 'fixed'))
    candidates = sorted((dict(domain=d, normalized=n, example=v[0], count=len(v))
                         for (d, n), v in groups.items()), key=lambda x: (-x['count'], x['domain'], x['normalized']))[:10]
    result = dict(date=day, total=len(findings), missing_domains=missing, matched=matched, candidates=candidates)
    atomic_json(base / 'bugs/registry.json', data)
    atomic_json(base / 'bugs/daily' / (day + '.json'), result)
    (base / 'bugs/daily' / (day + '.md')).write_text(render(result) + '\n', encoding='utf-8')
    state_path = base / 'bugs/telegram_state.json'
    state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {'sent_dates': []}
    if telegram and (force_telegram or day not in state['sent_dates']):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'shared_racing/scripts'))
        import racing_telegram
        response = racing_telegram.send_message(render(result, 5), audience='primary')
        if not response.get('ok'):
            raise RuntimeError(f'Telegram 發送失敗：{response.get("status")}')
        if response.get('status') in ('disabled', 'dry_run'):
            return result  # 冇真發出：唔記已發，下次照推
        if day not in state['sent_dates']:
            state['sent_dates'].append(day)
        atomic_json(state_path, state)
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('run')
    p.add_argument('--date', default=datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat())
    p.add_argument('--telegram', action='store_true')
    p.add_argument('--force-telegram', action='store_true', help='同一日期再次發送（需要 --telegram）')
    sub.add_parser('list')
    p = sub.add_parser('mark')
    p.add_argument('--id', required=True)
    p.add_argument('--status', required=True, choices=('open', 'fixed', 'wontfix'))
    p.add_argument('--commit')
    p.add_argument('--reason')
    args = parser.parse_args()
    base = root()
    if args.command == 'run':
        if args.force_telegram and not args.telegram:
            parser.error('--force-telegram 需要 --telegram')
        print(render(run(args.date, base, args.telegram, args.force_telegram)))
        return
    with locked(base):
        data = registry(base)
        if args.command == 'list':
            print(json.dumps(data['bugs'], ensure_ascii=False, indent=2))
            return
        if args.status == 'fixed' and not re.fullmatch(r'[0-9a-fA-F]{7,40}', args.commit or ''):
            parser.error('fixed 需要 --commit SHA（7–40 個十六進位字元）')
        if args.status == 'wontfix' and not (args.reason or '').strip():
            parser.error('wontfix 需要 --reason')
        bug = next((b for b in data['bugs'] if b['id'] == args.id), None)
        if bug is None:
            parser.error('未知 bug id')
        bug.update(status=args.status, commit=args.commit if args.status == 'fixed' else None,
                   reason=args.reason if args.status == 'wontfix' else None)
        atomic_json(base / 'bugs/registry.json', data)
        print(f"{bug['id']}: {bug['status']}")

if __name__ == '__main__':
    main()
