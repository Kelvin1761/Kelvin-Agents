#!/usr/bin/env python3
"""Quarterly diagnostic screen. Never registers hypotheses or changes models.

Run `seal --quarter YYYYQn` before the quarter starts; `run --due` screens
last quarter and seals the next one. Late seals are exploratory only. A market
check passes only when same-sample de-vigged market log-loss is strictly lower
than model log-loss. The DSL supports single atoms, not pairs.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import NormalDist
from zoneinfo import ZoneInfo

import hypothesis_judge as judge
import learning_arm_dsl as dsl
from review_ai import mechanism_key

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')
SYDNEY = ZoneInfo('Australia/Sydney')
NORMAL = NormalDist()
ALPHA = .05


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def quarter_bounds(quarter):
    if not re.fullmatch(r'\d{4}Q[1-4]', quarter):
        raise ValueError('invalid quarter')
    year, q = int(quarter[:4]), int(quarter[-1])
    start = date(year, 3 * q - 2, 1)
    end = date(year + (q == 4), 1 if q == 4 else 3 * q + 1, 1)
    return start, end


def quarter_of(day):
    return f'{day.year}Q{(day.month - 1) // 3 + 1}'


def build_members(domain):
    catalog = dsl.atoms()
    if domain not in DOMAINS or domain not in catalog or not catalog[domain]:
        raise ValueError('missing domain atom catalogue')
    # PR2a schema has maxItems=1: no double-term template is legal yet.
    members = {mechanism_key(domain, [atom], direction)
               for atom in catalog[domain] for direction in dsl.DIRECTIONS}
    return [[d, list(cohort), direction] for d, cohort, direction in sorted(members)]


def make_family(domain, quarter, now):
    quarter_bounds(quarter)
    payload = dict(family_id=f'{domain}-L4-{quarter}', domain=domain, quarter=quarter,
                   alpha=ALPHA, correction='holm', members=build_members(domain),
                   sealed_at=now.astimezone(timezone.utc).isoformat())
    payload['sha256'] = dsl.family_digest(payload)
    return payload


def atomic_write(path, data, force=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not force:
        return False
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name, suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(canonical(data) + '\n')
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            os.replace(path, path.with_name(path.name + '.superseded-' + stamp))
        os.replace(tmp, path)
        fd_dir = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd_dir)
        finally:
            os.close(fd_dir)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return True


def seal(domain, quarter, root, now):
    path = root / 'learning' / 'families' / f'{domain}-L4-{quarter}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / ('.' + path.name + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not path.exists():
            atomic_write(path, make_family(domain, quarter, now))
        # Validate using the actual DSL reader and injected root.
        original = dsl.control_root
        try:
            dsl.control_root = lambda: root
            family = dsl.read_family(f'{domain}-L4-{quarter}', domain)
        finally:
            dsl.control_root = original
        if family is None:
            raise ValueError(f'invalid sealed family: {path}')
        return family


def holm(ps):
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    out = [1.] * len(ps)
    previous = 0.
    for rank, i in enumerate(order):
        previous = max(previous, min(1., (len(ps) - rank) * ps[i]))
        out[i] = previous
    return out


def assert_disjoint(screen, dev, forward):
    groups = [set(screen), set(dev), set(forward)]
    if any(groups[i] & groups[j] for i in range(3) for j in range(i + 1, 3)):
        raise ValueError('screen, dev and forward IDs overlap')


def valid_probability(x):
    return type(x) in (int, float) and math.isfinite(x) and 0 <= x <= 1


def market_check(rows):
    # Only accept explicitly de-vigged probabilities, on every same-sample row.
    if not rows or any(not valid_probability(r.get('p_mkt')) for r in rows):
        return {'status': 'unavailable'}
    def loss(y, p):
        p = min(1 - 1e-15, max(1e-15, p))
        return -(y * math.log(p) + (1 - y) * math.log1p(-p))
    model = sum(loss(r['y'], r['p']) for r in rows) / len(rows)
    market = sum(loss(r['y'], r['p_mkt']) for r in rows) / len(rows)
    return {'status': 'pass' if market < model else 'fail', 'model_log_loss': model, 'market_log_loss': market}


def evaluate(member, rows, family_size):
    domain, atoms, direction = member
    target = set(atoms)
    xs = [r for r in rows if target <= set(mechanism_key(domain, list(r.get('cohorts') or []), direction)[1])]
    groups = defaultdict(list)
    invalid = False
    for r in xs:
        if (not isinstance(r.get('date'), str) or not valid_probability(r.get('p'))
                or type(r.get('y')) not in (int, float) or r['y'] not in (0, 1)):
            invalid = True
            continue
        groups[r['date']].append((r['y'] - r['p']) * (1 if direction == 'model_under' else -1))
    result = {'member': member, 'n': len(xs), 'days': len(groups), 'p': 1.,
              'holm_p': 1., 'effect': None, 'ci_lower_corrected': None,
              'market_check': {'status': 'unavailable'}, 'nomination': None}
    if invalid or len(xs) < judge.MIN_N[domain] or len(groups) < judge.MIN_DAYS:
        result['reason'] = 'missing data' if invalid else 'insufficient samples or days'
        return result
    n, days = len(xs), len(groups)
    mean = sum(map(sum, groups.values())) / n
    # Cluster-robust asymptotic SE of the observation-weighted mean, with
    # finite-cluster correction. Bonferroni CI is simultaneous and conservative.
    variance = days / (days - 1) * sum((sum(v) - len(v) * mean) ** 2 for v in groups.values()) / n**2
    se = math.sqrt(variance)
    # Zero observed variance supplies no reliable uncertainty estimate.
    p = 1. if se == 0 else 1 - NORMAL.cdf((mean - judge.EFFECT) / se)
    lower = None if se == 0 else mean - NORMAL.inv_cdf(1 - ALPHA / family_size) * se
    result.update(p=p, effect=mean, ci_lower_corrected=lower, market_check=market_check(xs),
                  reason='zero cluster variance' if se == 0 else 'tested')
    return result


def nominate(result, presealed):
    lower = result['ci_lower_corrected']
    market = result['market_check']['status']
    if not presealed:
        return None, 'family not sealed before quarter: exploratory only'
    if result['holm_p'] > ALPHA or lower is None or lower <= judge.EFFECT:
        return None, 'Holm significance or corrected lower bound not met'
    if market == 'fail':
        return None, 'market log-loss not lower than model'
    if market == 'unavailable':
        return 'needs_market_check', 'market probabilities unavailable'
    return 'candidate', 'Holm and corrected effect bound passed; market check passed'


def screen(domain, quarter, root=None, rows_fn=None, now=None, force=False):
    root = Path(root) if root is not None else judge.control_root()
    now = now or datetime.now(timezone.utc)
    rows_fn = rows_fn or judge.rows_for
    start, end = quarter_bounds(quarter)
    if end > now.astimezone(SYDNEY).date():
        raise ValueError('quarter has not ended')
    path = root / 'learning' / 'screens' / quarter / f'{domain}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / f'.{domain}.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.exists() and not force:
            return 'skipped'
        family = seal(domain, quarter, root, now)
        presealed = datetime.fromisoformat(family['sealed_at'].replace('Z', '+00:00')) < datetime.combine(start, datetime.min.time(), SYDNEY)
        rows = rows_fn(domain, (start - timedelta(days=1)).isoformat(), (end - timedelta(days=1)).isoformat())
        normalized = [dict(r, cohorts=sorted(r.get('cohorts') or [])) for r in rows]
        normalized.sort(key=canonical)
        ids = sorted(r['event_id'] for r in rows if isinstance(r.get('event_id'), str) and r['event_id'])
        ids_hash = digest(ids)
        ids_path = path.with_name(f'{domain}.ids-{ids_hash}.json')
        results = [evaluate(m, rows, len(family['members'])) for m in family['members']]
        for result, adjusted in zip(results, holm([r['p'] for r in results])):
            result['holm_p'] = adjusted
            result['nomination'], result['reason'] = nominate(result, presealed)
        try:
            head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).resolve().parent,
                                  text=True, capture_output=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            head = None
        output = {'domain': domain, 'quarter': quarter, 'family': family, 'presealed': presealed,
                  'sample': {'row_count': len(rows), 'id_count': len(ids), 'ids_sha256': ids_hash,
                             'ids_file': ids_path.name, 'ids_unavailable': len(ids) != len(rows)},
                  'pairs': 'not_supported_by_dsl',
                  'input_sha256': digest(normalized), 'code_head': head,
                  'method': 'day-cluster robust normal one-sided; Bonferroni simultaneous lower bound',
                  'generated_at': now.isoformat(), 'results': results,
                  'nominations': [r for r in results if r['nomination']]}
        if ids_path.exists() and json.loads(ids_path.read_text(encoding='utf-8')) != ids:
            raise ValueError(f'invalid ID list: {ids_path}')
        atomic_write(ids_path, ids)
        atomic_write(path, output, force)
        return 'written'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('seal', 'run'):
        p = sub.add_parser(name)
        p.add_argument('--quarter')
        p.add_argument('--domain', choices=DOMAINS)
        if name == 'run':
            p.add_argument('--due', action='store_true')
            p.add_argument('--force', action='store_true')
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    today = now.astimezone(SYDNEY).date()
    if args.command == 'run' and args.due:
        if args.quarter or args.force:
            parser.error('--due cannot be combined with --quarter or --force')
        start, _ = quarter_bounds(quarter_of(today))
        quarter = quarter_of(start - timedelta(days=1))
    else:
        if not args.quarter:
            parser.error('--quarter required')
        quarter = args.quarter
    root = judge.control_root()
    for domain in (args.domain,) if args.domain else DOMAINS:
        if args.command == 'seal':
            print(domain, quarter, seal(domain, quarter, root, now)['sha256'])
        else:
            print(domain, quarter, screen(domain, quarter, root, now=now, force=args.force))
            if args.due:
                _, next_start = quarter_bounds(quarter_of(today))
                seal(domain, quarter_of(next_start), root, now)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
