"""Stage preregistration drafts in the existing hypothesis ledger.

Drafts are explicitly not approved for judging or arm registration. Sources are
untrusted data; this module neither executes them nor treats them as prompts.
"""
from __future__ import annotations
from datetime import date, datetime, timezone, timedelta
import fcntl
import hashlib
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo
import tempfile

import review_ai
from learning_chain import canonical, fsync_dir

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')
SOURCE_KINDS = frozenset(('knowledge', 'gap_report', 'field_health', 'investigator', 'miss_autopsy', 'forward_board'))
REQUIRED = ('title', 'cohort', 'direction', 'baseline', 'metric', 'power', 'fold', 'seed', 'stopping', 'family')


def collect_sources(domain, sources, *, as_of):
    """Accept explicit, timestamped source envelopes; never infer unknown dates."""
    if domain not in DOMAINS or as_of.tzinfo is None:
        raise ValueError('invalid domain or as-of')
    result, seen = [], set()
    for item in sources:
        if item.get('kind') not in SOURCE_KINDS or item.get('domain') != domain:
            raise ValueError('unknown source or domain')
        try:
            stamp = datetime.fromisoformat(item['as_of'].replace('Z', '+00:00'))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError('source needs as-of timestamp') from exc
        if stamp.tzinfo is None or stamp > as_of:
            raise ValueError('future or unzoned source')
        if not isinstance(item.get('data'), (dict, list, str)):
            raise ValueError('invalid source data')
        digest = hashlib.sha256(canonical(item['data']).encode()).hexdigest()
        if item.get('sha256') != digest:
            raise ValueError('source digest mismatch')
        key = (item['kind'], digest)
        if key not in seen:
            seen.add(key)
            result.append(dict(item))
    return result


def preregister(root, domain, proposal, sources, *, as_of, born=None):
    """Store a fully specified draft; no L3 judgment or L4 registration occurs."""
    if domain not in DOMAINS or as_of.tzinfo is None:
        raise ValueError('invalid domain or as-of')
    now = datetime.now(timezone.utc)
    if as_of > now:
        raise ValueError('future as-of')
    local_today = now.astimezone(ZoneInfo('Asia/Hong_Kong' if domain == 'hkjc' else 'Australia/Sydney')).date()
    birth = born or local_today
    if not isinstance(birth, date) or isinstance(birth, datetime) or birth != local_today:
        raise ValueError('invalid birth date')
    sources = collect_sources(domain, sources, as_of=as_of)
    if not sources:
        raise ValueError('at least one source required')
    if any(key not in proposal or proposal[key] is None or proposal[key] == '' for key in REQUIRED):
        raise ValueError('missing preregistration field')
    if (not isinstance(proposal['cohort'], list) or not proposal['cohort'] or
        any(not isinstance(c, str) or not c.strip() for c in proposal['cohort']) or
        proposal['direction'] not in ('model_over', 'model_under') or
        type(proposal['seed']) is not int or proposal['seed'] < 0 or
        any(not isinstance(proposal[k], str) or not proposal[k].strip()
            for k in ('title', 'baseline', 'metric', 'power', 'fold', 'stopping', 'family'))):
        raise ValueError('invalid preregistration fields')
    identity = review_ai.mechanism_key(domain, proposal['cohort'], proposal['direction'])
    ledger = Path(root) / 'learning' / 'hypotheses.jsonl'
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = [json.loads(line) for line in ledger.read_text(encoding='utf-8').splitlines() if line.strip()] if ledger.exists() else []
        for row in rows:
            if (row.get('domain') == domain and row.get('state') in ('watching', 'covered', 'pending_review')
                    and not row.get('merged_into') and review_ai.mechanism_key(domain, row.get('cohort') or [], row.get('direction')) == identity):
                return row, False
        key = hashlib.sha256(canonical([domain, list(identity[1]), identity[2], birth.isoformat()]).encode()).hexdigest()[:20]
        row = {'id': 'H-v2-' + key, 'domain': domain, 'born': birth.isoformat(),
               'source_day': as_of.date().isoformat(), 'source': 'v2-preregistration', 'state': 'pending_review',
               **{k: proposal[k] for k in REQUIRED}, 'as_of': as_of.astimezone(timezone.utc).isoformat(),
               'sources': [{'kind': s['kind'], 'as_of': s['as_of'], 'sha256': s['sha256'],
                            'url': s.get('url')} for s in sources],
               'note': '待獨立審核；失手體檢只用作產生假設；不可自動入分或判決'}
        if any(r.get('id') == row['id'] for r in rows):
            raise ValueError('hypothesis ID collision')
        rows.append(row)
        fd, name = tempfile.mkstemp(dir=ledger.parent, prefix='.hypotheses.')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                for entry in rows:
                    f.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + '\n')
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, ledger)
            fsync_dir(ledger.parent)
        finally:
            if os.path.exists(name):
                os.unlink(name)
    return row, True


def read_json_source(domain, kind, path, *, as_of):
    """Wrap an existing timestamped JSON artifact for collect_sources().

    Callers supply the actual source path; unrecognised/missing timestamps are
    rejected instead of manufacturing a historical availability date.
    """
    if kind not in SOURCE_KINDS or domain not in DOMAINS:
        raise ValueError('invalid source')
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('source must be an object')
    if data.get('domain') not in (None, domain):
        raise ValueError('source domain mismatch')
    stamp = data.get('generated_at') or data.get('updated_at') or data.get('observed_at')
    envelope = {'kind': kind, 'domain': domain, 'as_of': stamp, 'data': data,
                'sha256': hashlib.sha256(canonical(data).encode()).hexdigest()}
    return collect_sources(domain, [envelope], as_of=as_of)[0]


def build_queue(root, domain, ingest_result, *, as_of, use_writer=False):
    """Create review-only drafts from the existing ledger and gap report.

    External documents are referenced by hash only: their text is never a prompt.
    This is a proposal queue, not the formal preregistration or judgment ledger.
    """
    if domain not in DOMAINS or as_of.tzinfo is None or as_of > datetime.now(timezone.utc):
        raise ValueError('invalid domain or as-of')
    root = Path(root)
    learning = root / 'learning'
    ledger = learning / 'hypotheses.jsonl'
    gap_path = learning / 'gap_report.json'
    existing = [json.loads(line) for line in ledger.read_text(encoding='utf-8').splitlines() if line.strip()] if ledger.exists() else []
    gap = read_json_source(domain, 'gap_report', gap_path, as_of=as_of) if gap_path.exists() else None
    references = []
    for item in ingest_result.get('items', []):
        if item.get('domain') != domain:
            continue
        try:
            observed = datetime.fromisoformat(item['observed_at'].replace('Z', '+00:00'))
            published = datetime.fromisoformat(item['published_at'].replace('Z', '+00:00')) if item.get('published_at') else None
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError('invalid knowledge timestamp') from exc
        if observed.tzinfo is None or observed > as_of or (published and (published.tzinfo is None or published > as_of)):
            raise ValueError('future or unzoned knowledge')
        references.append({k: item.get(k) for k in ('url', 'published_at', 'observed_at', 'license', 'content_sha256')})
    candidates = []
    if gap:
        for item in gap['data'].get('domains', {}).get(domain, {}).get('gaps', []):
            field = item.get('field')
            if not isinstance(field, str) or not field.strip():
                continue
            candidates.append({'hypothesis': f'改善 {field} 賽前可用資料的填充率', 'fields': [field],
                               'direction': 'increase', 'baseline': '現有資料管道，以同一批全歷史 dev 記錄計算',
                               'metric': '賽前可用欄位填充率',
                               'decision_rule': '候選填充率高於同樣本基準，且無賽後資料洩漏；否則不通過',
                               'source': {'kind': 'gap_report', 'as_of': gap['as_of'], 'sha256': gap['sha256']}})
    for row in existing:
        fields = row.get('cohort')
        if row.get('domain') != domain or row.get('state') != 'watching' or not isinstance(fields, list) or not fields or not all(isinstance(x, str) and x.strip() for x in fields):
            continue
        if row.get('direction') not in ('model_over', 'model_under'):
            continue
        try:
            born = date.fromisoformat(row['born'])
        except (KeyError, TypeError, ValueError):
            continue
        if born > as_of.date():
            continue
        candidates.append({'hypothesis': row.get('title') or '既有觀察假設', 'fields': fields,
                           'direction': row['direction'], 'baseline': '現有凍結模型',
                           'metric': '組別預測與實際結果的偏差',
                           'decision_rule': '必須先由獨立審核確定效應門檻、功效及驗證方法；未確定前不可判決',
                           'source': {'kind': 'hypothesis_ledger', 'id': row.get('id'), 'born': row['born']}})
    writer_result = None
    if use_writer:
        # Supply only controlled metadata, never external webpage text or ledger prose.
        safe_review = {'summary': {'candidate_count': len(candidates), 'knowledge_count': len(references)}, 'cohorts': []}
        with tempfile.TemporaryDirectory(prefix='hypothesis-review-') as folder:
            path = Path(folder) / 'review.json'
            path.write_text(json.dumps(safe_review, ensure_ascii=False), encoding='utf-8')
            writer_result, writer_error = review_ai.run_gemini(domain, path)
        if not writer_result:
            writer_result = review_ai._python_fallback_review(domain, safe_review)
            writer_result['_error'] = writer_error
    learning.mkdir(parents=True, exist_ok=True)
    queue = learning / 'hypothesis_queue.jsonl'
    created = []
    with (learning / 'hypothesis_queue.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = [json.loads(line) for line in queue.read_text(encoding='utf-8').splitlines() if line.strip()] if queue.exists() else []
        for candidate in candidates:
            identity = review_ai.mechanism_key(domain, candidate['fields'], candidate['direction'])
            duplicate = False
            for row in rows:
                try:
                    stamp = datetime.fromisoformat(row['as_of'].replace('Z', '+00:00'))
                    same = review_ai.mechanism_key(row['domain'], row['fields'], row['direction']) == identity
                except (KeyError, TypeError, ValueError):
                    raise ValueError('invalid existing queue row')
                if stamp.tzinfo is None or stamp > as_of:
                    raise ValueError('future or unzoned queue row')
                if same and as_of - stamp < timedelta(days=30):
                    duplicate = True
                    break
            if duplicate:
                continue
            key = hashlib.sha256(canonical([identity, as_of.isoformat()]).encode()).hexdigest()[:20]
            new = {'id': 'HQ-' + key, 'domain': domain, 'as_of': as_of.astimezone(timezone.utc).isoformat(),
                   'state': 'pending_review', 'dev_window': '全歷史 dev，依現有分區規則；不包括 holdout',
                   'knowledge_references': references, **candidate}
            rows.append(new)
            created.append(new)
        if created:
            fd, name = tempfile.mkstemp(dir=learning, prefix='.hypothesis_queue.')
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as out:
                    for row in rows:
                        out.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(name, queue)
                fsync_dir(learning)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
    return {'created': created, 'skipped_sources': ingest_result.get('errors', []), 'writer': writer_result}


def run(root, domain, *, knowledge_root=None, sources_path=None, as_of=None, use_writer=False):
    """Collect configured sources and stage suggestions for one domain."""
    import knowledge_ingest
    as_of = as_of or datetime.now(timezone.utc)
    options = {'root': knowledge_root, 'now': as_of}
    if sources_path is not None:
        options['sources_path'] = sources_path
    result = knowledge_ingest.collect(domain, **options)
    return build_queue(root, domain, result, as_of=as_of, use_writer=use_writer)
