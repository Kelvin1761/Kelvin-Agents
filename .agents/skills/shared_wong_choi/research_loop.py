"""Build an offline, review-only list of research leads; never judge or change models."""
import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')


def build_leads(hypotheses, knowledge, *, as_of, observed_at):
    """Observed-at is the known acquisition time of these exact input snapshots."""
    now = datetime.now(timezone.utc)
    if any(t.tzinfo is None for t in (as_of, observed_at)) or observed_at > as_of or as_of > now:
        raise ValueError('invalid snapshot availability time')
    leads = {}
    for row in hypotheses:
        domain = row.get('domain')
        if domain not in DOMAINS or row.get('state') != 'watching':
            continue
        try:
            born = date.fromisoformat(row['born'])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError('watching hypothesis has invalid birth date') from exc
        if born > as_of.date():
            raise ValueError('future hypothesis')
        fields = row.get('cohort')
        if not isinstance(fields, list) or not fields or not all(isinstance(f, str) and f.strip() for f in fields):
            continue
        identity = json.dumps([domain, sorted(set(fields)), row.get('direction')], ensure_ascii=False, separators=(',', ':'))
        key = hashlib.sha256(identity.encode()).hexdigest()
        entry = leads.setdefault(key, {'id': key, 'domain': domain, 'fields': sorted(set(fields)),
                                      'direction': row.get('direction'), 'source_ids': [],
                                      'status': 'unmapped', 'reason': '需要具體比較規則及完整 dev 資料；尚未評估'})
        entry['source_ids'].append(str(row.get('id', '')))
    references = []
    for item in knowledge:
        if item.get('domain') not in DOMAINS:
            raise ValueError('invalid knowledge domain')
        try:
            stamp = datetime.fromisoformat(item['observed_at'].replace('Z', '+00:00'))
            published = datetime.fromisoformat(item['published_at'].replace('Z', '+00:00')) if item.get('published_at') else None
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError('invalid knowledge timestamp') from exc
        if stamp.tzinfo is None or stamp > as_of or (published and (published.tzinfo is None or published > as_of)):
            raise ValueError('future or unzoned knowledge')
        references.append({k: item.get(k) for k in ('domain', 'url', 'observed_at', 'published_at', 'content_sha256', 'license')})
    for lead in leads.values():
        lead['source_ids'] = sorted(set(lead['source_ids']))
    references.sort(key=lambda x: json.dumps(x, sort_keys=True))
    return {'as_of': as_of.astimezone(timezone.utc).isoformat(), 'observed_at': observed_at.astimezone(timezone.utc).isoformat(),
            'research_only': True, 'leads': sorted(leads.values(), key=lambda x: x['id']),
            'knowledge_references': references, 'note': '外部資料只作參考；未執行 dev 篩選或判決。'}


def preflight(queue, fitted_by_domain, state, *, as_of, observed_at, rule=None):
    """Exploratory preflight only; date matching does not prove full dev or PIT.

    The caller must verify the acquisition time of the queue, packs and ledger.
    Use learning_prioritiser.load_fitted to validate frozen dev dates before calling.
    """
    import learning_prioritiser
    if (as_of.tzinfo is None or observed_at.tzinfo is None or observed_at > as_of
            or as_of > datetime.now(timezone.utc)):
        raise ValueError('invalid snapshot availability time')
    cleaned = []
    for original in queue:
        row = dict(original)
        try:
            stamp = datetime.fromisoformat(row['as_of'].replace('Z', '+00:00'))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError('invalid queue timestamp') from exc
        if stamp.tzinfo is None or stamp > as_of:
            raise ValueError('future or unzoned queue row')
        row.pop('priority_score', None)
        row.pop('diversity_excess', None)
        cleaned.append(row)
    ranked, diversity = learning_prioritiser.prioritise(cleaned, fitted_by_domain, state=state, rule=rule)
    return {'research_only': True, 'as_of': as_of.astimezone(timezone.utc).isoformat(),
            'queue': ranked, 'diversity': diversity, 'scorecard': learning_prioritiser.scorecard(ranked),
            'note': '預檢只供排序，並非正式判決；缺 dev pack 為 needs_data。'}


def daily_refresh(root, *, now=None, config=None):
    """Refresh research-only output; no formal dev verdicts are available yet.

    Config keys: queue, pack_dir, au_dev_dates, control_root, ledger,
    observed_at (timezone-aware ISO timestamp), optionally rule and knowledge.
    Input timestamps must describe when all supplied snapshots became available.
    """
    from collections import Counter, defaultdict
    from immutable_snapshot import bounded_regular_read
    from research_worklist import MAX_QUEUE_BYTES, MAX_ROWS
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now > datetime.now(timezone.utc):
        raise ValueError('invalid now')
    learning = root / 'learning'
    hypothesis_path = learning / 'hypotheses.jsonl'
    has_hypotheses = hypothesis_path.exists()
    hypotheses = []
    if has_hypotheses:
        # An empty local journal is valid. Never treat symlinks or special files as empty.
        if hypothesis_path.is_symlink() or not hypothesis_path.is_file():
            raise ValueError("invalid local hypothesis journal")
        if hypothesis_path.stat().st_size:
            for line in bounded_regular_read(hypothesis_path, MAX_QUEUE_BYTES).splitlines():
                if line.strip():
                    if len(hypotheses) >= MAX_ROWS:
                        raise ValueError("hypothesis batch exceeds inspection resource limit")
                    hypotheses.append(json.loads(line))
    knowledge = []
    if config and config.get('knowledge'):
        knowledge = json.loads(bounded_regular_read(Path(config['knowledge']), MAX_QUEUE_BYTES))
        if not isinstance(knowledge, list) or len(knowledge) > MAX_ROWS:
            raise ValueError("invalid knowledge batch")
    observed = now
    if config and config.get('observed_at'):
        observed = datetime.fromisoformat(config['observed_at'].replace('Z', '+00:00'))
    report = build_leads(hypotheses, knowledge, as_of=now, observed_at=observed)
    report['inputs'] = {'hypotheses': 'available' if has_hypotheses else 'missing',
                        'gap_report': 'missing', 'dev_preflight': 'not_configured'}
    gap_path = learning / 'gap_report.json'
    report['gaps'] = {}
    gap_usable = False
    if gap_path.exists():
        try:
            from hypothesis_factory import read_json_source
            # Verify and reuse these exact bytes, including for the staging factory.
            gap_bytes = bounded_regular_read(gap_path, MAX_QUEUE_BYTES)
            with tempfile.TemporaryDirectory(prefix='research-gap-') as directory:
                snapshot = Path(directory) / 'gap_report.json'
                snapshot.write_bytes(gap_bytes)
                source = read_json_source('au', 'gap_report', snapshot, as_of=now)
            gap_at = datetime.fromisoformat(source['as_of'].replace('Z', '+00:00'))
            if now - gap_at > timedelta(days=8):
                report['inputs']['gap_report'] = 'stale'
            else:
                gap_usable = True
                for domain in DOMAINS:
                    report['gaps'][domain] = source['data'].get('domains', {}).get(domain, {}).get('gaps', [])
                report['inputs']['gap_report'] = 'available'
        except (OSError, ValueError, TypeError, KeyError):
            report['inputs']['gap_report'] = 'invalid'
    counts = defaultdict(Counter)
    for row in hypotheses:
        source = row.get('source')
        source = source.get('kind', 'unknown') if isinstance(source, dict) else (source or 'unknown')
        state = row.get('state')
        if state in ('dev_supported', 'dev_rejected'):
            counts[source]['judged'] += 1
            if state == 'dev_supported':
                counts[source]['supported'] += 1
    report['source_scorecard'] = {key: {'judged': value['judged'], 'supported': value['supported'],
                                       'support_rate': value['supported'] / value['judged']}
                                  for key, value in sorted(counts.items())}
    # Smoothed historical rate is advisory only; never changes the frozen judge.
    by_id = {str(row.get('id', '')): row for row in hypotheses}
    for lead in report['leads']:
        sources = []
        for key in lead['source_ids']:
            source = by_id[key].get('source')
            sources.append(source.get('kind', 'unknown') if isinstance(source, dict) else (source or 'unknown'))
        lead['sources'] = sorted(set(sources))
        rates = [(counts[src]['supported'] + 1) / (counts[src]['judged'] + 2) for src in lead['sources']]
        lead['priority_hint'] = max(rates, default=0.5)
    report['leads'].sort(key=lambda row: (-row['priority_hint'], row['id']))
    try:
        import learning_decisions
        report['approved_research'] = learning_decisions.approved_research(root)
        report['approval_check'] = 'ok'
    except (OSError, ValueError, TypeError, KeyError) as exc:
        report['approved_research'] = []
        report['approval_check'] = 'error: ' + type(exc).__name__
    import research_screen
    queue_path = Path(config['queue']) if config and config.get('queue') else learning / 'hypothesis_queue.jsonl'
    if queue_path.exists():
        try:
            report['dev_screen'] = research_screen.screen(root, queue_path, as_of=now)
            report['inputs']['dev_preflight'] = 'blocked_no_verified_full_dev'
        except (OSError, ValueError, TypeError, KeyError) as exc:
            research_screen.record_failure(root, queue_path, as_of=now, reason=str(exc))
            report['dev_screen'] = {'status': 'invalid_input', 'reason': str(exc), 'evaluated': 0}
            report['inputs']['dev_preflight'] = 'invalid_input'
    else:
        identity = json.dumps({'hypotheses': hypotheses, 'knowledge': knowledge,
                               'gap': hashlib.sha256(gap_bytes).hexdigest() if gap_usable else None},
                              sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
        source_version = hashlib.sha256(identity).hexdigest()
        cached = research_screen.cached(root, source_version, as_of=now)
        if cached and 'factory' in cached:
            report['dev_screen'] = cached
            report['factory'] = cached['factory']
            report['inputs']['dev_preflight'] = 'blocked_no_verified_full_dev'
        else:
            # Isolate factory writes; inputs are local snapshots and no writer/network is used.
            import hypothesis_factory
            with tempfile.TemporaryDirectory(prefix='research-factory-') as folder:
                staging = Path(folder) / 'learning'
                staging.mkdir()
                if has_hypotheses:
                    (staging / 'hypotheses.jsonl').write_text(
                        ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in hypotheses), encoding='utf-8')
                if gap_usable:
                    (staging / 'gap_report.json').write_bytes(gap_bytes)
                factory = {}
                staged_queue = staging / 'hypothesis_queue.jsonl'
                for domain in DOMAINS:
                    result = hypothesis_factory.build_queue(Path(folder), domain, {'items': knowledge},
                                                            as_of=now, use_writer=False, limit=None, fitted=None)
                    factory[domain] = {'created': len(result['created']), 'rejected': len(result['rejected'])}
                    if ((staged_queue.exists() and staged_queue.stat().st_size > MAX_QUEUE_BYTES)
                            or sum(v['created'] for v in factory.values()) > MAX_ROWS):
                        raise ValueError("draft batch exceeds inspection resource limit")
                report['factory'] = factory
                if staged_queue.exists():
                    report['dev_screen'] = research_screen.screen(root, staged_queue, as_of=now,
                                                                    source_version=source_version, factory=factory)
                    report['inputs']['dev_preflight'] = 'blocked_no_verified_full_dev'
                else:
                    research_screen.record_failure(root, queue_path, as_of=now, reason='missing_queue')
                    report['dev_screen'] = {'status': 'missing_queue', 'evaluated': 0,
                                            'reason': 'factory produced no concrete drafts; full dev unavailable'}
    recorded = report['dev_screen'].get('screen_recorded_at')
    report['screen_reused'] = (datetime.fromisoformat(recorded.replace('Z', '+00:00')) < now
                               if recorded else None)
    report['nba_early_dev_coverage'] = {'status': 'not_configured'}
    if config and config.get('nba_early_dev_pack'):
        try:
            import research_nba_coverage
            report['nba_early_dev_coverage'] = research_nba_coverage.run(
                root, config['nba_early_dev_pack'], root, as_of=now)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            report['nba_early_dev_coverage'] = {'status': 'invalid_or_unavailable',
                                                'reason': f'{type(exc).__name__}: {exc}'}
    learning.mkdir(parents=True, exist_ok=True)
    output = learning / 'research_loop.json'
    payload = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n'
    fd, name = tempfile.mkstemp(dir=learning, prefix='.research-loop-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, output)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--hypotheses', type=Path, required=True)
    p.add_argument('--knowledge', type=Path, help='optional JSON list of offline metadata')
    p.add_argument('--as-of', required=True)
    p.add_argument('--observed-at', required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    if a.output.resolve() in {a.hypotheses.resolve(), a.knowledge.resolve() if a.knowledge else a.hypotheses.resolve()}:
        raise ValueError('output overwrites input')
    hypotheses = [json.loads(x) for x in a.hypotheses.read_text().splitlines() if x.strip()]
    knowledge = json.loads(a.knowledge.read_text()) if a.knowledge else []
    def parse(value):
        return datetime.fromisoformat(value.replace('Z', '+00:00'))
    report = build_leads(hypotheses, knowledge, as_of=parse(a.as_of), observed_at=parse(a.observed_at))
    payload = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n'
    a.output.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=a.output.parent, prefix='.research-loop-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, a.output)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    print(json.dumps({'leads': len(report['leads'])}))


if __name__ == '__main__':
    main()
