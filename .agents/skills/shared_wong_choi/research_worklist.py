"""Read-only, source-bound triage counts; never judges or spends alpha.

The original queue bytes must still exist. Factory-only staged queues that were
discarded cannot be reconstructed from the reduced screen outcomes.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat

import learning_specificity
from learning_split import _reject_symlinks
import lord
import research_screen
from research_counts import DOMAINS
from learning_chain import Chain

MAX_QUEUE_BYTES = 32 * 1024 * 1024
MAX_ROWS = 100_000



def _safe(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('absolute path required')
    return _reject_symlinks(path)


def _clock(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError('aware time required')
    return value.astimezone(timezone.utc)


def _queue(path):
    path = _safe(Path(path))
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_QUEUE_BYTES:
            raise ValueError('invalid or oversized queue')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            raw = stream.read(MAX_QUEUE_BYTES + 1)
        after = os.fstat(fd)
        if len(raw) > MAX_QUEUE_BYTES or research_screen._identity(before) != research_screen._identity(after):
            raise ValueError('queue changed')
        if research_screen._identity(after) != research_screen._identity(os.stat(path, follow_symlinks=False)):
            raise ValueError('queue replaced')
        _safe(path)
    finally:
        os.close(fd)
    rows = []
    for line in raw.splitlines():
        if len(line) > research_screen.MAX_ROW_BYTES:
            raise ValueError('oversized queue row')
        if line.strip():
            rows.append(json.loads(line))
            if len(rows) > MAX_ROWS:
                raise ValueError('too many queue rows')
    return raw, rows


class TriageCounts:
    """Count drafts while the input still exists. No proposals or outcomes leave this object."""

    def __init__(self):
        self.domains = {d: {'total': 0, 'statuses': {}, 'fingerprint_comparable': 0,
                       'fingerprint_unavailable': 0, 'duplicate_rows': 0,
                       'recorded_underpowered': 0} for d in DOMAINS}
        self.fingerprints = {d: Counter() for d in DOMAINS}

    def add(self, rows, checked):
        if len(rows) != len(checked):
            raise ValueError('partial triage page')
        for row, outcome in zip(rows, checked):
            if row.get("id") != outcome.get("id") or row.get("domain") != outcome.get("domain"):
                raise ValueError('misaligned outcome')
            domain = row['domain']
            group = self.domains[domain]
            group['total'] += 1
            status = outcome['status']
            group['statuses'][status] = group['statuses'].get(status, 0) + 1
            group['recorded_underpowered'] += row.get('state') == 'underpowered'
            try:
                rule = row.get('frozen_rule') or row.get('rule') or lord.DEFAULT_RULE
                if rule not in (lord.DEFAULT_RULE, 'racing_dev_score_v1', 'racing_dev_score_v2'):
                    raise ValueError('unknown rule')
                if row.get('rule') and row['rule'] != rule:
                    raise ValueError('conflicting rule')
                if rule in ('racing_dev_score_v1', 'racing_dev_score_v2') and domain not in ('au', 'hkjc'):
                    raise ValueError('rule/domain mismatch')
                if learning_specificity.validate(row, domain) is not None:
                    raise ValueError('not a comparable draft')
                identity = lord.fingerprint({**row, 'rule': rule})
                if 'frozen_proposal' in row or 'frozen_fingerprint' in row:
                    if (not isinstance(row.get('frozen_proposal'), dict)
                            or row.get('frozen_fingerprint') != identity
                            or lord.fingerprint(row['frozen_proposal']) != identity):
                        raise ValueError('unverified frozen proposal')
                if rule in ('racing_dev_score_v1', 'racing_dev_score_v2'):
                    # 跨版本 True／1／1.0 當同一個（同 dev_judge._score_duplicate 一致）
                    cond = row.get('condition')
                    if isinstance(cond, dict):
                        cond = {k: (int(v) if type(v) is bool or (type(v) in (int, float) and v in (0, 1)) else v)
                                for k, v in cond.items()}
                    identity = lord.fingerprint({**row, 'condition': cond, 'rule': 'racing_dev_score_v1'})
                self.fingerprints[domain][identity] += 1
                group['fingerprint_comparable'] += 1
            except (ValueError, TypeError, KeyError, OverflowError):
                group['fingerprint_unavailable'] += 1

    def summary(self):
        for domain in DOMAINS:
            self.domains[domain]['duplicate_rows'] = sum(n - 1 for n in self.fingerprints[domain].values())
            self.domains[domain]['statuses'] = dict(sorted(self.domains[domain]['statuses'].items()))
        return self.domains


def inspect(root, queue_path, *, source_version, recorded_at, as_of):
    """Validate a specific chain event, all pages and the identical queue.

    ``recorded_at`` selects the intended screen receipt; a newer receipt cannot
    be silently substituted. Hashes attest integrity, not source authenticity.
    """
    now, recorded = _clock(as_of), _clock(recorded_at)
    if now > datetime.now(timezone.utc) or recorded > now:
        raise ValueError('invalid observation time')
    if not isinstance(source_version, str) or not source_version:
        raise ValueError('source version required')
    root = _safe(Path(root))
    _safe(root / 'learning')
    chain = Chain(root, 'research_screen')
    events = chain.verify()  # no locked(): it creates files and directories
    code = research_screen._code_hash()
    matches = [event for event in events if event.get('source_version') == source_version
               and event.get('code_sha256') == code
               and _clock(datetime.fromisoformat(event['recorded_at'].replace('Z', '+00:00'))) == recorded]
    if len(matches) != 1:
        raise ValueError('screen receipt unavailable or ambiguous')
    event = matches[0]
    if (event.get('research_only') is not True or type(event.get('evaluated')) is not int
            or event['evaluated'] != 0):
        raise ValueError('not a triage receipt')
    raw, rows = _queue(queue_path)
    if hashlib.sha256(raw).hexdigest() != event.get('source_sha256'):
        raise ValueError('queue source differs from receipt')
    if event.get('pages'):
        _safe(root / 'learning' / 'research_screen_pages')
    checked = list(research_screen.read_outcomes(root, event))
    seen = set()
    expected = []
    for start in range(0, len(rows), research_screen.PAGE_ROWS):
        expected.extend(research_screen._outcomes(rows[start:start + research_screen.PAGE_ROWS], seen))
    if checked != expected or dict(Counter(r['status'] for r in checked)) != event.get('counts'):
        raise ValueError('screen outcomes differ from source')
    for row in rows:
        stamp = _clock(datetime.fromisoformat(row['as_of'].replace('Z', '+00:00')))
        if stamp > recorded or stamp > now:
            raise ValueError('future queue row')

    tally = TriageCounts()
    tally.add(rows, checked)
    domains = tally.summary()
    if 'worklist' in event and event['worklist'] != domains:
        raise ValueError('inconsistent triage counts')
    if _queue(queue_path)[0] != raw or chain.verify() != events:
        raise ValueError('source changed during audit')
    if list(research_screen.read_outcomes(root, event)) != checked:
        raise ValueError('screen pages changed during audit')
    return {'research_only': True, 'source_sha256': event['source_sha256'],
            'source_version': source_version, 'screen_recorded_at': recorded.isoformat(),
            'domains': domains, 'evaluated': 0, 'model_promotion_allowed': False,
            'required_inputs': ['matching_original_queue', 'verified_screen_chain_and_pages',
                                'verified_full_dev_and_pit_before_formal_screen'],
            'limitations': ['fingerprints_compare_drafts_only', 'underpowered_is_recorded_state_only',
                            'no_dev_pack_or_lord_ledger_was_read']}
