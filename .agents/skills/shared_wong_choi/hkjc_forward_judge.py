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
        by_key = {}
        for sha in {value for key, value in wanted.items() if key[0] == meeting}:
            races, _ = forward.collect_meeting(arm, folder, core, observation_root, snapshot_sha256=sha)
            for race in races:
                key = (race['meeting'], race['race'])
                if wanted.get(key) == sha:
                    if key in by_key:
                        raise ValueError('duplicate_reconstructed_race')
                    by_key[key] = race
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


def _load_v5_ruler():
    """Import the single canonical HKJC replay ruler v5.2 module."""
    import sys
    reflector = Path(__file__).resolve().parents[1] / 'hkjc_racing' / 'hkjc_reflector' / 'scripts'
    if str(reflector) not in sys.path:
        sys.path.insert(0, str(reflector))
    import hkjc_replay_compare_v5
    return hkjc_replay_compare_v5


def _guardrail_state(ev):
    """Return ('ok' | 'failed' | 'unavailable', reason) from v5.2 guardrail output."""
    guard = ev.get('guardrail') if isinstance(ev, dict) else None
    if not isinstance(guard, dict) or guard.get('status') != 'available':
        reason = guard.get('reason') if isinstance(guard, dict) and guard.get('reason') else 'guardrail_unavailable'
        return 'unavailable', reason
    if guard.get('passed') is True and guard.get('guardrail_2') is True and guard.get('guardrail_4') is True:
        return 'ok', None
    return 'failed', 'v52_guardrail_failed'


def _market_state(ev):
    """Return ('ok' | 'worsened' | 'unavailable', reason) from m3 market_ruler output."""
    mkt = ev.get('market') if isinstance(ev, dict) else None
    if not isinstance(mkt, dict) or mkt.get('status') != 'available':
        return 'unavailable', 'market_unavailable'
    gap = mkt.get('gap_change')
    counted = mkt.get('counted_races')
    if type(gap) not in (int, float) or not math.isfinite(gap):
        return 'unavailable', 'market_unavailable'
    if counted is not None and (type(counted) is not int or counted <= 0):
        return 'unavailable', 'market_unavailable'
    if gap > 0:
        return 'worsened', 'market_gap_worsened'
    return 'ok', None


def _counts_summary(ev):
    stats = ev.get('statistics') if isinstance(ev, dict) and isinstance(ev.get('statistics'), dict) else {}
    guard = ev.get('guardrail') if isinstance(ev, dict) and isinstance(ev.get('guardrail'), dict) else {}
    mkt = ev.get('market') if isinstance(ev, dict) and isinstance(ev.get('market'), dict) else {}
    return {
        'statistics_races': stats.get('races'),
        'statistics_days': stats.get('days'),
        'guardrail_races': guard.get('races'),
        'guardrail_days': guard.get('days'),
        'market_total_races': mkt.get('total_races'),
        'market_common_races': mkt.get('common_races'),
        'market_counted_races': mkt.get('counted_races'),
        'market_counted_days': mkt.get('counted_days'),
        'market_warmup_days': mkt.get('warmup_days'),
    }


def evaluate_sealed(arm, seal_path, meetings_root, *, core=None, observation_root=None):
    """Return statistics, m3 market comparison, and v5.2 guardrails; all outcomes read after verification.

    Note on ``market_ruler`` warm-up: ``market_ruler.evaluate`` consumes its first
    ``WARMUP_DAYS`` (20) distinct race days for walk-forward calibration before
    scoring ``gap_change`` (so a 23-race, 23-day set counts 3 post-warmup races).
    Both sealed totals and post-warmup counted N are reported explicitly.
    """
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
    outcomes = []
    for race in races:
        outcome = results[race['meeting']].get(race['race'])
        if not outcome or outcome.get('scratched_horse_numbers') or outcome.get('scratched_horse_names'):
            raise ValueError('incomplete_result_field')
        rows = outcome['results']
        outcome_by_no = {row['horse_no']: row for row in rows}
        if len(outcome_by_no) != len(rows) or set(outcome_by_no) != {row['horse_no'] for row in race['rows']}:
            raise ValueError('incomplete_result_field')
        for row in race['rows']:
            row['winner'] = outcome_by_no[row['horse_no']]['placing'] == 1
        outcomes.append(outcome_by_no)
    stats = paired_logloss(races)
    base, candidate = [], []
    guard_base, guard_cand = [], []
    for race, outcome_by_no in zip(races, outcomes):
        ordered_rows = sorted(race['rows'], key=lambda r: r['horse_no'])
        meta = {k: race[k] for k in ('date', 'meeting', 'race')}
        for side, m_target, g_target in (('a', base, guard_base), ('b', candidate, guard_cand)):
            market_rows = []
            guard_horses = []
            for row in ordered_rows:
                result = outcome_by_no[row['horse_no']]
                try:
                    price = float(result['odds'])
                    if not math.isfinite(price) or price <= 1:
                        price = None
                except (TypeError, ValueError):
                    price = None
                ability = math.log(row[side])
                market_rows.append({'name': str(row['horse_no']), 'pos': result['placing'],
                                    'ability': ability, 'sp': price})
                guard_horses.append({'n': row['horse_no'], 'pos': result['placing'], 'raw': ability})
            m_target.append(meta | {'rows': market_rows})
            g_target.append(meta | {'horses': guard_horses})
    market = {
        'status': 'market_unavailable',
        'total_races': len(races),
        'common_races': None,
        'counted_races': None,
        'counted_days': None,
        'warmup_days': None,
        'warmup_excluded_races': None,
    }
    try:
        import market_ruler
        warmup_days = getattr(market_ruler, 'WARMUP_DAYS', None)
        result = market_ruler.evaluate(base, candidate)
        gap = result['paired']['gap_change']
        value = gap.get('dll_per_race')
        common_races = result.get('common_races')
        counted_races = gap.get('races') if type(gap.get('races')) is int else None
        counted_days = gap.get('days') if type(gap.get('days')) is int else None
        excluded = (common_races - counted_races) if (type(common_races) is int and type(counted_races) is int) else None
        market.update({
            'common_races': common_races,
            'counted_races': counted_races,
            'counted_days': counted_days,
            'warmup_days': warmup_days,
            'warmup_excluded_races': excluded,
        })
        if (common_races == len(races) and not result.get('mismatched_races')
                and not result.get('fit_failures') and value is not None and math.isfinite(value)
                and (counted_races is None or counted_races > 0)):
            market.update({'status': 'available', 'gap_change': value, 'details': gap})
    except (ImportError, KeyError, ValueError, TypeError, ArithmeticError):
        pass
    guardrail = {
        'status': 'unavailable',
        'ruler': 'hkjc_replay_compare_v5.2',
        'passed': False,
        'guardrail_2': False,
        'guardrail_4': False,
        'reason': 'guardrail_unavailable',
    }
    try:
        v5 = _load_v5_ruler()
        # Inputs are pre-registered log-probabilities (`beta_win * raw + const`), so
        # `top2_beta=(1.0, 1.0)` applies Plackett-Luce directly without in-sample fitting.
        guardrail = v5.evaluate_v52_guardrails(guard_base, guard_cand, top2_beta=(1.0, 1.0))
    except (ImportError, KeyError, ValueError, TypeError, ArithmeticError):
        pass
    ev = {'statistics': stats, 'market': market, 'guardrail': guardrail}
    ev['counts'] = _counts_summary(ev)
    g_state, g_reason = _guardrail_state(ev)
    m_state, m_reason = _market_state(ev)
    if g_state == 'unavailable':
        verdict, reason = 'UNDETERMINED', g_reason
    elif g_state == 'failed':
        verdict, reason = 'NO_PASS', g_reason
    elif m_state == 'unavailable':
        verdict, reason = 'UNDETERMINED', m_reason
    elif m_state == 'worsened':
        verdict, reason = 'NO_PASS', m_reason
    elif stats['delta_logloss'] >= 0:
        verdict, reason = 'NO_PASS', 'insufficient_evidence'
    else:
        verdict, reason = 'PENDING_FAMILY', 'awaiting_family_holm'
    ev['verdict'] = verdict
    ev['reason'] = reason
    return ev


def family_statistics(family, evaluations):
    """Compute Holm with the pre-registered family size and enforce v5.2 guardrails + m3 market gate."""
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
    out = {}
    for arm_id, ev in evaluations.items():
        holm_entry = adjusted[arm_id]
        counts = _counts_summary(ev)
        if not isinstance(ev, dict) or not isinstance(ev.get('statistics'), dict):
            verdict = 'UNDETERMINED'
            reason = (ev.get('reason') if isinstance(ev, dict) and ev.get('reason') else 'expired_missing_sample')
        else:
            g_state, g_reason = _guardrail_state(ev)
            m_state, m_reason = _market_state(ev)
            delta = ev['statistics'].get('delta_logloss')
            if g_state == 'unavailable':
                verdict, reason = 'UNDETERMINED', g_reason
            elif g_state == 'failed':
                verdict, reason = 'NO_PASS', g_reason
            elif m_state == 'unavailable':
                verdict, reason = 'UNDETERMINED', m_reason
            elif m_state == 'worsened':
                verdict, reason = 'NO_PASS', m_reason
            elif type(delta) in (int, float) and math.isfinite(delta) and delta < 0 and holm_entry['reject']:
                verdict, reason = 'PASS', 'paper_improvement_kelvin_decides'
            else:
                verdict, reason = 'NO_PASS', 'insufficient_evidence'
        out[arm_id] = {'holm': holm_entry, 'verdict': verdict, 'reason': reason, 'counts': counts}
    return out


def _judge_family(family_id, root, meetings_root, *, today=None, core=None, observation_root=None):
    """Close and judge a whole registered family once, without changing any model."""
    import calendar
    import fcntl
    import os
    import tempfile
    import learning_registry as registry
    from learning_snapshot_observer import fixed_observations, unchanged_observations, WitnessOffline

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
            waiting = []
            for aid, arm in members.items():
                # Tracker and judge make the same decision under the arm lock.
                state = forward.resolve_arm(arm, folder, meetings_root, today=day,
                                            core=core, observation_root=observation_root)
                if state['state'] == 'paused':
                    return {'state': 'paused', 'arm_id': aid, 'reason': state.get('reason', 'source_offline')}
                if state['state'] not in ('ready', 'expired'):
                    waiting.append(aid)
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
                    except (OSError, ValueError, KeyError, TypeError, UnicodeError, WitnessOffline) as exc:
                        return {'state': 'pending', 'arm_id': aid, 'reason': 'data_unavailable', 'detail': str(exc)}
                evaluations[aid] = ev
            stats = family_statistics(family, evaluations)
            for aid in evaluations:
                evaluations[aid]['family'] = stats[aid]['holm']
                evaluations[aid]['verdict'] = stats[aid]['verdict']
                evaluations[aid]['reason'] = stats[aid]['reason']
                evaluations[aid]['counts'] = stats[aid]['counts']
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


def judge_family(*args, **kwargs):
    from learning_snapshot_observer import WitnessOffline, WitnessChanged
    try:
        return _judge_family(*args, **kwargs)
    except (WitnessOffline, WitnessChanged) as exc:
        return {'state': 'paused', 'reason': str(exc)}
