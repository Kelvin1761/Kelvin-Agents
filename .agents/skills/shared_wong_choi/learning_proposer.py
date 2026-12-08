#!/usr/bin/env python3
"""Create immutable proposals from formal quarterly nominations only.

Gap approximates abs(group residual) / (1 - coverage), assuming overall
calibration; it is not a directly observed difference in placement rates.
"""
import argparse
from datetime import datetime, timedelta, timezone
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


def propose(quarter, domain, *, root=None, now=None, runner=None):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    screen.quarter_bounds(quarter)
    if domain not in RULES: raise ValueError('unknown domain')
    path = root / 'learning' / 'screens' / quarter / (domain + '.json')
    data = dsl.load_dsl_json(path.read_text(encoding='utf-8'))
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
    today = (now or datetime.now(timezone.utc)).astimezone(SYDNEY).date()
    ledger = root / 'learning' / 'hypotheses.jsonl'
    rows = [dsl.load_dsl_json(line) for line in ledger.read_text(encoding='utf-8').splitlines() if line.strip()] if ledger.exists() else []
    watching = sum(1 for row in rows if row.get('domain') == domain and hypothesis_judge._effective_state(row) == 'watching')
    config_path = root / 'learning' / 'power_config.json'
    config = dsl.load_dsl_json(config_path.read_text(encoding='utf-8')) if config_path.exists() else {}
    base = (config.get(domain) or {}).get('base')
    baseline_sha = hashlib.sha256(Path(base).read_bytes()).hexdigest() if base and Path(base).is_file() else None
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
            result.append(dsl.load_dsl_json(out.read_text(encoding='utf-8')))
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
            elif base and baseline_sha is None:
                power = {'status': 'power_error', 'error': 'baseline file missing'}
            else:
                power = learning_power.power_check({'domain': domain, 'gap_pp': gap_pp, 'coverage': coverage}, base=base, runner=runner)
        except (TypeError, ValueError, ZeroDivisionError):
            inputs = {'effect_pp': None, 'coverage': None, 'gap_pp': None, 'base': base, 'baseline_sha256': baseline_sha}
            power = {'status': 'power_inputs_out_of_range'}
        power['inputs'] = inputs
        proposal = {'arm_id': arm_id, 'domain': domain, 'quarter': quarter, 'born': today.isoformat(), 'dsl': obj,
                    'metadata': {'arm_id': arm_id, 'baseline': base or 'unconfigured', 'source_atomic_sha256': hashlib.sha256(dsl.ATOMS_PATH.read_bytes()).hexdigest(), 'fit_cutoff': (today - timedelta(days=1)).isoformat(), 'sample_unit': RULES[domain]['sample_unit'], 'ordering': ORDERING, 'cutoff_rule': CUTOFF_RULE},
                    'status': 'l3_full' if watching >= 10 else power['status'], 'power': power}
        out = root / 'learning' / 'proposals' / quarter / domain / (arm_id + '.json')
        _write_once(out, proposal)
        result.append(dsl.load_dsl_json(out.read_text(encoding='utf-8')))
    return result


def status(root=None):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    proposals = []
    for path in sorted((root / 'learning' / 'proposals').glob('*/*/*.json')):
        obj = dsl.load_dsl_json(path.read_text(encoding='utf-8'))
        proposals.append({k: obj.get(k) for k in ('quarter', 'domain', 'arm_id', 'status')})
    return {'proposals': proposals, 'quota': learning_quota.slots(root)}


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
