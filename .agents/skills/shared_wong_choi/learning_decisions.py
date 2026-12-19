"""Human decisions on evidence-bound research proposals; never alter models or verdicts."""
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
from datetime import date, datetime, timezone


def _rows(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def _candidate(root, row):
    ident = row.get('id')
    result = row.get('result')
    progress = row.get('progress')
    snap = row.get('evidence_snapshot')
    if (row.get('state') != 'supported' or row.get('merged_into') or
            not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', ident) or
            row.get('domain') not in ('au', 'hkjc', 'nba', 'tennis') or
            not isinstance(result, dict) or not isinstance(progress, dict) or not isinstance(snap, dict)):
        return None
    try:
        judged = date.fromisoformat(row['judged_at'])
        born = date.fromisoformat(row['born'])
        if judged <= born or judged > date.today():
            return None
        if row.get('expires_at') and date.fromisoformat(row['expires_at']) < date.today():
            return None
        ci = result['ci_pp']
        effect = result['effect_pp']
        if (not isinstance(ci, list) or len(ci) != 2 or
                any(type(x) not in (int, float) or not math.isfinite(x) for x in [*ci, effect]) or
                ci[0] <= effect or ci[0] > ci[1] or
                any(type(progress[k]) is not int or progress[k] < progress['need_' + k] for k in ('n', 'days'))):
            return None
        path = (root / snap['path']).resolve()
        path.relative_to(root.resolve())
        expected = snap['sha256']
        raw = path.read_bytes()
        if not re.fullmatch(r'[0-9a-f]{64}', expected) or hashlib.sha256(raw).hexdigest() != expected:
            return None
        sealed = json.loads(raw)
        if any(sealed.get(k) != row.get(k) for k in ('id', 'domain', 'born', 'cohort', 'direction', 'judged_at', 'result', 'progress')):
            return None
        if sealed.get('version') != 1 or not isinstance(sealed.get('rows'), list) or not sealed['rows']:
            return None
    except (KeyError, ValueError, TypeError, OSError):
        return None
    canonical = json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    selector = ident + '-' + digest[:16]
    return {'id': ident, 'selector': selector, 'digest': digest, 'title': row.get('title') or ident,
            'domain': row['domain'], 'evidence': {'judged_at': row['judged_at'], 'result': result,
                                                  'progress': progress, 'snapshot_sha256': expected},
            'recommendation': '批准後只進入獨立研究驗證／提案，不會部署或修改模型。',
            'approve_command': '/study yes ' + selector, 'reject_command': '/study no ' + selector}


def dashboard_summary(root):
    root = Path(root)
    learning = root / 'learning'
    rows = _rows(learning / 'hypotheses.jsonl')
    decisions = _rows(learning / 'research_decisions.jsonl')
    ids = [r.get('id') for r in rows]
    duplicates = {x for x in ids if ids.count(x) > 1}
    resolved_keys = {(r['id'], r['digest']) for r in decisions}
    pending = []
    for row in rows:
        candidate = _candidate(root, row)
        if candidate and candidate['id'] not in duplicates and (candidate['id'], candidate['digest']) not in resolved_keys:
            pending.append(candidate)
    return {'pending': pending, 'resolved': decisions[-50:][::-1]}


def decide(root, selector, action, *, actor):
    if action not in ('yes', 'no') or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}-[0-9a-f]{16}', selector):
        raise ValueError('invalid decision or selector')
    if not isinstance(actor, str) or not actor:
        raise ValueError('missing authenticated actor')
    root = Path(root)
    learning = root / 'learning'
    learning.mkdir(parents=True, exist_ok=True)
    # Same lock as the hypothesis judge prevents a change between check and decision.
    with (learning / 'hypotheses.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = learning / 'research_decisions.jsonl'
        decisions = _rows(path)
        prior = next((r for r in decisions if r.get('selector') == selector), None)
        if prior:
            if prior['action'] != action:
                raise ValueError('already decided')
            return prior
        candidate = next((r for r in dashboard_summary(root)['pending'] if r['selector'] == selector), None)
        if not candidate:
            raise ValueError('proposal missing, stale or ineligible')
        record = {**candidate, 'action': action, 'actor': actor,
                  'decided_at': datetime.now(timezone.utc).isoformat()}
        decisions.append(record)
        fd, name = tempfile.mkstemp(dir=learning, prefix='.research-decisions-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                for item in decisions:
                    f.write(json.dumps(item, ensure_ascii=False, allow_nan=False) + '\n')
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        return record


def approved_research(root):
    """Revalidate each accepted snapshot; queue only for separate future research."""
    root = Path(root)
    rows = _rows(root / 'learning' / 'hypotheses.jsonl')
    decisions = _rows(root / 'learning' / 'research_decisions.jsonl')
    by_id = {}
    for row in rows:
        by_id.setdefault(row.get('id'), []).append(row)
    output = []
    for decision in decisions:
        if decision.get('action') != 'yes':
            continue
        matches = by_id.get(decision.get('id'), [])
        candidate = _candidate(root, matches[0]) if len(matches) == 1 else None
        valid = bool(candidate and candidate['digest'] == decision.get('digest'))
        output.append({'id': decision.get('id'), 'domain': decision.get('domain'),
                       'digest': decision.get('digest'), 'decided_at': decision.get('decided_at'),
                       'status': 'blocked_full_dev_unverified' if valid else 'stale_or_invalid_evidence',
                       'evidence_verified': valid,
                       'reason': ('完整 dev、賽前來源及預登記規則未核實；不作統計判決' if valid else
                                  '原假設或封存證據已變更、失效或缺失')})
    return output


def proposal_text(candidate):
    evidence = candidate["evidence"]
    progress = evidence["progress"]
    low, high = evidence["result"]["ci_pp"]
    title = " ".join(str(candidate["title"]).split())[:160]
    return (f"待決定研究｜{candidate['domain'].upper()}\n{title}\n"
            f"新數據 {progress['days']} 日，共 {progress['n']} 個觀察。"
            f"方向差距嘅信賴區間為 {low:g} 至 {high:g} 個百分點。\n"
            "接受後會核對證據，排入研究。唔會改分、上線或落注。\n"
            f"版本 {candidate['digest'][:12]}")


def decide_button(root, callback, *, actor):
    """Resolve one short, version-bound Telegram button without trusting the display title."""
    match = re.fullmatch(r"study:(yes|no):([0-9a-f]{40})", callback)
    if not match:
        raise ValueError("invalid callback")
    action, digest = match.groups()
    summary = dashboard_summary(root)
    candidates = summary["pending"] + summary["resolved"]
    matches = [r for r in candidates if str(r.get("digest", "")).startswith(digest)]
    if len(matches) != 1:
        raise ValueError("stale or ambiguous proposal")
    return decide(root, matches[0]["selector"], action, actor=actor)
