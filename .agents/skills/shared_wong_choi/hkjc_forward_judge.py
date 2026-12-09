"""Post-seal HKJC forward evaluation. Never read outcomes until the seal is verified."""
from __future__ import annotations

import json
import math
import re
from datetime import date
from pathlib import Path

import hkjc_registered_forward as forward
from hkjc_forward_statistics import paired_logloss


def verified_sample(arm, seal_path, meetings_root, *, core=None, observation_root=None):
    """Reconstruct exactly the sealed races, rechecking their witnessed snapshot hashes."""
    path = Path(seal_path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('sample_unavailable')
    seal = json.loads(path.read_bytes())
    manifest = arm['manifest']
    if seal.get('arm_id') != manifest['arm_id'] or seal.get('manifest_sha256') != arm['manifest_sha256']:
        raise ValueError('sample_manifest_mismatch')
    samples = seal.get('samples')
    if not isinstance(samples, list) or not samples:
        raise ValueError('empty_sample')
    cutoff = date.fromisoformat(seal['cutoff_date']).isoformat()
    end = date.fromisoformat(manifest['dsl']['end_date']).isoformat()
    wanted = {}
    for sample in samples:
        if not isinstance(sample, dict) or set(sample) != {'meeting', 'race', 'snapshot_sha256'}:
            raise ValueError('invalid_sample')
        meeting, race, sha = sample['meeting'], sample['race'], sample['snapshot_sha256']
        if (not isinstance(meeting, str) or Path(meeting).name != meeting or meeting in ('.', '..')
                or type(race) is not int or race < 1 or not isinstance(sha, str)
                or not re.fullmatch(r'[0-9a-f]{64}', sha)):
            raise ValueError('invalid_sample_key')
        day = date.fromisoformat(meeting[:10]).isoformat()
        if day > cutoff or day > end:
            raise ValueError('sample_outside_window')
        key = (meeting, race)
        if key in wanted:
            raise ValueError('duplicate_sample')
        wanted[key] = sha
    rebuilt = []
    for meeting in sorted({key[0] for key in wanted}):
        folder = Path(meetings_root) / meeting
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError('meeting_unavailable')
        races, _ = forward.collect_meeting(arm, folder, core, observation_root)
        by_key = {(r['meeting'], r['race']): r for r in races}
        if len(by_key) != len(races):
            raise ValueError('duplicate_reconstructed_race')
        for key, sha in wanted.items():
            if key[0] != meeting:
                continue
            race = by_key.get(key)
            if race is None or race['snapshot_sha256'] != sha or race['date'] != meeting[:10]:
                raise ValueError('snapshot_mismatch')
            rebuilt.append(race)
    rebuilt.sort(key=lambda r: (r['date'], r['meeting'], r['race']))
    counts = forward.forward_counts(arm, rebuilt)
    if counts['cutoff'] != cutoff or counts['races_at_cutoff'] != len(rebuilt):
        raise ValueError('invalid_sample_cutoff')
    if seal.get('counts') != counts:
        raise ValueError('sample_counts_mismatch')
    return rebuilt


def evaluate_sealed(arm, seal_path, meetings_root, *, core=None, observation_root=None):
    """Return statistics and m3 market comparison; all outcomes read after verification."""
    if core is None:
        import sys
        reflector = forward._RACING.parent / 'race_reflector' / 'scripts'
        if str(reflector) not in sys.path:
            sys.path.insert(0, str(reflector))
        import unified_reflector_core as core
    races = verified_sample(arm, seal_path, meetings_root, core=core, observation_root=observation_root)
    results = {}
    for meeting in sorted({r['meeting'] for r in races}):
        path = core.find_existing_results_file('hkjc', Path(meetings_root) / meeting)
        if path is None or Path(path).suffix.lower() != '.json':
            raise ValueError('results_unavailable')
        results[meeting] = core.load_structured_results('hkjc', Path(path))
    base, candidate = [], []
    for race in races:
        outcome = results[race['meeting']].get(race['race'])
        if not outcome or outcome.get('scratched_horse_numbers') or outcome.get('scratched_horse_names'):
            raise ValueError('incomplete_result_field')
        rows = outcome['results']
        outcome_by_no = {row['horse_no']: row for row in rows}
        if len(outcome_by_no) != len(rows) or set(outcome_by_no) != {row['horse_no'] for row in race['rows']}:
            raise ValueError('incomplete_result_field')
        for side, target in (('a', base), ('b', candidate)):
            market_rows = []
            for row in race['rows']:
                result = outcome_by_no[row['horse_no']]
                row['winner'] = result['placing'] == 1
                try:
                    price = float(result['odds'])
                    if not math.isfinite(price) or price <= 1:
                        price = None
                except (TypeError, ValueError):
                    price = None
                market_rows.append({'name': str(row['horse_no']), 'pos': result['placing'],
                                    'ability': math.log(row[side]), 'sp': price})
            target.append({k: race[k] for k in ('date', 'meeting', 'race')} | {'rows': market_rows})
    stats = paired_logloss(races)
    market = {'status': 'market_unavailable'}
    try:
        import market_ruler
        result = market_ruler.evaluate(base, candidate)
        gap = result['paired']['gap_change']
        value = gap.get('dll_per_race')
        if (result.get('common_races') == len(races) and not result.get('mismatched_races')
                and not result.get('fit_failures') and value is not None and math.isfinite(value)):
            market = {'status': 'available', 'gap_change': value, 'details': gap}
    except (ImportError, KeyError, ValueError, TypeError, ArithmeticError):
        pass
    return {'statistics': stats, 'market': market, 'guardrail': 'guardrail_unavailable',
            'verdict': 'UNDETERMINED', 'reason': 'guardrail_unavailable'}


def family_statistics(family, evaluations):
    """Compute Holm with the pre-registered family size; never issue a PASS."""
    from holm import holm
    m = len(family['members'])
    if not m or len(evaluations) > m or family.get('alpha') != 0.05 or family.get('correction') != 'holm':
        raise ValueError('invalid_family')
    pvalues = {}
    for arm_id, ev in evaluations.items():
        if not isinstance(arm_id, str) or arm_id.startswith('~'):
            raise ValueError('invalid_arm_id')
        p = (ev.get('statistics') or {}).get('p_dlogloss_ge0_boot')
        pvalues[arm_id] = float(p) if type(p) in (int, float) and math.isfinite(p) and 0 <= p <= 1 else 1.0
    for i in range(m - len(evaluations)):
        pvalues[f'~missing-{i}'] = 1.0
    adjusted = holm(pvalues, 0.05)
    return {arm_id: {'holm': adjusted[arm_id], 'verdict': 'UNDETERMINED',
                     'reason': 'guardrail_unavailable'} for arm_id in evaluations}


def judge_family(family_id, root, meetings_root, *, today=None, core=None, observation_root=None):
    """Close and judge a whole registered family once, without changing any model."""
    import calendar
    import fcntl
    import os
    import tempfile
    import learning_registry as registry
    from learning_snapshot_observer import fixed_observations, unchanged_observations

    root = Path(root)
    if not registry.SAFE.fullmatch(family_id):
        raise ValueError('invalid family id')
    folder = root / 'learning' / 'forward' / 'hkjc'
    folder.mkdir(parents=True, exist_ok=True)
    verdict_path = folder / (family_id + '.verdict.json')
    lock_path = folder / (family_id + '.judge.lock')
    if lock_path.is_symlink() or verdict_path.is_symlink():
        raise ValueError('symlink rejected')
    from datetime import datetime
    from zoneinfo import ZoneInfo
    day = date.fromisoformat(today) if isinstance(today, str) else (today or datetime.now(ZoneInfo('Asia/Hong_Kong')).date())
    with lock_path.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if verdict_path.is_symlink():
            raise ValueError('symlink rejected')
        if verdict_path.exists():
            return json.loads(verdict_path.read_text())
        with fixed_observations():
            closure = registry.read_family_closure(root, family_id)
            chain_members = closure['members'] if closure else registry.family_members(root, family_id)
            arms, rejected, error = forward.registered(root)
            if error:
                return {'state': 'registry_error', 'error': error}
            members = {aid: arms[aid] for aid in chain_members if aid in arms and arms[aid]['manifest'].get('family_id') == family_id}
            if not members:
                return {'state': 'registry_error', 'error': 'no valid family members'}
            family = next(iter(members.values()))['family']
            if any(a['family'] != family for a in members.values()) or len(chain_members) > len(family['members']):
                return {'state': 'registry_error', 'error': 'inconsistent family'}
            quarter = family['quarter']
            year, q = int(quarter[:4]), int(quarter[-1])
            month = q * 3
            if day < date(year, month, calendar.monthrange(year, month)[1]):
                return {'state': 'waiting_family', 'waiting_for': ['quarter_end']}
            waiting, expired = [], []
            for aid, arm in members.items():
                sample = folder / (aid + '.sample.json')
                if sample.is_symlink():
                    raise ValueError('sample symlink rejected')
                expiry = folder / (aid + '.expired.json')
                if expiry.is_symlink():
                    raise ValueError('expiry symlink rejected')
                if not sample.exists() and not expiry.exists():
                    if day <= date.fromisoformat(arm['manifest']['dsl']['end_date']):
                        waiting.append(aid)
                    else:
                        expired.append(aid)
            if expired:
                def seal_expired():
                    for aid in expired:
                        forward.seal_once(folder / (aid + '.expired.json'),
                                          {'arm_id': aid, 'manifest_sha256': members[aid]['manifest_sha256']})
                with unchanged_observations():
                    if not registry.run_if_family_unchanged(root, family_id, chain_members, seal_expired):
                        return {'state': 'waiting_family', 'waiting_for': ['registrations_changed']}
            if waiting:
                return {'state': 'waiting_family', 'waiting_for': waiting}
            if closure is None:
                with unchanged_observations():
                    closure = registry.close_family(root, family_id, expect_members=chain_members)
                if closure is None:
                    return {'state': 'waiting_family', 'waiting_for': ['registrations_changed']}
            evaluations = {}
            for aid, arm in members.items():
                sample = folder / (aid + '.sample.json')
                if (folder / (aid + '.expired.json')).exists() or not sample.exists():
                    ev = {'verdict': 'UNDETERMINED', 'reason': 'expired_missing_sample'}
                else:
                    try:
                        ev = evaluate_sealed(arm, sample, meetings_root, core=core, observation_root=observation_root)
                    except (OSError, ValueError, KeyError, TypeError, UnicodeError) as exc:
                        ev = {'verdict': 'UNDETERMINED', 'reason': 'data_unavailable', 'detail': str(exc)}
                evaluations[aid] = ev
            stats = family_statistics(family, evaluations)
            for aid in evaluations:
                evaluations[aid]['family'] = stats[aid]['holm']
            result = {'state': 'evaluated', 'family_id': family_id, 'family_sha256': family['sha256'],
                      'closure': closure, 'rejected': rejected, 'evaluations': evaluations}
            with unchanged_observations():
                fd, tmp = tempfile.mkstemp(dir=folder, prefix='.' + family_id, suffix='.tmp')
                try:
                    with os.fdopen(fd, 'w', encoding='utf-8') as fh:
                        json.dump(result, fh, ensure_ascii=False, sort_keys=True, allow_nan=False)
                        fh.write('\n'); fh.flush(); os.fsync(fh.fileno())
                    os.replace(tmp, verdict_path)
                    registry.fsync_dir(folder)
                finally:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
            return result
