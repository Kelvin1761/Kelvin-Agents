#!/usr/bin/env python3
"""Quarterly diagnostic screen. Never registers hypotheses or changes models.

Run `seal --quarter YYYYQn` before the quarter starts; `run --due` screens
last quarter after settlement. Late seals are exploratory only. A market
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
import shutil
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
HONG_KONG = ZoneInfo('Asia/Hong_Kong')


def domain_zone(domain):
    return HONG_KONG if domain == 'hkjc' else SYDNEY
NORMAL = NormalDist()
ALPHA = .05
SCREEN_MIN_DAYS = {"au": 30, "hkjc": 20, "nba": 30, "tennis": 30}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def clean_json(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: clean_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_json(v) for v in value]
    if isinstance(value, set):
        return sorted(clean_json(v) for v in value)
    return value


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


def build_members(domain, quarter=None):
    catalog = dsl.atoms()
    if domain not in DOMAINS or domain not in catalog or not catalog[domain]:
        raise ValueError('missing domain atom catalogue')
    # Newly introduced atoms cannot be added retroactively to a missing old family.
    if domain == 'au' and quarter is not None and quarter < '2027Q1':
        from learning_sealed_extract import AU_NEW_ATOMS
        catalog = dict(catalog, au=[a for a in catalog['au'] if a not in AU_NEW_ATOMS])
    # PR2a schema has maxItems=1: no double-term template is legal yet.
    members = {mechanism_key(domain, [atom], direction)
               for atom in catalog[domain] for direction in dsl.DIRECTIONS}
    return [[d, list(cohort), direction] for d, cohort, direction in sorted(members)]


def make_family(domain, quarter, now):
    quarter_bounds(quarter)
    payload = dict(family_id=f'{domain}-L4-{quarter}', domain=domain, quarter=quarter,
                   alpha=ALPHA, correction='holm', members=build_members(domain, quarter),
                   sealed_at=now.astimezone(timezone.utc).isoformat(),
                   sealed_late=now.astimezone(domain_zone(domain)).date() >= quarter_bounds(quarter)[0])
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
            shutil.copy2(path, path.with_name(path.name + '.superseded-' + stamp))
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
            family = dsl.read_family(f'{domain}-L4-{quarter}', domain, allow_exploratory=True)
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
    xs = [r for r in rows if judge.cohort_row_allowed(r, target)
          and target <= set(mechanism_key(domain, list(r.get('cohorts') or []), direction)[1])]
    groups = defaultdict(list)
    invalid = False
    for r in xs:
        if (not isinstance(r.get('date'), str) or not valid_probability(r.get('p'))
                or type(r.get('y')) not in (int, float) or r['y'] not in (0, 1)):
            invalid = True
            continue
        groups[r['date']].append((r['y'] - r['p']) * (1 if direction == 'model_under' else -1))
    result = {'member': member, 'n': len(xs), 'days': len(groups), 'p': 1.,
              'holm_p': 1., 'effect': None, 'info_lower_bonferroni': None,
              'market_check': {'status': 'unavailable'}, 'nomination': None}
    if invalid or len(xs) < judge.MIN_N[domain] or len(groups) < SCREEN_MIN_DAYS[domain]:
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
    result.update(p=p, effect=mean, info_lower_bonferroni=lower, market_check=market_check(xs),
                  reason='zero cluster variance' if se == 0 else 'tested')
    return result


def nominate(result, presealed):
    """Holm rejects H0: effect <= 3pp; Bonferroni lower bound is informational.

    A second Bonferroni bound gate is unnecessary and disagrees with Holm's
    step-down decisions. Market must strictly outperform on the same sample.
    """
    market = result['market_check']['status']
    if not presealed:
        return None, 'family not sealed before quarter: exploratory only'
    if result['holm_p'] > ALPHA:
        return None, 'Holm significance not met'
    if market == 'fail':
        return None, 'market log-loss not lower than model'
    if market == 'unavailable':
        return 'needs_market_check', 'market probabilities unavailable'
    return 'candidate', 'Holm and market check passed'


def AU_FAMILY_ATOMS():
    from learning_sealed_extract import AU_NEW_ATOMS
    return AU_NEW_ATOMS


def screen(domain, quarter, root=None, rows_fn=None, now=None, force=False):
    root = Path(root) if root is not None else judge.control_root()
    now = now or datetime.now(timezone.utc)
    custom_rows_fn = rows_fn
    start, end = quarter_bounds(quarter)
    if end > now.astimezone(domain_zone(domain)).date():
        raise ValueError('quarter has not ended')
    if not force and now.astimezone(domain_zone(domain)).date() < end + timedelta(days=7):
        raise ValueError('screen is due on the eighth day after quarter end')
    formal_path = root / 'learning' / 'screens' / quarter / f'{domain}.json'
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    path = formal_path.parent / 'exploratory' / f'{domain}.explore-{stamp}.json' if force else formal_path
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / f'.{domain}.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        original = dsl.control_root
        try:
            dsl.control_root = lambda: root
            family = dsl.read_family(f'{domain}-L4-{quarter}', domain, allow_exploratory=True)
        finally:
            dsl.control_root = original
        if family is None:
            family_path = root / 'learning' / 'families' / f'{domain}-L4-{quarter}.json'
            if family_path.exists():
                raise ValueError(f'invalid sealed family: {family_path}')
            return 'missing_family'
        if path.exists() and not force:
            return 'skipped'
        presealed = (not family.get('sealed_late', False) and
                     datetime.fromisoformat(family['sealed_at'].replace('Z', '+00:00')) < datetime.combine(start, datetime.min.time(), domain_zone(domain)))
        since, until = (start - timedelta(days=1)).isoformat(), (end - timedelta(days=1)).isoformat()
        if custom_rows_fn is not None:
            raw_rows = custom_rows_fn(domain, since, until)
        elif domain in ("au", "hkjc"):
            # 先按 family 決定要驗邊啲封存組別：冇用到嘅唔觸發見證，舊季唔會被無關見證阻斷。
            family_labels = {atom for _, cohort, _ in family['members'] for atom in cohort}
            sealed = (judge.QUARTERLY_SEALED_AU_ATOMS | frozenset(AU_FAMILY_ATOMS())
                      if domain == "au" else judge.QUARTERLY_SEALED_HKJC_ATOMS)
            # family 存正規化名；用 mechanism_key 對返原名再交去驗證。
            needed = frozenset(a for a in sealed
                               if mechanism_key(domain, [a], 'model_over')[1][0] in family_labels)
            raw_rows = judge.racing_rows(domain, since, until, **{f"sealed_{domain}_atoms": needed})
        else:
            raw_rows = judge.rows_for(domain, since, until)
        def valid_date(row):
            try:
                value = row.get('date')
                return isinstance(value, str) and bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}', value)) and start <= date.fromisoformat(value) < end
            except (ValueError, TypeError):
                return False
        rows = [r for r in raw_rows if valid_date(r) and valid_probability(r.get('p')) and type(r.get('y')) in (int, float) and r['y'] in (0, 1)]
        invalid_market = sum(not valid_probability(r.get('p_mkt')) for r in rows)
        rows = [dict(r, p_mkt=r.get('p_mkt') if valid_probability(r.get('p_mkt')) else None) for r in rows]
        if domain in ('au', 'hkjc'):
            from learning_sealed_extract import AU_NEW_ATOMS
            new_atoms = AU_NEW_ATOMS if domain == 'au' else judge.QUARTERLY_SEALED_HKJC_ATOMS
            family_atoms = {atom for _, cohort, _ in family['members'] for atom in cohort}
            excluded_atoms = {atom for atom in new_atoms
                              if mechanism_key(domain, [atom], 'model_over')[1][0] not in family_atoms}
            rows = [dict(r, cohorts=set(r.get('cohorts') or ()) - excluded_atoms) for r in rows]
        normalized = [clean_json(dict(r, cohorts=sorted(r.get('cohorts') or []))) for r in rows]
        normalized.sort(key=canonical)
        ids = sorted(r['event_id'] for r in rows if isinstance(r.get('event_id'), str) and r['event_id'])
        ids_hash = digest(ids)
        ids_path = path.with_name(f'{domain}.ids-{ids_hash}.json')
        results = [evaluate(m, rows, len(family['members'])) for m in family['members']]
        for result, adjusted in zip(results, holm([r['p'] for r in results])):
            result['holm_p'] = adjusted
            result['nomination'], nomination_reason = nominate(result, presealed and not force)
            if result['reason'] == 'tested':
                result['reason'] = nomination_reason
        try:
            head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).resolve().parent,
                                  text=True, capture_output=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            head = None
        output = {'domain': domain, 'quarter': quarter, 'family': family, 'presealed': presealed,
                  'exploratory': force or not presealed, 'sealed_late': family.get('sealed_late', not presealed),
                  'thresholds': {'min_days': SCREEN_MIN_DAYS[domain], 'min_n': judge.MIN_N[domain]},
                  'sample': {'row_count': len(rows), 'invalid_rows_removed': len(raw_rows) - len(rows), 'invalid_market_rows': invalid_market, 'id_count': len(ids), 'ids_sha256': ids_hash,
                             'ids_file': ids_path.name, 'ids_unavailable': len(ids) != len(rows)},
                  'pairs': 'not_supported_by_dsl',
                  'input_sha256': digest(normalized), 'code_head': head,
                  'method': 'day-cluster robust normal one-sided; Bonferroni simultaneous lower bound',
                  'generated_at': now.isoformat(), 'results': results,
                  'nominations': [r for r in results if r['nomination'] == 'candidate'],
                  'pending_market_check': [r for r in results if r['nomination'] == 'needs_market_check']}
        if ids_path.exists() and json.loads(ids_path.read_text(encoding='utf-8')) != ids:
            raise ValueError(f'invalid ID list: {ids_path}')
        atomic_write(ids_path, ids)
        atomic_write(path, output)
        return 'written'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('seal', 'run'):
        p = sub.add_parser(name)
        p.add_argument('--quarter')
        p.add_argument('--domain', choices=DOMAINS)
        p.add_argument('--due', action='store_true')
        if name == 'run':
            p.add_argument('--force', action='store_true')
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    if args.due and (args.quarter or (args.command == 'run' and args.force)):
        parser.error('--due cannot be combined with --quarter or --force')
    if not args.due and not args.quarter:
        parser.error('--quarter required')
    not_due = set()
    if not args.due:
        _, requested_end = quarter_bounds(args.quarter)
        for domain in (args.domain,) if args.domain else DOMAINS:
            today = now.astimezone(domain_zone(domain)).date()
            if args.command == 'seal' and args.quarter < quarter_of(today):
                parser.error('cannot seal a past quarter')
            if args.command == 'run' and not args.force and today < requested_end + timedelta(days=7):
                if args.domain:
                    parser.error('screen is due on the eighth day after quarter end')
                not_due.add(domain)  # 各域自己時區判到期：一個未到唔阻其他域
        if not_due and not_due == set((args.domain,) if args.domain else DOMAINS):
            parser.error('screen is due on the eighth day after quarter end')
    root = judge.control_root()
    statuses = {}
    manifests = {}
    for domain in (args.domain,) if args.domain else DOMAINS:
        if domain in not_due:
            statuses[domain] = {'status': 'not_due'}
            manifests.setdefault(args.quarter, {})[domain] = statuses[domain]
            continue
        today = now.astimezone(domain_zone(domain)).date()
        if args.due:
            start, end = quarter_bounds(quarter_of(today))
            quarter = quarter_of(start - timedelta(days=1)) if args.command == 'run' else quarter_of(end)
        else:
            quarter = args.quarter
        start, end = quarter_bounds(quarter)
        try:
            if args.command == 'seal' and quarter < quarter_of(today):
                raise ValueError('cannot seal a past quarter')
            if args.command == 'run' and not args.force and today < end + timedelta(days=7):
                raise ValueError('screen is due on the eighth day after quarter end')
            if args.command == 'seal':
                family = seal(domain, quarter, root, now)
                statuses[domain] = {'status': 'ok', 'sha256': family['sha256']}
            else:
                state = screen(domain, quarter, root, now=now, force=args.force)
                path = root / 'learning' / 'screens' / quarter / f'{domain}.json'
                if state == 'missing_family':
                    statuses[domain] = {'status': 'missing_family'}
                elif args.force:
                    statuses[domain] = {'status': 'exploratory', 'result': state}
                else:
                    result = json.loads(path.read_text(encoding='utf-8'))
                    status = 'insufficient' if all(r.get('reason') == 'insufficient samples or days' for r in result['results']) else 'ok'
                    statuses[domain] = {'status': status, 'result': state}
            print(domain, quarter, statuses.get(domain, {'status': 'exploratory'}))
        except Exception as exc:
            statuses[domain] = {'status': 'failed', 'error': f'{type(exc).__name__}: {exc}'}
            print(domain, quarter, statuses[domain])
        manifests.setdefault(quarter, {})[domain] = statuses.get(domain, {'status': 'exploratory'})
    for quarter, quarter_statuses in manifests.items() if not getattr(args, 'force', False) else ():
        folder = root / 'learning' / ('screens' if args.command == 'run' else 'seal_runs') / quarter
        manifest = folder / 'manifest.json'
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / '.manifest.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            old = json.loads(manifest.read_text()) if manifest.exists() else {}
            merged = old.get('domains', {})
            merged.update(quarter_statuses)
            for domain in DOMAINS:
                merged.setdefault(domain, {'status': 'failed', 'error': 'not run'})
            payload = {'quarter': quarter, 'domains': merged, 'status': 'failed' if any(v['status'] == 'failed' for v in merged.values()) else 'ok', 'generated_at': now.isoformat()}
            atomic_write(manifest, payload, force=True)
    return int(any(v['status'] == 'failed' for v in statuses.values()))


if __name__ == '__main__':
    raise SystemExit(main())
