"""Version-bound human decisions; recording never executes an approved action."""
import argparse
import fcntl
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

DASHBOARD = 'https://wongchoi-dashboard.pages.dev/?sport=portfolio'
ENDPOINT = 'https://wongchoi-dashboard.pages.dev/api/decisions'
PIN_FILE = Path.home() / '.wongchoi_decision_pin'   # written only by 設定確認PIN.sh
REMIND = timedelta(days=3)
FOLLOW_UP = timedelta(hours=24)     # 批咗之後幾耐未上線就要提
FIELDS = {'kind', 'domain', 'title', 'what', 'gain', 'risk', 'recommend', 'if_yes'}


def control_root():
    return Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData/WongChoiControl')


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def validate(item):
    if not isinstance(item, dict) or not FIELDS <= item.keys() or item.keys() - FIELDS - {'evidence'}:
        raise ValueError('invalid fields')
    for key, value in item.items():
        if not isinstance(value, str) or not value.strip() or len(value) > (60 if key == 'title' else 240):
            raise ValueError('invalid ' + key)
    if item['kind'] not in ('model', 'bet', 'other') or item['domain'] not in ('au', 'hkjc', 'nba', 'tennis', 'system') or item['recommend'] not in ('yes', 'no', 'wait'):
        raise ValueError('invalid category')
    return item


def digest(item, created_at):
    """Binds an answer to this one request: same words proposed again need a new answer."""
    return hashlib.sha256(canonical([validate(item), created_at]).encode()).hexdigest()[:12]


@contextmanager
def locked(root):
    path = Path(root) / 'decisions'
    path.mkdir(parents=True, exist_ok=True)
    with (path / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield path


def read(path):
    obj = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(obj, dict) or type(obj.get('n')) is not int or path.name != f"D{obj['n']}.json" or obj.get('digest12') != digest(obj['item'], obj['created_at']):
        raise ValueError('invalid decision file')
    if obj.get('action') not in (None, 'yes', 'no', 'later'):
        raise ValueError('invalid action')
    return obj


def write(path, obj):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.decision-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(canonical(obj)); f.flush(); os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name): os.unlink(name)


def scan(path):
    rows, errors = [], []
    for p in path.glob('D*.json'):
        try: rows.append(read(p))
        except (ValueError, OSError, TypeError, KeyError): errors.append(p.name)
    return sorted(rows, key=lambda x: x['n']), sorted(errors)


def due(row, now=None):
    if row.get('action') != 'later': return row.get('action') is None
    try:
        return datetime.fromisoformat(row['decided_at']) + timedelta(days=7) <= (now or datetime.now(timezone.utc))
    except (ValueError, TypeError, KeyError): return True


def summary(root):
    rows, errors = scan(Path(root) / 'decisions')
    active = [r for r in rows if not r.get('superseded_by')]
    return {'pending': [r for r in active if due(r)], 'later': [r for r in active if r.get('action') == 'later' and not due(r)],
            'approved': [r for r in active if r.get('action') == 'yes' and not r.get('shipped')],
            'resolved': [r for r in reversed(active) if r.get('action') in ('yes', 'no')][:10], 'errors': errors}


def unshipped(root, now=None):
    """批咗超過 24 個鐘仲未標上線（D2 試過咁樣漏咗一日）。時間讀唔到當過期。"""
    now = now or datetime.now(timezone.utc); out = []
    for row in summary(root)['approved']:
        try: late = now - datetime.fromisoformat(row['decided_at']) >= FOLLOW_UP
        except (KeyError, ValueError, TypeError): late = True
        if late: out.append(row)
    return out


def propose(root, item, *, supersedes=None):
    validate(item)
    with locked(root) as path:
        rows, errors = scan(path)
        if errors: raise ValueError('invalid decision files; repair before proposing')
        old = None
        if supersedes is not None:
            old = read(path / f'D{int(supersedes)}.json')
            if old.get('superseded_by') or old.get('action') in ('yes', 'no'): raise ValueError('cannot supersede')
        for row in rows:
            if not row.get('superseded_by') and row.get('action') not in ('yes', 'no') and row['item'] == item:
                if old and old['n'] != row['n']:
                    old['superseded_by'] = row['n']; write(path / f"D{old['n']}.json", old)
                return row
        n = max((r['n'] for r in rows), default=0) + 1
        created = datetime.now(timezone.utc).isoformat()
        row = {'n': n, 'item': item, 'digest12': digest(item, created), 'created_at': created}
        write(path / f'D{n}.json', row)
        if old:
            old['superseded_by'] = n; write(path / f"D{old['n']}.json", old)
        return row


def decide(root, n, digest12, action, actor):
    if type(n) is not int or n < 1 or action not in ('yes', 'no', 'later') or not isinstance(actor, str) or not actor.strip(): raise ValueError('invalid decision')
    with locked(root) as path:
        p = path / f'D{n}.json'; row = read(p)
        if row['digest12'] != digest12 or row.get('superseded_by'): raise ValueError('stale or superseded')
        if row.get('action') == action and action != 'later': return row    # a new 'later' restarts its seven days
        if row.get('action') in ('yes', 'no'): raise ValueError('already decided')
        row.update(action=action, actor=actor, decided_at=datetime.now(timezone.utc).isoformat())
        write(p, row); return row


def mark_shipped(root, n, commit):
    if type(n) is not int or n < 1 or not isinstance(commit, str) or not re.fullmatch(r'[0-9a-f]{7,64}', commit): raise ValueError('invalid commit')
    with locked(root) as path:
        p = path / f'D{n}.json'; row = read(p)
        if row.get('action') != 'yes' or row.get('superseded_by'): raise ValueError('not approved')
        if row.get('shipped') and row['shipped'] != commit: raise ValueError('already shipped')
        row['shipped'] = commit; write(p, row); return row


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args): return None      # the PIN only ever goes to ENDPOINT


urlopen = build_opener(_NoRedirect).open


def saved_pin():
    try: return PIN_FILE.read_text(encoding='utf-8').strip()
    except OSError: return ''


def pull(root, pin=None):
    pin = pin if pin is not None else saved_pin()
    if not pin: return {'status': 'no_pin', 'recorded': 0}
    rows = summary(root); active = (rows['pending'] + rows['later'])[:20]     # oldest first; the rest follow next tick
    if not active: return {'status': 'ok', 'recorded': 0}
    answers = []
    try:
        ids = ','.join(str(r['n']) for r in active)
        req = Request(ENDPOINT + '?' + urlencode({'ids': ids}), headers={'Authorization': 'Bearer ' + pin, 'User-Agent': 'Mozilla/5.0 (wongchoi)'})
        with urlopen(req, timeout=5) as response: data = json.load(response)
        if not isinstance(data, dict) or not isinstance(data.get('answers'), list): raise ValueError('invalid response')
        answers.extend(data['answers'])
    except (OSError, ValueError) as exc: return {'status': f"error {getattr(exc, 'code', 'network')}", 'recorded': 0}
    by_id = {r['n']: r for r in active}; count = 0
    for answer in answers:
        if not isinstance(answer, dict): continue
        row = by_id.get(answer.get('n'))
        if row and answer.get('digest12') == row['digest12'] and answer.get('action') in ('yes', 'no', 'later'):
            if row.get('action') == 'later' and answer.get('action') == 'later':
                try:
                    if datetime.fromisoformat(answer['at'].replace('Z', '+00:00')) <= datetime.fromisoformat(row['decided_at']): continue
                except (ValueError, KeyError, TypeError): continue
            try: decide(root, row['n'], row['digest12'], answer['action'], 'kelvin-dashboard'); count += 1
            except (ValueError, OSError): pass
    return {'status': 'ok', 'recorded': count}


def tick(root, send, now=None):
    """Collect dashboard answers, then at most one short message: receipts plus unanswered items (every 3 days)."""
    now = now or datetime.now(timezone.utc)
    if not (Path(root) / 'decisions').is_dir(): return {'status': 'empty', 'sent': False}
    before = {r['n'] for r in summary(root)['pending'] + summary(root)['later']}
    status = pull(root)['status'] if before else 'nothing_open'
    rows, _ = scan(Path(root) / 'decisions')
    label = {'yes': '批准', 'no': '唔要', 'later': '遲啲先'}
    receipts = [r for r in rows if r.get('actor') == 'kelvin-dashboard' and r.get('receipt') != r.get('decided_at')]
    waiting = summary(root)['pending']
    def stale(r, key='reminded_at'):
        try: return now - datetime.fromisoformat(r[key]) >= REMIND
        except (KeyError, ValueError, TypeError): return True
    # Kelvin may have answered on a page we cannot read: say so after an hour, then once a day.
    state_path = Path(root) / 'decisions' / '.pull-state.json'
    try: state = json.loads(state_path.read_text(encoding='utf-8'))
    except (OSError, ValueError): state = {}
    fresh = {} if not status.startswith('error') else {'since': state.get('since') or now.isoformat(), 'told': state.get('told')}
    def older(key, gap):
        try: return now - datetime.fromisoformat(fresh[key]) >= gap
        except (KeyError, ValueError, TypeError): return True
    broken = bool(fresh) and older('since', timedelta(hours=1)) and older('told', timedelta(days=1))
    if fresh != state: write(state_path, fresh)
    remind = any(stale(r) for r in waiting)
    late = [r for r in unshipped(root, now) if stale(r, 'late_told_at')]
    lines = [f"收到你答 D{r['n']}「{r['item']['title']}」：{label[r['action']]}。唔係你撳就即刻話我知。" for r in receipts]
    if remind:
        lines += [f'有 {len(waiting)} 件事等你決定：'] + [f"D{r['n']} {r['item']['title']}" for r in waiting] + [DASHBOARD]
    if late:
        lines += ['你批咗超過一日、但仲未上線（我會跟，你唔使做嘢）：'] + [f"D{r['n']} {r['item']['title']}" for r in late]
    if broken: lines += [f'收唔到你喺網站撳嘅答案（{status}）。如果你答咗，請直接同我講，例如「D1 得」或「D1 唔要」。']
    if not lines: return {'status': status, 'sent': False}
    result = send('\n'.join(lines))
    if not (isinstance(result, dict) and result.get('ok') and result.get('status') == 'sent'): return {'status': status, 'sent': False}
    if broken: write(state_path, {**fresh, 'told': now.isoformat()})
    with locked(root) as path:
        for group, key, value in ((receipts, 'receipt', None), (waiting if remind else [], 'reminded_at', now.isoformat()),
                                  (late, 'late_told_at', now.isoformat())):
            for r in group:
                row = read(path / f"D{r['n']}.json"); row[key] = value or r['decided_at']; write(path / f"D{r['n']}.json", row)
    return {'status': status, 'sent': True}


RANGE = re.compile(r'D(\d+)\s*(?:TO|-|–|—|~|至|到)\s*D(\d+)')
MAX_RANGE = 20


def quote_names(quote, n):
    """Quote names D<n> itself, or sits inside a clear 'D21 to D23' range (low→high, ≤20 items)."""
    q = quote.upper()
    if f'D{n}' in q.replace(' ', ''): return True
    for m in RANGE.finditer(q):
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo <= n <= hi and hi - lo + 1 <= MAX_RANGE: return True
    return False


def main():
    parser = argparse.ArgumentParser(); sub = parser.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('propose'); p.add_argument('--json', required=True); p.add_argument('--supersedes', type=int)
    sub.add_parser('list'); p = sub.add_parser('show'); p.add_argument('n', type=int)
    p = sub.add_parser('shipped'); p.add_argument('n', type=int); p.add_argument('commit')
    p = sub.add_parser('record'); p.add_argument('n', type=int); p.add_argument('action', choices=['yes', 'no', 'later']); p.add_argument('--digest', required=True); p.add_argument('--quote', required=True)
    sub.add_parser('pull'); sub.add_parser('unshipped')
    a = parser.parse_args(); root = control_root()
    if a.cmd == 'propose': result = propose(root, json.loads(a.json), supersedes=a.supersedes)
    elif a.cmd == 'list': result = summary(root)
    elif a.cmd == 'unshipped':
        next((root / 'decisions').iterdir(), None)      # 目錄唔見咗或者讀唔到就要報錯，唔准當冇嘢
        rows = unshipped(root)
        for r in rows: print(f"D{r['n']} {r['item']['title']}（{r.get('decided_at') or '時間不明'} 批准）")
        bad = summary(root)['errors']
        if bad: print('讀唔到：' + '、'.join(bad))
        raise SystemExit(2 if bad else 10 if rows else 0)
    elif a.cmd == 'show': result = read(root / 'decisions' / f'D{a.n}.json')
    elif a.cmd == 'shipped': result = mark_shipped(root, a.n, a.commit)
    elif a.cmd == 'record':
        if not quote_names(a.quote, a.n): parser.error(f'quote must name D{a.n}')
        result = decide(root, a.n, a.digest, a.action, 'kelvin-chat: ' + a.quote)
    else: result = pull(root)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__': main()
