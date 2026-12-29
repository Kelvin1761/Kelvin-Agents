#!/usr/bin/env python3
"""Colab 實驗索引；原始記錄仍係真源。"""
import argparse
import fcntl
import json
import re
import sqlite3
import sys
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from colab_diagnostics import redact, redact_errors

INDEX = Path(__file__).resolve().parents[2] / 'docs/experiments/INDEX.md'
MANUAL_LINKS = Path(__file__).resolve().parent / 'resources/colab_db_manual_links.json'
STATES = ('pending', 'running', 'done', 'failed')
UNRESOLVED_FOLLOWUPS = ('冇登記判決', '判唔到', '失敗未處理', '掛住', '等判')
MANUAL_UNVERIFIED = '已對照（未核實）'

def read(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError) as exc:
        print(f'讀唔到 {path}: {redact(str(exc))}', file=sys.stderr)
        return None

def rows(path):
    if not Path(path).exists():
        return []
    with sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
            return []
        return [redact_errors(json.loads(r[0])) for r in con.execute('SELECT data FROM jobs ORDER BY id')]

def index_entries():
    result = {}
    try:
        lines = INDEX.read_text(encoding='utf-8').splitlines()
    except (OSError, UnicodeError) as exc:
        print(f'讀唔到實驗索引: {redact(str(exc))}', file=sys.stderr)
        return None
    for line in lines:
        match = re.search(r'\[(EXP-(\d+)-(\d+))(?:\s+至\s+-(\d+))?\]\(([^)]+)\)', line)
        if not match:
            continue
        first, date, start, end, link = match.groups()
        parts = line.split('|')
        decision = parts[5].strip() if line.startswith('|') and len(parts) >= 7 else (line.split(' — ', 1)[1] if ' — ' in line else '')
        for number in range(int(start), int(end or start) + 1):
            ident = f'EXP-{date}-{number:0{len(start)}d}'
            result.setdefault(ident, {'link': 'docs/experiments/' + link, 'decision': decision if not end else ''})
    return result

def has_decision(decision):
    if re.search(r'等結果|未判|未完成|預先登記|收集中|進行中', decision): return False
    # PASS followed by a number is a power estimate, not a formal verdict.
    return bool(re.search(r'(?<![A-Za-z])(?:REJECT|KEEP|FAIL|BLOCK)(?:_[A-Za-z]+)?(?![A-Za-z])|(?<![A-Za-z])PASS(?![A-Za-z]|\s*[<>＜＞=＝≥≤]?\s*[\d.])|已判|不啟動|唔啟動|值得再驗|只留|已決定', decision, re.I))

def dimension_alias(dim):
    if isinstance(dim, dict) and isinstance(dim.get('round'), str) and isinstance(dim.get('dimension'), str):
        return f"dim-{dim['round']}-{dim['dimension']}"
    return None

def clean(s):
    s = str(s or '')
    return '' if re.search(r'(?:~/[^\s]+|(?<![0-9])/[^\s]+|[a-f0-9]{64}|Traceback)', s, re.I) else s[:300]

def manual_links():
    """讀人手對照表（單號 → 實驗／結論／後續）；讀唔到回 None 以免抹走舊紀錄。"""
    data = read(MANUAL_LINKS)
    if not isinstance(data, dict):
        return None
    jobs = {k: v for k, v in (data.get('jobs') or {}).items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(data.get('jobs'), dict) else {}
    prefixes = {k: v for k, v in (data.get('prefixes') or {}).items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(data.get('prefixes'), dict) else {}
    return {'jobs': jobs, 'prefixes': prefixes}

def lookup_manual(links, ident):
    """精確單號優先；冇先睇最長前綴。"""
    if not isinstance(links, dict) or not isinstance(ident, str):
        return None
    if ident in links.get('jobs', {}):
        return links['jobs'][ident]
    for prefix in sorted(links.get('prefixes', {}), key=len, reverse=True):
        if ident.startswith(prefix):
            return links['prefixes'][prefix]
    return None

def verdict_and_stale(row):
    follow = row.get('followup')
    manual = row.get('manual_link') if isinstance(row.get('manual_link'), dict) else None
    verdicts = re.findall(r'^\s*(?:v5\.2\s+)?判決[：:].*$', str(row.get('judge_text') or ''), re.M | re.I) if follow == '已判' else []
    # 已核實嘅人手對照（例如 EXP-20261226-10 確認結果）優先過較舊嘅維度自判／錯誤提示
    if manual and manual.get('verified') is True and manual.get('summary') and follow in ('已人手判', '維度自判'):
        verdict = manual['summary']
        stale = row.get('step_kind') in ('fix', 'read')
    else:
        verdict = verdicts[-1].strip() if verdicts else (row.get('exp_decision') if follow == '已人手判' else '')
        # read = 上游判決句後面有說明就分唔到類，所以有正式判決時佢嘅「冇過關判決」唔啱；冇正式判決先係純分析
        stale = follow in ('已判', '維度自判', '已人手判') and (row.get('step_kind') == 'fix' or (row.get('step_kind') == 'read' and bool(verdicts)))
    return verdict, stale

def output_exists(outputs):
    return [Path(o['path']).exists() if isinstance(o, dict) and isinstance(o.get('path'), str) and o['path'] else False for o in (outputs if isinstance(outputs, list) else [])]

def update(control, path=None, rebuild=False):
    path = Path(path or Path(control) / 'learning/colab_experiments.db')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _update(control, path, rebuild)

def _update(control, path, rebuild=False):
    control = Path(control)
    path = Path(path or control / 'learning/colab_experiments.db')
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        previous = {r['id']: r for r in rows(path)}
    except sqlite3.DatabaseError as exc:
        if isinstance(exc, sqlite3.OperationalError) or not any(x in str(exc).lower() for x in ('malformed', 'not a database', 'database disk image is malformed')):
            raise
        # Preserve the corrupt database for forensic recovery. Never overwrite an earlier backup.
        n = 1
        while path.with_name(path.name + f'.corrupt-{n}').exists():
            n += 1
        path.rename(path.with_name(path.name + f'.corrupt-{n}'))
        previous = {}
        print('資料庫損壞，已保留副本；無法恢復已消失嘅原始記錄', file=sys.stderr)
    for row in previous.values():
        row['source_missing'] = True
        row['output_exists'] = output_exists(row.get('outputs'))
    queue = control / 'colab_queue'
    judge_refs = {}
    for state_path in sorted((queue / 'judges').glob('*/state.json')):
        state = read(state_path)
        args = state.get('args') if isinstance(state, dict) else None
        if not state_path.parent.name.startswith('.') and isinstance(args, list) and all(isinstance(a, str) for a in args):
            for ref in re.findall(r'\{result:([^{}]+)\}', ' '.join(args)):
                judge_refs.setdefault(ref, state_path)
    next_data = read(control / 'learning/colab_next_steps.json') or {}
    items = next_data.get('items', []) if isinstance(next_data, dict) else []
    if not isinstance(items, list): items = []
    steps = {}
    for item in sorted((x for x in items if isinstance(x, dict) and isinstance(x.get('id'), str)), key=lambda x: str(x.get('at', '')), reverse=True):
        steps.setdefault(item['id'], item)
    dims = {}
    for p in sorted((control / 'learning/dimension_checks').glob('*_daily/*/*.json')):
        d = read(p)
        if isinstance(d, dict) and isinstance(d.get('job'), str) and d['job']:
            dims[d['job']] = d
            if dimension_alias(d):
                alias = dimension_alias(d)
                if alias != d['job'] and alias in steps:
                    steps[d['job']] = steps.pop(alias)
    exp_index = index_entries()
    manual_map = manual_links()
    sources = [(state, p, None) for state in STATES for p in sorted((queue / state).glob('*.json'))]
    present = {p.stem for _, p, _ in sources}
    for ident, old in previous.items():
        if ident not in present:
            sources.append((old.get('state', 'done'), queue / old.get('state', 'done') / (ident + '.json'), old))
    for state, p, retained in sources:
            job = read(p) if retained is None else {**retained, 'args': retained.get('args') or {}, 'status': retained.get('job_status'), 'cancelled': retained.get('cancelled')}

            if not isinstance(job, dict) or not job.get('id'):
                if p.stem in previous:
                    previous[p.stem]['source_missing'] = False
                continue
            ident = job['id']
            if not isinstance(ident, str) or not isinstance(job.get('args') or {}, dict) or not isinstance(job.get('charges') or [], list) or not isinstance(job.get('outputs') or [], list):
                print(f'單格式錯誤: {p}', file=sys.stderr)
                continue
            old = previous.get(ident, {})
            try:
                judge_path = queue / 'judges' / ident / 'state.json'
                if not judge_path.exists(): judge_path = judge_refs.get(ident, judge_path)
                judge = read(judge_path) if judge_path.exists() else old.get('judge', {})
                if not isinstance(judge, dict): judge = old.get('judge') or {}
                text_path = judge_path.parent / 'output.txt'
                try: judge_text = text_path.read_text(encoding='utf-8') if text_path.exists() else judge.get('text', '')
                except (OSError, UnicodeError): judge_text = judge.get('text', '')
                title = str(job.get('title') or (job.get('args') or {}).get('title') or '')
                match = re.search(r'EXP-\d+-\d+', title)
                manual = lookup_manual(manual_map, ident) if manual_map is not None else (old.get('manual_link') if isinstance(old.get('manual_link'), dict) else None)
                exp = match.group() if match else ((manual.get('exp') or None) if manual else None)
                entry = exp_index.get(exp, {}) if exp_index is not None else {'link': old.get('exp_link'), 'decision': old.get('exp_decision', '')}
                exp_link = (manual.get('exp_link') or entry.get('link')) if manual else entry.get('link')
                decision = (manual.get('summary') or entry.get('decision', '')) if manual and manual.get('verified') is True else entry.get('decision', '')
                status = judge.get('status')
                dim = dims.get(ident) or old.get('dimension')
                if job.get('superseded_by') or status == 'superseded': follow = '已被取代'
                elif status == 'waiting' and (state == 'failed' or job.get('cancelled') or job.get('status') == 'cancelled' or any((queue / 'failed' / f'{ref}.json').exists() for ref in [judge_path.parent.name, *re.findall(r'\{result:([^{}]+)\}', ' '.join(a for a in (judge.get('args') or []) if isinstance(a, str)))])): follow = '掛住'
                elif status == 'judged': follow = '已判'
                elif dim and dim.get('status') == 'failed': follow = '判唔到'
                elif state == 'failed' or job.get('cancelled') or job.get('status') == 'cancelled': follow = '失敗未處理'
                elif dim and dim.get('conclusion'): follow = '維度自判'
                elif status == 'error' and has_decision(decision): follow = '已人手判'
                elif status == 'error': follow = '判唔到'
                elif status == 'waiting': follow = '等判'
                else: follow = '冇登記判決'
                # 只喺未判／失敗／冇登記時補狀態；保留已被取代、已判、維度自判嘅原分類
                if manual and follow in UNRESOLVED_FOLLOWUPS:
                    follow = '已人手判' if manual.get('verified') is True else MANUAL_UNVERIFIED
                charges = job.get('charges') or []
                args = job.get('args') or {}
                outputs = job.get('outputs') or []
                step = steps.get(ident, {}) if follow != '已被取代' else {}
                stale_step = follow in ('已判', '維度自判', '已人手判') and (step.get('next') if step else old.get('step_kind')) == 'fix'
                if stale_step: step = {}
                manual_note = manual.get('followup_note') if manual and (manual.get('verified') is True or follow == MANUAL_UNVERIFIED) else ''
                next_step_text = manual_note if manual_note else (('；'.join(dict.fromkeys(filter(None, (step.get('next_text'), step.get('step'))))) if step else old.get('next_step', '')) if follow != '已被取代' and not stale_step else '')
                previous[ident] = {'id': ident, 'title': title, 'domain': args.get('domain') or ('hkjc' if re.search(r'\bHKJC\b|港馬|香港', title, re.I) else ''), 'exp': exp,
                    'exp_link': exp_link, 'exp_decision': decision, 'manual_link': manual, 'state': state, 'followup': follow,
                    'started': job.get('started'), 'gpu': ', '.join(dict.fromkeys(str(c.get('gpu')) for c in charges if isinstance(c, dict) and c.get('gpu'))) or args.get('gpu'),
                    'seconds': sum(c.get('seconds', 0) or 0 for c in charges if isinstance(c, dict)),
                    'cu': 0}
                row = previous[ident]
                row.update(cu=sum(c.get('cu', 0) or 0 for c in charges if isinstance(c, dict)), args=args,
                           attempts=job.get('attempts'), charges=charges, hashes=job.get('hashes'), dir_manifest=job.get('dir_manifest'), outputs=outputs,
                           output_exists=output_exists(outputs),
                           error=job.get('error'), superseded_by=job.get('superseded_by'), judge=judge, dimension=dim,
                           job_status=job.get('status'), cancelled=job.get('cancelled'),
                           judge_text=judge_text or (dim or {}).get('conclusion', '') or old.get('judge_text', ''),
                           meaning='' if (follow == '已被取代' or stale_step or (manual and manual.get('verified') is True)) else (step.get('meaning') or old.get('meaning', '')),
                           next_step=next_step_text,
                           step_kind=None if manual_note else (step.get('next') if step else (None if stale_step else old.get('step_kind'))), source_missing=retained is not None)
                if verdict_and_stale(row)[1]:
                    row.update(meaning='', next_step=manual_note or '', step_kind=None)
            except (TypeError, ValueError, AttributeError, KeyError, OverflowError) as exc:
                print(f'單格式錯誤: {p}: {redact(str(exc))}', file=sys.stderr)
                if old:
                    previous[ident] = old
                else:
                    previous.pop(ident, None)

    with sqlite3.connect(path) as con:
        con.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, data TEXT NOT NULL)')
        if rebuild:
            con.execute('DELETE FROM jobs')
        con.executemany('INSERT OR REPLACE INTO jobs VALUES (?, ?)', [(k, json.dumps(redact_errors(v), ensure_ascii=False, sort_keys=True)) for k,v in previous.items()])
    return len(previous)

def export(path):
    all_rows = rows(path)
    safe = ('id', 'title', 'domain', 'exp', 'state', 'followup', 'started', 'cu', 'source_missing')
    ordered = sorted(all_rows, key=lambda x: str(x.get('started') or ''), reverse=True)
    result = []
    for r in ordered[:60]:
        item = {k: r.get(k) for k in safe}
        for key in ('id', 'title', 'domain', 'exp', 'state', 'followup'):
            item[key] = clean(item[key])
        started = r.get('started')
        if isinstance(started, (int, float)):
            try: item['started'] = datetime.fromtimestamp(started, ZoneInfo('Australia/Sydney')).date().isoformat()
            except (OverflowError, OSError, ValueError): item['started'] = ''
        else: item['started'] = clean(started)[:10]
        follow = r.get('followup')
        manual = r.get('manual_link') if isinstance(r.get('manual_link'), dict) else None
        manual_summary = manual.get('summary') if manual and (manual.get('verified') is True or follow == MANUAL_UNVERIFIED) else None
        manual_note = manual.get('followup_note') if manual and (manual.get('verified') is True or follow == MANUAL_UNVERIFIED) else None
        result_text = follow if follow == '已被取代' else (r.get('judge_text') if follow == '已判' else None) or manual_summary or (r.get('judge_text') if follow == '維度自判' else None) or (r.get('exp_decision') if follow == '已人手判' else None) or r.get('meaning') or follow
        verdict, stale = verdict_and_stale(r)
        if verdict: result_text = verdict
        step = '' if follow == '已被取代' else (manual_note if manual_note else ('' if stale else r.get('next_step')))
        item.update(result=clean(result_text), next_step=clean(step))
        result.append(item)
    return {'rows': result, 'counts': dict(Counter(r['followup'] for r in all_rows))}

def main():
    import codex_delegate
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('update').add_argument('--rebuild', action='store_true'); listing = sub.add_parser('list'); listing.add_argument('--domain'); listing.add_argument('--todo', action='store_true')
    sub.add_parser('show').add_argument('query'); sub.add_parser('search').add_argument('query'); sub.add_parser('export-json')
    a = p.parse_args(); root = codex_delegate.control_root(); path = root / 'learning/colab_experiments.db'
    if a.command == 'update': print(f'已更新 {update(root, path, rebuild=a.rebuild)} 張'); return
    if a.command == 'export-json': print(json.dumps(export(path), ensure_ascii=False)); return
    data = rows(path)
    if a.command == 'list':
        data = [r for r in data if (not a.domain or r.get('domain') == a.domain) and (not a.todo or r.get('followup') not in ('已判', '維度自判', '已人手判', '已被取代'))]
        data = [{k: r.get(k) for k in ('id', 'title', 'domain', 'exp', 'followup')} for r in data]
    elif a.command == 'show': data = [r for r in data if a.query in (r.get('id'), r.get('exp'))]
    else: data = [r for r in data if a.query.casefold() in json.dumps(r, ensure_ascii=False).casefold()]
    print(json.dumps(data, ensure_ascii=False, indent=2))

if __name__ == '__main__': main()
