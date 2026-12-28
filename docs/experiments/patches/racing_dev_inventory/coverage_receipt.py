"""Research-only reproducibility receipt; hashes provide integrity, not authenticity."""
import sys
import hashlib
import json
from pathlib import Path

import candidate_inputs
import research_worklist
_ENGINE = str(candidate_inputs.SKILLS / 'hkjc_racing' / 'hkjc_wong_choi_auto' / 'scripts')
if _ENGINE not in sys.path:
    sys.path.insert(0, _ENGINE)
from hkjc_racing_engine import dimensions  # load the registry before measuring code


def _digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _file(path):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError('expected an absolute regular file')
    if path.resolve() != path or path.stat().st_size > 64 * 1024**2:
        raise ValueError('invalid path or oversized receipt input')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(512 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _code():
    # Explicitly bind the implementation and its local transitive dependencies.
    base = candidate_inputs.SKILLS
    local = Path(__file__).resolve().parent
    paths = [local / 'coverage_receipt.py', local / 'candidate_inputs.py',
             local.parent / 'racing_calibration' / 'calibration_dev.py',
             Path(dimensions.__file__), base / 'shared_wong_choi' / 'resources' / 'learning_field_catalogue.json']
    for name in ('research_worklist', 'research_screen', 'research_counts', 'learning_chain',
                 'learning_split', 'learning_specificity', 'lord', 'dev_paired', 'day_bootstrap',
                 'research_loop', 'dev_judge', 'hypothesis_factory'):
        paths.append(base / 'shared_wong_choi' / (name + '.py'))
    paths.append(base / 'shared_wong_choi' / 'resources' / 'knowledge_sources.json')
    # Never embed machine-specific absolute paths in a portable receipt.
    repo = base.parent.parent
    return {str(p.relative_to(repo)): _file(p) for p in sorted(paths, key=str)}


def _comparison(rows, result, domain):
    entries = []
    for row in rows:
        if row.get('domain') != domain:
            continue
        proposal = {key: row[key] for key in ('field', 'direction', 'condition', 'comparator')}
        entries.append({'proposal': proposal, 'counts': result['by_id'][row['id']]})
    if len(entries) != len(result['by_id']):
        raise ValueError('incomplete question mapping')
    # A sorted multiset preserves duplicates without preserving transient IDs.
    return _digest(sorted(entries, key=lambda x: json.dumps(x, sort_keys=True, ensure_ascii=True)))


def create(root, queue_path, *, au_dev, hk_dev, source_version, recorded_at, as_of):
    """Replay a specific triage receipt and both pinned dev coverage diagnostics."""
    sources = {'queue': Path(queue_path), 'au_dev': Path(au_dev), 'hk_dev': Path(hk_dev)}
    before = {k: _file(v) for k, v in sources.items()}
    code = _code()
    triage = research_worklist.inspect(root, queue_path, source_version=source_version,
                                       recorded_at=recorded_at, as_of=as_of)
    raw, rows = research_worklist._queue(queue_path)
    if (hashlib.sha256(raw).hexdigest() != before['queue']
            or triage.get('source_sha256') != before['queue']
            or triage.get('evaluated') != 0 or triage.get('model_promotion_allowed') is not False):
        raise ValueError('queue changed')
    au = candidate_inputs.audit(au_dev, rows, 'au')
    hk = candidate_inputs.hk_diagnostic(hk_dev, rows)
    for domain, result in (('au', au), ('hkjc', hk)):
        if len(result['by_id']) != sum(row.get('domain') == domain for row in rows):
            raise ValueError('missing questions')
    result = {'research_only': True, 'source_version': source_version,
              'recorded_at': recorded_at.isoformat(), 'as_of': as_of.isoformat(),
              'source_sha256': before, 'code_sha256': code, 'triage': triage,
              'coverage': {'au': au, 'hkjc': hk},
              'comparison_sha256': {'au': _comparison(rows, au, 'au'),
                                    'hkjc': _comparison(rows, hk, 'hkjc')},
              'eligible_for_promotion': False}
    if before != {k: _file(v) for k, v in sources.items()} or code != _code():
        raise ValueError('source or code changed during replay')
    result['receipt_sha256'] = _digest(result)
    return result


def verify(receipt, root, queue_path, *, au_dev, hk_dev, source_version, recorded_at, as_of):
    """Re-run against the original sources; raise on any difference."""
    actual = create(root, queue_path, au_dev=au_dev, hk_dev=hk_dev,
                    source_version=source_version, recorded_at=recorded_at, as_of=as_of)
    if actual != receipt or _digest(receipt) != _digest(actual):
        raise ValueError('receipt differs from replay')
    return True
