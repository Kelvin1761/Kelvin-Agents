"""Development identity inventories. Inputs must already be restricted to dev metadata.

A matching second index detects missing IDs, but cannot prove either source is a
complete historical census. No settlement, holdout content, or odds is loaded here.
"""
from __future__ import annotations
from datetime import date, datetime, timezone
import hashlib
import re
from pathlib import Path

import learning_split
from learning_chain import Chain, canonical

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')
AU_REPLAY_END = date(2026, 11, 23)
CUTOFF = date(2026, 12, 1)  # same boundary as learning_split for sports
# EXP-20261103-15-nba-rebuild-formula-protocol.md, frozen evaluation dates.
NBA_HOLDOUT_DAYS = frozenset(('2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'))


def _day(s):
    if not isinstance(s, str):
        raise ValueError('invalid date')
    d = date.fromisoformat(s)
    if d.isoformat() != s:
        raise ValueError('invalid date')
    return d


def _unique(values):
    vals = list(values)
    if not vals or any(not isinstance(x, str) or not x.strip() or x != x.strip() for x in vals):
        raise ValueError('empty or invalid identity')
    if len(vals) != len(set(vals)):
        raise ValueError('duplicate identity')
    return sorted(vals)


def au_dates(date_index, *, as_of):
    dates = _unique(date_index)
    for day in dates:
        if _day(day) > as_of or day < '2026-08-05':
            raise ValueError('future or outside AU date index')
    return [day for day in dates if _day(day) <= AU_REPLAY_END]


def hkjc_seasons():
    # The official WIN dev window, expressed as whole racing seasons.
    return ['2020-21', '2021-22', '2022-23', '2023-24']


def build(domain, records, expected_ids, *, as_of, source_sha256, au_date_index=None):
    if domain not in DOMAINS or not isinstance(as_of, date) or isinstance(as_of, datetime):
        raise ValueError('invalid domain or as-of date')
    if as_of > datetime.now(timezone.utc).date():
        raise ValueError('future as-of date')
    if not re.fullmatch(r'[0-9a-f]{64}', source_sha256 or ''):
        raise ValueError('source hash required')
    expected = _unique(expected_ids)
    rows = list(records)
    ids = _unique([r.get('id') for r in rows])
    if ids != expected:
        raise ValueError('missing or unexpected IDs')
    if domain == 'hkjc':
        if ids != hkjc_seasons():
            raise ValueError('HKJC dev seasons incomplete or outside dev')
    elif domain == 'au':
        for value in ids:
            if _day(value) > as_of or value < '2026-08-05':
                raise ValueError('invalid AU dev day')
        if au_date_index is None or ids != au_dates(au_date_index, as_of=as_of):
            raise ValueError('AU IDs do not match replay date index')
    else:
        for row in rows:
            day = _day(row.get('date'))
            if day >= CUTOFF or day > as_of:
                raise ValueError('future or non-dev sports date')
            if domain == 'nba' and day.isoformat() in NBA_HOLDOUT_DAYS:
                raise ValueError('NBA holdout day excluded from dev')
            if domain == 'nba' and not re.fullmatch(r'\d+', row['id']):
                raise ValueError('NBA identity must be ESPN game ID')
            if domain == 'nba' and type(row.get('historical_odds_available')) is not bool:
                raise ValueError('NBA odds availability must be explicit')
    entries = sorted(({'id': r['id'], 'date': r.get('date'),
                       **({'roi_evaluable': r['historical_odds_available']} if domain == 'nba' else {})}
                      for r in rows), key=lambda x: x['id'])
    body = {'version': 1, 'domain': domain, 'as_of': as_of.isoformat(), 'source_sha256': source_sha256,
            'entries': entries, 'coverage': 'matched supplied index; historical completeness not independently verified'}
    body['sha256'] = hashlib.sha256(canonical(body).encode()).hexdigest()
    return body


def freeze(root, inventory):
    """Write once per domain, using the existing durable learning chain."""
    domain = inventory.get('domain')
    if domain not in DOMAINS:
        raise ValueError('invalid domain')
    body = {k: v for k, v in inventory.items() if k != 'sha256'}
    if inventory.get('sha256') != hashlib.sha256(canonical(body).encode()).hexdigest():
        raise ValueError('inventory hash mismatch')
    chain = Chain(Path(root), 'dev_inventories')
    with chain.locked():
        rows = chain.verify(repair_head=True)
        prior = [r['inventory'] for r in rows if r.get('domain') == domain]
        if prior:
            if len(prior) != 1 or prior[0] != inventory:
                raise FileExistsError('inventory already frozen')
            return prior[0]
        chain.append(rows, {'event': 'freeze', 'domain': domain, 'inventory': inventory,
                            'recorded_at': datetime.now(timezone.utc).isoformat()})
    return inventory


def main():
    import argparse
    import json
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from wongchoi_paths import control_state_root
    parser = argparse.ArgumentParser()
    parser.add_argument('--domain', choices=('all', *DOMAINS), default='all')
    parser.add_argument('--control-root', type=Path, default=control_state_root())
    args = parser.parse_args()
    failed = False
    for domain in (DOMAINS if args.domain == 'all' else (args.domain,)):
        try:
            records = learning_split.read_dev(args.control_root, domain)
            dates = sorted({str(r.get('date') or r.get('day') or r.get('match_date'))[:10]
                            for r in records if r.get('date') or r.get('day') or r.get('match_date')})
            print(json.dumps({'domain': domain, 'dev_records': len(records), 'unit': 'sealed dev records (not necessarily unique games)',
                              'first_date': dates[0] if dates else None, 'last_date': dates[-1] if dates else None,
                              'coverage': 'sealed dev export only; historical completeness not verified'}, ensure_ascii=False))
        except (OSError, ValueError, KeyError) as exc:
            failed = True
            print(json.dumps({'domain': domain, 'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
