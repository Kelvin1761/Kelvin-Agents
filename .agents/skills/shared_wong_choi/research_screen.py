"""Bounded offline intake for research drafts. No statistical verdict is issued.

The current racing pack builders explicitly state that race completeness and
point-in-time provenance are unverified. Until those protections exist, all
formal historical-dev screening is blocked, including sealed date-only packs.
"""
import hashlib
import os
import re
import stat
import tempfile
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import dev_judge
import research_counts
from learning_chain import Chain, atomic_replace, fsync_dir

MAX_ROW_BYTES = 4 * 1024 * 1024
PAGE_ROWS = 500
INLINE_BYTES = 32 * 1024


def _code_hash():
    import hypothesis_factory
    import learning_specificity
    import lord
    code_paths = [Path(__file__), Path(__file__).with_name('research_loop.py'), Path(dev_judge.__file__), Path(hypothesis_factory.__file__),
                  Path(learning_specificity.__file__), Path(lord.__file__),
                  Path(__file__).with_name('research_worklist.py'), Path(research_counts.__file__),
                  Path(__file__).parent / 'resources' / 'learning_field_catalogue.json']
    return hashlib.sha256(b''.join(p.read_bytes() for p in code_paths)).hexdigest()


def _outcomes(rows, seen):
    for row in dev_judge.triage(rows):
        identity = row['id']
        if identity in seen:
            raise ValueError("duplicate queue identity across pages")
        seen.add(identity)
        if row.get("state") == "queued":
            status = "blocked_full_dev_unverified"
            reason = "race-level full-history coverage and point-in-time provenance not verified"
        elif row.get("state") == "pending_pack":
            status = "blocked_no_dev_adapter"
            reason = row.get("dev_blocker")
        else:
            status = "pending_review"
            reason = row.get("dev_blocker") or "requires independent preregistration and review"
        yield {key: row.get(key) for key in ("id", "domain", "field", "condition", "direction", "source")} | {
            "status": status, "reason": reason}


def _identity(stat_result):
    return (stat_result.st_dev, stat_result.st_ino, stat_result.st_size,
            stat_result.st_mtime_ns, stat_result.st_ctime_ns)


def _pages(path, as_of, digest, tally):
    """Use the same batch envelope as the inspector. Never seal a truncated queue."""
    from research_worklist import MAX_QUEUE_BYTES, MAX_ROWS
    seen = set()
    byte_total = row_total = 0

    def triage(rows):
        outcomes = list(_outcomes(rows, seen))
        tally.add(rows, outcomes)
        return outcomes

    if path.is_symlink() or not path.is_file():
        raise ValueError("invalid queue file")
    with path.open('rb') as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("invalid queue file")
        if before.st_size > MAX_QUEUE_BYTES:
            raise ValueError('batch exceeds inspection resource limit')
        rows, size = [], 0
        while True:
            line = stream.readline(MAX_ROW_BYTES + 1)
            if not line:
                break
            byte_total += len(line)
            if len(line) > MAX_ROW_BYTES or byte_total > MAX_QUEUE_BYTES:
                raise ValueError('queue record exceeds resource limit')
            digest.update(line)
            if not line.strip():
                continue
            row_total += 1
            if row_total > MAX_ROWS:
                raise ValueError('batch exceeds inspection resource limit')
            if rows and (len(rows) >= PAGE_ROWS or size + len(line) > MAX_ROW_BYTES):
                yield triage(rows)
                rows, size = [], 0
            row = json.loads(line)
            try:
                stamp = datetime.fromisoformat(row['as_of'].replace('Z', '+00:00'))
            except (AttributeError, TypeError, ValueError, KeyError) as exc:
                raise ValueError('queue timestamp missing or invalid') from exc
            if stamp.tzinfo is None or stamp > as_of:
                raise ValueError('future or unzoned queue row')
            rows.append(row)
            size += len(line)
        if rows:
            yield triage(rows)
        if (_identity(before) != _identity(os.fstat(stream.fileno()))
                or _identity(before) != _identity(path.stat())):
            raise ValueError('queue changed during intake')


def _page_path(folder, sha):
    if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha):
        raise ValueError('invalid screening page reference')
    return folder / (sha + '.json')


def read_outcomes(root, summary):
    """Integrity-check each immutable page before yielding its rows."""
    pages = summary.get('pages', [])
    if not pages:
        yield from summary['outcomes']
        return
    folder = Path(root) / 'learning' / 'research_screen_pages'
    if folder.is_symlink():
        raise ValueError("invalid screening page directory")
    for page in pages:
        path = _page_path(folder, page['sha256'])
        if path.is_symlink() or not path.is_file() or path.stat().st_size != page['bytes']:
            raise ValueError('screening page unavailable')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != page['sha256']:
            raise ValueError('screening page changed')
        values = json.loads(raw)
        if not isinstance(values, list) or len(values) != page['n']:
            raise ValueError('invalid screening page')
        yield from values


def _receipt(root, event, as_of):
    if as_of is not None:
        stamp = datetime.fromisoformat(event['recorded_at'].replace('Z', '+00:00'))
        if stamp.tzinfo is None or stamp > as_of:
            raise ValueError('cached research result is newer than as-of')
    summary = research_counts.counts_for_display(event)
    counts = {domain: Counter() for domain in research_counts.DOMAINS}
    for row in read_outcomes(root, event):
        if row.get('domain') not in counts:
            raise ValueError('unrecognized screening domain')
        counts[row['domain']][row['status']] += 1
    if any(dict(counts[d]) != event['worklist'][d]['statuses'] for d in summary['domains']):
        raise ValueError('screening page total mismatch')
    report = {k: v for k, v in event.items() if k not in ('seq', 'prev_hash', 'hash', 'recorded_at')}
    return {**report, 'screen_recorded_at': event['recorded_at']}


def cached(root, source_version, *, as_of=None):
    chain = Chain(root, "research_screen")
    code = _code_hash()
    with chain.locked():
        prior = next((r for r in chain.verify()
                      if r.get("source_version") == source_version and r.get("code_sha256") == code), None)
        return _receipt(root, prior, as_of) if prior else None


def screen(root, queue_path, *, as_of, source_version=None, factory=None):
    """Triage an entire queue once. Never read results or issue a dev verdict."""
    if as_of.tzinfo is None or as_of > datetime.now(timezone.utc):
        raise ValueError('invalid as-of')
    from research_worklist import TriageCounts
    tally = TriageCounts()
    path, code = Path(queue_path), _code_hash()
    digest = hashlib.sha256()
    counts, pages = Counter(), []
    chain = Chain(root, 'research_screen')
    folder = chain.dir / 'research_screen_pages'
    chain.dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=chain.dir, prefix='.screen-stage-') as temp:
        for values in _pages(path, as_of, digest, tally):
            raw = (json.dumps(values, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n').encode()
            sha = hashlib.sha256(raw).hexdigest()
            _page_path(Path(temp), sha).write_bytes(raw)
            pages.append({'sha256': sha, 'n': len(values), 'bytes': len(raw)})
            counts.update(it['status'] for it in values)
        version = source_version or digest.hexdigest()
        with chain.locked():
            events = chain.verify()
            prior = next((r for r in events if r.get('source_version') == version
                          and r.get('code_sha256') == code), None)
            if prior:
                if (prior.get('source_sha256') != digest.hexdigest()
                        or prior.get('worklist') != tally.summary()):
                    raise ValueError('source changed for the same screening version')
                return _receipt(root, prior, as_of)
            summary = {'version': 2, 'source_sha256': digest.hexdigest(), 'source_version': version,
                       'code_sha256': code, 'research_only': True, 'evaluated': 0,
                       'status': 'blocked_no_verified_full_dev' if pages else 'empty',
                       'counts': dict(sorted(counts.items())), 'outcomes': [],
                       'worklist': tally.summary(),
                       **({'factory': factory} if factory is not None else {})}
            if len(pages) == 1 and pages[0]['bytes'] <= INLINE_BYTES:
                summary['outcomes'] = values
            elif pages:
                if folder.is_symlink():
                    raise ValueError("invalid screening page directory")
                folder.mkdir(exist_ok=True)
                fsync_dir(chain.dir)
                for item in pages:
                    target = _page_path(folder, item['sha256'])
                    if target.is_symlink():
                        raise ValueError("invalid screening page")
                    staged = _page_path(Path(temp), item['sha256']).read_bytes()
                    if target.exists():
                        if not target.is_file() or target.read_bytes() != staged:
                            raise ValueError("conflicting screening page")
                    else:
                        atomic_replace(target, staged)
                summary['pages'] = pages
            research_counts.counts_for_display(summary)
            recorded = as_of.astimezone(timezone.utc).isoformat()
            chain.append(events, {**summary, 'recorded_at': recorded})
            return {**summary, 'screen_recorded_at': recorded}


def record_failure(root, queue_path, *, as_of, reason):
    """Record a blocked input version without copying untrusted queue content."""
    path = Path(queue_path)
    try:
        from immutable_snapshot import bounded_regular_read
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            version = 'not_regular'
        elif info.st_size == 0:
            version = hashlib.sha256(b'').hexdigest()
        elif info.st_size <= MAX_ROW_BYTES:
            version = hashlib.sha256(bounded_regular_read(path, MAX_ROW_BYTES)).hexdigest()
        else:
            version = f'oversize:{info.st_size}:{info.st_mtime_ns}'
    except (OSError, ValueError):
        version = 'missing'
    key = hashlib.sha256((version + '\0' + reason).encode()).hexdigest()
    chain = Chain(root, 'research_screen_failures')
    with chain.locked():
        events = chain.verify()
        existing = next((row for row in events if row.get('key') == key), None)
        if existing:
            return
        chain.append(events, {'key': key, 'source_version': version, 'reason': reason[:500],
                              'recorded_at': as_of.astimezone(timezone.utc).isoformat()})
