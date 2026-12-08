#!/usr/bin/env python3
"""Create immutable proposals from formal quarterly nominations only.

Gap approximates abs(group residual) / (1 - coverage), assuming overall
calibration; it is not a directly observed difference in placement rates.
"""
import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo

import hypothesis_judge
import learning_arm_dsl as dsl
import learning_power
import learning_quota
import quarterly_screen as screen
from learning_chain import canonical

RULES = {
    'au': {'sample_unit': 'horse: meeting|race|horse_no'},
    'hkjc': {'sample_unit': 'horse: meeting|race|horse_no'},
    'nba': {'sample_unit': 'leg'},
    'tennis': {'sample_unit': 'bet'},
}
ORDERING = 'event_start ascending, then event_id ascending'
CUTOFF_RULE = 'through last event start on end_date in Australia/Sydney'
SYDNEY = ZoneInfo('Australia/Sydney')


def _write_once(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.proposal-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False, sort_keys=True, allow_nan=False)
            f.write('\n'); f.flush(); os.fsync(f.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            return False
        fd_dir = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(fd_dir)
        finally: os.close(fd_dir)
        return True
    finally:
        os.unlink(tmp)


def content_digest(proposal):
    return hashlib.sha256(canonical({k: v for k, v in proposal.items() if k != 'proposal_sha256'}).encode()).hexdigest()


def proposal_digest(path):
    path = Path(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    seal = path.with_suffix('.sha256')
    if not seal.is_file() or seal.read_text(encoding='utf-8').strip() != digest:
        raise ValueError('proposal digest mismatch')
    return digest


def propose(quarter, domain, *, root=None, now=None, runner=None):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    start, end = screen.quarter_bounds(quarter)
    today = (now or datetime.now(timezone.utc)).astimezone(SYDNEY).date()
    if today < end + timedelta(days=7): raise ValueError('screen not yet due')
    if domain not in RULES: raise ValueError('unknown domain')
    path = root / 'learning' / 'screens' / quarter / (domain + '.json')
    screen_raw = path.read_bytes()
    screen_sha = hashlib.sha256(screen_raw).hexdigest()
    for existing in (root / 'learning' / 'proposals' / quarter / domain).glob('*.json'):
        proposal_digest(existing)
        prior = dsl.load_dsl_json(existing.read_text(encoding='utf-8'))
        if prior.get('screen_sha256') != screen_sha: raise ValueError('screen digest mismatch')
    data = dsl.load_dsl_json(screen_raw.decode('utf-8'))
    if data.get('exploratory') is not False or data.get('presealed') is not True:
        return []
    if data.get('domain') != domain or data.get('quarter') != quarter:
        raise ValueError('screen identity mismatch')
    old = dsl.control_root
    try:
        dsl.control_root = lambda: root
        family = dsl.read_family(f'{domain}-L4-{quarter}', domain)
    finally:
        dsl.control_root = old
    if not family or family != data.get('family'): raise ValueError('screen family mismatch')
    ledger = root / 'learning' / 'hypotheses.jsonl'
    rows = [dsl.load_dsl_json(line) for line in ledger.read_text(encoding='utf-8').splitlines() if line.strip()] if ledger.exists() else []
    watching = sum(1 for row in rows if row.get('domain') == domain and hypothesis_judge._effective_state(row) == 'watching')
    config_path = root / 'learning' / 'power_config.json'
    config = dsl.load_dsl_json(config_path.read_text(encoding='utf-8')) if config_path.exists() else {}
    profile = config.get(domain) or {}
    base = profile.get('base')
    try:
        baseline_raw = Path(base).read_bytes() if isinstance(base, str) and Path(base).is_file() else None
        baseline_sha = hashlib.sha256(baseline_raw).hexdigest() if baseline_raw is not None else None
    except OSError:
        baseline_sha = None
    try:
        if not baseline_sha or baseline_sha != profile.get('sha256'):
            raise ValueError('baseline missing or sha256 mismatch')
        if date.fromisoformat(profile['window_end']) >= start:
            raise ValueError('window_end must precede quarter')
        profile_error = None
    except (KeyError, TypeError, ValueError) as exc:
        profile_error = str(exc)
    result = []
    for nomination in data.get('nominations', []):
        member = nomination.get('member')
        if nomination.get('nomination') != 'candidate' or member not in family['members']: continue
        template = next(((name, t) for name, t in dsl.TEMPLATES.items() if not t.get('template_status') and json.loads(json.dumps(dsl.mechanism_key(domain, [t['atom']], t['direction']))) == member and t['atom'] in dsl.atoms().get(domain, [])), None)
        if not template: continue
        name, t = template
        arm_id = domain + '-' + hashlib.sha256(screen.canonical([domain, quarter, member[1], member[2]]).encode()).hexdigest()[:16]
        out = root / 'learning' / 'proposals' / quarter / domain / (arm_id + '.json')
        if out.exists():
            proposal_digest(out)
            prior = dsl.load_dsl_json(out.read_text(encoding='utf-8'))
            if prior.get('screen_sha256') != screen_sha: raise ValueError('screen digest mismatch')
            result.append(prior)
            continue
        obj = {k: t[k] for k in ('domain', 'direction', 'ruler', 'N', 'min_days', 'params')}
        obj.update(template_id=name, family=family['family_id'], cohort=[t['atom']], end_date=(today + timedelta(days=t.get('duration_days', 365))).isoformat())
        total = data.get('sample', {}).get('row_count')
        n, effect = nomination.get('n'), nomination.get('effect')
        try:
            coverage = n / total
            gap_pp = abs(effect * 100) / (1 - coverage)
            inputs = {'effect_pp': effect * 100, 'coverage': coverage, 'gap_pp': gap_pp, 'seeds': 100, 'window': 'dev', 'base': base, 'baseline_sha256': baseline_sha}
            if not math.isfinite(coverage) or not math.isfinite(gap_pp):
                raise ValueError('nonfinite inputs')
            if watching >= 10:
                power = {'status': 'l3_full'}
            elif domain in ('nba', 'tennis'):
                power = {'status': 'power_profile_missing'}
            elif not 0 < coverage < .5 or not 0 < gap_pp < 50:
                power = {'status': 'power_inputs_out_of_range'}
            elif profile_error:
                power = {'status': 'power_profile_missing', 'error': profile_error}
            else:
                with tempfile.TemporaryDirectory(prefix='learning-power-') as temp_dir:
                    snapshot = Path(temp_dir) / Path(base).name
                    snapshot.write_bytes(baseline_raw)
                    if hashlib.sha256(snapshot.read_bytes()).hexdigest() != baseline_sha: raise ValueError('baseline snapshot hash mismatch')
                    power = learning_power.power_check({'domain': domain, 'gap_pp': gap_pp, 'coverage': coverage}, base=str(snapshot), runner=runner)
                power['baseline'] = {'sha256': baseline_sha, 'window_end': profile['window_end']}
        except (TypeError, ValueError, ZeroDivisionError):
            inputs = {'effect_pp': None, 'coverage': None, 'gap_pp': None, 'base': base, 'baseline_sha256': baseline_sha}
            power = {'status': 'power_inputs_out_of_range'}
        power['inputs'] = inputs
        proposal = {'arm_id': arm_id, 'domain': domain, 'quarter': quarter, 'born': today.isoformat(), 'dsl': obj,
                    'metadata': {'arm_id': arm_id, 'baseline': base or 'unconfigured', 'source_atomic_sha256': hashlib.sha256(dsl.ATOMS_PATH.read_bytes()).hexdigest(), 'fit_cutoff': (today - timedelta(days=1)).isoformat(), 'sample_unit': RULES[domain]['sample_unit'], 'ordering': ORDERING, 'cutoff_rule': CUTOFF_RULE},
                    'status': 'l3_full' if watching >= 10 else power['status'], 'power': power, 'screen_sha256': screen_sha}
        proposal['proposal_sha256'] = content_digest(proposal)
        out = root / 'learning' / 'proposals' / quarter / domain / (arm_id + '.json')
        created = _write_once(out, proposal)
        if created:
            # A missing seal after interruption is deliberately fail-closed.
            seal = out.with_suffix('.sha256')
            fd = os.open(seal, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w') as f:
                f.write(hashlib.sha256(out.read_bytes()).hexdigest() + '\n'); f.flush(); os.fsync(f.fileno())
            fd_dir = os.open(out.parent, os.O_RDONLY)
            try: os.fsync(fd_dir)
            finally: os.close(fd_dir)
        proposal_digest(out)
        result.append(dsl.load_dsl_json(out.read_text(encoding='utf-8')))
    return result


def status(root=None):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    proposals = []
    for path in sorted((root / 'learning' / 'proposals').glob('*/*/*.json')):
        obj = dsl.load_dsl_json(path.read_text(encoding='utf-8'))
        proposals.append({k: obj.get(k) for k in ('quarter', 'domain', 'arm_id', 'status')})
    slots = learning_quota.slots(root)
    return {'proposals': proposals, 'quota': {'pending': [s for s in slots if s['status'] == 'pending'], 'committed': [s for s in slots if s['status'] == 'committed']}}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    cmd = sub.add_parser('propose'); cmd.add_argument('--quarter', required=True); cmd.add_argument('--domain', choices=RULES)
    sub.add_parser('status')
    a = p.parse_args()
    if a.command == 'status': out = status()
    else:
        out = {}
        for domain in (a.domain,) if a.domain else RULES:
            try: out[domain] = propose(a.quarter, domain)
            except FileNotFoundError: out[domain] = {'status': 'screen_missing'}
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == '__main__': main()
