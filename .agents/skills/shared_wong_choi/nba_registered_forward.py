"""NBA registered arm blind-phase collection; never reads game results.

This module deliberately contains no result or production-data reader.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo
from collections import Counter
from datetime import date, datetime, timezone
import nba_registered_arm


def paired_probabilities(rows, frozen):
    """Pair the published probability with the frozen treatment, per leg."""
    paired = []
    for row in rows:
        group = row['group']
        p = row['p_final']
        identity = row.get('probability_model_id')
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError('missing probability model id')
        b = nba_registered_arm.apply_offset(p, group, frozen)
        paired.append({**row, 'a': p, 'b': b})
    return paired


def forward_counts(arm, legs, excluded=None):
    """Count unique matched legs, games and Sydney dates through the first full day."""
    by_key = {}
    for leg in legs:
        key = tuple(leg[k] for k in ('date', 'game', 'player', 'market', 'line', 'side'))
        date.fromisoformat(key[0])
        if key in by_key and by_key[key] != leg:
            raise ValueError('conflicting duplicate leg')
        by_key[key] = leg
    rows = list(by_key.values())
    daily = Counter(row['date'] for row in rows)
    total = 0
    cutoff = None
    days_at_cutoff = None
    for days, day in enumerate(sorted(daily), 1):
        total += daily[day]
        if total >= arm['manifest']['dsl']['N'] and days >= arm['manifest']['dsl']['min_days']:
            cutoff, days_at_cutoff = day, days
            break
    return {'legs': len(rows), 'games': len({(r['date'], r['game']) for r in rows}),
            'days': len(daily), 'excluded': dict(excluded or {}), 'cutoff': cutoff,
            'legs_at_cutoff': total if cutoff else None, 'days_at_cutoff': days_at_cutoff}


def status(arm, legs, sources, today=None):
    """Report blind progress; unavailable witness always pauses collection."""
    from zoneinfo import ZoneInfo
    counts = forward_counts(arm, legs, sources.get('excluded'))
    paused = bool(sources.get('offline'))
    today = today or datetime.now(ZoneInfo('Australia/Sydney')).date()
    expired = not paused and not counts['cutoff'] and today > date.fromisoformat(arm['manifest']['dsl']['end_date'])
    # Include the entire cutoff Sydney day, including later games that have
    # not yet been witnessed when the threshold is first reached.
    full_day = bool(counts['cutoff']) and today > date.fromisoformat(counts['cutoff'])
    state = 'paused' if paused else 'ready' if full_day else 'expired' if expired else 'collecting'
    return {'arm_id': arm['manifest']['arm_id'], 'manifest_sha256': arm['manifest_sha256'],
            'state': state, 'paused': paused, 'ready': state == 'ready', 'expired': expired,
            'counts': counts, 'sources': sources, 'outcomes_visible': False,
            'generated_at': datetime.now(timezone.utc).isoformat()}


def seal_once(path, payload):
    """Use the existing immutable, atomic seal implementation."""
    from hkjc_registered_forward import seal_once as seal
    return seal(path, payload)


def registered(root=None):
    """Read verified NBA v2 registrations; isolate invalid individual arms.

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
                    if obj.get('domain') != 'nba' or obj.get('version') != 2:
                        continue
                    learning_quota.validate_manifest_unit(manifest)
                    at = dsl._utc(manifest['registered_at'])
                    family = dsl.read_family(manifest.get('family_id'), 'nba', at.date(), root=root)
                    member = json.loads(json.dumps(dsl.mechanism_key('nba', obj['cohort'], obj['direction'])))
                    valid, reasons = dsl.validate_dsl(obj, at.astimezone(ZoneInfo('Australia/Sydney')).date(), root=root)
                    if (not family or family['sha256'] != manifest.get('family_digest')
                            or obj.get('family') != manifest.get('family_id') or member not in family['members']
                            or not valid):
                        raise ValueError('invalid or changed family or template: ' + str(reasons))
                    registry.verify_registered_frozen(root, manifest)
                    frozen = manifest['power_report']['frozen']
                    treatment = nba_registered_arm.load_fixed(root, aid, frozen['sha256'], obj['template_id'], frozen['delta_logit'])
                    arms[aid] = {'manifest': manifest, 'manifest_sha256': sha, 'family': family, 'treatment': treatment}
                except (OSError, ValueError, TypeError, KeyError, UnicodeError) as exc:
                    rejected.append({'arm_id': aid, 'reason': str(exc)})
        return arms, rejected, None
    except Exception as exc:  # fail closed if chain or lock is unavailable
        return {}, [], f'{type(exc).__name__}: {exc}'


def collect(arm, roots, *, observation_root=None):
    """Collect sealed sidecars from both live and archived snapshot directories."""
    from learning_snapshot_observer import fixed_observations, _FIXED_ROWS, WitnessOffline
    try:
        if _FIXED_ROWS.get() is not None:
            return _collect_fixed(arm, roots, observation_root=observation_root)
        with fixed_observations(root=observation_root):
            return _collect_fixed(arm, roots, observation_root=observation_root)
    except WitnessOffline as exc:
        return [], {'offline': [str(exc)], 'excluded': {}}


def _collect_fixed(arm, roots, *, observation_root=None):
    import re
    import learning_sealed_extract as sealed
    import learning_arm_dsl as dsl
    from immutable_snapshot import bounded_regular_read
    from learning_snapshot_observer import WitnessOffline, _FIXED_ROWS
    from learning_chain import Chain
    from learning_snapshot_observer import _witness_root
    from wongchoi_paths import prediction_snapshot_dir, SnapshotArchiveOffline
    try:
        observations = _FIXED_ROWS.get()
        witness = json.loads(bounded_regular_read(Chain(_witness_root(observation_root), 'snapshot_observations').dir / 'snapshot_observer_status.json'))
        if witness.get('nba_live', {}).get('state') != 'succeeded' or witness.get('rows') != len(observations):
            raise WitnessOffline('NBA live witness offline')
        snapshots, seen, failed, excluded = [], set(), {}, Counter()
        start = dsl._utc(arm['manifest']['registered_at']).astimezone(ZoneInfo('Australia/Sydney')).date().isoformat()
        end = arm['manifest']['dsl']['end_date']
        allowed = re.compile(r'(?:Tip_Off_Times\.sealed\.json|NBA_Tip_Offs\.json|nba_game_data_[A-Za-z0-9_]+\.json|Sportsbet_Odds_[A-Za-z0-9_]+\.json|Game_[A-Za-z0-9_]+_Full_Analysis\.md\.market_legs\.json)\Z')
        for root in map(Path, roots):
            if not root.is_dir() or root.is_symlink():
                raise WitnessOffline('snapshot source offline')
            for day in sorted(root.iterdir()):
                if not day.is_dir() or day.is_symlink() or not re.fullmatch(r'\d{4}-\d{2}-\d{2} NBA Analysis', day.name):
                    continue
                comparison = not start <= day.name[:10] <= end
                folder = prediction_snapshot_dir(day)
                if not folder.exists():
                    continue
                if folder.is_symlink() or not folder.is_dir():
                    raise WitnessOffline('invalid snapshot directory')
                for version in sorted(folder.iterdir()):
                    if version.name.startswith('.') or version.name.endswith('.tmp'):
                        continue
                    if version.is_symlink() or not version.is_dir():
                        raise WitnessOffline('invalid snapshot version')
                    sha = None
                    try:
                        raw = bounded_regular_read(version / 'manifest.json')
                        sha = hashlib.sha256(raw).hexdigest()
                        if sha in seen:
                            continue
                        manifest = dsl.load_dsl_json(raw.decode('utf-8'))
                        names = [entry['name'] for entry in manifest['files'] if allowed.fullmatch(entry['name'])
                                 and (not comparison or not entry['name'].endswith('.market_legs.json'))]
                        if 'Tip_Off_Times.sealed.json' not in names:
                            # Older snapshots were never sealed with tip-off times: exclude, never pause.
                            seen.add(sha); excluded['no_tipoff_seal'] += 1
                            continue
                        sources = {name: bounded_regular_read(version / name) for name in names}
                        for entry in manifest['files']:
                            if entry['name'] in sources:
                                data = sources[entry['name']]
                                if hashlib.sha256(data).hexdigest() != entry['sha256']:
                                    raise ValueError('snapshot dependency hash mismatch')
                        seal = dsl.load_dsl_json(sources['Tip_Off_Times.sealed.json'].decode('utf-8'))
                        games = (set(seal.get('games', {})) | set(seal.get('candidates', {}))
                                 | set(seal.get('no_trusted_start', [])))
                        seen.add(sha)
                        for game in games:
                            key = {'date': day.name[:10], 'game': game, 'player': '_', 'market': '_', 'line': 0, 'side': 'over'}
                            snapshots.append({'entity_key': key, 'manifest_bytes': raw, 'sources': sources,
                                              'comparison_only': comparison})
                    except (OSError, ValueError, TypeError, KeyError, UnicodeError) as exc:
                        if sha is None:
                            raise WitnessOffline(f'snapshot unavailable: {version}: {exc}') from exc
                        failed[sha] = f'snapshot unavailable: {version}: {exc}'
        for sha, reason in failed.items():
            if sha not in seen:
                raise WitnessOffline(reason)
        extracted = sealed.extract_nba_forward(arm['manifest']['dsl']['cohort'][0], snapshots,
                                               registered_at=arm['manifest']['registered_at'], observation_root=observation_root)
        excluded.update(extracted['excluded'])
        frozen = arm['treatment']
        paired = paired_probabilities(extracted['samples'], frozen)
        matched = [row for row in paired if row['group']]
        excluded['not_in_cohort'] += len(paired) - len(matched)
        return matched, {'offline': [], 'excluded': dict(excluded)}
    except (OSError, WitnessOffline, SnapshotArchiveOffline) as exc:
        return [], {'offline': [str(exc)], 'excluded': {}}


def resolve_arm(arm, folder, roots, *, today=None, timeout=10):
    """Resolve the blind window under the arm and witness locks."""
    import fcntl
    import time
    from learning_snapshot_observer import fixed_observations, unchanged_observations, WitnessOffline, WitnessChanged
    folder = Path(folder)
    aid = arm['manifest']['arm_id']
    if not nba_registered_arm.SAFE_ID.fullmatch(aid):
        raise ValueError('invalid arm id')
    folder.mkdir(parents=True, exist_ok=True)
    sample, expiry, lock_path = (folder / (aid + suffix) for suffix in ('.sample.json', '.expired.json', '.arm.lock'))
    if any(path.is_symlink() for path in (sample, expiry, lock_path)):
        raise ValueError('symlink rejected')
    try:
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
            if sample.is_symlink() or expiry.is_symlink():
                raise ValueError('symlink rejected')
            if sample.exists():
                _, witness = collect(arm, ())
                if witness['offline']:
                    return status(arm, [], witness, today=today)
                data = json.loads(sample.read_bytes())
                if data.get('arm_id') != aid or data.get('manifest_sha256') != arm['manifest_sha256']:
                    raise ValueError('invalid seal identity')
                result = status(arm, data['samples'], data['sources'], today=today)
                if not result['ready'] or result['counts']['cutoff'] != data['cutoff_date']:
                    raise ValueError('invalid sample seal')
                return result
            if expiry.exists():
                return {'state': 'expired', 'reason': 'sealed expiry'}
            with fixed_observations():
                legs, sources = collect(arm, roots)
                state = status(arm, legs, sources, today=today)
                if state['ready'] or state['expired']:
                    cutoff = state['counts']['cutoff']
                    selected = [row for row in legs if cutoff and row['date'] <= cutoff]
                    with unchanged_observations():
                        # Recheck domain status even when the inventory is empty.
                        _, checked = collect(arm, ())
                        if checked['offline']:
                            return status(arm, [], checked, today=today)
                        if state['ready']:
                            seal_once(sample, {'arm_id': aid, 'manifest_sha256': arm['manifest_sha256'],
                                               'cutoff_date': cutoff, 'counts': forward_counts(arm, selected),
                                               'sources': sources, 'samples': selected})
                            state = status(arm, selected, sources, today=today)
                        else:
                            seal_once(expiry, {'arm_id': aid, 'manifest_sha256': arm['manifest_sha256']})
                elif not state['paused']:
                    with unchanged_observations():
                        _, checked = collect(arm, ())
                        if checked['offline']:
                            return status(arm, [], checked, today=today)
                return state
    except (WitnessOffline, WitnessChanged, OSError) as exc:
        return {'state': 'paused', 'reason': str(exc)}


def main(argv=None):
    import argparse
    import os
    import tempfile
    from hypothesis_judge import control_root
    from wongchoi_paths import NBA_ANALYSIS
    from learning_snapshot_observer import SCHEDULER_ROOT
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['status', 'judge'])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--arm')
    group.add_argument('--family')
    args = parser.parse_args(argv)
    root = Path(control_root())
    arms, rejected, error = registered(root)
    if error:
        raise RuntimeError(error)
    if args.command == 'judge':
        import nba_forward_judge
        family = args.family
        if args.arm:
            if args.arm not in arms:
                raise ValueError(f'arm unavailable: {args.arm}; rejected={rejected}')
            family = arms[args.arm]['manifest']['family_id']
        return nba_forward_judge.judge_family(family, root, (NBA_ANALYSIS, SCHEDULER_ROOT))
    if not args.arm:
        parser.error('status requires --arm')
    if args.arm not in arms:
        raise ValueError(f'arm unavailable: {args.arm}; rejected={rejected}')
    arm = arms[args.arm]
    folder = root / 'learning' / 'forward' / 'nba'
    state = resolve_arm(arm, folder, (NBA_ANALYSIS, SCHEDULER_ROOT))
    if 'arm_id' not in state:
        name = state['state']
        state = {'arm_id': args.arm, 'manifest_sha256': arm['manifest_sha256'], 'state': name,
                 'paused': name == 'paused', 'ready': False, 'expired': name == 'expired',
                 'counts': {'legs': 0, 'games': 0, 'days': 0, 'cutoff': None, 'excluded': {}},
                 'counts_known': False, 'sources': {'offline': [state.get('reason', '')]},
                 'outcomes_visible': False, 'generated_at': datetime.now(timezone.utc).isoformat()}
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix='.' + args.arm, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2); fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, folder / (args.arm + '.json'))
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return state


if __name__ == '__main__':
    print(json.dumps(main(), ensure_ascii=False, indent=2))
