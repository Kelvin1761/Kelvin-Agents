#!/usr/bin/env python3
"""Create immutable proposals from formal quarterly nominations only.

Gap approximates abs(group residual) / (1 - coverage), assuming overall
calibration; it is not a directly observed difference in placement rates.
"""
import argparse
import ast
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
import learning_split
import quarterly_screen as screen
from learning_chain import canonical

AU_SCRIPTS = Path(__file__).resolve().parents[1] / 'au_racing' / 'au_wong_choi_auto' / 'scripts'


def _au_registered_arm():
    """Lazy import: only AU proposals need the AU engine helpers."""
    import sys
    if str(AU_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(AU_SCRIPTS))
    import au_registered_arm
    return au_registered_arm


def freeze_au_weights(root, arm_id, obj, dev_raw, *, fit_cutoff, born, fit_rows=None):
    """Compile the AU template and fit/seal its frozen weights once (SL-PR3c-1).
    Returns the power-report fragment; never raises for a template or fit refusal."""
    module = _au_registered_arm()
    try:
        compiled = module.compile_au_arm({'arm_id': arm_id, 'dsl': obj})
    except ValueError as exc:
        return 'template_unmapped', {'status': 'template_unmapped', 'reason': str(exc)}
    kwargs = {} if fit_rows is None else {'collect_races': fit_rows}
    try:
        sha, doc = module.freeze_once(root, compiled, lambda: module.fit_weights(
            compiled, dev_raw, fit_cutoff=fit_cutoff, born=born, direction=obj['direction'], **kwargs))
    except (ValueError, KeyError, ZeroDivisionError) as exc:
        return 'fit_rejected', {'status': 'fit_rejected', 'reason': str(exc)}
    return None, {'status': 'sealed', 'sha256': sha, 'weights': doc['weights'], 'program_sha256': doc['program_sha256']}

RULES = {
    'au': {'sample_unit': 'race: meeting|race'},
    'hkjc': {'sample_unit': 'race: meeting|race'},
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


def au_contract_dev_end(dates):
    """Return the last development race date under the locked 15% split."""
    unique = sorted({date.fromisoformat(day) for day in dates})
    holdout_count = max(1, math.ceil(len(unique) * .15))
    if len(unique) <= holdout_count:
        raise ValueError('AU corpus has no development dates')
    return unique[-holdout_count - 1].isoformat()


def window_details(raw, domain, configured, *, split=None):
    configured_date = date.fromisoformat(configured) if configured is not None else None
    if split is not None:
        if configured_date is None:
            if domain not in ('au', 'hkjc') or not split['keys']:
                raise ValueError('window_end missing')
            configured_date = date.fromisoformat(max(split['keys']))
        return {'window_end': configured_date.isoformat()}
    if domain != 'au':
        if configured_date is None: raise ValueError('window_end missing')
        return {'window_end': configured_date.isoformat()}
    records = json.loads(raw)['races']
    contract = date.fromisoformat(au_contract_dev_end([record['date'] for record in records]))
    effective = min(configured_date, contract) if configured_date else contract
    return {'window_end': effective.isoformat(), 'configured_window_end': configured,
            'contract_dev_end': contract.isoformat(),
            'window_end_clamped': configured_date is None or configured_date > contract}


def dev_snapshot(raw, domain, window_end, *, split=None):
    """Filter race records before any runner sees the corpus."""
    if domain == 'au':
        window_end = window_details(raw, domain, window_end, split=split)['window_end']
    cutoff = date.fromisoformat(window_end)
    if domain == 'hkjc' and split is None:
        # Read the replay ruler's single authoritative window without importing it.
        ruler = Path(__file__).resolve().parents[1] / 'hkjc_racing' / 'hkjc_reflector' / 'scripts' / 'hkjc_replay_compare_v5.py'
        tree = ast.parse(ruler.read_text(encoding='utf-8'))
        definitions = [n.value for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'WIN' for t in n.targets)]
        if len(definitions) != 1: raise ValueError('HKJC dev window unavailable')
        limit = date.fromisoformat(ast.literal_eval(definitions[0])['dev'][1])
        if cutoff > limit: raise ValueError('window_end exceeds HKJC dev window')
    if domain == 'au':
        corpus = json.loads(raw)
        records = corpus['races']
    else:
        records = [json.loads(line) for line in raw.decode('utf-8').splitlines() if line.strip()]
    kept, dates = [], []
    keys = set(split['keys']) if split is not None else None
    for record in records:
        if keys is not None:
            identity = learning_split._record_key(record, domain, split)
            if identity not in keys:
                continue
        try:
            day = date.fromisoformat(record.get('date') or record.get('day') or record.get('match_date'))
        except (KeyError, TypeError, ValueError):
            continue
        if day <= cutoff and (domain != 'hkjc' or date(2020, 9, 1) <= day <= date(2024, 7, 31)):
            kept.append(record); dates.append(day)
    if not kept or max(dates) > cutoff:
        raise ValueError('empty or invalid dev corpus')
    if domain == 'au':
        corpus['races'] = kept
        output = (json.dumps(corpus, ensure_ascii=False, sort_keys=True) + '\n').encode()
    else:
        output = ''.join(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n' for row in kept).encode()
    return output, {'rows': len(kept), 'min_date': min(dates).isoformat(), 'max_date': max(dates).isoformat()}


def validate_hkjc_prob_mapping(mapping, born):
    """Validate the mapping signed with an HKJC proposal; never consult live calibration."""
    import re
    keys = {'source', 'beta_win', 'beta_source', 'calibration_sha256', 'fit_until'}
    if not isinstance(mapping, dict) or set(mapping) != keys:
        raise ValueError('needs_resign: HKJC probability mapping missing')
    beta = mapping['beta_win']
    if (mapping['source'] != 'model_probability.v1'
            or mapping['beta_source'] not in ('current_model', 'reference_all_models')
            or type(beta) not in (int, float) or not math.isfinite(beta) or beta <= 0
            or not isinstance(mapping['calibration_sha256'], str)
            or not re.fullmatch(r'[0-9a-f]{64}', mapping['calibration_sha256'])):
        raise ValueError('invalid HKJC probability mapping')
    try:
        fit_until = date.fromisoformat(mapping['fit_until'])
        born_day = dsl._utc(born).astimezone(ZoneInfo('Asia/Hong_Kong')).date()
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError('invalid HKJC calibration date') from exc
    if fit_until >= born_day:
        raise ValueError('HKJC calibration must precede proposal')
    return mapping


def hkjc_prob_mapping(path, born):
    raw = Path(path).read_bytes()
    calibration = dsl.load_dsl_json(raw.decode('utf-8'))
    current = calibration.get('status') == 'ok'
    source = calibration if current else calibration.get('reference_all_models')
    if not isinstance(source, dict) or source.get('status') != 'ok':
        raise ValueError('HKJC probability calibration unavailable')
    return validate_hkjc_prob_mapping({
        'source': 'model_probability.v1', 'beta_win': source.get('beta_win'),
        'beta_source': 'current_model' if current else 'reference_all_models',
        'calibration_sha256': hashlib.sha256(raw).hexdigest(),
        'fit_until': source.get('fit_until'),
    }, born)


def propose(quarter, domain, *, root=None, now=None, runner=None, fit_rows=None, hkjc_offsets=None):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    start, end = screen.quarter_bounds(quarter)
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    today = now.astimezone(screen.domain_zone(domain)).date()
    if today < end + timedelta(days=7): raise ValueError('screen not yet due')
    if domain not in RULES: raise ValueError('unknown domain')
    split = None if domain == 'nba' else learning_split.optional_split(root, domain)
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
    # NBA is forward-only: it never uses the development power profile, so a bad config must not block it.
    config = (dsl.load_dsl_json(config_path.read_text(encoding='utf-8'))
              if domain != 'nba' and config_path.exists() else {})
    profile = config.get(domain) or {}
    base = profile.get('base')
    try:
        if domain in ('hkjc', 'nba'):
            raise ValueError('forward blind: no development power')
        if split is not None:
            records, baseline_sha = learning_split.read_dev(root, domain, with_digest=True)
            baseline_raw = learning_split.dev_baseline(records, domain)
            if Path(base).resolve() != learning_split.dev_path(root, domain, learning_split.split_version(root, domain, split)).resolve():
                raise ValueError('baseline must be the sealed dev file')
        else:
            raise ValueError('split manifest missing')
        if (not isinstance(base, str) or not isinstance(baseline_sha, str) or len(baseline_sha) != 64
                or any(c not in '0123456789abcdef' for c in baseline_sha) or baseline_sha != profile.get('sha256')):
            raise ValueError('baseline missing or sha256 mismatch')
        window = window_details(baseline_raw, domain, profile.get('window_end'), split=split) if domain in ('au', 'hkjc') else None
        if window and date.fromisoformat(window['window_end']) >= start:
            raise ValueError('window_end must precede quarter')
        if window:
            checked_raw, _ = dev_snapshot(baseline_raw, domain, window['window_end'], split=split)
            if not learning_power.eligible_count(domain, checked_raw):
                raise ValueError('power ruler has no eligible development races')
            learning_power.validate_calibration(domain, checked_raw)
        profile_error = None
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        baseline_raw = None
        baseline_sha = None
        profile_error = str(exc)
    result = []
    for nomination in data.get('nominations', []):
        member = nomination.get('member')
        if nomination.get('nomination') != 'candidate' or member not in family['members']: continue
        template = next(((name, t) for name, t in dsl.TEMPLATES.items() if t['domain'] == domain and quarter >= t.get('min_quarter', '') and not t.get('template_status') and json.loads(json.dumps(dsl.mechanism_key(domain, [t['atom']], t['direction']))) == member and t['atom'] in dsl.atoms().get(domain, [])), None)
        if not template: continue
        name, t = template
        if domain == 'nba':
            if quarter < '2027Q1': continue
            t = dict(t, ruler='paired_log_loss')
        arm_id = domain + '-' + hashlib.sha256(screen.canonical([domain, quarter, member[1], member[2]]).encode()).hexdigest()[:16]
        out = root / 'learning' / 'proposals' / quarter / domain / (arm_id + '.json')
        if out.exists():
            proposal_digest(out)
            prior = dsl.load_dsl_json(out.read_text(encoding='utf-8'))
            if prior.get('screen_sha256') != screen_sha: raise ValueError('screen digest mismatch')
            if prior.get('status') == 'l3_full':
                _write_once(root / 'learning' / 'proposal_blocked' / (content_digest(prior) + '.json'), prior)
                out.with_suffix('.sha256').unlink()
                out.unlink()
            else:
                if domain == 'hkjc':
                    validate_hkjc_prob_mapping(prior.get('prob_mapping'), prior['born'])
                if domain == 'hkjc' and hkjc_offsets is not None and hkjc_offsets.get(prior['dsl']['template_id']) != prior['power']['frozen']['delta_logit']:
                    raise ValueError('existing fixed offset differs from proposal')
                result.append(prior)
                continue
        obj = {k: t[k] for k in ('domain', 'direction', 'ruler', 'N', 'min_days', 'params')}
        obj.update(template_id=name, family=family['family_id'], cohort=[t['atom']], end_date=(today + timedelta(days=t.get('duration_days', 365))).isoformat())
        if domain in ('hkjc', 'nba'):
            obj.update(version=2, sample_unit=RULES[domain]['sample_unit'])
        if domain == 'hkjc':
            import hkjc_registered_arm as hkarm
            from wongchoi_paths import HK_RACING
            try:
                prob_mapping = hkjc_prob_mapping(Path(HK_RACING) / 'HKJC_Prob_Calibration.json', now.isoformat())
            except (OSError, ValueError, TypeError) as exc:
                result.append({'arm_id': arm_id, 'dsl': obj, 'status': 'prob_mapping_unavailable', 'reason': str(exc)})
                continue
            offsets = hkjc_offsets or {}
            delta = offsets.get(name)
            try:
                treatment = hkarm.fixed_offset(arm_id, name, delta)
            except ValueError:
                result.append({'arm_id': arm_id, 'dsl': obj, 'status': 'fixed_offset_required'})
                continue
            sha, stored = hkarm.freeze_once(root, arm_id, lambda: treatment)
            hkarm.load_fixed(root, arm_id, sha, name, delta)
            result_doc = {'status': 'dev_unavailable', 'mode': 'forward_blind'}
            result_path = root / 'learning' / 'power' / arm_id / 'result.json'
            if not _write_once(result_path, result_doc) and dsl.load_dsl_json(result_path.read_text()) != result_doc:
                raise ValueError('power result conflict')
            power = dict(result_doc, result_sha256=hashlib.sha256(result_path.read_bytes()).hexdigest(),
                         frozen={'status': 'sealed', 'sha256': sha, 'delta_logit': delta})
            inputs = None
        elif domain == 'nba':
            import nba_registered_arm as nba_arm
            delta = -0.10 if t['direction'] == 'model_over' else 0.10
            treatment = nba_arm.fixed_offset(arm_id, name, delta)
            sha, _ = nba_arm.freeze_once(root, arm_id, lambda: treatment)
            nba_arm.load_fixed(root, arm_id, sha, name, delta)
            result_doc = {'status': 'dev_unavailable', 'mode': 'forward_blind'}
            result_path = root / 'learning' / 'power' / arm_id / 'result.json'
            if not _write_once(result_path, result_doc) and dsl.load_dsl_json(result_path.read_text()) != result_doc: raise ValueError('power result conflict')
            power = dict(result_doc, result_sha256=hashlib.sha256(result_path.read_bytes()).hexdigest(), frozen={'status': 'sealed', 'sha256': sha, 'delta_logit': delta})
        else:
            power = None
        total = data.get('sample', {}).get('row_count')
        n, effect = nomination.get('n'), nomination.get('effect')
        if domain not in ('hkjc', 'nba'):
            try:
                coverage = n / total
                gap_pp = abs(effect * 100) / (1 - coverage)
                inputs = {'effect_pp': effect * 100, 'coverage': coverage, 'gap_pp': gap_pp, 'seeds': 100, 'window': 'dev', 'base': base, 'baseline_sha256': baseline_sha}
                if not math.isfinite(coverage) or not math.isfinite(gap_pp):
                    raise ValueError('nonfinite inputs')
            except (TypeError, ValueError, ZeroDivisionError):
                inputs = {'effect_pp': None, 'coverage': None, 'gap_pp': None, 'base': base, 'baseline_sha256': baseline_sha}
                power = ({'status': 'power_profile_missing', 'error': profile_error}
                         if profile_error else {'status': 'power_inputs_out_of_range'})
            else:
                if profile_error:
                    power = {'status': 'power_profile_missing', 'error': profile_error}
                elif domain == 'hkjc':
                    # The legacy synthetic full-dev runner does not measure the
                    # registered offset or the 400-race/30-day design. Fail closed.
                    power = {'status': 'power_profile_missing', 'error': 'HKJC v2 offset power runner unavailable'}
                elif watching >= 10:
                    power = {'status': 'l3_full'}
                elif domain in ('nba', 'tennis'):
                    power = {'status': 'power_profile_missing'}
                elif not 0 < coverage < .5 or not 0 < gap_pp < 50:
                    power = {'status': 'power_inputs_out_of_range'}
                elif profile_error:
                    power = {'status': 'power_profile_missing', 'error': profile_error}
                else:
                    dev_raw, dev_info = dev_snapshot(baseline_raw, domain, window['window_end'], split=split)
                    snapshot = out.with_suffix('.devdata')
                    proposal_root = root / 'learning' / 'proposals'
                    for part in (snapshot, *snapshot.parents):
                        if part.is_symlink():
                            raise OSError('dev snapshot symlink rejected')
                    if not snapshot.resolve().is_relative_to(proposal_root.resolve()):
                        raise OSError('dev snapshot outside proposal root')
                    snapshot.parent.mkdir(parents=True, exist_ok=True)
                    dev_sha = hashlib.sha256(dev_raw).hexdigest()
                    reports = []
                    # A failed run must not reserve the immutable snapshot name.
                    with tempfile.TemporaryDirectory(dir=snapshot.parent, prefix='.power-') as temp_dir:
                        temporary_snapshot = Path(temp_dir) / 'devdata'
                        with temporary_snapshot.open('xb') as f:
                            f.write(dev_raw); f.flush(); os.fsync(f.fileno())
                        power = learning_power.power_check({'domain': domain, 'gap_pp': gap_pp, 'coverage': coverage}, base=str(temporary_snapshot), runner=runner, capture=reports)
                        if reports:
                            try:
                                os.link(temporary_snapshot, snapshot)
                            except FileExistsError:
                                if snapshot.is_symlink() or snapshot.read_bytes() != dev_raw:
                                    raise ValueError('dev snapshot conflict')
                            fd_dir = os.open(snapshot.parent, os.O_RDONLY)
                            try: os.fsync(fd_dir)
                            finally: os.close(fd_dir)
                    if reports:
                        if snapshot.is_symlink() or hashlib.sha256(snapshot.read_bytes()).hexdigest() != dev_sha:
                            raise ValueError('dev snapshot hash mismatch')
                        result_path = root / 'learning' / 'power' / arm_id / 'result.json'
                        # Bind the raw seed runs to the exact runner inputs (Sol r6):
                        # the same runs must not back a proposal with a different gap/coverage/corpus.
                        result_doc = {'arm_id': arm_id, 'domain': domain, 'gap_pp': gap_pp, 'coverage': coverage,
                                      'dev_corpus_sha256': dev_sha, 'runs': reports[0]}
                        if not _write_once(result_path, result_doc):
                            if dsl.load_dsl_json(result_path.read_text()) != result_doc:
                                raise ValueError('power result conflict')
                        power['result_sha256'] = hashlib.sha256(result_path.read_bytes()).hexdigest()
                    power['baseline'] = dict(window, path=str(Path(base).resolve()), sha256=baseline_sha)
                    power['dev_corpus'] = dict(dev_info, path=str(snapshot.resolve()), sha256=dev_sha)
                    if domain == 'au' and power.get('status') == 'power_ok':
                        blocked, frozen = freeze_au_weights(root, arm_id, obj, dev_raw, fit_cutoff=(today - timedelta(days=1)).isoformat(),
                                                            born=now.isoformat(), fit_rows=fit_rows)
                        power['frozen'] = frozen
                        if blocked: power['status'] = blocked
            power['inputs'] = inputs
        proposal = {'arm_id': arm_id, 'domain': domain, 'quarter': quarter, 'born': now.isoformat(), 'dsl': obj,
                    'metadata': {'arm_id': arm_id, 'baseline': base or 'unconfigured', 'source_atomic_sha256': hashlib.sha256(dsl.ATOMS_PATH.read_bytes()).hexdigest(), 'fit_cutoff': (today - timedelta(days=1)).isoformat(), 'sample_unit': RULES[domain]['sample_unit'], 'ordering': ORDERING, 'cutoff_rule': CUTOFF_RULE if domain != 'hkjc' else 'through last event start on end_date in Asia/Hong_Kong'},
                    'status': 'l3_full' if watching >= 10 and (domain in ('hkjc', 'nba') or not profile_error) else power['status'], 'power': power, 'screen_sha256': screen_sha,
                    'split': {'domain': domain, 'keys_sha256': split['keys_sha256'], 'version': learning_split.split_version(root, domain, split), 'manifest_sha256': split['manifest_sha256']} if split is not None else None}
        if domain == 'hkjc':
            proposal['prob_mapping'] = prob_mapping
        proposal['proposal_sha256'] = content_digest(proposal)
        if proposal['status'] == 'l3_full' or power['status'] in ('power_profile_missing', 'power_error'):
            # A transient missing prerequisite must never reserve the immutable arm ID.
            blocked_id = content_digest(proposal)
            _write_once(root / 'learning' / 'proposal_blocked' / (blocked_id + '.json'), proposal)
            result.append(proposal)
            continue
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
    warnings = learning_quota.migration_warnings(root) if (root / 'learning' / 'registrations.sqlite').exists() else []
    return {'proposals': proposals, 'quota': {'pending': [s for s in slots if s['status'] == 'pending'], 'committed': [s for s in slots if s['status'] == 'committed'], 'migration_conflicts': warnings}}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    cmd = sub.add_parser('propose'); cmd.add_argument('--quarter', required=True); cmd.add_argument('--domain', choices=RULES); cmd.add_argument('--hkjc-delta-logit', type=float)
    sub.add_parser('status')
    a = p.parse_args()
    if a.command == 'status': out = status()
    else:
        out = {}
        for domain in (a.domain,) if a.domain else RULES:
            try: out[domain] = propose(a.quarter, domain, hkjc_offsets={k: a.hkjc_delta_logit for k in ('hkjc_draw_one', 'hkjc_days_ind')} if a.hkjc_delta_logit is not None and domain == 'hkjc' else None)
            except FileNotFoundError: out[domain] = {'status': 'screen_missing'}
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == '__main__': main()
