"""Build confirmation drafts from existing local evidence. Never register or run them."""
import hashlib
import json
from pathlib import Path
import re
import sys

import colab_queue as queue
import weekly_scorecard
from gap_report import watching


def fingerprint(shas):
    """輸入資料指紋：只睇 CSV 內容（sha256 排序），同種子帳一樣。"""
    return hashlib.sha256(json.dumps(sorted(shas)).encode()).hexdigest()


def input_seal(row):
    paths, seal = row.get('input'), row.get('input_sha256')
    if (isinstance(paths, list) and paths and all(isinstance(p, str) and p for p in paths)
            and isinstance(seal, dict) and len(set(paths)) == len(paths) and set(paths) == set(seal)
            and all(isinstance(v, str) and re.fullmatch('[0-9a-f]{64}', v) for v in seal.values())):
        return seal
    return None


def dimension_evidence(path, domain, row):
    """Join the daily result to the input manifest frozen for this exact round."""
    mark = path.parent / '_round.json'
    if not mark.is_file():
        return row
    try:
        cfg = json.loads(weekly_scorecard.read(mark)['cfg'])
        if (cfg.get('platform', 'hkjc') != domain or cfg['round'] != path.parent.name
                or cfg['engine'] != row.get('engine') or row.get('dimension') not in cfg['order']):
            return {**row, 'problem': '結果同輪次登記矛盾'}
        sealed = {str(Path(cfg['table']) / p): sha for p, sha in cfg['files'].items() if p == Path(p).name}
        if (len(sealed) != len(cfg['files'])
                or (('input' in row or 'input_sha256' in row) and input_seal(row) != sealed)):
            return {**row, 'problem': '結果同輪次嘅輸入封印矛盾'}
        return {**row, 'input': list(sealed), 'input_sha256': sealed}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {**row, 'problem': '輪次封印損壞或欠欄位'}


def sources(control):
    learning = control / 'learning'
    for row in watching(control, full=True):
        yield 'hypothesis', row.get('domain'), row.get('id'), row.get('dimension') or row.get('id'), row.get('title'), row
    gap = learning / 'gap_report.json'
    report = weekly_scorecard.read(gap)
    domains = report.get('domains') if isinstance(report, dict) else None
    if not isinstance(domains, dict):
        if gap.exists():
            print('舊判決來源 gap_report.json 讀唔到', file=sys.stderr)
        domains = {}
    for domain in weekly_scorecard.DOMAINS:
        box = domains.get(domain)
        for row in weekly_scorecard.listed(box.get('old_rejects')) if isinstance(box, dict) else []:
            yield 'old_reject', domain, row.get('id'), row.get('id'), row.get('text'), row
        for path in sorted((learning / 'dimension_checks' / (domain + '_daily')).glob('*/[!_.]*.json')):
            row = weekly_scorecard.read(path)
            if not isinstance(row, dict):
                print(f'維度結果讀唔到：{path}', file=sys.stderr)
                continue
            if row.get('status') != 'candidate':
                continue
            evidence = dimension_evidence(path, domain, row)
            passed = row.get('passed')
            if not isinstance(passed, list) or not passed or not all(isinstance(q, str) for q in passed):
                yield 'dimension', domain, str(path.relative_to(learning)), path.stem, None, {**evidence, 'problem': '維度結果欠通過項目'}
                continue
            checks = row.get('checks')
            for question in passed:
                check = checks.get(question) if isinstance(checks, dict) else None
                if (row.get('round') != path.parent.name or row.get('dimension') != path.stem
                        or not isinstance(check, dict) or check.get('passes') is not True):
                    item = {**evidence, 'problem': '維度結果同通過項目矛盾'}
                else:
                    item = evidence
                yield 'dimension', domain, str(path.relative_to(learning)), path.stem, question, item


def refresh(control, opened, *, write=True):
    """Caller holds .supply.lock when writing. Preserve manually added fields and registered topics."""
    path = control / 'learning/colab_backlog.json'
    exists = path.exists()
    original = json.loads(path.read_text()) if exists else {'version': 1, 'items': []}
    def managed(row):
        return (isinstance(row, dict) and isinstance(row.get('id'), str) and row.get('origin') == 'research_supply'
                and row.get('state') in ('draft', 'needs_input'))

    items = [r for r in original['items'] if not managed(r)]
    waiting = [r for r in original.get('needs_input', []) if not managed(r)]
    generated = {r['id']: r for r in original['items'] + original.get('needs_input', []) if managed(r)}
    seen = {r['id'] for r in items + waiting if isinstance(r, dict) and isinstance(r.get('id'), str)}
    known = set(opened)
    for row in items:
        seal = input_seal(row) if isinstance(row, dict) and row.get('kind') == 'confirm' else None
        if seal and all(isinstance(row.get(k), str) for k in ('domain', 'dimension', 'question')):
            known.add((row.get('domain'), row.get('dimension'), row.get('question'), fingerprint(seal.values())))
    digests = {}
    for source, domain, ref, dim, question, row in sources(control):
        if domain not in weekly_scorecard.DOMAINS:
            print(f'候選來源欠有效旺財：{source} {ref}', file=sys.stderr)
            continue
        key = [source, domain, ref, dim, question]
        ident = 'draft-' + hashlib.sha256(json.dumps(key).encode()).hexdigest()[:24]
        if ident in seen:
            continue
        seen.add(ident)
        previous = generated.pop(ident, {})
        draft = dict(previous, id=ident, origin='research_supply', source=source, reference=ref,
                     domain=domain, dimension=dim, question=question, kind='confirm')
        draft.pop('reason', None)
        if previous.get('seal_source') == 'source':
            for field in ('input', 'input_sha256', 'seal_source'):
                draft.pop(field, None)
        supplied = 'input' in row or 'input_sha256' in row
        seal = input_seal(row if supplied else draft)
        problem = row.get('problem') or ('來源類型同確認題矛盾' if row.get('kind', 'confirm') != 'confirm' else '')
        if not all(isinstance(x, str) and x.strip() for x in (ref, dim, question)):
            problem = problem or '來源欠編號、維度或問題'
        if row.get('domain', domain) != domain:
            problem = '來源旺財同題目矛盾'
        if seal:
            draft.update(input=list(seal), input_sha256=seal, seal_source='source' if supplied else 'supplement')
            topic = (domain, dim, question, fingerprint(seal.values()))
            if not problem and topic in known:
                continue
            for name, sha in seal.items():
                try:
                    file = Path(name)
                    if file.is_symlink() or not file.name.lower().endswith(('.csv', '.csv.gz')):
                        raise ValueError('要原裝 CSV 輸入檔')
                    if name not in digests:
                        digests[name] = queue.colab_job.inspect_file(file)['sha256']
                except (ValueError, OSError) as exc:
                    problem = problem or f'輸入無法核實：{exc}'
                    break
                if digests[name] != sha:
                    problem = problem or '輸入內容同來源封印不符'
                    break
        if problem or not seal:
            waiting.append(dict(draft, state='needs_input', reason=problem or '欠完整輸入同來源指紋'))
        else:
            items.append(dict(draft, state='draft'))
            known.add(topic)
    for row in generated.values():
        if row.get('id') not in seen:
            waiting.append(dict(row, state='needs_input', reason='今次來源冇呢條線索'))
    updated = {**original, 'items': items, 'needs_input': waiting}
    if write and (waiting or items != original['items'] or 'needs_input' in original) and updated != original:
        if path.exists() != exists or (exists and json.loads(path.read_text()) != original):
            raise ValueError('候選清單同時被修改，下輪再試')
        path.parent.mkdir(parents=True, exist_ok=True)
        queue.atomic(path, updated)
    return sum(isinstance(r, dict) and r.get('origin') == 'research_supply' and r.get('state') == 'draft'
               for r in items), len(waiting)
