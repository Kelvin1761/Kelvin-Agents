"""HKJC registered forward blind progress collection (no outcome reads)."""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path
from datetime import date
from zoneinfo import ZoneInfo

_RACING = Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts'
if str(_RACING) not in sys.path:
    sys.path.insert(0, str(_RACING))


def paired_probabilities(rows, beta_win, delta_logit):
    """Compute paired A/B win probabilities for an already verified full field.

    The caller must validate registration, witness, atom and field completeness.
    """
    if (type(beta_win) not in (int, float) or not math.isfinite(beta_win) or beta_win <= 0
            or type(delta_logit) not in (int, float) or not math.isfinite(delta_logit)
            or delta_logit >= 0 or not isinstance(rows, list) or len(rows) < 2):
        raise ValueError('invalid treatment or field')
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('invalid runner')
        number, raw, group = row.get('horse_no'), row.get('raw'), row.get('group')
        if (type(number) is not int or number < 1 or number in seen
                or type(raw) not in (int, float) or not math.isfinite(raw)
                or type(group) is not bool):
            raise ValueError('invalid or unpaired runner')
        seen.add(number)
    from model_probability import win_probs
    raw = [row['raw'] for row in rows]
    # Reuse the sole win-probability mapping. Adding delta/beta to raw is
    # algebraically identical to adding delta to the group's win logit.
    treated = [row['raw'] + (delta_logit / beta_win if row['group'] else 0)
               for row in rows]
    if any(not math.isfinite(value) for value in treated):
        raise ValueError('nonfinite treated score')
    a, b = win_probs(raw, beta_win), win_probs(treated, beta_win)
    if not all(math.isfinite(float(x)) for x in (*a, *b)):
        raise ValueError('nonfinite probability')
    return [{'horse_no': row['horse_no'], 'group': row['group'],
             'a': float(pa), 'b': float(pb)} for row, pa, pb in zip(rows, a, b)]


def registered(root=None):
    """Read verified HKJC v2 registrations; isolate invalid individual arms.

    A broken chain stops the entire source. Nothing in this function reads races.
    """
    import learning_arm_dsl as dsl
    import learning_proposer
    import learning_quota
    import learning_registry as registry
    from learning_chain import Chain
    from hypothesis_judge import control_root

    try:
        root = Path(root) if root is not None else Path(control_root())
        chain = Chain(root, 'registrations')
        arms, rejected = {}, []
        with chain.locked():
            rows = chain.verify()
            counts = {}
            for row in rows:
                aid = row.get('arm_id')
                if isinstance(aid, str):
                    counts[aid] = counts.get(aid, 0) + 1
            for row in rows:
                aid, sha = row.get('arm_id'), row.get('manifest_sha256')
                try:
                    if (row.get('event') != 'register' or not isinstance(aid, str)
                            or not registry.SAFE.fullmatch(aid) or counts[aid] != 1
                            or not isinstance(sha, str) or not registry.SHA.fullmatch(sha)):
                        raise ValueError('invalid or duplicate registration')
                    folder = root / 'learning' / 'arms' / aid
                    path = folder / (sha + '.json')
                    if any(p.is_symlink() for p in (folder.parent.parent, folder.parent, folder, path)):
                        raise ValueError('manifest symlink rejected')
                    if list(folder.glob('*.json')) != [path]:
                        raise ValueError('manifest missing or conflict')
                    raw = path.read_bytes()
                    if hashlib.sha256(raw).hexdigest() != sha:
                        raise ValueError('manifest hash mismatch')
                    manifest = dsl.load_dsl_json(raw.decode('utf-8'))
                    if manifest.get('arm_id') != aid or manifest.get('registered_at') != row.get('at'):
                        raise ValueError('manifest registration mismatch')
                    if 'family_id' in row and row['family_id'] != manifest.get('family_id'):
                        raise ValueError('chain family differs from manifest')
                    obj = manifest.get('dsl') or {}
                    if obj.get('domain') != 'hkjc' or obj.get('version') != 2:
                        continue
                    learning_proposer.validate_hkjc_prob_mapping(manifest.get('prob_mapping'), manifest.get('proposed_at') or manifest['registered_at'])
                    learning_quota.validate_manifest_unit(manifest)
                    at = dsl._utc(manifest['registered_at'])
                    family = dsl.read_family(manifest.get('family_id'), 'hkjc', at.date(), root=root)
                    member = json.loads(json.dumps(dsl.mechanism_key('hkjc', obj['cohort'], obj['direction'])))
                    template = dsl.TEMPLATES.get(obj.get('template_id'), {})
                    if (not family or family['sha256'] != manifest.get('family_digest')
                            or obj.get('family') != manifest.get('family_id') or member not in family['members']
                            or obj.get('cohort') != [template.get('atom')]
                            or any(obj.get(k) != template.get(k) for k in ('domain', 'direction', 'ruler', 'N', 'min_days', 'params'))):
                        raise ValueError('invalid or changed family or template')
                    hk_day = at.astimezone(ZoneInfo('Asia/Hong_Kong')).date()
                    if (set(obj) != set(dsl.V2_FIELDS) or type(obj['version']) is not int
                            or date.fromisoformat(obj['end_date']) <= hk_day
                            or (template.get('min_quarter') and manifest['family_id'][-6:] < template['min_quarter'])):
                        raise ValueError('invalid HKJC v2 registration')
                    registry.verify_registered_frozen(root, manifest)
                    arms[aid] = {'manifest': manifest, 'manifest_sha256': sha, 'family': family}
                except (OSError, ValueError, TypeError, KeyError, UnicodeError) as exc:
                    rejected.append({'arm_id': aid, 'reason': str(exc)})
        return arms, rejected, None
    except Exception as exc:  # fail closed if chain or lock is unavailable
        return {}, [], f'{type(exc).__name__}: {exc}'


def collect_meeting(arm, meeting_dir, core=None, observation_root=None, snapshot_sha256=None):
    """Collect only authenticated pre-race data; never open results."""
    import re
    import learning_arm_dsl as dsl
    import learning_sealed_extract as sealed
    from immutable_snapshot import bounded_regular_read
    from learning_snapshot_observer import WitnessOffline
    from wongchoi_paths import SnapshotArchiveOffline, is_snapshot_staging_dir, prediction_snapshot_dir

    if core is None:
        reflector = _RACING.parent / 'race_reflector' / 'scripts'
        if str(reflector) not in sys.path:
            sys.path.insert(0, str(reflector))
        import unified_reflector_core as core
    meeting_dir = Path(meeting_dir)
    info = {'source': 'snapshot', 'excluded': {}}
    def exclude(reason):
        info['excluded'][reason] = info['excluded'].get(reason, 0) + 1
    try:
        for name in ('Prediction_Snapshots', '_prediction_snapshots'):
            prediction_snapshot_dir(meeting_dir, name)
        if snapshot_sha256 is None:
            snapshot, created, cutoff = core.select_prerace_snapshot(meeting_dir, 'hkjc')
        else:
            from datetime import datetime
            cutoff = core.first_post_time(meeting_dir)
            snapshot = created = None
            for name in ('Prediction_Snapshots', '_prediction_snapshots'):
                for candidate in prediction_snapshot_dir(meeting_dir, name).glob('*/manifest.json'):
                    if is_snapshot_staging_dir(candidate.parent):
                        continue
                    try:
                        raw = bounded_regular_read(candidate)
                        if hashlib.sha256(raw).hexdigest() != snapshot_sha256:
                            continue
                        timestamp = datetime.fromisoformat(json.loads(raw)['created_at'])
                        if cutoff is not None and timestamp.tzinfo is not None and timestamp < cutoff:
                            snapshot, created = candidate.parent, timestamp
                            break
                    except (OSError, ValueError, KeyError, TypeError):
                        continue
                if snapshot is not None:
                    break
    except SnapshotArchiveOffline as exc:
        raise WitnessOffline(str(exc)) from exc
    if snapshot is None or created is None or cutoff is None:
        return [], dict(info, source='no_snapshot')
    try:
        snapshot = Path(snapshot)
        manifest_raw = bounded_regular_read(snapshot / 'manifest.json')
        manifest = json.loads(manifest_raw)
        names = [entry['name'] for entry in manifest['files']]
        # Only dependencies of the sealed extractor, never results files.
        allowed = lambda n: (n in ('Race_Start_Times.sealed.json', 'Extraction_Readiness.json')
                             or bool(re.fullmatch(r'Race_\d+_Logic\.json', n))
                             or (n.endswith('排位表.md') and '/' not in n and '\\' not in n))
        sources = {n: bounded_regular_read(snapshot / n) for n in names if allowed(n)}
        numbers = sorted(int(m.group(1)) for n in sources if (m := re.fullmatch(r'Race_(\d+)_Logic\.json', n)))
        races = []
        if not numbers:
            exclude('missing_logic')
        for number in numbers:
            key = {'meeting': meeting_dir.name, 'race': number}
            ok, reasons, ev = sealed.validate_sealed_extract('hkjc', None, key, manifest_bytes=manifest_raw,
                        sources=sources, extractor_id='hkjc-v1', observation_root=observation_root)
            if not ok:
                exclude(reasons[0]); continue
            observed = ev.get('observed_at')
            decision = ev.get('decision_at')
            earliest = min(dsl._utc(ev['cutoff']), dsl._utc(cutoff.isoformat()))
            # registered < decision <= witnessed < earliest cutoff: a snapshot
            # built before registration must not count even if witnessed later.
            if not observed or not decision:
                exclude('no_witness'); continue
            registered_at = dsl._utc(arm['manifest']['registered_at'])
            decision_at = dsl._utc(decision)
            if (decision_at != dsl._utc(created.isoformat())
                    or not registered_at < decision_at <= dsl._utc(observed) < earliest):
                exclude('order'); continue
            doc = json.loads(sources[f'Race_{number}_Logic.json'])
            horses = doc['horses']
            if not isinstance(horses, dict) or len(horses) < 2:
                exclude('invalid_field'); continue
            rows = []
            reason = None
            for k, horse in horses.items():
                try:
                    n = int(horse.get('horse_number') or k)
                    raw = horse['python_auto']['ability_score_raw']
                    if type(raw) not in (int, float) or not math.isfinite(raw):
                        raise ValueError('missing_raw')
                except (ValueError, TypeError, KeyError, AttributeError):
                    reason = 'missing_raw'; break
                ok, why, _ = sealed.validate_sealed_extract('hkjc', arm['manifest']['dsl']['cohort'][0],
                    {**key, 'horse_no': n}, manifest_bytes=manifest_raw, sources=sources,
                    extractor_id='hkjc-v1', observation_root=observation_root)
                if not ok and why != ['atom_mismatch']:
                    reason = why[0]; break
                rows.append({'horse_no': n, 'raw': raw, 'group': ok})
            if reason:
                exclude(reason); continue
            try:
                paired = paired_probabilities(rows, arm['manifest']['prob_mapping']['beta_win'],
                                              arm['manifest']['power_report']['frozen']['delta_logit'])
            except (ValueError, KeyError, TypeError):
                exclude('invalid_field'); continue
            day = dsl._utc(ev['cutoff']).astimezone(ZoneInfo('Asia/Hong_Kong')).date().isoformat()
            races.append({'date': day, 'meeting': meeting_dir.name, 'race': number,
                          'snapshot_sha256': ev['manifest_sha256'], 'rows': paired})
        return races, info
    except WitnessOffline:
        raise
    except (OSError, ValueError, KeyError, TypeError, UnicodeError) as exc:
        exclude('invalid_snapshot')
        return [], info


def collect(arm, meetings, core=None, observation_root=None):
    from collections import Counter
    from learning_snapshot_observer import WitnessOffline, verified_observations
    races, sources, excluded, offline = [], Counter(), Counter(), []
    try:
        verified_observations(root=observation_root)
    except WitnessOffline:
        return [], {'meetings': {}, 'excluded': {}, 'offline': ['witness']}
    for meeting in sorted(map(Path, meetings)):
        try:
            got, info = collect_meeting(arm, meeting, core, observation_root)
        except WitnessOffline:
            offline.append(meeting.name)
            continue
        sources[info['source']] += 1
        excluded.update(info['excluded'])
        races.extend(got)
    return sorted(races, key=lambda r: (r['date'], r['meeting'], r['race'])), {
        'meetings': dict(sources), 'excluded': dict(excluded), 'offline': offline}


def sample_ready(races, days, minimum, min_days):
    return (type(races) is int and type(days) is int and type(minimum) is int and type(min_days) is int
            and races >= minimum and days >= min_days)


def _race_day_counts(arm, dates):
    from collections import Counter
    counts = Counter(dates)
    cutoff = None
    total = 0
    for days, day in enumerate(sorted(counts), 1):
        total += counts[day]
        if sample_ready(total, days, arm['manifest']['dsl']['N'], arm['manifest']['dsl']['min_days']):
            cutoff = day
            break
    return {'races': sum(counts.values()), 'days': len(counts),
            'cutoff': cutoff, 'races_at_cutoff': total if cutoff else None,
            'days_at_cutoff': days if cutoff else None}


def forward_counts(arm, races):
    counts = _race_day_counts(arm, (r['date'] for r in races))
    counts['matched_horses'] = sum(sum(row['group'] for row in r['rows']) for r in races)
    return counts


def status(arm, races, sources, today=None):
    from datetime import datetime, timezone
    counts = forward_counts(arm, races)
    paused = bool(sources['offline'])
    today = today or datetime.now(ZoneInfo('Asia/Hong_Kong')).date()
    expired = not paused and not counts['cutoff'] and today > date.fromisoformat(arm['manifest']['dsl']['end_date'])
    state = 'paused' if paused else 'ready' if counts['cutoff'] else 'expired' if expired else 'collecting'
    return {'arm_id': arm['manifest']['arm_id'], 'manifest_sha256': arm['manifest_sha256'],
            'state': state, 'paused': paused, 'ready': state == 'ready', 'expired': expired,
            'counts': counts, 'sources': sources, 'outcomes_visible': False,
            'generated_at': datetime.now(timezone.utc).isoformat()}


def seal_once(path, payload):
    """Publish immutable JSON once; identical repeats are idempotent."""
    import os
    import tempfile
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name, suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(raw); fh.flush(); os.fsync(fh.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != raw:
                raise ValueError('immutable seal differs')
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            try:
                os.fsync(dir_fd)
            except OSError as exc:
                raise RuntimeError('seal directory fsync failed') from exc
        finally:
            os.close(dir_fd)
    finally:
        os.unlink(tmp)



def _resolve_arm(arm, folder, meetings_root, *, today=None, core=None, observation_root=None, timeout=10):
    """Atomically decide sample versus expiry, using only blind observations."""
    import fcntl
    import os
    import time
    import learning_arm_dsl as dsl
    from learning_snapshot_observer import WitnessOffline
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    aid = arm['manifest']['arm_id']
    sample, expiry, lock_path = (folder / (aid + suffix) for suffix in
                                 ('.sample.json', '.expired.json', '.arm.lock'))
    if any(p.is_symlink() for p in (sample, expiry, lock_path)):
        raise ValueError('symlink rejected')
    sample_preexisting = sample.exists()
    with lock_path.open('a') as lock:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    return {'state': 'paused', 'reason': 'arm_lock_timeout'}
                time.sleep(min(.05, max(0, deadline - time.monotonic())))
        if any(p.is_symlink() for p in (sample, expiry)):
            raise ValueError('symlink rejected')
        if sample.exists() and expiry.exists():
            raise ValueError('樣本封印同到期標記同時存在')
        if sample.exists() and sample_preexisting:
            # 上次可能 link 咗但目錄 fsync 失敗：信之前先確認落盤
            dir_fd = os.open(folder, os.O_RDONLY)
            try:
                try:
                    os.fsync(dir_fd)
                except OSError as exc:
                    raise RuntimeError('seal directory fsync failed') from exc
            finally:
                os.close(dir_fd)
            return {'state': 'ready'}
        if expiry.exists():
            return {'state': 'expired'}
        try:
            start = dsl._utc(arm['manifest']['registered_at']).astimezone(ZoneInfo('Asia/Hong_Kong')).date().isoformat()
            meetings = [p for p in Path(meetings_root).iterdir() if p.is_dir() and start <= p.name[:10] <= arm['manifest']['dsl']['end_date']]
            races, sources = collect(arm, meetings, core, observation_root)
        except (OSError, WitnessOffline) as exc:
            return {'state': 'paused', 'reason': str(exc)}
        state = status(arm, races, sources, today=today)
        if sample.exists() and not sample_preexisting and not state['ready']:
            raise ValueError('immutable seal differs')
        if state['ready']:
            cutoff = state['counts']['cutoff']
            selected = [r for r in races if r['date'] <= cutoff]
            from learning_snapshot_observer import unchanged_observations
            with unchanged_observations():
                seal_once(sample, {'arm_id': aid, 'manifest_sha256': arm['manifest_sha256'],
                'cutoff_date': cutoff, 'counts': forward_counts(arm, selected), 'sources': sources,
                'samples': [{'meeting': r['meeting'], 'race': r['race'], 'snapshot_sha256': r['snapshot_sha256']} for r in selected]})
        elif state['expired']:
            from learning_snapshot_observer import unchanged_observations
            with unchanged_observations():
                seal_once(expiry, {'arm_id': aid, 'manifest_sha256': arm['manifest_sha256']})
        return state


def _complete_state(state, arm_id, manifest_sha256):
    """Short lock/expiry/offline returns carry the full blind-status schema.

    The tracker rejects anything without identity and integer counts, which
    used to turn a paused or expired arm into `unknown` and drop the reason.
    """
    from datetime import datetime, timezone
    if isinstance(state, dict) and 'arm_id' in state and 'counts' in state:
        return state
    state = dict(state or {})
    name = state.get('state') if state.get('state') in ('paused', 'ready', 'expired', 'collecting') else 'paused'
    reason = state.get('reason')
    return {'arm_id': arm_id, 'manifest_sha256': manifest_sha256, 'state': name,
            'paused': name == 'paused', 'ready': name == 'ready', 'expired': name == 'expired',
            # Counts are unknown on these paths; 0 is reported with counts_known=False.
            'counts': {'races': 0, 'days': 0, 'matched_horses': None, 'cutoff': None},
            'counts_known': False,
            'sources': {'offline': [reason] if reason else [], 'excluded': {}, 'meetings': {}},
            'reason': reason, 'outcomes_visible': False,
            'generated_at': datetime.now(timezone.utc).isoformat()}


def resolve_arm(*args, **kwargs):
    from learning_snapshot_observer import fixed_observations, WitnessOffline, WitnessChanged
    try:
        with fixed_observations():
            return _resolve_arm(*args, **kwargs)
    except (WitnessOffline, WitnessChanged, OSError) as exc:
        return {'state': 'paused', 'reason': str(exc)}

def main(argv=None):
    import argparse
    import os
    import tempfile
    from hypothesis_judge import control_root
    from wongchoi_paths import HK_RACING
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['status', 'judge'])
    parser.add_argument('--arm')
    parser.add_argument('--family')
    args = parser.parse_args(argv)
    root = Path(control_root())
    if args.command == 'judge':
        if not args.family or args.arm:
            parser.error('judge requires --family and does not accept --arm')
        from hkjc_forward_judge import judge_family
        result = judge_family(args.family, root, HK_RACING)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return result
    if not args.arm or args.family:
        parser.error('status requires --arm and does not accept --family')
    arms, rejected, error = registered(root)
    if error:
        raise RuntimeError(error)
    if args.arm not in arms:
        raise ValueError(f'arm unavailable: {args.arm}; rejected={rejected}')
    arm = arms[args.arm]
    folder = root / 'learning' / 'forward' / 'hkjc'
    seal_path = folder / (args.arm + '.sample.json')
    if seal_path.is_symlink():
        raise ValueError('invalid sample seal')
    seal_preexisting = seal_path.exists()
    if seal_preexisting:
        # 上次可能 link 咗但目錄 fsync 失敗：信封印之前先確認落盤
        dir_fd = os.open(folder, os.O_RDONLY)
        try:
            try:
                os.fsync(dir_fd)
            except OSError as exc:
                raise RuntimeError('seal directory fsync failed') from exc
        finally:
            os.close(dir_fd)
    state = _complete_state(resolve_arm(arm, folder, HK_RACING), args.arm, arm['manifest_sha256'])
    # Once sealed, first run and every rerun report from the seal itself —
    # but a seal that only appeared during this run is trusted only if this run's
    # resolver itself sealed it (ready); otherwise its durability was never confirmed.
    if seal_path.exists() and (seal_preexisting or state.get('state') == 'ready'):
        from datetime import datetime, timezone
        seal = json.loads(seal_path.read_bytes())
        if (seal.get('arm_id') != args.arm or seal.get('manifest_sha256') != arm['manifest_sha256']
                or not isinstance(seal.get('samples'), list) or not seal['samples']):
            raise ValueError('invalid sample seal')
        samples = seal['samples']
        keys = {(s['meeting'], s['race']) for s in samples}
        if len(keys) != len(samples) or any(type(race) is not int or race < 1 for _, race in keys):
            raise ValueError('invalid sealed race keys')
        dates = [date.fromisoformat(meeting[:10]).isoformat() for meeting, _ in keys]
        counts = _race_day_counts(arm, dates)
        cutoff = date.fromisoformat(seal['cutoff_date']).isoformat()
        if counts['cutoff'] is None:
            raise ValueError('樣本封印未達登記場數或港日數')
        if counts['cutoff'] != cutoff or max(dates) != cutoff or cutoff > arm['manifest']['dsl']['end_date']:
            raise ValueError('invalid sample cutoff')
        saved = seal.get('counts', {})
        if not isinstance(saved, dict) or any(saved[k] != v for k, v in counts.items() if k in saved):
            raise ValueError('樣本封印計數同逐場記錄矛盾')
        counts['matched_horses'] = saved.get('matched_horses')
        state = {'arm_id': args.arm, 'manifest_sha256': arm['manifest_sha256'],
                 'state': 'ready', 'paused': False, 'ready': True, 'expired': False,
                 'counts': counts, 'sources': seal.get('sources', {'sealed': True, 'offline': []}),
                 'outcomes_visible': False, 'generated_at': datetime.now(timezone.utc).isoformat()}
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix='.' + args.arm, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2); fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, folder / (args.arm + '.json'))
        dir_fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    return state


if __name__ == '__main__':
    main()
